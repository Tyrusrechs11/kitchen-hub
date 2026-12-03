#!/usr/bin/python3
"""Kitchen hub server (Phase 1). LAN-only HTTP server + refresh loops, stdlib only (+dateutil via hub_data).

  GET /            -> static/index.html
  GET /data.json   -> live data (rebuilt every 60 s)
  GET /healthz     -> short status JSON
Requests from non-private (non-LAN) addresses get 403. Run by LaunchAgent com.example.kitchen-hub.

Refresh: calendar = gather.sh every 15 min (skipped 06:00-06:35 so the 06:14 the household newspaper
gather is never disturbed, and skipped if another gather is already running); weather 30 min;
news + Sky live id 60 min; Message of the Day (Apple Notes, read-only via read_motd.applescript) every
5 min, also skipped 06:00-06:35; the school school calendar ICS every 12 hours (12s cap, last-good cache, skipped 06:00-06:35). v2 (30 Oct 2026, each switchable in config.json "features"): air quality hourly
(Open-Meteo), metro departures every 2 min but ONLY inside the commute windows (TfL), live channel ids for the
Channel button hourly with the news. Usage: server.py [--port 8787] [--no-gather] [--once OUT.json]
"""
import argparse, ipaddress, json, os, re, signal, subprocess, sys, threading, time, traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import hub_data as H
import family_reminders as FR
import school_calendar as FC

HERE = Path(__file__).resolve().parent
PROJECT = Path(os.environ.get("HUB_PROJECT", str(HERE)))
RAW = Path(os.environ.get("CALENDAR_RAW", str(HERE / "data" / "calendar_raw.txt")))
GATHER = Path(os.environ.get("CALENDAR_GATHER", str(HERE / "bin" / "gather.sh")))
DATA = HERE / "data"
LOG = HERE / "logs" / "hub.log"
MOTD_SCRIPT = HERE / "read_motd.applescript"
MOTD_TITLE = "Message of the Day"
MOTD_MAX = 200
NOTE_SCRIPT = HERE / "read_note.applescript"   # generic read-only Notes lookup by title
MEALS_TITLE = os.environ.get("MEALS_NOTE_TITLE", "Weekly Meals")
MEAL_DAYS = 7          # tonight + the rest of the week (the card is meals only)
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

state = dict(rows=None, raw_mtime=None, seen_mtime=None, cal_source=None, cal_problem=None, cal_errors=[], wx=None, news=None, sky=None,
             last_gather=None, gather_result="not run yet", data=b"{}", lock=threading.Lock(),
             motd=dict(text="", updated=None), motd_status="not run yet",
             air=None, air_status="not run yet", trains=None, trains_t=0, trains_status="not run yet",
             channels={}, channels_status="not run yet",
             meals=None, meals_status="not run yet",
             cast_seen={},  # last /data.json poll by LAN client; never persisted or logged
             notes_prev={})


def log(msg):
    LOG.parent.mkdir(exist_ok=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".log.1"))
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (H.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def load_cache(name):
    p = DATA / name
    try:
        return json.load(open(p))
    except Exception:
        return None


def save_cache(name, obj):
    DATA.mkdir(exist_ok=True)
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False))
    tmp.replace(DATA / name)


def in_quiet_window(t):
    return (t.hour == 6 and t.minute < 35)


def other_gather_running():
    r = subprocess.run(["/usr/bin/pgrep", "-f", "gather_calendar.applescript"], capture_output=True)
    return r.returncode == 0


