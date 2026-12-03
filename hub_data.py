#!/usr/bin/python3
"""Kitchen Hub data layer (stdlib + python-dateutil, Python 3.9 compatible).

Never outputs event locations or addresses; titles containing surprise/gift
are replaced by "Private plan".
"""
import html, json, os, re, urllib.parse, urllib.request
from defusedxml import ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from dateutil.rrule import rrulestr
import family_reminders as FR
import school_calendar as FC

HERE = Path(__file__).resolve().parent
LONDON = ZoneInfo("Europe/London")
US = "\x1f"
UA = {"User-Agent": "KitchenHub/1.0 (family LAN display)"}
PRIVATE_WORDS = ("surprise", "gift")
SKY_CHANNEL = "UCoMdktPbSTixAyNGwb-UYkQ"  # youtube.com/@SkyNews (verified 30 Oct 2026)

WMO = {0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Freezing fog",
       51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
       71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Light showers",
       81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Heavy snow showers",
       95: "Thunderstorms", 96: "Thunderstorms with hail", 99: "Thunderstorms with hail"}


def now():
    return datetime.now(LONDON)


def load_cfg():
    cfg = json.load(open(HERE / "config.json"))
    m = json.load(open(HERE / "members.json"))
    return cfg, m["members"], [a.lower() for a in m.get("whole_family_aliases", [])]


# ---------------------------------------------------------------- calendar (from parse_calendar.py)
def fix_rrule(rule, dtstart=None):
    """Normalise Calendar RRULE quirks before dateutil expands them.

    Apple Calendar can export a yearly all-day birthday as BYMONTHDAY without
    BYMONTH. Calendar treats DTSTART's month as implied; dateutil instead
    generates that day in every month. Preserve the Calendar meaning.
    """
    def repl(m):
        v = m.group(1)
        if v.endswith("Z"):
            dt = datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=ZoneInfo("UTC"))
            return "UNTIL=" + dt.astimezone(LONDON).strftime("%Y%m%dT%H%M%S")
        if len(v) == 8:
            return "UNTIL=" + v + "T235959"
        return "UNTIL=" + v
    fixed = re.sub(r"UNTIL=([0-9TZ]+)", repl, rule)
    if (dtstart is not None and
            re.search(r"(?:^|;)FREQ=YEARLY(?:;|$)", fixed, re.I) and
            re.search(r"(?:^|;)BYMONTHDAY=", fixed, re.I) and
            not re.search(r"(?:^|;)BYMONTH=", fixed, re.I)):
        fixed += ";BYMONTH=%d" % dtstart.month
    return fixed


def load_raw(path):
    rows, errors = [], []
    with open(path, encoding="utf-8", errors="replace") as source:
        for line in source:
            line = line.rstrip("\n")
            if not line:
                continue
            p = line.split(US)
            if p[0] == "ERROR":
                errors.append(p[1:]); continue
            if len(p) < 8 or not p[2]:
                continue
            cal, title, s, e, ad, loc, rr, uid = p[:8]
            try:
                st = datetime.fromisoformat(s)
                en = datetime.fromisoformat(e) if e else st
            except ValueError:
                continue
            # location (p[5]) is deliberately dropped: never shown on the kitchen screen
            rows.append(dict(calendar=cal, title=title.strip(), start=st, end=en,
                             all_day=(ad == "true"), rrule=rr.strip(), uid=uid))
    return rows, errors


def expand(rows, d0, days=9):
    d0 = datetime.combine(d0, datetime.min.time())
    d1 = d0 + timedelta(days=days)
    groups = defaultdict(list)
    for r in rows:
        groups[(r["calendar"], r["uid"])].append(r)
    out, seen = [], set()

    def add(r, start):
        key = (r["uid"], start.isoformat())
        if key in seen:
            return
        seen.add(key)
        out.append(dict(title=r["title"], calendar=r["calendar"], start=start.isoformat(),
                        end=(start + (r["end"] - r["start"])).isoformat(), all_day=r["all_day"]))

    for (cal, uid), evs in groups.items():
        evs.sort(key=lambda r: r["start"])
        recurring = [r for r in evs if r["rrule"]]
        for r in evs:
            if not r["rrule"] and (d0 <= r["start"] < d1 or (r["start"] < d0 < r["end"])):
                add(r, r["start"])
        if not recurring:
            continue
        master, detached = recurring[0], recurring[1:]
        rule = fix_rrule(master["rrule"], master["start"])
        weeklyish = re.search(r"FREQ=(WEEKLY|MONTHLY|YEARLY)", rule) is not None
        for r in detached:
            if d0 - timedelta(days=1) <= r["start"] < d1:
                add(r, r["start"])
        try:
            occ = rrulestr("RRULE:" + rule, dtstart=master["start"]).between(d0 - timedelta(days=2), d1, inc=True)
        except Exception:
            continue
        for o in occ:
            if not (d0 <= o < d1 or (o < d0 < o + (master["end"] - master["start"]))):
                continue
            if weeklyish and any(abs((r["start"].date() - o.date()).days) <= 3 for r in detached):
                if not any(r["start"] == o for r in detached):
                    continue
            add(master, o)
    out.sort(key=lambda e: (e["start"][:10], not e["all_day"], e["start"]))
    return out


# ---------------------------------------------------------------- classification (from render.py)
def classify(ev, cfg):
    t = ev["title"].lower()
    if ev["calendar"] == "Birthdays" or re.search(r"birthday|b'day|bday|b\u2019day", t):
        return "birthday"
    if ev["calendar"] == "Scheduled Reminders":
        return "reminder"
    if ev["calendar"] == "UK Holidays":
        return "holiday"
    if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in cfg["bin_keywords"]):
        return "bin"
    return "event"


