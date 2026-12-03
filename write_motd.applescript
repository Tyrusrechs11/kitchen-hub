-- Write one supplied message to the newest Apple Note titled exactly "Message of the Day".
-- The note must already exist. The script never creates, moves or deletes notes.
-- Output: UPDATED or UNCHANGED. Errors are returned by osascript with a non-zero exit.

on run argv
	if (count of argv) is not 1 then error "Expected one message argument"
	set newMessage to item 1 of argv
	set expectedText to "Message of the Day" & linefeed & linefeed & newMessage
	set bestNote to missing value
	set bestDate to missing value

	tell application "Notes"
		repeat with acc in accounts
			repeat with n in (notes of acc whose name is "Message of the Day")
				set skipIt to false
				try
					if (name of container of n) is "Recently Deleted" then set skipIt to true
				end try
				if not skipIt then
					set d to modification date of n
					if bestDate is missing value or d > bestDate then
						set bestDate to d
						set bestNote to n
					end if
				end if
			end repeat
		end repeat

		if bestNote is missing value then error "No note titled Message of the Day"
		if (plaintext of bestNote) is expectedText then return "UNCHANGED"
		set body of bestNote to "<div><b>Message of the Day</b></div><div><br></div><div>" & newMessage & "</div>"
	end tell

	return "UPDATED"
end run
