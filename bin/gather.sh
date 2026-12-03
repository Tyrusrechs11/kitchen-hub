#!/bin/sh
# Optional calendar gather hook. The live deployment on a Mac can call a local
# script that dumps Calendar.app events to $CALENDAR_RAW (unit-separator fields).
# This stub exists so a demo can run without that integration.
# Field order: calendar, title, start ISO, end ISO, all_day true/false, location (ignored), rrule, uid
echo "gather.sh: no calendar source configured; using existing $CALENDAR_RAW if present" >&2
exit 0
