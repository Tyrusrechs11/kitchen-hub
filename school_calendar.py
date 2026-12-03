#!/usr/bin/env python3
"""Public school iCalendar helper for Kitchen Hub.

Fetches the official public ICS feed, classifies events for the kitchen panel,
caches for 12 hours, and falls back to the last good cache if a fetch fails.
The 60-second data rebuild never fetches — it only reads the last-good cache
and recomputes the end-of-term window and day counts for today.

The example source is intentionally invalid and must be configured locally.
Week A / Week B timetable markers and parent-association meetings are dropped.
The window runs through the feed's next "End of Term" event, inclusive. When that day
passes, it rolls forward to the following End of Term. If no such event is found, fall back
to 30 days. Same-day items are merged, consecutive INSET days are collapsed, and a shorter
event inside a same-kind range (e.g. HE Fair in Careers Fortnight) is folded into that row.
Official titles are slightly shortened for the kitchen.
The HTTP server does not serve this file or the cache.
"""
from __future__ import print_function

import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta

ICS_URL = "https://example.invalid/school-calendar.ics"
SOURCE_PAGE = "https://example.invalid/school-calendar"
CACHE_MAX_AGE = 12 * 60 * 60  # 12 hours
LOOKAHEAD_DAYS = 30  # fallback only, if the feed has no upcoming End of Term
FETCH_TIMEOUT = 12


