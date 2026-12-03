import EventKit
import Foundation

// Read-only: incomplete reminders with a due date in the Family list.
// Never creates, completes, edits, or deletes a reminder.
// Never calls requestAccess unless run with --request-access (one-time permission setup only).

func clean(_ raw: String?) -> String {
    guard var s = raw, !s.isEmpty else { return "" }
    for ch in ["\r", "\n", "\t", "|"] {
        s = s.replacingOccurrences(of: ch, with: " ")
    }
    return s
}

func iso(_ comps: DateComponents) -> String? {
    guard let y = comps.year, let m = comps.month, let d = comps.day else { return nil }
    let hh = comps.hour ?? 0
    let mm = comps.minute ?? 0
    let ss = comps.second ?? 0
    return String(format: "%04d-%02d-%02dT%02d:%02d:%02d", y, m, d, hh, mm, ss)
}

func authName(_ status: EKAuthorizationStatus) -> String {
    switch status {
    case .notDetermined: return "notDetermined"
    case .restricted: return "restricted"
    case .denied: return "denied"
    case .fullAccess: return "fullAccess"
    case .writeOnly: return "writeOnly"
    @unknown default: return "unknown(\(status.rawValue))"
    }
}

let status = EKEventStore.authorizationStatus(for: .reminder)
if CommandLine.arguments.contains("--request-access") {
    let rs = EKEventStore(); let rsem = DispatchSemaphore(value: 0)
    rs.requestFullAccessToReminders { g, e in
        FileHandle.standardError.write(Data("request granted=\(g) err=\(String(describing: e))\n".utf8)); rsem.signal() }
    _ = rsem.wait(timeout: .now() + 170)
    let st = EKEventStore.authorizationStatus(for: .reminder)
    FileHandle.standardError.write(Data("reminders_auth=\(authName(st))\n".utf8))
    exit(st == .fullAccess ? 0 : 2)
}
if CommandLine.arguments.contains("--status-only") {
    FileHandle.standardError.write(Data("reminders_auth=\(authName(status)) raw=\(status.rawValue)\n".utf8))
    exit(status == .fullAccess ? 0 : 2)
}

guard status == .fullAccess else {
    FileHandle.standardError.write(Data("error: Reminders access is \(authName(status)) (no prompt sent)\n".utf8))
    exit(2)
}

let store = EKEventStore()
let cals = store.calendars(for: .reminder)
guard let family = cals.first(where: { $0.title == "Family" }) else {
    FileHandle.standardError.write(Data("error: Family list not found\n".utf8))
    exit(3)
}

let pred = store.predicateForIncompleteReminders(
    withDueDateStarting: nil, ending: nil, calendars: [family]
)
let sem = DispatchSemaphore(value: 0)
var fetched: [EKReminder]? = nil
var fetchError = false
store.fetchReminders(matching: pred) { reminders in
    if let reminders = reminders {
        fetched = reminders
    } else {
        fetchError = true
    }
    sem.signal()
}
if sem.wait(timeout: .now() + 20) == .timedOut {
    FileHandle.standardError.write(Data("error: EventKit fetch timed out\n".utf8))
    exit(4)
}
if fetchError || fetched == nil {
    FileHandle.standardError.write(Data("error: EventKit fetch failed\n".utf8))
    exit(4)
}

var lines: [String] = []
for r in fetched! {
    guard let due = r.dueDateComponents, let dueIso = iso(due) else { continue }
    let title = clean(r.title)
    if title.isEmpty { continue }
    let listName = clean(r.calendar?.title ?? family.title)
    lines.append("\(dueIso)|\(title)|\(listName)")
}

print(lines.joined(separator: "\n"), terminator: lines.isEmpty ? "" : "\n")
exit(0)
