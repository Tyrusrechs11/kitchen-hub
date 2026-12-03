-- Read-only Calendar.app exporter for Kitchen Hub.
-- Output is written by gather.sh to the gitignored data directory.
-- Locations, attendees, notes, URLs and account identifiers are never exported.

on pad(n)
	set s to (n as integer) as string
	if length of s < 2 then set s to "0" & s
	return s
end pad

on iso(d)
	set t to time of d
	return ((year of d) as string) & "-" & my pad((month of d) as integer) & "-" & my pad((day of d) as integer) & "T" & my pad(t div 3600) & ":" & my pad((t mod 3600) div 60) & ":" & my pad(t mod 60)
end iso

on cleanText(raw)
	try
		if raw is missing value then return ""
		set s to raw as string
	on error
		return ""
	end try
	set unitSep to ASCII character 31
	set AppleScript's text item delimiters to {return, linefeed, tab, unitSep}
	set bits to text items of s
	set AppleScript's text item delimiters to " "
	set s to bits as string
	set AppleScript's text item delimiters to ""
	return s
end cleanText

on wantedCalendar(calName, filterText)
	if filterText is "" then return true
	set AppleScript's text item delimiters to ","
	set wanted to text items of filterText
	set AppleScript's text item delimiters to ""
	repeat with itemName in wanted
		if my cleanText(itemName) is calName then return true
	end repeat
	return false
end wantedCalendar

on run argv
	set daysAhead to 30
	set calendarFilter to ""
	if (count of argv) > 0 then
		try
			set daysAhead to (item 1 of argv) as integer
		end try
	end if
	if (count of argv) > 1 then set calendarFilter to item 2 of argv

	set startWindow to current date
	set time of startWindow to 0
	set startWindow to startWindow - (2 * days)
	set endWindow to startWindow + ((daysAhead + 2) * days)
	set unitSep to ASCII character 31
	set rows to {}

	with timeout of 180 seconds
		tell application "Calendar"
			repeat with cal in calendars
				set calName to my cleanText(name of cal)
				if my wantedCalendar(calName, calendarFilter) then
					set matches to (every event of cal whose start date < endWindow and end date > startWindow)
					repeat with ev in matches
						try
							set startsAt to start date of ev
							set endsAt to end date of ev
							set allDayText to "false"
							if allday event of ev then set allDayText to "true"
							set eventUid to my cleanText(uid of ev)
							if eventUid is "" then set eventUid to calName & "-" & my iso(startsAt) & "-" & my cleanText(summary of ev)
							set end of rows to calName & unitSep & my cleanText(summary of ev) & unitSep & my iso(startsAt) & unitSep & my iso(endsAt) & unitSep & allDayText & unitSep & "" & unitSep & "" & unitSep & eventUid
						on error errorText
							set end of rows to "ERROR" & unitSep & my cleanText(errorText)
						end try
					end repeat
				end if
			end repeat
		end tell
	end timeout

	set AppleScript's text item delimiters to linefeed
	set outputText to rows as string
	set AppleScript's text item delimiters to ""
	return outputText
end run