def unfold(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n[ \t]", "", text)


def _parse_dt(value, params):
    value = (value or "").strip()
    if params.get("VALUE") == "DATE" or (value and "T" not in value):
        return datetime.strptime(value[:8], "%Y%m%d"), True
    v = value.rstrip("Z")
    return datetime.strptime(v[:15], "%Y%m%dT%H%M%S"), False


def parse_ics(text):
    text = unfold(text)
    events, cur = [], None
    for line in text.split("\n"):
        if line == "BEGIN:VEVENT":
            cur = {"_params": {}}
        elif line == "END:VEVENT":
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            head, val = line.split(":", 1)
            name, *rest = head.split(";")
            params = {}
            for p in rest:
                if "=" in p:
                    k, v = p.split("=", 1)
                    params[k.upper()] = v
            val = (
                val.replace("\\n", " ")
                .replace("\\,", ",")
                .replace("\\;", ";")
                .replace("\\\\", "\\")
            )
            cur[name] = val
            cur["_params"][name] = params
    out = []
    for e in events:
        if "DTSTART" not in e:
            continue
        st, ad = _parse_dt(e["DTSTART"], e["_params"].get("DTSTART") or {})
        if e.get("DTEND"):
            en, ad2 = _parse_dt(e["DTEND"], e["_params"].get("DTEND") or {})
            end_date = (en.date() - timedelta(days=1)) if ad else en.date()
        else:
            end_date = st.date()
        start_date = st.date()
        if end_date < start_date:
            end_date = start_date
        out.append(
            {
                "title": (e.get("SUMMARY") or "").strip(),
                "start": start_date,
                "end": end_date,
                "timed": not ad,
            }
        )
    return out


def classify(title):
    """Return a short kitchen kind, or None to drop the event."""
    t = title.lower()
    if re.search(r"\bweek [ab]\b", t):
        return None
    if re.search(r"\bptfa\b", t):
        return None
    if "inset" in t:
        return "INSET"
    # Concert before Holiday so "Christmas Concert" is not a holiday.
    if (
        "concert" in t
        or "musical" in t
        or "performing arts" in t
        or "art show" in t
        or "showcase" in t
    ):
        return "Concert"
    if "holiday" in t or "half term" in t or "half-term" in t or "bank holiday" in t or "may day" in t:
        return "Holiday"
    if "parents" in t or "consultation evening" in t:
        return "Parents"
    if re.search(r"\bexam|pre-public|pre public|gcse|a[- ]?level", t):
        return "Exams"
    if "open evening" in t or "open morning" in t or "open day" in t:
        return "Open"
    if "careers" in t or "higher education" in t or re.search(r"\bchef\b", t):
        return "Careers"
    if "trip" in t or "residential" in t:
        return "Trip"
    if "late start" in t or "early finish" in t or "early close" in t:
        return "Timing"
    if "options evening" in t:
        return "Options"
    if re.search(r"end of term|term ends|term \d+ starts|term starts|^term \d+", t):
        return "Term"
    return "Event"


def display_title(title):
    """Shorter kitchen wording; meaning is unchanged."""
    t = (title or "").strip()
    t = re.sub(
        r"Parents' & Students' Consultation Evening",
        "Parents' Evening",
        t,
        flags=re.I,
    )
    t = re.sub(r"\((\d{1,2}\.\d{2})\s*[-–]\s*(\d{1,2}\.\d{2})\)", r"(\1–\2)", t)
    t = re.sub(
        r"(?<!\()\b(\d{1,2}\.\d{2})\s*[-–]\s*(\d{1,2}\.\d{2})\b(?!\))",
        r"(\1–\2)",
        t,
    )
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def _fmt_one(d, today):
    if d == today:
        return "Today"
    if (d - today).days == 1:
        return "Tomorrow"
    return d.strftime("%a %d %b").replace(" 0", " ")


def range_label(a, b, today, dates=None):
    if dates and len(dates) > 1:
        dates = sorted(dates)
        if all(d.month == dates[0].month and d.year == dates[0].year for d in dates):
            parts = [d.strftime("%a %d").replace(" 0", " ") for d in dates]
            return " & ".join(parts) + dates[-1].strftime(" %b")
        return " & ".join(d.strftime("%a %d %b").replace(" 0", " ") for d in dates)
    if a == b:
        return _fmt_one(a, today)
    # compact ranges, no repeated weekdays: "11–18 Nov" / "24 Nov–4 Dec"
    if a.month == b.month and a.year == b.year:
        return "%d–%d %s" % (a.day, b.day, b.strftime("%b"))
    return "%d %s–%d %s" % (a.day, a.strftime("%b"), b.day, b.strftime("%b"))


def _plain_date(d):
    return d.strftime("%a %d %b").replace(" 0", " ")


KIND_PRIORITY = {
    "Term": 0,
    "INSET": 1,
    "Holiday": 2,
    "Exams": 3,
    "Parents": 4,
    "Open": 5,
    "Concert": 6,
    "Careers": 7,
    "Options": 8,
    "Trip": 9,
    "Timing": 10,
    "Event": 11,
}


def merge_events(raw):
    """Collapse contained same-kind events, consecutive INSETs, and same-day rows."""
    raw = sorted(raw, key=lambda e: (e["start"], e["end"], e["title"].lower()))
    used = [False] * len(raw)
    covered = []
    for i, e in enumerate(raw):
        if used[i]:
            continue
        inner = []
        for j, o in enumerate(raw):
            if i == j or used[j]:
                continue
            if (
                o["kind"] == e["kind"]
                and o["start"] >= e["start"]
                and o["end"] <= e["end"]
                and (o["start"] > e["start"] or o["end"] < e["end"])
            ):
                inner.append(o)
                used[j] = True
        row = dict(e)
        if inner:
            bits = []
            for o in inner:
                short = display_title(o["title"])
                short = re.sub(
                    r"Careers & Higher Education Fair",
                    "HE Fair",
                    short,
                    flags=re.I,
                )
                bits.append("%s %s" % (short, _plain_date(o["start"])))
            row["title"] = display_title(row["title"]) + " (" + "; ".join(bits) + ")"
        covered.append(row)

    inset = [e for e in covered if e["kind"] == "INSET"]
    other = [e for e in covered if e["kind"] != "INSET"]
    inset.sort(key=lambda e: e["start"])
    groups, acc = [], []
    for e in inset:
        if acc and (e["start"] - acc[-1]["end"]).days <= 3:
            acc.append(e)
        else:
            if acc:
                groups.append(acc)
            acc = [e]
    if acc:
        groups.append(acc)
    for g in groups:
        if len(g) == 1:
            other.append(g[0])
        else:
            other.append(
                {
                    "kind": "INSET",
                    "start": g[0]["start"],
                    "end": g[-1]["end"],
                    "title": "INSET days",
                    "dates": [x["start"] for x in g],
                }
            )

    singles = [e for e in other if e["start"] == e["end"] and not e.get("dates")]
    ranges = [e for e in other if e["start"] != e["end"] or e.get("dates")]
    from collections import defaultdict

    byday = defaultdict(list)
    for e in singles:
        byday[e["start"]].append(e)
    merged = list(ranges)
    for d, evs in byday.items():
        if len(evs) == 1:
            merged.append(evs[0])
            continue
        evs = sorted(evs, key=lambda e: (KIND_PRIORITY.get(e["kind"], 99), e["title"].lower()))
        merged.append(
            {
                "kind": evs[0]["kind"],
                "start": d,
                "end": d,
                "title": ", ".join(display_title(e["title"]) for e in evs),
            }
        )
    merged.sort(key=lambda e: (e["start"], e["end"], e["title"].lower()))
    return merged


def is_end_of_term(title):
    return bool(re.search(r"end of term|term ends", (title or "").lower()))


def term_horizon(events, today=None):
    """Inclusive end date of the current term, from the next End of Term event.

    If today is the end-of-term day, that date is still used. The following day
    rolls forward to the next End of Term in the feed. Returns None if none remain.
    """
    today = today or date.today()
    ends = []
    for e in events:
        if is_end_of_term(e.get("title") or "") and e["end"] >= today:
            ends.append(e["end"])
    return min(ends) if ends else None


def to_items(events, today=None, lookahead_days=None, horizon=None):
    today = today or date.today()
    if horizon is None:
        horizon = term_horizon(events, today)
    if horizon is None:
        days = LOOKAHEAD_DAYS if lookahead_days is None else lookahead_days
        horizon = today + timedelta(days=days)
    raw = []
    for e in events:
        kind = classify(e["title"])
        if kind is None:
            continue
        if e["end"] < today:
            continue
        if e["start"] > horizon:
            continue
        raw.append(
            {
                "kind": kind,
                "start": e["start"],
                "end": e["end"],
                "title": e["title"],
            }
        )
    items = []
    for e in merge_events(raw):
        in_days = max(0, (e["start"] - today).days)
        row = {
            "k": e["kind"],
            "d": range_label(e["start"], e["end"], today, e.get("dates")),
            "x": display_title(e["title"]),
            "date": e["start"].isoformat(),
            "end": e["end"].isoformat(),
            "in_days": in_days,
        }
        if e["start"] < today <= e["end"]:
            left = (e["end"] - today).days
            if left == 0:
                row["in_label"] = "ends today"
            elif left == 1:
                row["in_label"] = "ends tomorrow"
            else:
                row["in_label"] = "ends in %d days" % left
        items.append(row)
    return items


def fetch_ics(url=ICS_URL, timeout=FETCH_TIMEOUT):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only HTTP(S) calendar URLs are allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "KitchenHub/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        raw = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").lower()
    text = raw.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text:
        raise ValueError("response is not an iCalendar feed (Content-Type %s)" % ctype)
    return text