def run_gather():
    t = H.now()
    if in_quiet_window(t):
        state["gather_result"] = "skipped (06:00-06:35 print window)"; return
    if other_gather_running():
        state["gather_result"] = "skipped (another gather running)"; log("gather skipped: another running"); return
    t0 = time.time()
    p = subprocess.Popen(["/bin/zsh", str(GATHER)], cwd=str(PROJECT), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=300)
        res = "ok" if p.returncode == 0 else "error rc=%s" % p.returncode
        out = out.decode("utf-8", "replace").strip().splitlines()
        res += " (%ds) %s" % (time.time() - t0, out[-1][-120:] if out else "")
        if p.returncode == 0:
            try:
                rows, errs = H.load_raw(RAW)
                prob = raw_problem(rows, errs)
                if prob and not rows:
                    res = "ERROR (%ds): %s" % (time.time() - t0, prob)
                elif prob:
                    res = "WARN (%ds): %d rows, %s" % (time.time() - t0, len(rows), prob)
            except Exception as e:
                res = "ERROR (%ds): dump unreadable (%s)" % (time.time() - t0, e)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM); p.wait()
        res = "timeout after 300 s"
    state["last_gather"] = H.now().isoformat(timespec="seconds")
    state["gather_result"] = res
    log("gather: " + res)