def people_and_title(title, members, fam_aliases):
    names = {}
    for m in members:
        for a in [m["name"]] + m.get("aliases", []):
            names[a.lower()] = m["name"]
    found, clean = [], title.strip()
    # Multi-word display names ("Parent A - In town") before the single-token parser.
    for alias in sorted(names, key=len, reverse=True):
        mt = re.match(r"^\s*" + re.escape(alias) + r"\s*(?:-|–|:)\s+(.+)$", clean, re.I)
        if mt:
            return [names[alias]], mt.group(1).strip()
    mt = re.match(r"^\s*([A-Za-z]+(?:\s*(?:/|&|and)\s*[A-Za-z]+)*)\s*(?:-|–|:)\s*(.+)$", clean)
    if mt:
        toks = [x.strip().lower() for x in re.split(r"/|&|\band\b", mt.group(1))]
        if all(x in names for x in toks):
            found = [names[x] for x in toks]; clean = mt.group(2)
        elif len(toks) == 1 and toks[0] in fam_aliases:
            return [], mt.group(2).strip()
    if not found:
        mt = re.match(r"^(.+?)\s*(?:-|–)\s*([A-Za-z ,&]+)$", clean)
        if mt:
            toks = [x.strip().lower() for x in re.split(r",|&|\band\b", mt.group(2)) if x.strip()]
            if toks and all(x in names for x in toks):
                found = [names[x] for x in toks]; clean = mt.group(1)
    if not found:
        for w in re.findall(r"[A-Za-z]+", clean):
            if w.lower() in names and names[w.lower()] not in found and w[0].isupper():
                found.append(names[w.lower()])
    return list(dict.fromkeys(found)), clean.strip(" -–:")


ADDR_RES = [
    re.compile(r"https?://\S+|www\.\S+", re.I),
    re.compile(r"\b[A-Z]{1,2}[0-9][A-Z0-9]?\s*[0-9][A-Z]{2}\b"),  # UK postcode
    re.compile(r"\b\d+[A-Za-z]?,?\s+(?:[A-Z][a-z]+\s+){1,3}(?:Road|Rd|Street|St|Lane|Ln|Avenue|Ave|Close|Drive|Dr|Way|"
               r"Crescent|Court|Ct|Gardens|Place|Pl|Grove|Terrace|Hill|Row|Mews|Square|Sq|Park)\b\.?"),
]


def scrub(t):
    """Belt and braces: strip URLs, postcodes and 'number + street' fragments from titles."""
    for r in ADDR_RES:
        t = r.sub("", t)
    return re.sub(r"\s{2,}", " ", t).strip(" ,-–:")


def shape(events, cfg, members, fam):
    out = []
    for ev in events:
        ev = dict(ev)
        ev["kind"] = classify(ev, cfg)
        ev["people"], ev["clean"] = people_and_title(ev["title"], members, fam)
        ev["clean"] = scrub(ev["clean"]) or "Event"
        if any(w in ev["title"].lower() for w in PRIVATE_WORDS):
            ev["clean"], ev["private"] = "Private plan", True
        ev["date"] = date.fromisoformat(ev["start"][:10])
        out.append(ev)
    return out


def tm(ev):
    return "All day" if ev["all_day"] else ev["start"][11:16]


def item(ev, who=False):
    d = dict(t=tm(ev), x=ev["clean"])
    if ev.get("private"):
        d["priv"] = 1
    if who and ev["people"]:
        d["who"] = ", ".join(ev["people"])
        d["ppl"] = list(ev["people"])
    if ev["kind"] == "bin":
        d["bin"] = 1
    return d


# ---------------------------------------------------------------- weather + news (from gather_web.py)
def get(url, timeout=20, headers=None):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only HTTP(S) feed URLs are allowed")
    h = dict(UA)
    if headers:
        h.update(headers)
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:  # nosec B310
        return r.read()


def what_to_wear(hi, lo, rain, wind, code):
    feel = (hi + lo) / 2
    if feel < 3: s = "Big coat, hat and gloves"
    elif feel < 8: s = "Warm coat and a jumper"
    elif feel < 13: s = "Jacket or a warm jumper"
    elif feel < 18: s = "Light jacket or hoodie"
    elif feel < 23: s = "T-shirt, with a layer for later"
    else: s = "Shorts and sun cream weather"
    extras = []
    if rain >= 60 or code in (63, 65, 81, 82, 95, 96, 99): extras.append("take a proper waterproof")
    elif rain >= 30: extras.append("pack a brolly just in case")
    if wind >= 25: extras.append("hold on to your hat - it's blowy")
    if code in (71, 73, 75, 77, 85, 86): extras.append("boots for the snow")
    return s + (" - " + "; ".join(extras) if extras else "") + "."


def fetch_weather(cfg):
    """Raw Open-Meteo forecast for today+tomorrow (location = Hometown from config)."""
    loc = cfg["location"]
    q = dict(latitude=loc["latitude"], longitude=loc["longitude"], timezone=loc["timezone"], forecast_days=2,
             current="temperature_2m,weather_code",
             daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,weather_code,wind_speed_10m_max",
             hourly="temperature_2m,precipitation_probability,weather_code", wind_speed_unit="mph")
    d = json.loads(get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))
    d["_fetched"] = now().isoformat(timespec="seconds")
    return d


