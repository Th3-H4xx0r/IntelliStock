import Foundation

// What the approvals screens show, worked out apart from the views so tests
// can pin it down: the device countdown, and the list and detail labels
// (docs/superpowers/plans/2026-11-19-mcp-ios-approvals.md, Tasks 5 and 6).

/// "m:ss" for a countdown, rounded up to whole seconds, so it reads "0:00"
/// only once the moment has come: 572.2 s → "9:33", 0.4 s → "0:01".
nonisolated func approvalCountdown(_ remaining: TimeInterval) -> String {
    let seconds = remaining > 0 ? Int(remaining.rounded(.up)) : 0
    let rest = seconds % 60
    return "\(seconds / 60):" + (rest < 10 ? "0\(rest)" : "\(rest)")
}

/// The status a request shows: a pending one past its expiry reads
/// "expired" before the server gets round to marking it.
nonisolated func approvalDisplayStatus(_ a: McpApproval, now: Date) -> String {
    a.isPending && a.isExpired(at: now) ? "expired" : a.status
}

/// A status in words; an unknown one reads as the server sent it.
nonisolated func approvalStatusLabel(_ status: String) -> String {
    switch status {
    case "pending": "Waiting for you"
    case "approved": "Approved · running"
    case "executed": "Done"
    case "failed": "Failed"
    case "denied": "Denied"
    case "expired": "Expired"
    default: status
    }
}

/// A status's dot: amber while it waits for the operator, live while the
/// server runs it, gain once it ran, loss when it failed.
nonisolated func approvalStatusTone(_ status: String) -> DSStatusTone {
    switch status {
    case "pending": .warn
    case "approved": .live
    case "executed": .positive
    case "failed": .error
    default: .off
    }
}

/// What the request puts at stake. A value this build doesn't know (or none)
/// is never shown as harmless: it reads as unrecognised, in amber.
nonisolated func moneyStateLabel(_ state: String) -> String {
    switch state {
    case "live": "Live money"
    case "unknown": "Unknown account · treated as live"
    case "protected": "Protected paper target"
    case "irreversible": "Can't be undone"
    default: state.isEmpty ? "Unrecognised · treat as live" : "Unrecognised (\(approvalVisibleText(state))) · treat as live"
    }
}

nonisolated func moneyStateTone(_ state: String) -> DSStatusTone {
    switch state {
    case "live", "irreversible": .error
    default: .warn
    }
}

/// "Expires in m:ss" while time is left (never "0:00"), then "Expired".
nonisolated func expiryLabel(remaining: TimeInterval) -> String {
    remaining <= 0 ? "Expired" : "Expires in " + approvalCountdown(remaining)
}

/// No parameters: JSON null or an empty object.
nonisolated func approvalParametersAreEmpty(_ json: JSON) -> Bool {
    json.isNull || json.orderedObject?.isEmpty == true
}

/// A request's query, body or result as 2-space pretty JSON in the
/// server's key order; "None" when there is nothing. Hidden characters in
/// it are spelled out (`approvalVisibleText`).
nonisolated func approvalParametersText(_ json: JSON) -> String {
    if approvalParametersAreEmpty(json) { return "None" }
    return approvalVisibleText((try? json.dartEncoded(indent: "  ")) ?? json.dartDescription)
}

/// Text the agent chose, as the operator has to read it before signing: every
/// character that draws nothing, moves the text around it or breaks the line
/// (zero-width and bidi controls, U+2028, no-break and other odd spaces,
/// fillers, control and unassigned code points) is written as `\u202e`, or
/// `\u{e0041}` past U+FFFF. A newline and an ordinary space stay.
///
/// The fingerprint covers the real bytes either way; this is so a value
/// such as "TQQQ" + U+200B, or a path with a right-to-left override, can't
/// read as something other than what runs.
nonisolated func approvalVisibleText(_ text: String) -> String {
    guard text.unicodeScalars.contains(where: approvalScalarIsHidden) else { return text }
    var out = String.UnicodeScalarView()
    for scalar in text.unicodeScalars {
        guard approvalScalarIsHidden(scalar) else {
            out.append(scalar)
            continue
        }
        let hex = String(scalar.value, radix: 16)
        let escape = scalar.value <= 0xFFFF
            ? "\\u" + String(repeating: "0", count: 4 - hex.count) + hex
            : "\\u{" + hex + "}"
        out.append(contentsOf: escape.unicodeScalars)
    }
    return String(out)
}

private nonisolated func approvalScalarIsHidden(_ scalar: Unicode.Scalar) -> Bool {
    if scalar == " " || scalar == "\n" { return false }
    switch scalar.properties.generalCategory {
    case .control, .format, .lineSeparator, .paragraphSeparator, .spaceSeparator,
         .privateUse, .surrogate, .unassigned:
        return true
    default:
        // Fillers and joiners outside those categories (U+3164, U+115F,
        // U+034F), and the blank Braille cell.
        return scalar.properties.isDefaultIgnorableCodePoint || scalar.value == 0x2800
    }
}
