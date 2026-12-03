# Self-hosting Kitchen Hub

Kitchen Hub is designed for a private home network. It does not need a cloud host, domain name, paid dashboard subscription or inbound internet access.

## Hardware choices

| Use case | Suggested host | Other hardware | Notes |
|---|---|---|---|
| Full Apple integration | An existing supported Mac; a used Apple-silicon Mac mini is ample | TV/monitor, network connection, optional Chromecast | Required for Apple Calendar, Reminders and Notes. Buying the newest Mac is unnecessary for this workload. |
| Simple dedicated display | Raspberry Pi 4 with 2GB+ or Raspberry Pi 5 with 2GB+ | Official-quality power supply, case/cooling, microSD or SSD, micro-HDMI cable, TV/monitor | Run the dashboard and Chromium directly over HDMI. Raspberry Pi 5 benefits from active cooling and a suitable 5V/5A supply. |
| Reuse what you own | Small Linux PC, old laptop, NAS with Python, or a lightweight VM | TV browser, HDMI, or optional Chromecast | The dashboard is light; reliability and a wired network matter more than CPU speed. Apple-only integrations will be unavailable. |
| Display only | 1080p TV/monitor with an HDMI-connected host | HDMI cable | This is the most predictable option. A Chromecast with DashCast is optional and less direct. |

Practical minimums for the hub process are modest: two CPU cores, 2GB RAM and roughly 1GB free storage are comfortable. Runtime caches and logs are small. A wired Ethernet connection is preferable for an always-on display, but ordinary home Wi-Fi is adequate.

Raspberry Pi publishes current model and power guidance at <https://www.raspberrypi.com/products/raspberry-pi-5/>. Apple publishes current Mac mini specifications at <https://www.apple.com/uk/mac-mini/specs/>. These are examples, not purchasing requirements.

## Software

| Component | Required? | Cost | Purpose |
|---|---:|---:|---|
| Python 3.9+ | Yes | Free | Runs the server and data builders. |
| `python-dateutil` | Yes | Free/open source | Expands recurring calendar rules. Installed by `requirements.txt`. |
| A modern browser | Yes | Free | Displays the dashboard. The page also supports older Chromium-based TV browsers. |
| macOS Calendar, Reminders and Notes | Only for Apple integration | Included with macOS | Local, read-only household sources. |
| Xcode Command Line Tools / Swift compiler | Optional | Free from Apple | Builds the faster EventKit reminders helper. AppleScript fallback is included. |
| PyChromecast 13.1.0 | Optional | Free/open source | Talks to a Chromecast. Installed by `requirements-cast.txt`. |
| DashCast | Optional | Free/open source | Chromecast receiver for dashboard URLs: <https://github.com/stestagg/dashcast>. |

There is no Docker image in this repository. A container would not provide access to Apple apps and is not necessary for the small Python service.

## Services, subscriptions and APIs

The synthetic demo needs no accounts or API keys.

| Service | Needed for | Account/key | Typical household cost and caveat |
|---|---|---|---|
| Open-Meteo weather and air quality | Weather panels | No key for its non-commercial free API | Free non-commercial tier is rate-limited and has no uptime guarantee. Commercial use requires an appropriate subscription. See <https://open-meteo.com/en/pricing>. |
| BBC/Guardian RSS feeds | Headlines | No key | No subscription in the example; use remains subject to each publisher's terms. You can replace or disable feeds. |
| TfL Unified API | Optional London transport data | Registration and application credentials are recommended by TfL | TfL open-data terms apply. Register at <https://api-portal.tfl.gov.uk/signup>. Keep credentials outside git. |
| Rail Data Marketplace / Live Departure Board | Optional National Rail departures | Registered account and API key | The listed public data product is currently free for registered users, subject to its licence and attribution terms. See <https://raildata.org.uk/>. |
| School iCalendar feed | Optional school panel | Usually no key when the school publishes a public feed | Do not commit a private or token-bearing feed URL. |
| Council bin lookup | Optional bin panel | Council-specific; may require a local property identifier | Usually no subscription, but compatibility and terms vary. A UPRN or address must remain only in ignored local config. |
| Apple/iCloud | Optional Apple data | Existing local Apple account as applicable | No extra Kitchen Hub subscription. The scripts use the Mac's local apps and permissions. |

API availability, pricing and terms can change. Check each provider before deploying, especially for commercial use.

## Network safety

1. Start on loopback and verify the synthetic demo.
2. Copy example configuration to ignored local files.
3. If another LAN device needs access, start with `--bind 0.0.0.0` deliberately.
4. Do not create a router port-forward, public DNS route, Cloudflare Tunnel, Tailscale Funnel or unauthenticated reverse proxy to this service.
5. Treat every device on the permitted LAN/VLAN as able to read the dashboard. Put untrusted guest and IoT devices on a separate network if possible.
6. Use OS firewall rules to restrict port 8787 to the intended private subnet when your environment supports it.

The application trusts the direct source address. A reverse proxy on the same machine or private network can make an internet request appear local, so the built-in address filter must not be treated as authentication.

## Basic installation

Follow the README demo first. Then edit `config.json` and `members.json`, enable only the feeds you need, and test locally:

```bash
. .venv/bin/activate
python server.py --bind 127.0.0.1 --port 8788 --no-gather
curl --fail http://127.0.0.1:8788/healthz
```

For a Mac LaunchAgent, copy the examples from `launchd/`, replace every `/PATH/TO/...` placeholder, and review the explicit `--bind 0.0.0.0` choice before loading the job.

## Backups and updates

Back up only your ignored configuration and any hand-maintained school dates. Runtime caches can be regenerated. Before updating:

1. Stop the service.
2. Back up local configuration outside the repository.
3. Pull the new code and reinstall requirements.
4. Run tests and the localhost smoke test.
5. Restart and check `/healthz` before refreshing the display.