def weather_view(d, cfg, today):
    """Shape the cached forecast for 'today' (recomputed each minute so periods roll on)."""
    dl, hr = d["daily"], d["hourly"]
    ds = today.isoformat()
    if ds not in dl["time"]:
        return None
    i = dl["time"].index(ds)
    hi, lo = dl["temperature_2m_max"][i], dl["temperature_2m_min"][i]
    rain = dl["precipitation_probability_max"][i] or 0
    wind = dl["wind_speed_10m_max"][i] or 0
    code = dl["weather_code"][i]
    n = now()
    slots = []
    for off, hh in ((0, 8), (0, 13), (0, 18), (1, 8), (1, 13)):
        dd = today + timedelta(days=off)
        key = "%sT%02d:00" % (dd.isoformat(), hh)
        if key in hr["time"] and (off > 0 or hh > n.hour or (hh == n.hour and today != n.date())):
            j = hr["time"].index(key)
            slots.append(dict(time=("Tmrw " if off else "") + "%02d:00" % hh, temp=round(hr["temperature_2m"][j]),
                              rain=hr["precipitation_probability"][j]))
    cur = d.get("current") or {}
    return dict(location=cfg["location"]["name"], high=round(hi), low=round(lo), rain_chance=rain,
                wind_mph=round(wind), summary=WMO.get(code, "Mixed"), now=round(cur["temperature_2m"]) if "temperature_2m" in cur else None,
                now_summary=WMO.get(cur.get("weather_code"), ""), sunrise=dl["sunrise"][i][-5:], sunset=dl["sunset"][i][-5:],
                periods=slots[:3], wear=what_to_wear(hi, lo, rain, wind, code), fetched=d.get("_fetched", "")[11:16])


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()
    return re.sub(r"\s+", " ", s)


def feed(url, name, n, bad, skip_titles, cat="NEWS"):
    root = ET.fromstring(get(url))
    items = []
    for it in root.iter("item"):
        t, desc, link = clean(it.findtext("title")), clean(it.findtext("description")), it.findtext("link") or ""
        low = " %s %s " % (t, desc)
        low = low.lower()
        if not t or t in skip_titles or any(w in low for w in bad):
            continue
        if "/live/" in link or "/av/" in link or "/videos/" in link:
            continue
        items.append(dict(title=t, source=name, cat=cat))
        skip_titles.add(t)
        if len(items) >= n:
            break
    return items


def fetch_news(cfg):
    bad = [w.lower() for w in cfg["family_filter_words"]]
    seen, out, errs = set(), [], []
    hh = cfg.get("hub_headlines")
    if not hh:  # old config: UK news + rugby only
        plan = [dict(f, cat="NEWS", count=6) for f in cfg["feeds"]["news"]] + [dict(f, cat="SPORT", count=2) for f in cfg["feeds"]["sport"][:1]]
        hh = dict(feeds=plan, max_items=8)
    lists, counts = [], {}
    for f in hh["feeds"]:
        try:
            got = feed(f["url"], f["name"], int(f.get("count", 4)), bad, seen, f.get("cat", "NEWS"))
        except Exception as e:
            errs.append("%s: %s" % (f["name"], e)); got = []
        counts[f["name"]] = len(got)
        lists.append(got)
    i = 0  # interleave: news, tech, food, sport, news, tech, food, ...
    while any(i < len(l) for l in lists):
        out += [l[i] for l in lists if i < len(l)]
        i += 1
    out = out[:int(hh.get("max_items", 12))]
    return dict(items=out, errors=errs, counts=counts, fetched=now().isoformat(timespec="seconds"))


def resolve_sky():
    """Current Sky News live video id from the public channel /live page (no family data sent)."""
    return resolve_live(SKY_CHANNEL)[0]


# ---------------------------------------------------------------- page data
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def colours(members, fam_colour=None):
    """Per-person colours from members.json (one place to change them)."""
    if fam_colour is None:
        try:
            fam_colour = json.load(open(HERE / "members.json")).get("family_colour")
        except Exception:
            fam_colour = None
    out = []
    for m in members:
        c = m.get("colour")
        out.append(dict(name=m["name"], colour=c if c and HEX.match(c) else "#9AA4B2", aliases=list(m.get("aliases", []))))
    out.append(dict(name="Family", colour=fam_colour if fam_colour and HEX.match(fam_colour) else "#839CB9", aliases=[]))
    return out



def _coming_label(d):
    return d.strftime("%a ") + str(d.day) + d.strftime(" %b")


def _coming_range(a, b):
    if a == b:
        return _coming_label(a)
    if a.month == b.month and a.year == b.year:
        return "%s %d–%d %s" % (a.strftime("%a"), a.day, b.day, a.strftime("%b"))
    return "%s–%s" % (_coming_label(a), _coming_label(b))


