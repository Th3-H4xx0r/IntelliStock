import Foundation
import Testing
@testable import IntelliStock

/// What the approvals list and detail say: the countdown, the status and
/// money-state words and dots, and the parameters as text.
struct ApprovalPresentationTests {
    @Test(arguments: [(872.0, "Expires in 14:32"), (5.0, "Expires in 0:05"), (0.4, "Expires in 0:01"), (0.0, "Expired"), (-3.0, "Expired")])
    func expiryCountsDownAndNeverShowsZeroWhileOpen(remaining: Double, text: String) {
        #expect(expiryLabel(remaining: remaining) == text)
    }

    @Test func statusAndMoneyLabels() {
        let statuses: [(String, String, DSStatusTone)] = [
            ("pending", "Waiting for you", .warn),
            ("approved", "Approved · running", .live),
            ("executed", "Done", .positive),
            ("failed", "Failed", .error),
            ("denied", "Denied", .off),
            ("expired", "Expired", .off),
            ("weird", "weird", .off),
        ]
        for (status, label, tone) in statuses {
            #expect(approvalStatusLabel(status) == label, "status \(status)")
            #expect(approvalStatusTone(status) == tone, "status \(status)")
        }
        let moneyStates: [(String, String, DSStatusTone)] = [
            ("live", "Live money", .error),
            ("unknown", "Unknown account · treated as live", .warn),
            ("protected", "Protected paper target", .warn),
            ("irreversible", "Can't be undone", .error),
            // Anything the app doesn't know is not shown as harmless.
            ("weird", "Unrecognised (weird) · treat as live", .warn),
            ("", "Unrecognised · treat as live", .warn),
        ]
        for (state, label, tone) in moneyStates {
            #expect(moneyStateLabel(state) == label, "money_state \(state)")
            #expect(moneyStateTone(state) == tone, "money_state \(state)")
        }
    }

    @Test func aPendingRequestPastItsExpiryReadsExpired() {
        #expect(approvalDisplayStatus(approvalA(), now: kT0 + 899) == "pending")
        #expect(approvalDisplayStatus(approvalA(), now: kT0 + 900) == "expired")
        #expect(approvalDisplayStatus(approvalA(status: "executed"), now: kT0 + 9999) == "executed")
    }

    @Test func parametersArePrettyAndEmptyReadsNone() {
        #expect(approvalParametersText(["qty": 10, "symbol": "TQQQ"]) == "{\n  \"qty\": 10,\n  \"symbol\": \"TQQQ\"\n}")
        #expect(approvalParametersText(.null) == "None")
        #expect(approvalParametersText(.object(JSONObject())) == "None")
    }

    /// A value the agent chose can carry characters that draw nothing (zero-width,
    /// Hangul filler), reorder the text around them (bidi overrides) or break
    /// the line (U+2028). The operator must see every one of them.
    @Test func hiddenAndReorderingCharactersAreSpelledOut() {
        let body: JSON = ["symbol": "TQ\u{200B}QQ\u{202E}x\u{2028}y\u{00A0}z\u{3164}"]
        #expect(approvalParametersText(body) == "{\n  \"symbol\": \"TQ\\u200bQQ\\u202ex\\u2028y\\u00a0z\\u3164\"\n}")
        #expect(approvalVisibleText("POST /a\u{FEFF}b\u{E0041}/\u{7F}") == "POST /a\\ufeffb\\u{e0041}/\\u007f")
        #expect(approvalVisibleText("POST /strategies/doc 7 é ☕\nnext") == "POST /strategies/doc 7 é ☕\nnext")
        #expect(approvalVisibleText("a\u{200D}b\u{2066}c\u{2800}d") == "a\\u200db\\u2066c\\u2800d")
    }

    @Test func aLongLineIsSplitSoNoLineIsWiderThanTheLimit() {
        let long = String(repeating: "a", count: ApprovalJSONBlock.maxColumns * 2 + 5)
        let lines = ApprovalJSONBlock.lines("{\n  \"k\": \"\(long)\"\n}")
        #expect(lines.count == 5)
        #expect(lines.allSatisfy { $0.count <= ApprovalJSONBlock.maxColumns })
        let marker = ApprovalJSONBlock.continuation
        #expect(lines[2].hasPrefix(marker) && lines[3].hasPrefix(marker))
        #expect(lines.map { $0.hasPrefix(marker) ? String($0.dropFirst(marker.count)) : $0 }.joined()
                == "{" + "  \"k\": \"\(long)\"" + "}")                             // nothing dropped
        #expect(ApprovalJSONBlock.lines("a\n\nb") == ["a", "", "b"])                 // blank lines kept
    }

    /// A value padded to the split column can't put text at the start of a
    /// line of its own: "  ʺqtyʺ: 1," (U+02BA, which draws like a quote)
    /// would read as a second qty beside the real one.
    @Test func aSplitLineCantPassForAMemberOfItsOwn() {
        let pad = String(repeating: "x", count: ApprovalJSONBlock.maxColumns - "  \"note\": \"".count)
        let body: JSON = ["qty": 1000, "note": .string(pad + "  \u{2BA}qty\u{2BA}: 1,")]
        let lines = ApprovalJSONBlock.lines(approvalParametersText(body))
        #expect(lines.count == 5)
        #expect(!lines.contains { $0.hasPrefix("  \u{2BA}qty") })
        #expect(lines[3].hasPrefix(ApprovalJSONBlock.continuation))
    }
}
