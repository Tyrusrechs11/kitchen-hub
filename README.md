# Kitchen family hub

A self-refreshing, **LAN-only** dashboard for a kitchen TV: today's family calendar, a rolling week, reminders, school dates, trains, headlines, weather, a message of the day, and light seasonal animations.

This copy is a **sanitised staging tree** prepared so the owner can create a *private* GitHub repository and review it. It is **not approved for a public release**. Example names (Parent A, Parent B, Child A, Child B), places (Hometown) and fixtures are synthetic. Live household details, addresses, property identifiers and API keys are not included.

![Synthetic demo of the kitchen hub](docs/screenshot.png)

## Features

- 1920x1080 stage, scaled to the screen, designed to fit without scrolling (checked at 1280x800 as well as 1920x1080)
- ES5 / flexbox only, so older TV browsers (for example webOS Chromium ~53) can render it
- Live clock, weather, optional sun/moon/air tiles
- Today & Tomorrow columns, coloured per person
- Rolling 7-day week strip starting today, with **today highlighted** (amber outline) and a faint tint for tomorrow; a divider marks the start of a new week mid-strip
- Week tiles show calendar events only; reminders and bills stay on the Notices card
- Notices (reminders, school dates, birthdays), school calendar panel, headlines, optional train strip
- Bins panel aligned with the Notices column; Message of the Day uses the remaining width
- **Seasonal effects**: winter snow, spring petals, summer fireflies, autumn leaves; special days (Halloween, Bonfire Night, Easter, a birthday today); a small original inline-SVG character about once an hour
- Last-good caches if a feed fails; the footer says so honestly
- Daily self-reload of the HTML at 03:30 so CSS/JS updates arrive even without recasting

## Requirements

- Python 3 (the live Mac deployment uses the system `/usr/bin/python3`)
- A machine on your home LAN (typically a Mac, if you want Calendar, Reminders and Apple Notes)
- Optional: a Chromecast and the [DashCast](https://github.com/stestagg/dashcast) receiver, plus a Python venv with `pychromecast` for `cast_hub.py`
- Optional: a Rail Data Marketplace (or similar) key for national rail departures; TfL Open Data if you point the metro feed at it

## Quick start (demo, no live calendars)

```bash
cp config.example.json config.json
cp members.example.json members.json
cp school_dates.example.json school_dates.json
mkdir -p data logs
cp fixtures/calendar_raw.example.txt data/calendar_raw.txt
python3 server.py --port 8788 --bind 127.0.0.1 --no-gather
```

Open `http://127.0.0.1:8788/`. Stop the process when you are finished. Do not use the port your household already serves on.

## Configuration

Copy the example files and edit them locally (`config.json` and `members.json` are gitignored):

- `location` — display name, coordinates and timezone for weather
- `members` — display names, optional aliases, colours
- `features` — toggles for sun, moon, air, trains, school
- `trains` — stop ids, CRS codes, operator codes, direction labels (`london_label` / `west_label`, defaulting to Eastbound / Westbound) and commute windows. The example values (`STATION_A`, `LINE_ID`, `OP_A`) are fake. Put real ids and API keys only in gitignored `config.json` or in `ldb_key_file` outside the repo
- `bins.uprn` — leave empty unless this file stays only on the home machine
- `school_cal.url` — a public ICS if you have one; the example URL is a placeholder
- `countdown.label` — text for the Christmas countdown chip (no hard-coded names)

See also `.env.example`.

## Running under launchd (macOS)

Example job definitions are in `launchd/*.plist.example`. Copy them to `~/Library/LaunchAgents/`, replace `/PATH/TO/kitchen-hub` and `/PATH/TO/HOME` with real paths, then:

```bash
launchctl load ~/Library/LaunchAgents/com.example.kitchen-hub.plist
launchctl load ~/Library/LaunchAgents/com.example.kitchen-cast.plist   # optional watchdog
launchctl load ~/Library/LaunchAgents/com.example.kitchen-motd.plist   # optional 06:40 message update
```

`com.example.kitchen-hub` is KeepAlive and starts at login. `com.example.kitchen-cast` runs every five minutes and recasts only if the Chromecast is idle, or if DashCast is open but the hub has not seen a `data.json` poll recently. It must not interrupt another app (for example YouTube).

## Chromecast / DashCast

```bash
# venv recommended; on macOS, building it from /usr/bin/python3 helps with Local Network permission
python3 -m venv venv
./venv/bin/pip install pychromecast
CC_TARGET=chromecast.example.internal HUB_URL=http://127.0.0.1:8787 ./venv/bin/python cast_hub.py --status
# Cast now (interrupts whatever is on the TV — get agreement first):
HUB_URL='http://HUB_HOST:8787/?v=YYYYMMDD-label' ./venv/bin/python cast_hub.py
```

HTML and CSS changes on an already-open DashCast page often need a quit and relaunch with a cache-busting `?v=`, or they will appear at the 03:30 self-reload. A watchdog `load_url` into a running DashCast may not replace the page. Data changes (`data.json`) show on the next 60-second poll.

## URL parameters

Useful for previews (the default is automatic):

- `?season=winter|spring|summer|autumn`
- `?special=halloween|bonfire|easter|birthday|christmas`
- `?character=now` (optional `&who=robin|reindeer|bunny|crab|hedgehog|bat`)
- `?effects=off`
- `?snow=1` — force winter snow

## Project layout

- `server.py` — stdlib HTTP server and refresh loops (`/`, `/data.json`, `/healthz`, `/cast-status`)
- `hub_data.py` — calendar shaping, weather, trains, week strip, notices
- `static/index.html` — the page
- `cast_hub.py` — Chromecast helper (`--status`, `--watchdog`, or cast now)
- `family_reminders.py`, `school_calendar.py`, `council_bins.py` — optional helpers
- `CHANGELOG.md` — short feature summary (not a private deployment history)

## Licence

See `LICENSE`. The owner has not yet chosen a licence; this tree is all rights reserved until they do.

## Privacy and security

Please read `PRIVACY.md` and `SECURITY.md` before you copy this anywhere, even into a private repository.
