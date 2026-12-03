# Contributing

Contributions are welcome when they preserve the project's LAN-only and privacy-first design.

## Never submit household data

Use synthetic fixtures only. Do not commit real names, event exports, screenshots, addresses, postcodes, coordinates, station or school identifiers, hostnames, IP addresses, device IDs, property identifiers, private feed URLs, credentials, logs or backups.

If sensitive data enters a commit, stop and remove it from history before pushing. Rotate any exposed credential.

## Checks

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-cast.txt
python -m unittest discover -s tests -v
python -m compileall -q .
```

On macOS, also run:

```bash
sh -n bin/gather.sh
osacompile -o /tmp/read-calendar.scpt bin/read_calendar.applescript
swiftc -typecheck bin/read_reminders_eventkit.swift
```

Explain privacy and compatibility effects in the pull request. Changes that add internet exposure, telemetry or write access to household sources need explicit design review.