def _atomic_write(path, payload):
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".school_cal_", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_cache(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_school_calendar(cache_path, today=None, lookahead_days=LOOKAHEAD_DAYS):
    """Return (items, meta). Never raises — falls back to last-good cache."""
    today = today or date.today()
    now = time.time()
    cached = None
    if cache_path and os.path.exists(cache_path):
        try:
            cached = _read_cache(cache_path)
        except (OSError, ValueError, json.JSONDecodeError):
            cached = None

    if cached and (now - float(cached.get("fetched_ts") or 0)) <= CACHE_MAX_AGE:
        items = cached.get("items") or []
        meta = cached.get("meta") or {}
        meta["from_cache"] = True
        meta["stale"] = False
        return items, meta

    try:
        ics = fetch_ics()
        events = parse_ics(ics)
        end = term_horizon(events, today)
        items = to_items(events, today=today, lookahead_days=lookahead_days, horizon=end)
        meta = {
            "source": ICS_URL,
            "source_page": SOURCE_PAGE,
            "calendar_name": "Parents' Calendar — the school",
            "fetched": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "fetched_ts": now,
            "window": "end of current term",
            "term_end": end.isoformat() if end else None,
            "lookahead_days": None if end else (lookahead_days if lookahead_days is not None else LOOKAHEAD_DAYS),
            "excluded": "Week A / Week B timetable markers; PTFA meetings; events after the current term end",
            "merged": "Consecutive INSET days; same-kind event inside a covering range; same-day items; shortened parents' evening titles",
            "item_count": len(items),
            "types": dict(Counter(it["k"] for it in items)),
            "from_cache": False,
            "stale": False,
        }
        if cache_path:
            _atomic_write(cache_path, {"fetched_ts": now, "items": items, "meta": meta, "ics": ics})
        return items, meta
    except Exception as exc:
        if cached and cached.get("items") is not None:
            meta = cached.get("meta") or {}
            meta["from_cache"] = True
            meta["stale"] = True
            meta["error"] = "%s: %s" % (type(exc).__name__, exc)
            return cached["items"], meta
        return [], {
            "source": ICS_URL,
            "error": "%s: %s" % (type(exc).__name__, exc),
            "from_cache": False,
            "stale": True,
            "item_count": 0,
        }



def _here():
    return os.path.dirname(os.path.abspath(__file__))


def _conf(cfg=None):
    block = ((cfg or {}).get("school_cal") or {})
    out = dict(
        url=ICS_URL,
        cache="data/school_cal_cache.json",
        cache_fresh_s=CACHE_MAX_AGE,
        timeout_s=FETCH_TIMEOUT,
        refresh_s=CACHE_MAX_AGE,
    )
    for k, v in block.items():
        if str(k).startswith("_"):
            continue
        out[k] = v
    return out


def cache_path(cfg=None):
    raw = _conf(cfg)["cache"]
    p = raw if os.path.isabs(raw) else os.path.join(_here(), raw)
    return p


def _events_from_cache(cached):
    if not cached:
        return None
    evs = cached.get("events")
    if evs:
        out = []
        for e in evs:
            try:
                out.append(
                    {
                        "title": e["title"],
                        "start": date.fromisoformat(e["start"]),
                        "end": date.fromisoformat(e["end"]),
                    }
                )
            except Exception:
                continue
        return out or None
    ics = cached.get("ics")
    if ics and "BEGIN:VCALENDAR" in ics:
        return parse_ics(ics)
    return None


def _status_checked(cached):
    try:
        ts = float(cached.get("fetched_ts") or 0)
        return datetime.fromtimestamp(ts).strftime("%H:%M")
    except Exception:
        return "?"


def refresh(cfg=None):
    """Fetch the ICS if the cache is older than 12h. Never raises.

    On success, atomically writes last-good cache (tmp + rename). On failure,
    the previous cache is left untouched. Status strings never include event titles.
    """
    conf = _conf(cfg)
    path = cache_path(cfg)
    timeout = float(conf.get("timeout_s") or FETCH_TIMEOUT)
    fresh = float(conf.get("cache_fresh_s") or CACHE_MAX_AGE)
    now = time.time()
    cached = None
    if os.path.exists(path):
        try:
            cached = _read_cache(path)
        except Exception:
            cached = None
    if cached and (now - float(cached.get("fetched_ts") or 0)) <= fresh:
        evs = _events_from_cache(cached) or []
        return "ok, cache fresh, %d event(s) in feed (checked %s)" % (len(evs), _status_checked(cached))
    try:
        ics = fetch_ics(url=conf.get("url") or ICS_URL, timeout=timeout)
        parsed = parse_ics(ics)
        payload = {
            "fetched_ts": now,
            "fetched": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "url": conf.get("url") or ICS_URL,
            "ics": ics,
            "events": [
                {"title": e["title"], "start": e["start"].isoformat(), "end": e["end"].isoformat()}
                for e in parsed
            ],
        }
        _atomic_write(path, payload)
        return "ok, fetched %d event(s) from ICS" % len(parsed)
    except Exception as exc:
        why = "%s: %s" % (type(exc).__name__, exc)
        # keep it short; never include feed body
        why = why.replace("\n", " ")[:180]
        if cached and _events_from_cache(cached) is not None:
            return "error: %s (kept previous cache)" % why
        return "error: %s (no cache yet)" % why


def panel_items(cfg, today=None, status=None):
    """Return (items, slim_meta) from last-good cache. Never fetches, never raises."""
    today = today or date.today()
    cached = None
    path = cache_path(cfg)
    try:
        if os.path.exists(path):
            cached = _read_cache(path)
    except Exception:
        cached = None
    events = _events_from_cache(cached)
    if events is None:
        if status is not None:
            status["school_cal"] = "no cache yet"
        return [], dict(item_count=0, from_cache=False, stale=True, term_end=None)
    items = to_items(events, today=today)
    horizon = term_horizon(events, today)
    age_s = None
    try:
        age_s = time.time() - float(cached.get("fetched_ts") or 0)
    except Exception:
        age_s = None
    fresh = float(_conf(cfg).get("cache_fresh_s") or CACHE_MAX_AGE)
    stale = age_s is None or age_s > fresh
    checked = _status_checked(cached) if cached else "?"
    term = horizon.isoformat() if horizon else None
    term_lab = horizon.strftime("%d %b") if horizon else "unknown"
    n = len(items)
    if status is not None:
        status["school_cal"] = "ok, %d item(s) through %s (%s, checked %s)" % (
            n,
            term_lab,
            "stale cache" if stale else "ICS",
            checked,
        )
    meta = {
        "source": (cached or {}).get("url") or ICS_URL,
        "calendar_name": "Parents' Calendar — the school",
        "window": "end of current term",
        "term_end": term,
        "item_count": n,
        "from_cache": True,
        "stale": stale,
        "fetched": (cached or {}).get("fetched"),
    }
    return items, meta



if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    items, meta = load_school_calendar(os.path.join(here, "school_cal_cache.json"))
    print(json.dumps({"meta": meta, "count": len(items), "first": items[:3]}, indent=2, default=str))
