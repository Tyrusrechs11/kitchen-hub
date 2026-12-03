-- READ-ONLY lookup of an Apple Notes note by exact title, passed as argument 1.
-- Never creates, edits, moves or deletes notes. Searches every account/folder (skips Recently Deleted);
-- if several match, the most recently modified wins. Shared notes are found like any other.
-- Output: "NONE"  or  "FOUND<tab>yyyy-mm-ddThh:mm:ss<linefeed><plaintext body>"
on run argv
	if (count of argv) is 0 then return "NONE"
	set wanted to item 1 of argv
	set bestNote to missing value
	set bestDate to missing value
	tell application "Notes"
		repeat with acc in accounts
			repeat with n in (notes of acc whose name is wanted)
				set skipIt to false
				try
					if (name of container of n) is "Recently Deleted" then set skipIt to true
				end try
				if not skipIt then
					set d to modification date of n
					if bestDate is missing value or d > bestDate then
						set bestDate to d
						set bestNote to contents of n
					end if
				end if
			end repeat
		end repeat
		if bestNote is missing value then return "NONE"
		set bodyText to plaintext of bestNote
	end tell
	return "FOUND" & tab & ((bestDate as «class isot») as string) & linefeed & bodyText
end run
