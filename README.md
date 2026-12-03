# Kitchen Hub

A self-hosted, LAN-only dashboard for a kitchen TV or wall display. It combines a family calendar, rolling week, reminders, school dates, bins, weather, travel, headlines, a message of the day, and subtle seasonal effects in a 1920×1080 interface designed for older TV browsers.

![Synthetic Kitchen Hub demo](docs/screenshot.png)

All people, events and places in this repository are synthetic. Household configuration, runtime data and secrets are deliberately excluded.

## What you need

You may already own everything required:

- A host that can run Python 3.9 or later.
- A 1080p TV or monitor.
- A private home network.
- Either a browser connected directly by HDMI, or optionally a Chromecast running DashCast.

For Apple Calendar, Reminders and Notes integration, use a supported Mac. For a synthetic demo or non-Apple feeds, a Raspberry Pi 4/5, small Linux PC, NAS or always-on computer is sufficient. See [Hardware, software and services](docs/SELF_HOSTING.md) for complete recommendations and costs.

## Five-minute private demo

```bash
git clone https://github.com/Tyrusrechs11/kitchen-hub.git
cd kitchen-hub
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.json config.json
cp members.example.json members.json
cp school_dates.example.json school_dates.json
mkdir -p data logs
cp fixtures/calendar_raw.example.txt data/calendar_raw.txt
python server.py --port 8788 --bind 127.0.0.1 --no-gather
```

Open <http://127.0.0.1:8788/> on the same computer. This mode makes no calendar changes and does not expose the dashboard to your LAN.

## Put it on your home LAN

Read [Self-hosting](docs/SELF_HOSTING.md) and [Privacy](PRIVACY.md) first. When you are ready, bind explicitly to your LAN interfaces:

```bash
python server.py --bind 0.0.0.0 --port 8787
```

The server rejects clients outside loopback, RFC1918, link-local and IPv6 private ranges. That check is a safety layer, not authentication. Do not port-forward it, place it behind an unauthenticated proxy or tunnel, or expose it to the public internet.

## Configure your household

Copy the example files and edit only the ignored local copies:

- `config.json` — location, feed and feature settings.
- `members.json` — display names, aliases and colours.
- `school_dates.json` — optional manually maintained school dates.
- `.env` — optional local environment values; source it before starting.

Never commit those files. Keep API keys in environment variables or files outside the repository. The example configuration uses placeholders and an empty council property identifier.

For macOS Calendar integration, see [Apple integrations](docs/APPLE_INTEGRATIONS.md). The included calendar gatherer is read-only and writes only to the ignored `data/` directory.

## Optional Chromecast support

```bash
python -m pip install -r requirements-cast.txt
CC_TARGET=chromecast.example.internal \
  HUB_URL='http://HUB_HOST:8787/' \
  .venv/bin/python cast_hub.py --status
```

Replace `HUB_HOST` with a private hostname or LAN address that the Chromecast can reach. Running `cast_hub.py` without `--status` changes what the TV is showing, so do that only with the household's agreement. A directly connected kiosk browser is simpler and more reliable than casting.

## Features

- Today and tomorrow columns plus a rolling seven-day strip.
- Calendar events, reminders, school dates and birthdays.
- Weather, air quality, headlines and optional train departures.
- Council-bin integration where a compatible lookup is configured.
- Apple Notes message-of-the-day and meals support on macOS.
- Last-good caches and honest stale-data indicators.
- No-scroll 1920×1080 stage with ES5/flexbox compatibility.
- Seasonal effects and small inline-SVG characters with no external media assets.

## Repository map

- `server.py` — local HTTP server and refresh loops.
- `hub_data.py` — calendar shaping, privacy filtering and feed integration.
- `static/index.html` — TV interface.
- `bin/gather.sh` and `bin/read_calendar.applescript` — optional read-only macOS Calendar gatherer.
- `family_reminders.py` and `bin/read_reminders_eventkit.swift` — optional reminders support.
- `school_calendar.py` and `council_bins.py` — optional school and bins helpers.
- `cast_hub.py` — optional Chromecast/DashCast helper.
- `docs/SELF_HOSTING.md` — hardware, software, services and deployment guidance.
- `docs/APPLE_INTEGRATIONS.md` — macOS permissions and helper setup.

## Security and privacy

Read [SECURITY.md](SECURITY.md) and [PRIVACY.md](PRIVACY.md). The project intentionally does not serve configuration, cache or log files. Event locations are discarded and titles are scrubbed for URLs, UK postcodes and common street-address forms, but you should still review what your own calendars contain.

## Development

```bash
python -m unittest discover -s tests -v
python -m compileall -q .
```

Pull requests must use synthetic fixtures. Never submit real calendar exports, screenshots, hostnames, addresses, property identifiers or credentials.

## Licence

[MIT](LICENSE)
