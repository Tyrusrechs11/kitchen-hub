#!/usr/bin/env python3
"""Fetch and parse a council household bin-collection page.

Used by the kitchen hub (hub_data.build). The UPRN is read from config only and
must never appear in data.json, HTML, logs, or healthz.

Privacy design:
  * Server-side fetch of the official per-property HTML page.
  * Cache the *parsed* result for about 12 hours (not the raw HTML: the official
    page includes the property address, which must not be written to the cache,
    data.json, or the served page).
  * If the fetch or parse fails, fall back to bin events already in the family
    calendar, and label the source honestly.
  * The UPRN lives only in ignored local config, never in served or committed data.

The generic parser expects a ``widget-bin-collections`` table with Service and
Date columns. Council markup varies and can change; a failed parse must not
invent dates. Adapt and test it locally for your authority.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DEFAULT_CONFIG_NAME = "bins-config.json"
DEFAULT_UA = "KitchenHub/1.0 (family kitchen display; read-only bin lookup)"
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SERVICE_MAP = (
    ("recycling", "Recycling"),
    ("refuse", "Refuse"),
    ("food", "Food"),
    ("garden", "Garden"),
)
# Word-boundary calendar fallback (avoid matching "Combinations", etc.).
CAL_BIN_RE = re.compile(
    r"\b(bins?|rubbish|recycling|refuse|garden waste|green waste|food waste|"
    r"waste collection|bin (day|collection))\b",
    re.I,
)
DATE_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)\s+([A-Za-z]+)\s+(\d{4})\b"
)
TABLE_RE = re.compile(
    r'<div[^>]*class="[^"]*widget-bin-collections[^"]*"[^>]*>([\s\S]*?)</table>',
    re.I,
)
ROW_RE = re.compile(
    r"<tr>\s*<td>([\s\S]*?)</td>\s*<td>([\s\S]*?)</td>\s*</tr>",
    re.I,
)
USUAL_DAY_RE = re.compile(
    r"usual collection day is\s+([A-Za-z]+)",
    re.I,
)
TEXTILES_RE = re.compile(
    r"textiles are collected on the same day your refuse bin is emptied,?\s*"
    r"your electrical items are collected on the same day your recycling bin is emptied",
    re.I,
)
ADDRESS_RE = re.compile(r"\bAddress\s*:", re.I)
UPRN_IN_TEXT_RE = re.compile(r"\buprn\b", re.I)


class BinsError(Exception):
    """Fetch or parse failed; the caller should use the calendar fallback."""


def _tz(name: str = "Europe/London"):
    if ZoneInfo is None:
        raise BinsError("zoneinfo is required")
    return ZoneInfo(name)


def _strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return unescape(re.sub(r"\s+", " ", s)).strip()


def load_config(path: Path) -> Dict[str, Any]:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if not str(cfg.get("uprn") or "").strip():
        raise BinsError("bins config is missing a property id")
    cfg["_config_path"] = str(path)
    return cfg


def config_url(cfg: Dict[str, Any]) -> str:
    template = cfg.get("url_template") or "https://example.invalid/bincollections?uprn={uprn}"
    return template.format(uprn=str(cfg["uprn"]).strip())


def parse_ordinal_date(text: str):
    m = DATE_RE.search(text or "")
    if not m:
        return None
    day = int(m.group(1))
    month = MONTHS.get(m.group(2).lower())
    year = int(m.group(3))
    if not month:
        return None
    try:
        return datetime(year, month, day).date()
    except ValueError:
        return None


def normalise_service(name: str) -> Optional[str]:
    raw = _strip_html(name)
    if not raw or ADDRESS_RE.search(raw):
        return None
    low = raw.lower()
    for needle, label in SERVICE_MAP:
        if needle in low:
            return label
    cleaned = re.sub(r"\s*collection service\s*$", "", raw, flags=re.I).strip()
    return cleaned or None


def parse_collections(html: str) -> Dict[str, Any]:
    """Parse official the council HTML into dates and service names only.

    Does not return the property address or UPRN. Raises BinsError if the
    expected table is missing or no rows can be parsed.
    """
    if not html or len(html) < 200:
        raise BinsError("the council page was empty or too short to parse")
    block = TABLE_RE.search(html)
    if not block:
        raise BinsError("the council page had no widget-bin-collections table")
    table_html = block.group(0)
    # The official widget can include an "Address:" line *before* the table.
    # Only row cells are used; that line is ignored and never copied out.
    rows: List[Dict[str, Any]] = []
    for service_html, date_html in ROW_RE.findall(table_html):
        service = normalise_service(service_html)
        date_text = _strip_html(date_html)
        if ADDRESS_RE.search(date_text) or ADDRESS_RE.search(service or ""):
            continue
        day = parse_ordinal_date(date_text)
        if not service or not day:
            continue
        rows.append({"date": day.isoformat(), "service": service})
    if not rows:
        raise BinsError("the council table had no parseable collection rows")

    grouped: Dict[str, List[str]] = {}
    order: List[str] = []
    for row in rows:
        d = row["date"]
        if d not in grouped:
            grouped[d] = []
            order.append(d)
        if row["service"] not in grouped[d]:
            grouped[d].append(row["service"])
    collections = [{"date": d, "services": grouped[d]} for d in order]

    usual = None
    um = USUAL_DAY_RE.search(html)
    if um:
        usual = um.group(1).title()

    notes = None
    if TEXTILES_RE.search(_strip_html(html)):
        notes = (
            "Textiles are collected with refuse; electrical items with recycling."
        )

    parsed: Dict[str, Any] = {
        "ok": True,
        "source": "council",
        "usual_day": usual,
        "collections": collections,
        "notes": notes,
    }
    _assert_no_address(parsed, html_already_checked=False)
    return parsed


def _assert_no_address(obj: Any, html_already_checked: bool = False) -> None:
    blob = json.dumps(obj, ensure_ascii=True)
    if ADDRESS_RE.search(blob) or UPRN_IN_TEXT_RE.search(blob):
        raise BinsError("refusing to keep address or UPRN in parsed bin data")


def format_day(iso_date: str) -> str:
    y, m, d = (int(p) for p in iso_date.split("-"))
    dt = datetime(y, m, d)
    return "%s %d %s" % (WEEKDAYS[dt.weekday()], d, dt.strftime("%b"))


def _morning_cutoff(now: datetime, cutoff_hhmm: str) -> datetime:
    hh, mm = (int(p) for p in cutoff_hhmm.split(":", 1))
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def pick_next(collections: List[Dict[str, Any]], now: datetime, cutoff_hhmm: str = "12:00") -> Optional[Dict[str, Any]]:
    """Next collection date, treating collections as morning runs.

    After the cutoff (default 12:00 local), today's date is no longer 'next'.
    """
    threshold = now.date()
    if now >= _morning_cutoff(now, cutoff_hhmm):
        threshold = (now + timedelta(days=1)).date()
    for item in collections:
        day = datetime.strptime(item["date"], "%Y-%m-%d").date()
        if day >= threshold:
            services = item["services"]
            return {
                "date": item["date"],
                "services": services,
                "label": format_day(item["date"]),
                "which": " + ".join(services),
            }
    return None


def _checked_clock(parsed: Dict[str, Any], now: datetime) -> tuple:
    raw = parsed.get("checked")
    when = now
    if raw:
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=now.tzinfo)
            else:
                dt = dt.astimezone(now.tzinfo)
            when = dt
        except (TypeError, ValueError):
            when = now
    return when.strftime("%H:%M"), when.isoformat(timespec="seconds")


def panel_from_parsed(parsed: Dict[str, Any], now: datetime, cutoff_hhmm: str = "12:00") -> Dict[str, Any]:
    nxt = pick_next(parsed.get("collections") or [], now, cutoff_hhmm)
    checked, as_of = _checked_clock(parsed, now)
    if not nxt:
        return {
            "found": False,
            "next": None,
            "which": None,
            "usual": parsed.get("usual_day"),
            "source": "council",
            "source_label": "the council, checked %s" % checked,
            "as_of": as_of,
            "notes": parsed.get("notes"),
            "detail": "The council page parsed, but no upcoming collection date remained after the morning cutoff.",
        }
    return {
        "found": True,
        "next": nxt["label"],
        "which": nxt["which"],
        "date": nxt["date"],
        "services": nxt["services"],
        "usual": parsed.get("usual_day"),
        "source": "council",
        "source_label": "the council, checked %s" % checked,
        "as_of": as_of,
        "notes": parsed.get("notes"),
        "collections": parsed.get("collections"),
    }


def bins_from_calendar(events: Iterable[Dict[str, Any]], now: datetime, cutoff_hhmm: str = "12:00") -> Optional[Dict[str, Any]]:
    """Fallback: next matching bin-day event already in the family calendar."""
    threshold = now.date()
    if now >= _morning_cutoff(now, cutoff_hhmm):
        threshold = (now + timedelta(days=1)).date()
    found: List[Dict[str, Any]] = []
    for ev in events or []:
        title = ev.get("title") or ev.get("summary") or ev.get("x") or ""
        if not CAL_BIN_RE.search(str(title)):
            continue
        raw_date = ev.get("date") or ev.get("start") or ev.get("start_date") or ""
        raw_date = str(raw_date)[:10]
        try:
            day = datetime.strptime(raw_date, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < threshold:
            continue
        found.append({"date": day.isoformat(), "title": str(title).strip()})
    if not found:
        return None
    found.sort(key=lambda r: r["date"])
    first = found[0]
    same = [r["title"] for r in found if r["date"] == first["date"]]
    checked = now.strftime("%H:%M")
    return {
        "found": True,
        "next": format_day(first["date"]),
        "which": "; ".join(same),
        "date": first["date"],
        "usual": None,
        "source": "calendar",
        "source_label": "Family calendar, checked %s" % checked,
        "as_of": now.isoformat(timespec="seconds"),
        "notes": None,
        "detail": "Council lookup was unavailable; used a bin event already in the family calendar.",
    }


def empty_calendar_panel(now: datetime, reason: str) -> Dict[str, Any]:
    return {
        "found": False,
        "next": None,
        "which": None,
        "usual": "Friday morning",
        "source": "calendar-fallback",
        "source_label": "Family calendar, %s" % now.strftime("%d %b"),
        "as_of": now.isoformat(timespec="seconds"),
        "notes": None,
        "detail": reason,
    }



def scrub_secrets(text, cfg=None):
    """Strip the UPRN and lookup URL from any message before it is logged or served."""
    s = str(text or "")
    if cfg:
        uprn = str(cfg.get("uprn") or "").strip()
        if uprn:
            s = s.replace(uprn, "<property-id>")
        try:
            s = s.replace(config_url(cfg), "the council lookup")
        except Exception:
            pass
    s = re.sub(r"uprn=\d+", "id=<property-id>", s, flags=re.I)
    s = re.sub(r"forms\.council\.gov\.uk/bincollections\?[^\s'\"]+", "the council lookup", s, flags=re.I)
    return s


def config_from_hub(cfg, here):
    """Build the helper config from hub config.json (UPRN stays in that unserved file)."""
    raw = dict((cfg or {}).get("bins") or {})
    b = {k: v for k, v in raw.items() if not str(k).startswith("_")}
    # Property id is optional; without it the hub falls back to calendar bin events.
    b["_config_path"] = str(Path(here) / "config.json")
    if not b.get("cache_file"):
        b["cache_file"] = "data/bins_cache.json"
    return b

def fetch_html(cfg: Dict[str, Any], timeout: int = 20) -> str:
    url = config_url(cfg)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BinsError("only HTTP(S) council lookup URLs are allowed")
    ua = cfg.get("user_agent") or DEFAULT_UA
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-GB,en;q=0.8",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            status = getattr(resp, "status", None) or resp.getcode()
            if status != 200:
                raise BinsError("the council lookup HTTP %s" % status)
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise BinsError("the council lookup HTTP %s" % exc.code) from exc
    except urllib.error.URLError as exc:
        raise BinsError("the council lookup failed") from exc
    except Exception:
        raise BinsError("the council lookup failed")
    charset = "utf-8"
    return raw.decode(charset, errors="replace")


def cache_path(cfg: Dict[str, Any]) -> Path:
    name = cfg.get("cache_file") or "bins-cache.json"
    p = Path(name)
    if p.is_absolute():
        return p
    base = Path(cfg.get("_config_path") or ".").resolve().parent
    return base / name


def read_cache(cfg: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    path = cache_path(cfg)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not data.get("ok") or not data.get("collections"):
        return None
    raw_checked = data.get("checked")
    try:
        checked = datetime.fromisoformat(raw_checked)
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=now.tzinfo)
    except (TypeError, ValueError):
        return None
    hours = float(cfg.get("cache_hours") or 12)
    if now - checked > timedelta(hours=hours):
        return None
    _assert_no_address(data)
    return data


def write_cache(cfg: Dict[str, Any], parsed: Dict[str, Any], now: datetime) -> Path:
    payload = {
        "ok": True,
        "checked": now.isoformat(timespec="seconds"),
        "source": "council",
        "usual_day": parsed.get("usual_day"),
        "notes": parsed.get("notes"),
        "collections": parsed.get("collections"),
    }
    _assert_no_address(payload)
    path = cache_path(cfg)
    path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return path


def resolve_bins(
    cfg: Dict[str, Any],
    now: Optional[datetime] = None,
    html: Optional[str] = None,
    calendar_events: Optional[Iterable[Dict[str, Any]]] = None,
    use_cache: bool = True,
    allow_fetch: bool = True,
) -> Dict[str, Any]:
    """Return a bins panel dict: council data if possible, else calendar fallback.

    ``html`` is for tests or a single already-fetched page (avoids another request).
    When ``allow_fetch`` is False and no html/cache is available, this falls back
    without hitting the network.
    """
    tz = _tz(cfg.get("timezone") or "Europe/London")
    if now is None:
        now = datetime.now(tz)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    else:
        now = now.astimezone(tz)
    cutoff = cfg.get("morning_cutoff") or "12:00"
    fail_reason = None

    cached = read_cache(cfg, now) if use_cache and html is None else None
    try:
        if not str(cfg.get("uprn") or "").strip() and html is None:
            raise BinsError("council property id is not configured")
        if cached:
            parsed = cached
        else:
            if html is None:
                if not allow_fetch:
                    raise BinsError("no cached council data and fetch was not allowed")
                html = fetch_html(cfg)
            parsed = parse_collections(html)
            parsed["checked"] = now.isoformat(timespec="seconds")
            if use_cache:
                write_cache(cfg, parsed, now)
        panel = panel_from_parsed(parsed, now, cutoff)
        if panel.get("found"):
            return panel
        fail_reason = panel.get("detail") or "No upcoming date on the council page"
    except BinsError as exc:
        fail_reason = str(exc)

    cal = bins_from_calendar(calendar_events or [], now, cutoff)
    if cal:
        cal["council_error"] = fail_reason
        return cal
    return empty_calendar_panel(
        now,
        "Council lookup failed (%s), and no bin-day event was found in the "
        "family calendar the hub reads." % fail_reason,
    )


def merge_into_data_json(data_path: Path, panel: Dict[str, Any]) -> None:
    data = json.loads(data_path.read_text(encoding="utf-8"))
    # Never persist UPRN or an address on the snapshot the preview page loads.
    clean = json.loads(json.dumps(panel))
    _assert_no_address(clean)
    data["bins"] = clean
    data_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _self_test(fixture: Path) -> None:
    html = fixture.read_text(encoding="utf-8")
    assert "Address:" not in html
    parsed = parse_collections(html)
    assert parsed["usual_day"] == "Friday"
    dates = {c["date"]: c["services"] for c in parsed["collections"]}
    assert dates["2026-11-13"] == ["Recycling"]
    assert dates["2026-11-20"] == ["Recycling", "Refuse"]
    assert dates["2026-12-04"] == ["Recycling", "Refuse"]
    assert "Food" not in {s for c in parsed["collections"] for s in c["services"]}
    tz = _tz("Europe/London")
    morning = datetime(2026, 11, 13, 9, 0, tzinfo=tz)
    afternoon = datetime(2026, 11, 13, 15, 33, tzinfo=tz)
    assert pick_next(parsed["collections"], morning)["date"] == "2026-11-13"
    nxt = pick_next(parsed["collections"], afternoon)
    assert nxt["date"] == "2026-11-20"
    assert nxt["which"] == "Recycling + Refuse"
    assert nxt["label"] == "Fri 20 Nov"
    # Broken markup must fail closed.
    try:
        parse_collections("<html><body>no table here</body></html>")
    except BinsError:
        pass
    else:
        raise SystemExit("expected parse failure on empty page")
    print("self-test ok")


def main(argv: Optional[List[str]] = None) -> int:
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description="Preview-only the council bin lookup helper")
    p.add_argument("--config", type=Path, default=here / DEFAULT_CONFIG_NAME)
    p.add_argument("--html", type=Path, help="Parse this HTML file instead of fetching")
    p.add_argument("--write-data", type=Path, help="Merge the panel into this data.json")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--no-fetch", action="store_true")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)

    if args.self_test:
        _self_test(here / "bins_fixture.html")
        return 0

    cfg = load_config(args.config)
    html = args.html.read_text(encoding="utf-8") if args.html else None
    # The official page includes an address; never copy that file into the preview folder.
    panel = resolve_bins(
        cfg,
        html=html,
        use_cache=not args.no_cache,
        allow_fetch=not args.no_fetch,
    )
    # Print only the panel (no UPRN, no address).
    print(json.dumps({k: v for k, v in panel.items() if k != "collections"}, ensure_ascii=True, indent=2))
    if args.write_data:
        merge_into_data_json(args.write_data, panel)
        print("updated", args.write_data, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