def clean_motd(body):
    """Plain text -> one tidy line: drop the repeated title line, collapse whitespace, cap ~200 chars."""
    lines = [l.strip() for l in (body or "").replace("\r", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    if lines and lines[0].lower() == MOTD_TITLE.lower():
        lines.pop(0)
    t = re.sub(r"\s+", " ", " ".join(l for l in lines if l)).strip()
    if len(t) > MOTD_MAX:
        cut = t[:MOTD_MAX - 1]
        sp = cut.rfind(" ")
        t = (cut[:sp] if sp > MOTD_MAX * 0.7 else cut).rstrip(" ,;:-") + "\u2026"
    return t


def do_motd():
    """Read-only Apple Notes lookup. Any failure -> empty motd (banner hidden) + reason in the log."""
    if in_quiet_window(H.now()):
        state["motd_status"] = "skipped (06:00-06:35 print window)"; return
    prev = state["motd_status"]
    text, updated, status = "", None, ""
    p = subprocess.Popen(["/usr/bin/osascript", str(MOTD_SCRIPT)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=90)
        out = out.decode("utf-8", "replace"); err = err.decode("utf-8", "replace").strip()
        if p.returncode != 0:
            code = re.search(r"\((-?\d+)\)\s*$", err)
            code = code.group(1) if code else "?"
            why = {"-1743": "Notes access not allowed (System Settings > Privacy & Security > Automation)",
                   "-1712": "Notes did not answer in time (permission prompt pending?)",
                   "-600": "Notes not running / could not launch"}.get(code, "osascript error")
            status = "error %s: %s" % (code, why)
        elif out.startswith("NONE"):
            status = "no note titled '%s'" % MOTD_TITLE
        elif out.startswith("FOUND\t"):
            head, _, body = out.partition("\n")
            updated = head.split("\t", 1)[1].strip() or None
            text = clean_motd(body)
            status = ("ok, %d chars" % len(text)) if text else "note is empty"
            if not text:
                updated = None
        else:
            status = "unexpected output"
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM); p.wait()
        status = "timeout after 90 s (Notes permission prompt pending?)"
    state["motd"] = dict(text=text, updated=updated)
    state["motd_status"] = status
    if status != prev or not status.startswith("ok"):
        log("motd: " + status)  # never logs the message text itself


def _read_note(title):
    """Read-only Apple Notes lookup by exact title -> (body, updated_iso, status).
    body is None on any failure, so callers hide the block rather than showing stale data."""
    p = subprocess.Popen(["/usr/bin/osascript", str(NOTE_SCRIPT), title], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = p.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGTERM); p.wait()
        return None, None, "timeout after 90 s (Notes permission prompt pending?)"
    out = out.decode("utf-8", "replace"); err = err.decode("utf-8", "replace").strip()
    if p.returncode != 0:
        code = re.search(r"\((-?\d+)\)\s*$", err)
        code = code.group(1) if code else "?"
        why = {"-1743": "Notes access not allowed (System Settings > Privacy & Security > Automation)",
               "-1712": "Notes did not answer in time (permission prompt pending?)",
               "-600": "Notes not running / could not launch"}.get(code, "osascript error")
        return None, None, "error %s: %s" % (code, why)
    if out.startswith("NONE"):
        return None, None, "no note titled '%s'" % title
    if not out.startswith("FOUND\t"):
        return None, None, "unexpected output"
    head, _, body = out.partition("\n")
    return body, (head.split("\t", 1)[1].strip() or None), "ok"


def _note_lines(body, title):
    """Plain text -> tidy non-empty lines, with the repeated title line dropped."""
    lines = [re.sub(r"\s+", " ", l).strip() for l in (body or "").replace("\r", "\n").split("\n")]
    lines = [l for l in lines if l]
    if lines and lines[0].lower() == title.lower():
        lines.pop(0)
    return lines


def parse_meals(lines):
    """'Monday: Spag bol' -> {'Monday': 'Spag bol'}. Lines that do not start with a day are ignored."""
    out = {}
    for l in lines:
        m = re.match(r"^([A-Za-z]{3,9})\s*[:\-]\s*(.*)$", l)
        if not m:
            continue
        word = m.group(1).strip().title()
        for d in DAY_NAMES:
            if d.startswith(word) or word.startswith(d[:3]):
                meal = m.group(2).strip()
                if meal:
                    out[d] = meal  # preserve complete meal names for responsive display
                break
    return out


def meals_view(by_day, today):
    """Tonight first, then the next few days. Trailing days with no meal are dropped."""
    out = []
    for i in range(MEAL_DAYS):
        day = today + timedelta(days=i)
        label = "Tonight" if i == 0 else ("Tomorrow" if i == 1 else day.strftime("%a"))
        out.append(dict(label=label, date=day.isoformat(), meal=by_day.get(DAY_NAMES[day.weekday()], "")))
    while out and not out[-1]["meal"]:
        out.pop()
    return out


def do_notes():
    """The week's meals, from a shared Apple Note (read-only, same approach as the MOTD)."""
    if in_quiet_window(H.now()):
        state["meals_status"] = "skipped (06:00-06:35 print window)"
        return

    body, updated, st = _read_note(MEALS_TITLE)
    if body is None:
        state["meals"], state["meals_status"] = None, st
    else:
        days = meals_view(parse_meals(_note_lines(body, MEALS_TITLE)), H.now().date())
        state["meals"] = dict(days=days, updated=updated)
        n = sum(1 for x in days if x["meal"])
        state["meals_status"] = ("ok, %d of %d day%s planned" % (n, len(days), "" if len(days) == 1 else "s")
                                 if days else "note has no meals yet")

    if state["meals_status"] != state["notes_prev"].get("meals") or not state["meals_status"].startswith("ok"):
        log("meals: " + state["meals_status"])     # never logs the note contents themselves
    state["notes_prev"]["meals"] = state["meals_status"]



def do_reminders():
    """Read-only refresh of incomplete Family reminders. Never blocks a request; timeout is bounded."""
    if in_quiet_window(H.now()):
        return
    cfg, _, _ = H.load_cfg()
    prev = state.get("reminders_status")
    try:
        st = FR.refresh(cfg)
    except Exception as e:
        st = "error: %s (kept previous cache)" % e
    state["reminders_status"] = st
    if st != prev or not st.startswith("ok"):
        log("reminders: " + st)  # counts and reasons only; never titles
    rebuild()


def do_school_cal():
    """Refresh the public the school ICS (12s cap). Never blocks a request; last-good cache is kept on failure."""
    if in_quiet_window(H.now()):
        return
    cfg, _, _ = H.load_cfg()
    prev = state.get("school_cal_status")
    try:
        st = FC.refresh(cfg)
    except Exception as e:
        st = "error: %s (kept previous cache)" % e
    state["school_cal_status"] = st
    if st != prev or not st.startswith("ok"):
        log("school_cal: " + st)  # counts and reasons only; never event titles
    rebuild()

CAL_GOOD = "calendar_last_good.json"   # last fully good calendar refresh (hub/data/), locations never stored


def _row_out(r):
    return dict(calendar=r["calendar"], title=r["title"], start=r["start"].isoformat(), end=r["end"].isoformat(),
                all_day=r["all_day"], rrule=r["rrule"], uid=r["uid"])


def _row_in(r):
    return dict(calendar=r["calendar"], title=r["title"], start=datetime.fromisoformat(r["start"]),
                end=datetime.fromisoformat(r["end"]), all_day=bool(r["all_day"]), rrule=r.get("rrule") or "", uid=r["uid"])


def save_good(rows, mtime, source="calendar_raw.txt"):
    """Written (atomically, tmp + rename) only after a refresh with real events and no errors."""
    save_cache(CAL_GOOD, dict(saved=H.now().isoformat(timespec="seconds"), raw_mtime=mtime, source=source,
                              as_of=datetime.fromtimestamp(mtime).isoformat(timespec="seconds"), rows=[_row_out(r) for r in rows]))


def load_good():
    c = load_cache(CAL_GOOD)
    try:
        rows = [_row_in(r) for r in c["rows"]]
        return (rows, float(c["raw_mtime"])) if rows else (None, None)
    except Exception:
        return None, None


def raw_problem(rows, errs):
    """None if the dump is fully good, else a short reason (calendar names only, never event text)."""
    if errs:
        why = sorted(set((e[1] if len(e) > 1 else "").split(":")[-1].strip()[:60] for e in errs)) or ["?"]
        names = [re.sub(r"Calendar got an error.*$", "", (e[0] if e else "")).strip() or "?" for e in errs]
        return "%d calendar%s failed (%s): %s" % (len(errs), "" if len(errs) == 1 else "s", ", ".join(names), "; ".join(why))
    if not rows:
        return "no events in dump"
    return None


def load_rows():
    """Live dump if it changed and has events; a dump with only errors is an ERROR and the last good data stays
    (from memory, or from hub/data/calendar_last_good.json after a restart)."""
    try:
        m = RAW.stat().st_mtime
    except FileNotFoundError:
        m = None
    if m is not None and m != state["seen_mtime"]:
        state["seen_mtime"] = m
        rows, errs = H.load_raw(RAW)
        prob = raw_problem(rows, errs)
        if rows:  # never replace good data with an empty/broken dump
            state["rows"], state["cal_errors"], state["raw_mtime"], state["cal_source"] = rows, errs, m, "live"
            log("calendar loaded: %d rows, %d errors" % (len(rows), len(errs)))
            if not prob:
                try:
                    save_good(rows, m)
                except Exception as e:
                    log("ERROR calendar cache not saved: %s" % e)
            else:
                log("WARN calendar refresh partial: %s (cache not updated)" % prob)
            state["cal_problem"] = prob
        else:
            state["cal_problem"] = prob or "empty dump"
            log("ERROR calendar refresh failed: %s" % state["cal_problem"])
    if state["rows"] is None:
        rows, gm = load_good()
        if rows:
            state["rows"], state["raw_mtime"], state["cal_source"] = rows, gm, "cache"
            log("calendar from cache: %d rows, as of %s" % (len(rows), datetime.fromtimestamp(gm).strftime("%a %d %b %H:%M")))


BUILD_LOCK = threading.Lock()


def rebuild():
    with BUILD_LOCK:  # the build loop and the trains loop can both ask for a rebuild
        _rebuild()


def _rebuild():
    cfg, members, fam = H.load_cfg()
    load_rows()
    raw_age = None
    if state["raw_mtime"]:
        raw_age = int((time.time() - state["raw_mtime"]) / 60)
    as_of = datetime.fromtimestamp(state["raw_mtime"]) if state["raw_mtime"] else None
    stale = bool(as_of) and (state["cal_problem"] is not None or state["cal_source"] == "cache" or raw_age > 45)
    if state["rows"] is None:
        cal = "ERROR: not loaded" + (" (%s)" % state["cal_problem"] if state["cal_problem"] else "")
    elif state["cal_problem"]:
        cal = "ERROR: last refresh failed (%s); showing data as of %s" % (state["cal_problem"], as_of.strftime("%a %H:%M"))
    else:
        cal = "ok (%s)" % state["cal_source"] + ("; stale" if stale else "")
    status = dict(calendar=cal, calendar_source=state["cal_source"], calendar_stale=stale,
                  calendar_as_of=as_of.isoformat(timespec="minutes") if as_of else None,
                  calendar_age_min=raw_age, last_gather=state["last_gather"], gather=state["gather_result"],
                  weather_fetched=(state["wx"] or {}).get("_fetched"), news_fetched=(state["news"] or {}).get("fetched"),
                  motd=state["motd_status"], meals=state["meals_status"])
    f = H.features(cfg)
    status.update(air=state["air_status"] if f["air"] else "off", trains=state["trains_status"] if f["trains"] else "off",
                  channels=state["channels_status"] if f["channels"] else "off")
    d = H.build(H.now().date(), state["rows"], cfg, members, fam, state["wx"], state["news"], state["sky"], status)
    d["motd"] = dict(state["motd"])
    d["meals"] = dict(state["meals"]) if state["meals"] else dict(days=[], updated=None)
    add_v2(d, cfg, f)
    b = json.dumps(d, ensure_ascii=False).encode("utf-8")
    with state["lock"]:
        state["data"] = b
    save_cache("data.json", d)


def add_v2(d, cfg, f):
    """v2 blocks. A switched-off feature is simply absent, so the page shows what it showed before."""
    d["features"] = f
    if f["sun"]:
        d["sun"] = H.sun_view(d.get("weather"))
    if f["moon"]:
        d["moon"] = H.moon_phase()
    if f["air"]:
        a = state["air"]
        try:
            fresh = a and (H.now() - datetime.fromisoformat(a["fetched"])) < timedelta(hours=3)
        except Exception:
            fresh = False
        d["air"] = a if fresh else None  # stale air quality is hidden rather than shown as current
    if f["trains"]:
        tc = H.train_cfg(cfg)
        if H.in_train_window(tc):
            payload = dict(state["trains"] or {})
            payload.update(active=True, station=tc.get("station_name", "Hometown"),
                           london_label=tc.get("london_label") or "Eastbound",
                           west_label=tc.get("west_label") or "Westbound")
            d["trains"] = payload
        else:
            d["trains"] = dict(active=False)
    if f["channels"]:
        out = []
        for c in cfg.get("live_channels") or []:
            if not c.get("channel"):
                continue
            r = state["channels"].get(c.get("channel")) or {}
            out.append(dict(name=c.get("name"), channel=c.get("channel"), video_id=r.get("video_id"), live=r.get("live")))
        d["channels"] = out


def do_air():
    cfg, _, _ = H.load_cfg()
    if not H.features(cfg)["air"]:
        state["air_status"] = "off"; return
    try:
        state["air"] = H.fetch_air(cfg); save_cache("air.json", state["air"])
        state["air_status"] = "ok %s (%s)" % (state["air"]["eaqi"], state["air"]["band"]); log("air: " + state["air_status"])
    except Exception as e:
        state["air_status"] = "error: %s" % e; log("air failed: %s" % e)


def do_trains():
    """Polls TfL and the National Rail LDB only inside the commute windows; outside them nothing is fetched and the tile is hidden."""
    cfg, _, _ = H.load_cfg()
    tc = H.train_cfg(cfg)
    if not H.features(cfg)["trains"]:
        state["trains"], state["trains_status"] = None, "off"; return
    if not H.in_train_window(tc):
        if state["trains"] is not None:
            log("trains: window closed")
        state["trains"], state["trains_status"], state["trains_t"] = None, "outside commute windows", 0; return
    if time.time() - state["trains_t"] < int(tc.get("refresh_s", 120)):
        return
    state["trains_t"] = time.time()
    first = state["trains"] is None
    try:
        t = H.fetch_trains(cfg)
        state["trains"] = t
        ops = []
        for op in (tc.get("metro_operator") or "Metro", tc.get("rail_operator") or "Rail"):
            n = sum(1 for d in ("london", "west") for x in (t.get(d) or []) if x.get("op") == op)
            if n:
                ops.append("%d %s" % (n, op))
        extra = (" (" + ", ".join(ops) + ")") if ops else ""
        ldb = t.get("ldb")
        ldb_bit = "" if ldb == "ok" else ((", LDB " + ldb) if ldb else "")
        london_label = tc.get("london_label") or "Eastbound"
        west_label = tc.get("west_label") or "Westbound"
        state["trains_status"] = "ok %s, %d %s, %d %s%s%s" % (
            t["fetched"][11:16], len(t["london"]), london_label, len(t["west"]), west_label, extra, ldb_bit)
        if first:
            log("trains: " + state["trains_status"])
    except Exception as e:
        state["trains_status"] = "error: %s" % e; log("trains failed: %s" % e)  # last good list stays; page marks it stale
    rebuild()


def do_channels():
    """Live video id per Channel-button entry. A channel with no live stream is marked live=False so the page skips it;
    a fetch error keeps the previous answer (or unknown on first run, where the page uses the channel's live_stream embed)."""
    cfg, _, _ = H.load_cfg()
    if not H.features(cfg)["channels"]:
        state["channels_status"] = "off"; return
    res = []
    for i, c in enumerate(cfg.get("live_channels") or []):
        ch = c.get("channel")
        if not ch:
            continue
        if i:
            time.sleep(3)  # be gentle with YouTube
        try:
            vid, st = H.resolve_live(ch, c.get("title_hint"))
            state["channels"][ch] = dict(video_id=vid, live=bool(vid))
            if c.get("channel") == H.SKY_CHANNEL and vid:
                state["sky"] = vid
            res.append("%s %s" % (c.get("name"), vid or st))
        except Exception as e:
            res.append("%s error %s" % (c.get("name"), e))
    state["channels_status"] = "; ".join(res) + " @ " + H.now().strftime("%H:%M")
    log("channels: " + state["channels_status"])


def loop(name, fn, period_s, align=False, first_delay=0):
    def run():
        time.sleep(first_delay)
        while True:
            try:
                fn()
            except Exception as e:
                log("%s failed: %s" % (name, e))
                log(traceback.format_exc().strip().splitlines()[-1])
            if align:  # next quarter-hour boundary (+1 min)
                t = time.time()
                time.sleep(period_s - (t % period_s) + 60)
            else:
                time.sleep(period_s)
    threading.Thread(target=run, name=name, daemon=True).start()


def do_weather():
    cfg, _, _ = H.load_cfg()
    state["wx"] = H.fetch_weather(cfg); save_cache("weather.json", state["wx"]); log("weather ok")


def do_news():
    cfg, _, _ = H.load_cfg()
    n = H.fetch_news(cfg)
    if n["items"] or not state["news"]:
        state["news"] = n; save_cache("news.json", n)
    log("news: %d items %s" % (len(n["items"]), n["errors"]))
    if H.features(cfg)["channels"] and any(c.get("channel") == H.SKY_CHANNEL for c in cfg.get("live_channels") or []):
        return do_channels()  # resolves Sky too
    # No live-video panel on the page any more, so no Sky/YouTube lookup is needed.


ALLOWED = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                                "169.254.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]


class Handler(BaseHTTPRequestHandler):
    server_version = "KitchenHub/1"
    sys_version = ""

    def log_message(self, fmt, *a):
        pass  # no access log (keeps family data out of logs)

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0].replace("::ffff:", ""))
            if not any(ip in n for n in ALLOWED):
                return self.send(403, b"LAN only\n", "text/plain")
        except ValueError:
            return self.send(403, b"LAN only\n", "text/plain")
        parsed = urlsplit(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self.send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/data.json":
            with state["lock"]:
                state["cast_seen"][str(ip)] = time.time()
                b = state["data"]
            return self.send(200, b, "application/json; charset=utf-8")
        if path == "/cast-status":
            # The watchdog runs on this Mac. Do not expose other devices' recent
            # activity to the rest of the LAN just to recover a blank DashCast shell.
            if not ip.is_loopback:
                return self.send(403, b"local only\n", "text/plain")
            client = parse_qs(parsed.query).get("client", [""])[0]
            try:
                ipaddress.ip_address(client)
            except ValueError:
                return self.send(400, b"valid client address required\n", "text/plain")
            with state["lock"]:
                seen = state["cast_seen"].get(client)
            age = round(max(0, time.time() - seen), 1) if seen else None
            body = json.dumps(dict(client=client, age_s=age)).encode()
            return self.send(200, body, "application/json; charset=utf-8")
        if path == "/healthz":
            d = json.loads(state["data"] or b"{}")
            s = dict(ok=True, generated=d.get("generated"), status=d.get("status"))
            return self.send(200, json.dumps(s).encode(), "application/json")
        self.send(404, b"not found\n", "text/plain")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--no-gather", action="store_true", help="never run gather.sh (use existing dump)")
    ap.add_argument("--raw", help="calendar dump path override (testing)")
    ap.add_argument("--once", help="build data once to this file and exit (testing)")
    ap.add_argument("--seed-cache", metavar="RAW", help="write data/calendar_last_good.json from a good dump and exit")
    ap.add_argument("--data-dir", help="data folder override (testing / seeding)")
    a = ap.parse_args()
    global RAW, DATA
    if a.raw:
        RAW = Path(a.raw)
    if a.data_dir:
        DATA = Path(a.data_dir)
    if a.seed_cache:
        rp = Path(a.seed_cache)
        rows, errs = H.load_raw(rp)
        prob = raw_problem(rows, errs)
        if prob:
            print("not seeding: %s" % prob); sys.exit(1)
        save_good(rows, rp.stat().st_mtime, source="seed " + rp.name)
        print("seeded %s: %d rows, as of %s" % (DATA / CAL_GOOD, len(rows), datetime.fromtimestamp(rp.stat().st_mtime))); return
    state["wx"], state["news"], state["air"] = load_cache("weather.json"), load_cache("news.json"), load_cache("air.json")
    if a.once:
        for fn in (do_weather, do_news, do_air, do_trains, do_notes):
            try: fn()
            except Exception as e: print("warn", fn.__name__, e)
        rebuild(); Path(a.once).write_bytes(state["data"]); print("wrote", a.once); return
    try:
        rebuild()
    except Exception as e:
        log("initial build failed: %s" % e)
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    srv.daemon_threads = True
    log("serving on %s:%d (gather %s)" % (a.bind, a.port, "off" if a.no_gather else "every 15 min"))
    loop("weather", do_weather, 1800, first_delay=2)
    loop("news", do_news, 3600, first_delay=5)
    loop("motd", do_motd, 300, first_delay=8)
    loop("notes", do_notes, 300, first_delay=11)
    loop("reminders", do_reminders, int((H.load_cfg()[0].get("reminders") or {}).get("refresh_s", 900)), first_delay=3)
    loop("school_cal", do_school_cal, int((H.load_cfg()[0].get("school_cal") or {}).get("refresh_s", 43200)), first_delay=6)
    loop("air", do_air, 3600, first_delay=10)
    loop("trains", do_trains, 30, first_delay=12)
    loop("build", rebuild, 60, first_delay=15)
    if not a.no_gather:
        loop("gather", run_gather, 900, align=True, first_delay=20)
    srv.serve_forever()


if __name__ == "__main__":
    main()
