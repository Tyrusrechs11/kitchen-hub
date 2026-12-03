#!/bin/sh
# Read-only macOS Calendar gatherer.
# Writes an ignored local dump atomically; event locations are never exported.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
OUTPUT=${CALENDAR_RAW:-"$PROJECT_DIR/data/calendar_raw.txt"}
SCRIPT="$SCRIPT_DIR/read_calendar.applescript"

if [ "$(uname -s)" != "Darwin" ] || [ ! -x /usr/bin/osascript ]; then
  echo "gather.sh: macOS Calendar integration is unavailable; use --no-gather or provide CALENDAR_GATHER" >&2
  exit 2
fi

mkdir -p "$(dirname -- "$OUTPUT")"
TMP=$(mktemp "${OUTPUT}.tmp.XXXXXX")
trap 'rm -f -- "$TMP"' EXIT HUP INT TERM

/usr/bin/osascript "$SCRIPT" "${CALENDAR_DAYS:-30}" "${CALENDAR_NAMES:-}" >"$TMP"
mv -f -- "$TMP" "$OUTPUT"
trap - EXIT HUP INT TERM

COUNT=$(wc -l <"$OUTPUT" | tr -d ' ')
echo "calendar gather complete: ${COUNT} local event row(s)"
