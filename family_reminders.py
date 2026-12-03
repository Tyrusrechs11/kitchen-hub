#!/usr/bin/python3
"""Read-only Family Reminders helper for the kitchen hub Notices panel (16 Nov 2026).

Never creates, completes, edits or deletes a reminder. The HTTP server does not serve
this file or the cache. The cache stores due date, title and list name only.
"""
import json, os, signal, subprocess, time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
LONDON = ZoneInfo("Europe/London")
SCRIPT = HERE / "read_reminders.applescript"
EK_HELPER = HERE / "bin" / "read_reminders_eventkit"  # EventKit direct read (added 20 Nov 2026); AppleScript is the fallback


def now():
    return datetime.now(LONDON)


def _cfg(cfg=None):
    r = dict(list="Family", cache="data/reminders_cache.json", cache_fresh_min=15,
             cache_stale_ok_min=360, timeout_s=45, refresh_s=900)
    if cfg:
        r.update({k: v for k, v in (cfg.get("reminders") or {}).items() if not str(k).startswith("_")})
    return r


def cache_path(cfg=None):
    rel = Path(_cfg(cfg)["cache"])
    return rel if rel.is_absolute() else HERE / rel


def timeout_s(cfg=None):
    return int(_cfg(cfg)["timeout_s"])


def load_cache(cfg=None):
    """Return the parsed cache dict, or None if missing/unreadable."""
    p = cache_path(cfg)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        return None
    return d


def cache_age_min(cache, t=None):
    if not cache or not cache.get("as_of"):
        return None
    try:
        as_of = datetime.fromisoformat(cache["as_of"])
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=LONDON)
        return max(0, int(((t or now()) - as_of).total_seconds() / 60))
    except Exception:
        return None


def _atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def refresh(cfg=None, timeout=None):
    """Run the read-only AppleScript and write a new cache on success.

    On timeout or error the previous cache is left untouched. Never writes to Reminders.
    Returns a short status string with counts only — no reminder titles.
    """
    conf = _cfg(cfg)
    if timeout is None:
        timeout = int(conf["timeout_s"])
    source = "reminders-applescript"
    out = None
    if EK_HELPER.is_file():
        try:
            r = subprocess.run([str(EK_HELPER)], capture_output=True, timeout=20)
            if r.returncode == 0:
                out, source = r.stdout, "reminders-eventkit"
        except (subprocess.TimeoutExpired, OSError):
            pass
    if out is not None:
        return _parse_and_write(out, source, cfg)
    if not SCRIPT.is_file():
        return "error: read_reminders.applescript missing"
    p = subprocess.Popen(["/usr/bin/osascript", str(SCRIPT)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
        p.wait()
        return "timeout after %d s (kept previous cache)" % timeout
    err = (err.decode("utf-8", "replace") or "").strip()
    if p.returncode != 0:
        code = "?"
        m = __import__("re").search(r"\((-?\d+)\)\s*$", err)
        if m:
            code = m.group(1)
        why = {"-1743": "Reminders access not allowed",
               "-1712": "Reminders did not answer in time",
               "-600": "Reminders not running / could not launch"}.get(code, "osascript error")
        return "error %s: %s (kept previous cache)" % (code, why)
    return _parse_and_write(out, source, cfg)


def _parse_and_write(out, source, cfg=None):
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    items = []
    for line in out.splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        parts = line.split("|", 2)
        if len(parts) < 3:
            continue
        due, title, lst = parts[0].strip(), parts[1].strip(), parts[2].strip()
        try:
            datetime.fromisoformat(due)
        except ValueError:
            continue
        if not title:
            continue
        items.append(dict(due=due, title=title, list=lst))
    payload = dict(as_of=now().isoformat(timespec="seconds"), source=source,
                   items=items)
    try:
        _atomic_write(cache_path(cfg), payload)
    except OSError as e:
        return "error writing cache: %s" % e
    return "ok, %d incomplete with a due date" % len(items)


def _dlabel(d, today):
    if d == today:
        return "Today"
    if (d - today).days == 1:
        return "Tomorrow"
    return d.strftime("%a %d").replace(" 0", " ")


def notice_rows(today, cfg, status=None):
    """[(day offset, kind, notice)] from a fresh-enough cache, or None to use calendar fallback.

    Only incomplete reminders (already filtered at read time) on the configured list,
    with a due date up to tomorrow, including overdue. Overdue first comes from the
    negative day offset. Never raises; a bad cache is treated as a miss.
    """
    conf = _cfg(cfg)
    cache = load_cache(cfg)
    age = cache_age_min(cache)
    stale_ok = int(conf["cache_stale_ok_min"])
    wanted = (conf.get("list") or "Family")
    usable = bool(cache) and age is not None and age <= stale_ok
    if not usable:
        if status is not None:
            if not cache:
                status["reminders"] = "fallback: calendar today/tomorrow (no Reminders cache yet)"
            elif age is None:
                status["reminders"] = "fallback: calendar today/tomorrow (Reminders cache unreadable)"
            else:
                status["reminders"] = "fallback: calendar today/tomorrow (Reminders cache %d min old)" % age
        return None
    tomorrow = today + timedelta(days=1)
    rows = []
    overdue = 0
    for it in cache.get("items") or []:
        if (it.get("list") or "") != wanted:
            continue
        try:
            due = datetime.fromisoformat(it["due"]).date()
        except Exception:
            continue
        if due > tomorrow:
            continue
        is_od = due < today
        if is_od:
            overdue += 1
        rows.append(((due - today).days, 0, dict(
            k="Reminder", d=_dlabel(due, today), x=it.get("title") or "", overdue=is_od)))
    rows.sort(key=lambda t: (t[0], t[2]["x"].lower()))
    if status is not None:
        checked = ""
        try:
            checked = datetime.fromisoformat(cache["as_of"]).strftime("%H:%M")
        except Exception:
            checked = "unknown"
        n = len(rows)
        extra = ", %d overdue" % overdue if overdue else ""
        stale = "stale, " if age is not None and age > int(conf["cache_fresh_min"]) else ""
        status["reminders"] = "%sok, %d open due through tomorrow%s (Reminders, checked %s)" % (
            stale, n, extra, checked)
    return rows
