# Apple integrations

These integrations are optional and work only on macOS. The supplied readers are local and read-only, except `update_motd.py`, which is a separate optional writer and should not be scheduled unless you intentionally want it to update an existing note.

## Calendar

`bin/gather.sh` invokes `bin/read_calendar.applescript`. It reads a date window from Calendar.app and atomically writes `data/calendar_raw.txt`, which is ignored by git. It does not export locations, attendees, notes, URLs or account identifiers.

Test it manually before running the server:

```bash
mkdir -p data
CALENDAR_DAYS=30 bin/gather.sh
python server.py --bind 127.0.0.1 --port 8788
```

The first run may prompt for permission to control Calendar. Grant access only if you want this integration. You can restrict the reader to exact calendar display names with a comma-separated local environment value:

```bash
export CALENDAR_NAMES='Family,Birthdays,UK Holidays'
```

Do not put personal calendar names in committed files. Calendar.app supplies occurrences within the requested window; behaviour for unusual recurrence rules should be checked against your own data.

To use a different source, set `CALENDAR_GATHER` to an executable that writes the path in `CALENDAR_RAW`. Each UTF-8 line uses the ASCII unit separator (`0x1f`) and these eight fields:

1. calendar label
2. title
3. ISO start datetime
4. ISO end datetime
5. `true` or `false` for all-day
6. location (ignored; leave empty)
7. optional RRULE without the `RRULE:` prefix
8. stable event UID

Never include secrets, addresses or account identifiers in the dump. The entire `data/` directory is ignored and must remain private.

## Reminders

The AppleScript fallback works without compilation. The EventKit helper is faster and more predictable:

```bash
swiftc bin/read_reminders_eventkit.swift -o bin/read_reminders_eventkit
bin/read_reminders_eventkit --request-access
bin/read_reminders_eventkit --status-only
```

The helper reads incomplete reminders with due dates. Set the desired list name in the ignored `config.json`. It never creates, completes, edits or deletes a reminder.

## Notes

`read_motd.applescript` reads the most recently modified note titled exactly `Message of the Day`. `read_note.applescript` supports other configured display notes. The first run may prompt for permission to control Notes.

The optional `update_motd.py` and `write_motd.applescript` can modify the existing Message of the Day note. They are not required for the dashboard and should not be loaded from the example LaunchAgent unless that write is explicitly wanted.

## Permission troubleshooting

- Run each helper once in Terminal so macOS can present its permission prompt.
- Review access under System Settings → Privacy & Security.
- Rebuilding the Swift helper can require permission again because macOS may treat it as a new executable.
- Keep the service account logged in if the selected Apple apps require an interactive user session.
- A timeout or denial leaves last-good data in place; do not work around a denied prompt by granting broader filesystem access.
