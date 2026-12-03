-- Read-only: list incomplete reminders that have a due date.
-- Does not create, complete, edit, or delete anything.
on pad(n)
	set s to (n as integer) as string
	if length of s < 2 then set s to "0" & s
	return s
end pad
on iso(d)
	try
		set t to time of d
		return ((year of d) as string) & "-" & my pad((month of d) as integer) & "-" & my pad((day of d) as integer) & "T" & my pad(t div 3600) & ":" & my pad((t mod 3600) div 60) & ":" & my pad(t mod 60)
	on error
		return ""
	end try
end iso
on clean(s)
	try
		if s is missing value then return ""
		set s to s as string
	on error
		return ""
	end try
	set AppleScript's text item delimiters to {return, linefeed, tab, "|"}
	set parts to text items of s
	set AppleScript's text item delimiters to " "
	set s to parts as string
	set AppleScript's text item delimiters to ""
	return s
end clean
on run
	set outLines to {}
	with timeout of 180 seconds
		tell application "Reminders"
			set inc to (reminders whose completed is false)
			repeat with r in inc
				try
					set dd to due date of r
					if dd is not missing value then
						set lst to name of container of r
						set end of outLines to (my iso(dd)) & "|" & (my clean(name of r)) & "|" & (my clean(lst))
					end if
				end try
			end repeat
		end tell
	end timeout
	set AppleScript's text item delimiters to linefeed
	set res to outLines as string
	set AppleScript's text item delimiters to ""
	return res
end run