def coming_up(today, evs, cfg):
    """Birthdays, multi-day trips, school dates and Christmas, excluding today and tomorrow."""
    start_min = today + timedelta(days=2)
    horizon = today + timedelta(days=80)
    items = []

    groups = defaultdict(list)
    for e in evs:
        if e.get("kind") != "event" or not e.get("all_day"):
            continue
        if e["date"] < start_min or e["date"] > horizon:
            continue
        groups[e["clean"]].append(e["date"])
    for title, days in groups.items():
        days = sorted(set(days))
        run, prev = days[0], days[0]

        def emit(a, b):
            if (b - a).days < 1:
                return
            items.append(dict(k="Trip", d=_coming_range(a, b), x=title,
                              date=a.isoformat(), in_days=(a - today).days))

        for d in days[1:]:
            if (d - prev).days == 1:
                prev = d
            else:
                emit(run, prev)
                run = prev = d
        emit(run, prev)

    for e in evs:
        if e.get("kind") == "birthday" and start_min <= e["date"] <= horizon:
            items.append(dict(k="Birthday", d=_coming_label(e["date"]), x=e["clean"],
                              date=e["date"].isoformat(), in_days=(e["date"] - today).days))

    sc = dict(file="school_dates.json")
    sc.update({k: v for k, v in (cfg.get("school") or {}).items() if not str(k).startswith("_")})
    try:
        school_evs = json.load(open(HERE / sc["file"]))["events"]
    except Exception:
        school_evs = []
    for ev in school_evs:
        try:
            d = date.fromisoformat(ev["date"])
        except Exception:
            continue
        text = (ev.get("text") or "").strip()
        if not text:
            continue
        i = (d - today).days
        if 2 <= i and d <= horizon:
            items.append(dict(k="School", d=_coming_label(d), x=text,
                              date=d.isoformat(), in_days=i))

    xmas = date(today.year, 12, 25)
    if xmas <= today:
        xmas = date(today.year + 1, 12, 25)
    if xmas >= start_min:
        items.append(dict(k="Holiday", d=_coming_label(xmas), x="Christmas Day",
                          date=xmas.isoformat(), in_days=(xmas - today).days))

    seen, out = set(), []
    for it in sorted(items, key=lambda r: (r["date"], r["k"], r["x"])):
        key = (it["date"], it["k"], it["x"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    if len(out) > 6:
        xmas_items = [it for it in out if it.get("x") == "Christmas Day"]
        others = [it for it in out if it.get("x") != "Christmas Day"]
        out = sorted(others[: 6 - len(xmas_items)] + xmas_items, key=lambda r: r["date"])
    return out


def bins_view(cfg, evs, today, now_dt, status=None):
    """Next collection from the council (cached ~12h) or family-calendar fallback. Never returns the UPRN."""
    import council_bins as B
    cal_evs = []
    for e in evs or []:
        title = e.get("title") or e.get("clean") or ""
        d = e.get("date")
        cal_evs.append(dict(title=title, date=d.isoformat() if hasattr(d, "isoformat") else str(d)[:10],
                            kind=e.get("kind")))
    try:
        bcfg = B.config_from_hub(cfg, HERE)
        panel = B.resolve_bins(bcfg, now=now_dt, calendar_events=cal_evs)
    except Exception as exc:
        # Scrub in case a lower-level error included a URL
        try:
            msg = B.scrub_secrets(exc, (cfg or {}).get("bins") or {})
        except Exception:
            msg = "bins lookup failed"
        panel = {
            "found": False, "next": None, "which": None, "usual": "Friday morning",
            "source": "calendar-fallback",
            "source_label": "Family calendar, %s" % now_dt.strftime("%d %b"),
            "as_of": now_dt.isoformat(timespec="seconds"),
            "detail": "Council lookup failed (%s), and no bin-day event was found in the family calendar." % msg[:160],
        }
    # Final belt-and-braces: never emit UPRN/address
    blob = json.dumps(panel, default=str)
    if "uprn" in blob.lower() or "Address:" in blob:
        panel = {
            "found": False, "next": None, "which": None,
            "source": "error", "source_label": "Bins unavailable",
            "as_of": now_dt.isoformat(timespec="seconds"),
            "detail": "Refusing to publish bin data that may contain a property identifier.",
        }
    if status is not None:
        if panel.get("found"):
            status["bins"] = "ok, %s%s (%s)" % (
                panel.get("next") or "",
                " " + panel["which"] if panel.get("which") else "",
                panel.get("source_label") or panel.get("source") or "the council",
            )
        else:
            status["bins"] = "ok, no upcoming date (%s)" % (panel.get("source_label") or panel.get("source") or "fallback")
    # Do not ship the full collection list to the browser (unnecessary; keep the panel fields)
    slim = {k: panel[k] for k in panel if k not in ("collections", "council_error")}
    return slim


def build(today, rows, cfg, members, fam, wx_raw, news, sky_id, status, fam_colour=None):
    evs = shape(expand(rows, today, 9) if rows else [], cfg, members, fam)

    def day(i):
        d = today + timedelta(days=i)
        return [e for e in evs if e["date"] == d]

    td, tm_ = day(0), day(1)
    people = []
    groups = [(m["name"], (lambda nm: lambda e: e["kind"] in ("event", "bin") and nm in e["people"])(m["name"])) for m in members]
    groups.append(("Family", lambda e: e["kind"] in ("event", "bin") and not e["people"]))
    for name, f in groups:
        people.append(dict(name=name, today=[item(e) for e in td if f(e)], tomorrow=[item(e) for e in tm_ if f(e)]))

    notices = []  # bins deliberately NOT listed here (they show in the calendar columns)
    keyed = []  # (day offset, kind order, notice): overdue first, then by due date (16 Nov 2026)
    rem_keyed = FR.notice_rows(today, cfg, status)
    if rem_keyed is not None:
        keyed += rem_keyed
    else:
        for e in td + tm_:
            if e["kind"] == "reminder":
                keyed.append((0 if e["date"] == today else 1, 0, dict(k="Reminder", d="Today" if e["date"] == today else "Tomorrow", x=e["clean"])))
    for i in range(8):
        for e in day(i):
            if e["kind"] in ("holiday", "birthday"):
                keyed.append((i, 1, dict(k="Holiday" if e["kind"] == "holiday" else "Birthday",
                                         d="Today" if i == 0 else "Tomorrow" if i == 1 else e["date"].strftime("%a %d").replace(" 0", " "),
                                         x=e["clean"])))
    if features(cfg).get("school"):
        sc = school_notices(cfg, today)
        keyed += [(i, 2, n) for i, n in sc]
        if status is not None:
            status["school"] = "%d item(s) in the next %s days" % (len(sc), (cfg.get("school") or {}).get("lookahead_days", 14)) \
                if SCHOOL_ERR[0] is None else "error: %s" % SCHOOL_ERR[0]
    else:
        keyed.append((99, 9, dict(k="School", d="", x="Term & INSET dates (coming later)")))
    keyed.sort(key=lambda t: (t[0], t[1]))
    notices = [n for _, _, n in keyed]

    w = None
    if wx_raw:
        try:
            w = weather_view(wx_raw, cfg, today)
        except Exception:
            w = None
    note = []
    # (weather/clothing bullet removed 30 Oct 2026: it duplicated the weather panel top right)
    ev = [e for e in td if e["kind"] == "event"]
    if ev:
        late = [e for e in ev if not e["all_day"] and e["start"][11:13] >= "17"]
        note.append("%d thing%s on today" % (len(ev), "s" if len(ev) != 1 else "") + (", last one at %s." % tm(late[-1]) if late else "."))
    early = [e for e in tm_ if e["kind"] == "event" and not e["all_day"] and e["start"][11:16] < "09:00"]
    if early:
        note.append("Early start tomorrow: %s." % tm(early[0]))
    hol = [e for e in tm_ if e["kind"] == "holiday"]
    if hol:
        note.append("Tomorrow: %s." % hol[0]["clean"])

    # Rolling window starting today, in date order (2 Dec 2026). Nine days are sent so
    # the client can roll at local midnight from last-good data without a reload.
    week = []
    for i in range(0, 9):
        d = today + timedelta(days=i)
        # Reminders belong on Notices only (2 Dec 2026). They were already in this
        # list, but the rolling today-first strip made today/tomorrow visible, which
        # the previous Mon-first window (range(2, 9)) had omitted.
        items = [e for e in day(i) if e["kind"] in ("event", "bin", "holiday", "birthday")]
        week.append(dict(dow=d.strftime("%a"), day=d.day, date=d.isoformat(), items=[item(e, who=True) for e in items]))

    coming_evs = shape(expand(rows, today, 80) if rows else [], cfg, members, fam)
    coming = coming_up(today, coming_evs, cfg)
    bins = bins_view(cfg, coming_evs, today, now(), status)
    school_cal, school_cal_meta = FC.panel_items(cfg, today, status)
    cd = cfg.get("countdown") or {}
    countdown = dict(label=cd.get("label") or "Countdown", event=cd.get("event") or "Christmas")

    return dict(version=1, generated=now().isoformat(timespec="seconds"), today=today.isoformat(),
                date_long=today.strftime("%A ") + str(today.day) + today.strftime(" %B"),
                place=cfg["location"]["name"], weather=w, people=people, notices=notices[:40], note=note[:4],
                coming_up=coming, school_cal=school_cal, school_cal_meta=school_cal_meta, bins=bins,
                week=week, news=(news or {}).get("items", [])[:int((cfg.get("hub_headlines") or {}).get("max_items", 12))],
                sky=dict(channel=SKY_CHANNEL, video_id=sky_id), status=status,
                colours=colours(members, fam_colour), countdown=countdown)


# ---------------------------------------------------------------- v2 (30 Oct 2026): moon, sun, air, trains, live channels
# Each block is switched on/off in config.json "features". Nothing here sends family data anywhere.
import math

SYNODIC = 29.530588853
NEW_MOON_REF = datetime(2000, 1, 6, 18, 14, tzinfo=ZoneInfo("UTC"))
PHASES = ((1.84566, "New moon"), (5.53699, "Waxing crescent"), (9.22831, "First quarter"), (12.91963, "Waxing gibbous"),
          (16.61096, "Full moon"), (20.30228, "Waning gibbous"), (23.99361, "Last quarter"), (27.68493, "Waning crescent"),
          (99, "New moon"))


def features(cfg):
    f = dict(sun=False, moon=False, air=False, trains=False, channels=False)
    f.update({k: bool(v) for k, v in (cfg.get("features") or {}).items() if not k.startswith("_")})
    return f


def moon_phase(t=None):
    """Local calculation (mean synodic month from a known new moon); good to about +/- 1 day. No network."""
    t = t or now()
    age = ((t - NEW_MOON_REF).total_seconds() / 86400.0) % SYNODIC
    illum = (1 - math.cos(2 * math.pi * age / SYNODIC)) / 2
    name = next(n for lim, n in PHASES if age < lim)
    to_full = (SYNODIC / 2 - age) % SYNODIC
    soon = None
    if 0.5 < to_full <= 3.5:
        soon = "Full moon " + (t + timedelta(days=to_full)).strftime("%a")
    return dict(name=name, illum=round(illum, 3), waxing=age < SYNODIC / 2, age=round(age, 1),
                pct=int(round(illum * 100)), soon=soon)


def sun_view(w):
    if not w or not w.get("sunrise") or not w.get("sunset"):
        return None
    try:
        a = int(w["sunrise"][:2]) * 60 + int(w["sunrise"][3:5]); b = int(w["sunset"][:2]) * 60 + int(w["sunset"][3:5])
    except ValueError:
        return None
    return dict(rise=w["sunrise"], set=w["sunset"], length="%dh %02dm" % ((b - a) // 60, (b - a) % 60))


AQ_BANDS = ((20, "Good"), (40, "Fair"), (60, "Moderate"), (80, "Poor"), (100, "Very poor"), (10 ** 6, "Extremely poor"))


def fetch_air(cfg):
    """European AQI (CAMS via Open-Meteo, free, no key) for the configured location."""
    loc = cfg["location"]
    q = dict(latitude=loc["latitude"], longitude=loc["longitude"], timezone=loc["timezone"],
             current="european_aqi,pm2_5,pm10,nitrogen_dioxide,ozone,uv_index")
    d = json.loads(get("https://air-quality-api.open-meteo.com/v1/air-quality?" + urllib.parse.urlencode(q)))
    c = d.get("current") or {}
    if c.get("european_aqi") is None:
        raise ValueError("no european_aqi in reply")
    v = int(round(c["european_aqi"]))
    return dict(eaqi=v, band=next(n for lim, n in AQ_BANDS if v <= lim), pm2_5=c.get("pm2_5"), pm10=c.get("pm10"),
                no2=c.get("nitrogen_dioxide"), o3=c.get("ozone"), uv=c.get("uv_index"), time=c.get("time"),
                fetched=now().isoformat(timespec="seconds"))


def _code_set(values):
    """Uppercased non-empty codes from a config list. Defaults are empty so no real stop is built in."""
    return {str(c).strip().upper() for c in (values or []) if str(c).strip()}


def train_cfg(cfg):
    """Train settings. Stop ids, CRS codes and operator codes come only from config.

    Code defaults are empty or generic (Eastbound / Westbound, Metro / Rail). Put
    real values in gitignored config.json. config.example.json shows fake ids.
    """
    t = dict(stop="HOME_STATION_ID", line="", west_destinations=[], per_direction=3,
             horizon_min=90, weekdays_only=True, windows=[["06:30", "09:30"], ["16:00", "19:00"]], refresh_s=120, always_show=False,
             crs="HOME_STATION",
             ldb_key_file=str(Path.home() / ".config/kitchen-hub/ldb-consumer-key"),
             ldb_url="https://api1.raildata.org.uk/1010-live-departure-board-dep1_2/LDBWS/api/20220120/GetDepBoardWithDetails/{CRS}",
             tfl_app_id="", tfl_app_key_file="",
             london_label="Eastbound", west_label="Westbound",
             east_crs=[], west_crs=[], exclude_crs=[],
             metro_operator="Metro", rail_operator="Rail",
             metro_operator_codes=[], rail_operator_codes=[], metro_operator_match="")
    t.update({k: v for k, v in (cfg.get("trains") or {}).items() if not str(k).startswith("_")})
    return t


def in_train_window(tc, t=None):
    t = t or now()
    if tc.get("always_show"):
        return True
    if tc.get("weekdays_only", True) and t.weekday() >= 5:
        return False
    hm = t.strftime("%H:%M")
    return any(a <= hm < b for a, b in tc.get("windows") or [])


def _short_stn(n):
    s = re.sub(r"^London ", "", re.sub(r" (Rail|Underground) Station$", "", n or "")).strip()
    return re.sub(r" Parkway$", "", s)


def _ldb_key(tc):
    """Read the Rail Data Marketplace consumer key from a 600 file. Never log the value."""
    path = Path(tc.get("ldb_key_file") or (Path.home() / ".config/kitchen-hub/ldb-consumer-key"))
    if not path.is_file():
        raise FileNotFoundError("LDB key file missing")
    key = path.read_text().strip()
    if not key:
        raise ValueError("LDB key file empty")
    return key


def _tfl_url(path, tc):
    """Build a TfL URL with optional credentials kept in env/a local file."""
    params = {}
    app_id = os.environ.get("TFL_APP_ID") or str(tc.get("tfl_app_id") or "").strip()
    key = os.environ.get("TFL_APP_KEY") or ""
    key_path = str(tc.get("tfl_app_key_file") or "").strip()
    if not key and key_path:
        p = Path(key_path).expanduser()
        if p.is_file():
            key = p.read_text().strip()
    if app_id:
        params["app_id"] = app_id
    if key:
        params["app_key"] = key
    return "https://api.tfl.gov.uk/" + path + (("?" if "?" not in path else "&") + urllib.parse.urlencode(params) if params else "")


def _hm_local(hm, n):
    """Combine a Darwin HH:MM (UK local clock, not UTC) with today's local date."""
    parts = (hm or "").split(":")
    if len(parts) < 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    dt = n.replace(hour=h, minute=m, second=0, microsecond=0)
    if dt < n - timedelta(hours=12):
        dt += timedelta(days=1)
    elif dt > n + timedelta(hours=12):
        dt -= timedelta(days=1)
    return dt


def _ldb_locs(field):
    if not field:
        return []
    if isinstance(field, dict) and "location" in field:
        field = field["location"]
    if isinstance(field, dict):
        return [field]
    if isinstance(field, list):
        out = []
        for item in field:
            if isinstance(item, dict) and "location" in item and not item.get("crs"):
                loc = item["location"]
                out.extend(loc if isinstance(loc, list) else [loc])
            elif isinstance(item, dict):
                out.append(item)
        return out
    return []


def _ldb_calling_crs(svc):
    found = []
    for group in (svc.get("subsequentCallingPoints") or []):
        pts = group.get("callingPoint") if isinstance(group, dict) else None
        if isinstance(pts, dict):
            pts = [pts]
        for pt in pts or []:
            if isinstance(pt, dict) and pt.get("crs"):
                found.append(pt["crs"].upper())
    return found


def _ldb_direction(tc, dest_crs, calling):
    """'west', 'london' (the other direction), or None if the service should be omitted.

    Uses only trains.west_crs, trains.east_crs and trains.exclude_crs from config.
    """
    dest_crs = (dest_crs or "").upper()
    calling = [c.upper() for c in calling]
    ahead = set(calling + ([dest_crs] if dest_crs else []))
    branch = _code_set(tc.get("exclude_crs"))
    west = _code_set(tc.get("west_crs"))
    east = _code_set(tc.get("east_crs"))
    if branch and (dest_crs in branch or (ahead and ahead <= branch)):
        return None
    if dest_crs in west or any(c in west for c in calling):
        return "west"
    if dest_crs in east or any(c in east for c in calling):
        return "london"
    return None


def _public_item(item):
    return {a: b for a, b in item.items() if a != "_k"}


def _dedupe_key(item):
    return (item.get("exp") or item.get("t"), (item.get("to") or "").lower(), item.get("op") or "")


def _fetch_tfl_trains(tc, n, until):
    path = "StopPoint/%s/ArrivalDepartures?lineIds=%s" % (
        urllib.parse.quote(str(tc["stop"])), urllib.parse.quote(str(tc["line"])))
    try:
        rows = json.loads(get(_tfl_url(path, tc)))
    except Exception as exc:
        raise RuntimeError("TfL arrivals request failed") from exc
    out = dict(london=[], west=[])
    for r in rows:
        sch, est = r.get("scheduledTimeOfDeparture"), r.get("estimatedTimeOfDeparture") or r.get("scheduledTimeOfDeparture")
        if not sch or r.get("destinationNaptanId") == tc["stop"]:
            continue  # terminates here (arrival only)
        s = datetime.fromisoformat(sch.replace("Z", "+00:00")).astimezone(LONDON)
        e = datetime.fromisoformat(est.replace("Z", "+00:00")).astimezone(LONDON)
        if e < n - timedelta(minutes=1) or e > until:
            continue
        st = r.get("departureStatus") or ""
        late = int(round((e - s).total_seconds() / 60))
        west_ids = {str(x).strip() for x in (tc.get("west_destinations") or []) if str(x).strip()}
        item = dict(t=s.strftime("%H:%M"), exp=e.strftime("%H:%M"), late=max(late, 0), to=_short_stn(r.get("destinationName")),
                    plat=re.sub(r"^Platform\s*", "", r.get("platformName") or ""), cancelled=st.lower() == "cancelled",
                    status=st, op=tc.get("metro_operator") or "Metro", _k=e)
        out["west" if r.get("destinationNaptanId") in west_ids else "london"].append(item)
    return out


def _fetch_rail_trains(tc, n, until):
    """National Rail Live Departure Board rows selected by config operator codes. std/etd are UK local clock times."""
    key = _ldb_key(tc)
    crs = (tc.get("crs") or "HOME_STATION").upper()
    url = (tc.get("ldb_url") or "").replace("{CRS}", urllib.parse.quote(crs))
    url += ("%snumRows=50&timeWindow=%d" % ("&" if "?" in url else "?", int(tc.get("horizon_min", 90))))
    # A User-Agent is required; api1.raildata.org.uk returns 403 without one. UA is already in get().
    raw = get(url, timeout=20, headers={"x-apikey": key, "Accept": "application/json"})
    board = json.loads(raw)
    out = dict(london=[], west=[])
    metro_codes = _code_set(tc.get("metro_operator_codes"))
    rail_codes = _code_set(tc.get("rail_operator_codes"))
    match = (tc.get("metro_operator_match") or "").strip().lower()
    for svc in board.get("trainServices") or []:
        if (svc.get("serviceType") or "train") != "train":
            continue
        code = (svc.get("operatorCode") or "").upper()
        op_name = (svc.get("operator") or "").lower()
        if code in metro_codes or (match and match in op_name):
            continue  # already listed from the metro feed
        if not rail_codes or code not in rail_codes:
            continue
        dests = _ldb_locs(svc.get("destination"))
        dest = dests[0] if dests else {}
        dest_crs = (dest.get("crs") or "").upper()
        direction = _ldb_direction(tc, dest_crs, _ldb_calling_crs(svc))
        if not direction:
            continue
        std, etd = svc.get("std") or "", svc.get("etd") or ""
        s = _hm_local(std, n)
        if s is None:
            continue
        cancelled = bool(svc.get("isCancelled")) or etd.lower() == "cancelled"
        if cancelled:
            e = s
            late = 0
            status = "Cancelled"
        elif re.match(r"^\d{1,2}:\d{2}", etd):
            e = _hm_local(etd, n) or s
            late = max(int(round((e - s).total_seconds() / 60)), 0)
            status = "Delayed" if late else "On time"
        elif etd.lower() == "on time" or not etd:
            e = s
            late = 0
            status = "On time"
        else:
            e = s
            late = 0
            status = etd
        if e < n - timedelta(minutes=1) or e > until:
            continue
        item = dict(t=s.strftime("%H:%M"), exp=e.strftime("%H:%M"), late=late,
                    to=_short_stn(dest.get("locationName") or dest_crs),
                    plat=str(svc.get("platform") or ""), cancelled=cancelled,
                    status=status, op=tc.get("rail_operator") or "Rail", _k=e)
        out[direction].append(item)
    return out


def fetch_trains(cfg):
    """Departures in the next horizon_min minutes from the configured metro feed and national rail board.
    If the rail board call fails, metro times are still returned. Times use the hub timezone."""
    tc = train_cfg(cfg)
    n = now()
    horizon = int(tc.get("horizon_min", 90))
    until = n + timedelta(minutes=horizon)
    tfl_err = ldb_err = None
    tfl = dict(london=[], west=[])
    rail = dict(london=[], west=[])
    try:
        tfl = _fetch_tfl_trains(tc, n, until)
    except Exception as e:
        tfl_err = e
    try:
        rail = _fetch_rail_trains(tc, n, until)
    except Exception:
        ldb_err = True  # do not keep the exception text: it might mention the key path or headers
    out = dict(london=[], west=[])
    seen = set()
    for direction in ("london", "west"):
        # Metro feed first, then the national rail board; de-duplicate by expected time + destination + operator
        for item in tfl.get(direction, []) + rail.get(direction, []):
            k = _dedupe_key(item)
            if k in seen:
                continue
            seen.add(k)
            out[direction].append(item)
        out[direction].sort(key=lambda x: x["_k"])
        out[direction] = [_public_item(x) for x in out[direction]]
    if tfl_err and not out["london"] and not out["west"]:
        raise tfl_err
    status = None
    try:
        ls = json.loads(get(_tfl_url("Line/%s/Status" % urllib.parse.quote(str(tc["line"])), tc)))
        status = ", ".join(sorted(set(s.get("statusSeverityDescription", "") for s in ls[0].get("lineStatuses", [])))) or None
    except Exception:
        pass
    return dict(london=out["london"], west=out["west"], line_status=status, fetched=n.isoformat(timespec="seconds"),
                horizon_min=horizon, page_size=int(tc.get("per_direction", 3)),
                london_label=tc.get("london_label") or "Eastbound",
                west_label=tc.get("west_label") or "Westbound",
                ldb="ok" if not ldb_err else "unavailable")


def resolve_live(channel, hint=None):
    """(video_id or None, 'live' | 'not live'). Reads the public channel /live page (and /streams if a title hint
    regex is set and the /live stream's title does not match it)."""
    h = get("https://www.youtube.com/channel/%s/live" % channel).decode("utf-8", "replace")
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"', h)
    title = re.search(r"<title>(.*?)</title>", h)
    title = html.unescape(title.group(1)) if title else ""
    ok = bool(m) and '"isLive":true' in h and '"playableInEmbed":true' in h
    if ok and (not hint or re.search(hint, title, re.I)):
        return m.group(1), "live"
    if hint:  # the channel has several streams: look for the one whose title matches
        s = get("https://www.youtube.com/channel/%s/streams" % channel).decode("utf-8", "replace")
        for vid, t in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})".{0,1500}?"title":\{"runs":\[\{"text":"([^"]{0,200})"', s):
            if re.search(hint, html.unescape(t), re.I):
                w = get("https://www.youtube.com/watch?v=%s" % vid).decode("utf-8", "replace")
                if '"isLive":true' in w and '"playableInEmbed":true' in w:
                    return vid, "live"
                break
    if ok:
        return m.group(1), "live"  # live, just not the hinted stream
    return None, "not live"


# ---------------------------------------------------------------- school term dates (31 Oct 2026)
# Dates live in hub/school_dates.json (source URL inside). Read-only; nothing is written to any calendar.
SCHOOL_ERR = [None]


def _dlabel(d, today):
    i = (d - today).days
    if i == 0:
        return "Today"
    if i == 1:
        return "Tomorrow"
    s = d.strftime("%a ") + str(d.day)
    return s if i < 7 else s + d.strftime(" %b")


def school_notices(cfg, today):
    """[(day offset, notice)] for school dates within the look-ahead, plus an 'until' line while a holiday is on.
    If nothing falls in the window, optionally the next upcoming item (so the row is never empty)."""
    sc = dict(file="school_dates.json", lookahead_days=14, max_items=3, show_next_if_none=True)
    sc.update({k: v for k, v in (cfg.get("school") or {}).items() if not k.startswith("_")})
    try:
        evs = json.load(open(HERE / sc["file"]))["events"]
        evs = sorted((date.fromisoformat(e["date"]), e) for e in evs if e.get("date") and e.get("text"))
        SCHOOL_ERR[0] = None
    except Exception as ex:
        SCHOOL_ERR[0] = str(ex)[:120]
        return []
    look = int(sc["lookahead_days"]); out = []
    for d, e in evs:
        i = (d - today).days
        if e.get("until") and d <= today <= date.fromisoformat(e["until"]):
            back = date.fromisoformat(e["back"]) if e.get("back") else None
            if not back or (back - today).days > look:  # otherwise the 'Back to school' line already shows
                out.append((0, dict(k="School", d="Now", x=re.sub(r"\s+starts?$", "", e["text"]) + (" – back " + _dlabel(back, today) if back else ""))))
        elif 0 <= i <= look:
            out.append((i, dict(k="School", d=_dlabel(d, today), x=e["text"])))
    if not out and sc.get("show_next_if_none"):
        nxt = [(d, e) for d, e in evs if d > today]
        if nxt:
            d, e = nxt[0]
            out.append(((d - today).days, dict(k="School", d=_dlabel(d, today), x=e["text"])))
    return out[:int(sc["max_items"])]
