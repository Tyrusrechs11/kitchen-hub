# Security

This project is a **LAN-only** household display. The HTTP server answers only
addresses in the private ranges (loopback, 10/8, 172.16/12, 192.168/16, and
IPv6 unique-local / link-local). It must not be published on the public
internet or placed behind an unauthenticated reverse proxy.

## Secrets and identifiers

Keep these on the machine that runs the hub, never in git:

- `config.json`, `members.json`, and a live `school_dates.json` if it is the real school
- Council property identifiers (UPRN or equivalent) used for bin lookups
- National Rail / Rail Data Marketplace (or similar) API keys, typically in
  `~/.config/kitchen-hub/ldb-consumer-key` (see `.env.example`)
- Apple Notes / Reminders / Calendar access; the app reads them locally
- Chromecast device IDs, serials and MAC addresses
- Any webhook, bot token or credentials used by an optional alerting job

The example config leaves `bins.uprn` empty on purpose. The server and bins
helper are written so that an identifier, if present, is not served in
`data.json`, HTML, `/healthz` or logs.

## Reporting

If you find a leak in a published copy (names, addresses, keys, property ids),
remove it from git history as well as the working tree before the copy is made
public, and rotate any exposed keys.
