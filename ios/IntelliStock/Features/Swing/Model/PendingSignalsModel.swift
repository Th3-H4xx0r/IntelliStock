import Foundation
import Observation

// Ported from features/swing/application/swing_controller.dart.

// MARK: - Which lanes does this instance run?

nonisolated struct SwingLanes: Hashable, Sendable {
    static let none = SwingLanes(swing: false, wheel: false)

    let swing: Bool
    let wheel: Bool

    var any: Bool { swing || wheel }
}

nonisolated private let camelBoundary = try! NSRegularExpression(pattern: "([a-z0-9])([A-Z])")

/// `_canonicalStrategyId`: trim, camelCase → snake_case, lower-case.
nonisolated func swingCanonicalStrategyId(_ raw: JSON) -> String {
    let text = (raw.isNull ? "" : raw.dartDescription).trimmingCharacters(in: .whitespacesAndNewlines)
    let ns = text as NSString
    let snake = camelBoundary.stringByReplacingMatches(
        in: text, range: NSRange(location: 0, length: ns.length), withTemplate: "$1_$2"
    )
    return snake.lowercased()
}

/// Reads the instance's nested strategy document (`Instance.strategy`).
/// Accepts the lowercase id ("strategy_swing") and the class name
/// ("StrategySwing").
nonisolated func swingLanesOf(_ strategyDoc: JSONObject?) -> SwingLanes {
    guard let subs = strategyDoc?["strategies"]?.array else { return .none }
    var swing = false
    var wheel = false
    for sub in subs where sub.isObject {
        let id = swingCanonicalStrategyId(sub["strategy"])
        if id == "strategy_swing" { swing = true }
        if id == "strategy_wheel" { wheel = true }
    }
    return SwingLanes(swing: swing, wheel: wheel)
}

// MARK: - Copy shared by the confirm dialog and the toast

nonisolated func decisionLabel(_ decision: String) -> String {
    switch decision {
    case "approve": "Approve"
    case "approve_half": "Approve ½"
    default: "Reject"
    }
}

// Follow-up 5: an approval is not final. A transient refusal (no quote before
// the open, say) puts the signal back to pending.
nonisolated private let approveAfter = "Approving sends the order. If the broker can't place it "
    + "yet (e.g. before the open) the signal returns here to approve again."

nonisolated func decisionConfirmBody(_ s: SwingSignal, _ decision: String) -> String {
    switch decision {
    case "approve":
        "Approve \(s.symbol)? The broker rebuilds the order at the live price and checks it before sending. \(approveAfter)"
    case "approve_half":
        "Approve \(s.symbol) at half size? The broker rebuilds the order at the live price and checks it before sending. \(approveAfter)"
    default:
        "Reject \(s.symbol)? Decisions are final."
    }
}

nonisolated func decisionSuccessMessage(_ s: SwingSignal, _ decision: String) -> String {
    switch decision {
    // No notification is promised: some refusals send none (FW item 4).
    case "approve":
        "Approved \(s.symbol). The broker rebuilds and checks the order at the live price before sending it."
    case "approve_half":
        "Approved \(s.symbol) at half size. The broker rebuilds and checks the order at the live price before sending it."
    default:
        "Rejected \(s.symbol)."
    }
}

/// FW-api-I1 / follow-up 1: the wording for a 202 (the server sends the same
/// text); the fallback when a 202 carries no detail.
nonisolated func uncertainMessage(_ what: String = "Approval") -> String {
    "\(what) received, but its delivery to the broker could not be confirmed. "
        + "Do NOT place this order by hand — it may still be queued. The card will "
        + "show submitted or failed shortly."
}

nonisolated let kUncertainApproval = uncertainMessage()

// MARK: - Outcomes

nonisolated enum DecisionOutcome: Hashable, Sendable {
    /// The server recorded it; the card goes. It comes back only if the
    /// broker puts the signal back to pending (FW-api-I2).
    case recorded
    /// 202 (FW-api-I1): the approval is recorded but the broker command may
    /// or may not be queued.
    case uncertain
    /// 400/404/409: already decided elsewhere (or gone). The card is removed.
    case noLongerPending
    /// Anything else (401, 403, 5xx, network). The card stays.
    case failed
    /// A second tap while the first request was in flight. Nothing was sent.
    case ignored
    /// 412: the wheel card was regraded since the operator saw it. Nothing
    /// was sent; the card stays and the list has been re-read, so the review
    /// can show the new terms and a second approval names the new count.
    case regraded
}

/// What a 412 says when the server sent no detail.
nonisolated let kRegradedSinceOpened = "This card was regraded since you opened it; review the new terms and approve again."

/// A 412 whose re-read did not bring the card's new terms (the read failed,
/// or the card is gone). Approving again sends the same count, which the
/// server refuses again, so nothing stale can be traded.
nonisolated let kRegradedTermsUnavailable = "This card was regraded, but its new terms could not be loaded. "
    + "Close this and pull to refresh to see them; approving these terms is refused."

nonisolated struct DecisionResult: Hashable, Sendable {
    let outcome: DecisionOutcome
    let message: String

    init(_ outcome: DecisionOutcome, _ message: String) {
        self.outcome = outcome
        self.message = message
    }
}

/// An approval no broker command has claimed this long is offered a re-send
/// (fix wave item 3).
nonisolated let stuckAfter: TimeInterval = 120

/// `now.difference(from)` in seconds.
nonisolated private func elapsed(_ from: Date, _ to: Date) -> TimeInterval {
    to.timeIntervalSince(from)
}

/// Approved signals no broker command has claimed for more than
/// `stuckAfter`, counted from the later of the decision and this device's
/// last re-send. An undated one counts as stuck.
nonisolated func stuckApprovals(_ approved: [SwingSignal], _ now: Date, _ resentAt: [String: Date]) -> [SwingSignal] {
    approved.filter { s in
        let times = [s.decidedAt, resentAt[s.id]].compactMap { $0 }
        guard let since = times.max() else { return true }
        return elapsed(since, now) > stuckAfter
    }
}

nonisolated func stuckLabel(_ s: SwingSignal, _ now: Date) -> String {
    guard let at = s.decidedAt else { return "Approved; the broker has not picked it up yet." }
    let mins = Int((elapsed(at, now) / 60).rounded(.towardZero))
    return "Approved \(mins < 1 ? 1 : mins) min ago; the broker has not picked it up yet."
}

/// The New York calendar date ("YYYY-MM-DD") at `instant`: EDT (UTC-4) from
/// 02:00 local on the second Sunday of March to 02:00 local on the first
/// Sunday of November, EST (UTC-5) otherwise.
nonisolated func nyDate(_ instant: Date) -> String {
    var utc = Calendar(identifier: .gregorian)
    utc.timeZone = TimeZone(secondsFromGMT: 0)!
    let year = utc.component(.year, from: instant)
    func nthSunday(_ month: Int, _ n: Int) -> Date {
        let first = utc.date(from: DateComponents(year: year, month: month, day: 1))!
        // Calendar weekday: 1 = Sunday.
        let weekday = utc.component(.weekday, from: first)
        let offset = (8 - weekday) % 7
        return first.addingTimeInterval(Double(offset + 7 * (n - 1)) * 86_400)
    }
    let dstStart = nthSunday(3, 2).addingTimeInterval(7 * 3600) // 02:00 EST
    let dstEnd = nthSunday(11, 1).addingTimeInterval(6 * 3600) // 02:00 EDT
    let edt = !(instant < dstStart) && instant < dstEnd
    let local = instant.addingTimeInterval(-Double(edt ? 4 : 5) * 3600)
    let c = utc.dateComponents([.year, .month, .day], from: local)
    func two(_ v: Int) -> String { v < 10 ? "0\(v)" : "\(v)" }
    return "\(c.year!)-\(two(c.month!))-\(two(c.day!))"
}

/// Round 3 minor 1: the server re-sends only an approval made today in New
/// York, and the button follows the same rule. nil when the card may offer
/// Re-send, else the reason shown in its place. `today` is `nyDate(now)`.
nonisolated func resendBlockedReason(_ s: SwingSignal, _ today: String) -> String? {
    let madeOn = s.decidedAt.map(nyDate)
    if let madeOn, madeOn == today { return nil }
    return "This approval was made on \(madeOn ?? "an unknown date"); approve a fresh signal instead."
}

nonisolated func resendConfirmBody(_ s: SwingSignal) -> String {
    "Re-send the approval for \(s.symbol)? The broker rebuilds the order at the "
        + "live price and checks it before sending; a copy it already picked up is "
        + "ignored."
}

/// Follow-up 2: the badge on a card whose approval or re-send answered 202.
nonisolated let uncertainBadge = "uncertain — waiting for the broker"

/// Round 3 FU-1: what a waiting card says.
nonisolated let waitingCopy = "Delivery to the broker could not be confirmed. Do NOT "
    + "place this order by hand. This should show submitted or failed within a "
    + "minute; if it is still waiting after 2 minutes you can re-send it here."

/// A 202'd approval or re-send, kept on its own card until a poll begun
/// after the 202 settles it (follow-up 2).
nonisolated struct UncertainCard: Hashable, Sendable {
    let signal: SwingSignal
    /// The newest fetch generation started when the 202 arrived.
    let since: Int
    /// When the 202 arrived (device clock).
    let sinceAt: Date
    /// nil while waiting, then "submitted" or "failed".
    let resolved: String?

    init(signal: SwingSignal, since: Int, sinceAt: Date, resolved: String? = nil) {
        self.signal = signal
        self.since = since
        self.sinceAt = sinceAt
        self.resolved = resolved
    }

    var badge: String { resolved ?? uncertainBadge }

    /// Never without an action: Dismiss once settled, or once `stuckAfter`
    /// has passed since the 202.
    func canDismiss(_ now: Date) -> Bool {
        resolved != nil || elapsed(sinceAt, now) > stuckAfter
    }

    func settled(_ status: String) -> UncertainCard {
        UncertainCard(signal: signal, since: since, sinceAt: sinceAt, resolved: status)
    }
}

/// A sending or unknown approval decided this long ago may be dismissed even
/// while its poll still runs (swing dismiss, 2026-12-03).
nonisolated let swingDismissWaitingAfter: TimeInterval = 60

/// Whether an approved card's order may be dismissed — the web's
/// `orderDismissable` (frontend/src/utils/swing.js): rejected, failed or
/// stalled; canceled or expired with nothing filled; sending or unknown only
/// once the card's poll timed out or it was decided over a minute ago. Never
/// with any filled shares, and never for working, partially_filled, filled
/// or a state this build does not know.
nonisolated func swingOrderDismissable(_ order: SwingOrderStatus?, timedOut: Bool, decidedAt: Date?, now: Date) -> Bool {
    guard let order else { return false }
    if let filled = order.filledQty, filled > 0 { return false }
    switch order.state {
    case "rejected", "failed", "stalled", "canceled", "expired":
        return true
    case "sending", "unknown":
        if timedOut { return true }
        guard let decidedAt else { return false }
        return elapsed(decidedAt, now) > swingDismissWaitingAfter
    default:
        return false
    }
}

/// What a Dismiss (or Dismiss all) tells the operator.
nonisolated struct SwingDismissNotice: Hashable, Sendable {
    let message: String
    let isError: Bool
}

/// Where a card's short poll after an approval (or a re-send) stands
/// (wheel-approval broker status, 2026-12-03).
nonisolated enum SwingOrderWatch: Hashable, Sendable {
    /// Reading the card's broker status until the broker answers.
    case polling
    /// The poll's minute ran out first: the card offers Refresh.
    case timedOut
}

nonisolated struct PendingSignalsState: Hashable, Sendable {
    var signals: [SwingSignal] = []
    /// Approved signals no broker command has claimed for `stuckAfter`.
    var stuck: [SwingSignal] = []
    /// 202'd approvals and re-sends, waiting for the broker.
    var uncertain: [UncertainCard] = []
    /// Signal ids whose decision request is in flight.
    var deciding: Set<String> = []
    /// Signal ids whose re-send request is in flight.
    var resending: Set<String> = []
    /// Set when the latest poll failed; `signals` is then the last good list.
    var refreshError: String?
    /// The clock `stuck` was computed at.
    var asOf: Date?
    /// Signal ids whose regrade request is in flight.
    var regrading: Set<String> = []
    /// Decided cards shown in place beside the pending ones, so an approval's
    /// broker status shows on its own card (wheel-approval broker status,
    /// 2026-12-03): approved, approved ½, submitted or failed today in New
    /// York, and every card approved here. Never a stuck or waiting card.
    var decided: [SwingSignal] = []
    /// Signal ids whose approval request is in flight: the card says
    /// "Sending to the broker…" in place of its buttons.
    var approving: Set<String> = []
    /// id -> why its last approval request failed (503, a network error).
    /// Nothing was queued: the card stays pending with its buttons.
    var notSent: [String: String] = [:]
    /// id -> its short poll after an approval or a re-send.
    var watching: [String: SwingOrderWatch] = [:]
    /// Signal ids whose dismiss request is in flight.
    var dismissing: Set<String> = []
    /// Dismiss all is running.
    var dismissingAll = false

    /// A decided card whose order was not placed may be dismissed.
    func canDismiss(_ s: SwingSignal, now: Date) -> Bool {
        s.status != "pending"
            && decided.contains { $0.id == s.id }
            && swingOrderDismissable(s.order, timedOut: watching[s.id] == .timedOut, decidedAt: s.decidedAt, now: now)
    }

    /// The cards Dismiss all would take off, in list order.
    func dismissable(now: Date) -> [SwingSignal] {
        cards.filter { canDismiss($0, now: now) }
    }

    func isDeciding(_ id: String) -> Bool { deciding.contains(id) }
    func isResending(_ id: String) -> Bool { resending.contains(id) }
    func isRegrading(_ id: String) -> Bool { regrading.contains(id) }

    /// The pending and decided cards as one list, newest `created_at` first.
    var cards: [SwingSignal] {
        (signals + decided).enumerated()
            .sorted { a, b in
                let order = dartCompare(a.element.createdAt, b.element.createdAt)
                return order == 0 ? a.offset < b.offset : order > 0
            }
            .map(\.element)
    }

    /// The status line on `s`'s card; nil for a plain pending card.
    func orderLine(_ s: SwingSignal) -> SwingOrderLine? {
        if approving.contains(s.id) { return .sending }
        if let reason = notSent[s.id] { return .requestFailed(reason) }
        if s.status == "pending" {
            // Pending again after a transient refusal: say why, above the buttons.
            guard let order = s.order, order.state == "not_sent" else { return nil }
            return swingOrderLine(order)
        }
        if watching[s.id] == .timedOut, s.order?.waiting ?? true {
            return .stillWaiting(reason: s.order?.reason)
        }
        if let order = s.order { return swingOrderLine(order) }
        if watching[s.id] == .polling { return .sending }
        // An older API build sends no broker status: the signal's own.
        return SwingOrderLine(text: s.status.replacingOccurrences(of: "_", with: " ").dsSentenceCased, tone: .neutral)
    }
}

// MARK: - The repository seam

/// The swing endpoints `PendingSignalsModel` and `WheelModel` read — the
/// shape Dart's `FakeSwingRepo implements SwingRepository` stood in for.
nonisolated protocol SwingSignalsSource: Sendable {
    func pendingSignals(_ instanceId: String) async throws -> [SwingSignal]
    func approvedSignals(_ instanceId: String) async throws -> [SwingSignal]
    func signalsWithStatus(_ instanceId: String, _ status: String) async throws -> [SwingSignal]
    func decide(_ instanceId: String, _ signalId: String, _ decision: String, reason: String?, expectRegradeCount: Int?) async throws -> DecisionReceipt
    func resend(_ instanceId: String, _ signalId: String) async throws -> DecisionReceipt
    func wheel(_ instanceId: String) async throws -> WheelSnapshot
    func signal(_ instanceId: String, _ signalId: String) async throws -> SwingSignal
    func recentSignals(_ instanceId: String, limit: Int) async throws -> [SwingSignal]
    func regradeSignal(_ instanceId: String, _ signalId: String) async throws -> SwingSignal
    func dismissSignal(instanceId: String, signalId: String) async -> SwingDismissOutcome
    func startWheelRun(_ instanceId: String) async throws -> WheelRunStatus
    func wheelRunStatus(_ instanceId: String) async throws -> WheelRunStatus
}

extension SwingRepository: SwingSignalsSource {}

/// One poll's reads, each settled on its own (follow-up 4).
private struct SwingLoad {
    let pending: [SwingSignal]?
    let approved: [SwingSignal]?
    let error: (any Error)?
    var submitted: [SwingSignal]?
    var failed: [SwingSignal]?
}

/// The `toString()` of a Dart error: an `ApiError` prints its message.
nonisolated func swingErrorText(_ error: any Error) -> String {
    if let api = error as? ApiError { return api.message }
    return "\(error)"
}

// MARK: - Pending signals (polled)

/// AI-scored candidates awaiting a decision, polled every 30 s —
/// `PendingSignalsNotifier`. Approving or rejecting is a REAL trading action:
/// the guards (double-tap, hides, generations, the 202 waiting cards and the
/// stuck re-send rules) are ported exactly.
@Observable
final class PendingSignalsModel {
    static let pollEvery: Duration = .seconds(30)

    let instanceId: String
    private(set) var state: Loadable<PendingSignalsState> = .loading

    @ObservationIgnored private let source: () -> any SwingSignalsSource
    @ObservationIgnored private let clock: () -> Date

    /// FW-api-I2: id -> the newest generation started when its 2xx arrived.
    @ObservationIgnored private var hidden: [String: Int] = [:]
    @ObservationIgnored private var generation = 0
    /// The newest generation whose answer is on screen.
    @ObservationIgnored private var applied = 0
    /// id -> when this device last re-sent it (fix wave item 3).
    @ObservationIgnored private var resentAt: [String: Date] = [:]
    /// id -> the waiting card after a 202 (follow-up 2), in insertion order.
    @ObservationIgnored private var uncertainCards: [(id: String, card: UncertainCard)] = []
    /// Stuck ids the operator dismissed on this device (round 3 FU-1).
    @ObservationIgnored private var dismissedStuck: Set<String> = []
    /// Ids that left the waiting state for the stuck list (round 4, R3-1).
    @ObservationIgnored private var joinedStuck: Set<String> = []
    /// id -> the row a regrade request answered, until the list shows its
    /// regrade (`withLocalRegrades`).
    @ObservationIgnored private var localRegrades: [String: SwingSignal] = [:]
    /// id -> the newest copy of a card approved (or re-sent) on this device,
    /// and the generation it came from. A copy replaces it only from a read
    /// begun later (a 200's row, a poll's answer, a list), so an older
    /// answer never overwrites a newer one. The card shows this copy.
    @ObservationIgnored private var followed: [String: (row: SwingSignal, gen: Int)] = [:]
    /// Approvals made here: their poll ends in one toast (a re-send has its own).
    @ObservationIgnored private var noticeIds: Set<String> = []
    /// id -> the newest copy of each decided row the lists read (approved,
    /// approved ½, submitted, failed), and the generation it came from.
    @ObservationIgnored private var decidedCopies: [String: (row: SwingSignal, gen: Int)] = [:]
    /// id -> its short poll after an approval or a re-send.
    @ObservationIgnored private var watchMap: [String: SwingOrderWatch] = [:]
    /// id -> why its last approval request failed (the card stays pending).
    @ObservationIgnored private var notSentMap: [String: String] = [:]
    /// The waits between a card's status reads after an approval.
    @ObservationIgnored private let orderSleep: PollingSleep
    /// id -> the generation current when its dismiss landed. A list begun
    /// before then cannot bring the card back; one begun later that still
    /// has it (its order went live after all) ends the hide.
    @ObservationIgnored private var dismissedAt: [String: Int] = [:]

    /// A card's status reads after an approval: the broker answers in about
    /// a second, so its answer is on the card long before the 30 s poll. A
    /// minute in all; then the card offers Refresh.
    static let orderPollDelays: [Duration] = [1, 1, 2, 2, 3, 5, 5, 8, 8, 10, 10].map { .seconds($0) }

    /// Bumped when a card starts its short poll (an approval, a re-send,
    /// Refresh): the screen keys the task that runs `pollOrders` on it.
    private(set) var orderPollEpoch = 0

    init(
        instanceId: String,
        source: @escaping () -> any SwingSignalsSource,
        clock: @escaping () -> Date = Date.init,
        orderSleep: @escaping PollingSleep = realPollingSleep
    ) {
        self.instanceId = instanceId
        self.source = source
        self.clock = clock
        self.orderSleep = orderSleep
    }

    var value: PendingSignalsState? { state.value }

    // MARK: Uncertain-card map helpers (Dart's insertion-ordered map)

    private func uncertainCard(_ id: String) -> UncertainCard? {
        uncertainCards.first { $0.id == id }?.card
    }

    private func setUncertain(_ id: String, _ card: UncertainCard) {
        if let i = uncertainCards.firstIndex(where: { $0.id == id }) {
            uncertainCards[i].card = card
        } else {
            uncertainCards.append((id, card))
        }
    }

    private func removeUncertain(_ id: String) {
        uncertainCards.removeAll { $0.id == id }
    }

    private var uncertainValues: [UncertainCard] { uncertainCards.map(\.card) }

    // MARK: Build / refresh

    /// The first load, and every pull-to-refresh / Retry (`ref.invalidate`
    /// rebuilds the same notifier, so only the hides reset).
    func build() async {
        hidden.removeAll()
        generation += 1
        let gen = generation
        let load = await fetch()
        guard load.pending != nil else {
            // No pending list at all: the section shows the error with Retry.
            if let error = load.error, error.isCancellationOrTaskCancelled { return }
            state = .failed(load.error ?? ApiError(message: "Could not load signals."))
            return
        }
        if gen > applied { applied = gen }
        // A request still in flight keeps its guard across a rebuild.
        var fresh = PendingSignalsState()
        fresh.deciding = state.value?.deciding ?? []
        fresh.approving = state.value?.approving ?? []
        fresh.regrading = state.value?.regrading ?? []
        fresh.dismissing = state.value?.dismissing ?? []
        state = .loaded(apply(fresh, gen, load))
    }

    /// First load, then a poll every 30 s, pausing in the background.
    ///
    /// The loop always runs (Dart restarted its poller on every successful
    /// build): while there is no list yet, a failed first load included, a
    /// tick builds instead of refreshing, so the section recovers by itself.
    func poll(lifecycle: AppLifecycle?, sleep: @escaping PollingSleep = realPollingSleep) async {
        if state.value == nil { await build() }
        // Left during the first fetch: no poller outlives the screen.
        guard !Task.isCancelled else { return }
        await PollingLoop(interval: { Self.pollEvery }, sleep: sleep) { [weak self] in
            guard let self else { return }
            if self.state.value == nil {
                await self.build()
            } else {
                await self.refresh()
            }
        }
        .run(lifecycle: lifecycle)
    }

    /// The pending list and the approved, submitted and failed lists,
    /// requested together and settled independently (follow-up 4). The last
    /// two feed today's decided cards and settle the 202 waiting cards.
    private func fetch() async -> SwingLoad {
        let repo = source()
        let id = instanceId
        async let pendingRead = Self.settle { try await repo.pendingSignals(id) }
        async let approvedRead = Self.settle { try await repo.approvedSignals(id) }
        async let submittedRead = Self.settle { try await repo.signalsWithStatus(id, "submitted") }
        async let failedRead = Self.settle { try await repo.signalsWithStatus(id, "failed") }
        let (pending, pendingError) = await pendingRead
        let (approved, approvedError) = await approvedRead
        let (submitted, submittedError) = await submittedRead
        let (failed, failedError) = await failedRead
        return SwingLoad(
            pending: pending,
            approved: approved,
            error: pendingError ?? approvedError ?? submittedError ?? failedError,
            submitted: submitted,
            failed: failed
        )
    }

    /// A list begun after a followed card's newest copy speaks for it: the
    /// list's row (a decided read's over the pending read's) replaces it.
    private func foldFollowed(_ gen: Int, _ load: SwingLoad) {
        guard !followed.isEmpty else { return }
        var found: [String: SwingSignal] = [:]
        for row in (load.pending ?? []) + (load.approved ?? []) + (load.submitted ?? []) + (load.failed ?? []) {
            found[row.id] = row
        }
        for (id, copy) in followed where gen > copy.gen {
            if let row = found[id] { followed[id] = (row, gen) }
        }
    }

    /// Keeps each decided row's newest copy from the lists. A copy whose
    /// status this load read again without it has moved on (pending again,
    /// or to another list); one only a failed read could speak for stays.
    /// Only today's (New York) decisions and followed cards are kept.
    private func foldDecided(_ gen: Int, _ load: SwingLoad, _ now: Date) {
        let reads: [(statuses: Set<String>, rows: [SwingSignal]?)] = [
            (["approved", "approved_half"], load.approved),
            (["submitted"], load.submitted),
            (["failed"], load.failed),
        ]
        var found: [String: SwingSignal] = [:]
        for read in reads {
            for row in read.rows ?? [] { found[row.id] = row }
        }
        decidedCopies = decidedCopies.filter { id, copy in
            found[id] != nil || !reads.contains { $0.rows != nil && $0.statuses.contains(copy.row.status) }
        }
        // A dismissed card that a list begun after the dismiss still has
        // came back on purpose (its order went live): show it again.
        dismissedAt = dismissedAt.filter { id, at in !(gen > at && found[id] != nil) }
        for (id, row) in found where gen >= (decidedCopies[id]?.gen ?? .min) {
            decidedCopies[id] = (row, gen)
        }
        let today = nyDate(now)
        decidedCopies = decidedCopies.filter { id, copy in
            followed[id] != nil || copy.row.decidedAt.map(nyDate) == today
        }
    }

    /// The pending rows with the followed cards' newest copies: a followed
    /// card that is decided leaves the list, one pending again shows its
    /// newest copy (added when this list does not have it yet).
    private func withFollowed(_ rows: [SwingSignal]) -> [SwingSignal] {
        guard !followed.isEmpty else { return rows }
        var out = rows.compactMap { row -> SwingSignal? in
            guard let copy = followed[row.id]?.row else { return row }
            return copy.status == "pending" ? copy : nil
        }
        let listed = Set(out.map(\.id))
        for (id, copy) in followed where copy.row.status == "pending" && !listed.contains(id) {
            out.append(copy.row)
        }
        return out.enumerated()
            .sorted { a, b in
                let order = dartCompare(a.element.createdAt, b.element.createdAt)
                return order == 0 ? a.offset < b.offset : order > 0
            }
            .map(\.element)
    }

    /// The decided cards beside the pending ones: the lists' decided rows
    /// and the followed cards that are decided, minus `excluding` (pending,
    /// stuck and waiting cards keep their own place), newest first.
    private func decidedCards(excluding: Set<String>) -> [SwingSignal] {
        var rows = decidedCopies.mapValues(\.row)
        for (id, copy) in followed {
            rows[id] = copy.row.status == "pending" ? nil : copy.row
        }
        return rows.values
            .filter { !excluding.contains($0.id) }
            .sorted { a, b in
                let order = dartCompare(a.createdAt, b.createdAt)
                return order == 0 ? a.id < b.id : order > 0
            }
    }

    /// `state` with the pending list, the decided cards and the order
    /// bookkeeping redrawn from what the model holds (after a 200, a poll's
    /// answer, a drop).
    private func redrawn(_ current: PendingSignalsState) -> PendingSignalsState {
        var next = current
        next.signals = withFollowed(current.signals)
        let pendingIds = Set(next.signals.map(\.id))
        let elsewhere = pendingIds
            .union(next.stuck.map(\.id))
            .union(uncertainCards.map { $0.id })
            .union(dismissedAt.keys)
        next.decided = decidedCards(excluding: elsewhere)
        notSentMap = notSentMap.filter { pendingIds.contains($0.key) }
        next.notSent = notSentMap
        next.watching = watchMap
        return next
    }

    nonisolated private static func settle(_ read: () async throws -> [SwingSignal]) async -> ([SwingSignal]?, (any Error)?) {
        do {
            return (try await read(), nil)
        } catch {
            return (nil, error)
        }
    }

    /// Follow-up 2: settle the waiting cards a fetch begun after their 202
    /// can speak for. Returns the ids that joined the stuck list.
    private func foldUncertain(_ gen: Int, _ load: SwingLoad, _ now: Date) -> Set<String> {
        func ids(_ rows: [SwingSignal]?) -> Set<String>? { rows.map { Set($0.map(\.id)) } }
        let pending = ids(load.pending)
        let submitted = ids(load.submitted?.filter { !($0.orderClientId ?? "").isEmpty })
        let failed = ids(load.failed)
        let approved = ids(load.approved) ?? []
        var joined: Set<String> = []
        for (id, card) in uncertainCards {
            if card.resolved != nil || gen <= card.since { continue }
            if pending?.contains(id) ?? false {
                removeUncertain(id)
            } else if submitted?.contains(id) ?? false {
                setUncertain(id, card.settled("submitted"))
            } else if failed?.contains(id) ?? false {
                setUncertain(id, card.settled("failed"))
            } else if approved.contains(id), elapsed(card.sinceAt, now) > stuckAfter {
                removeUncertain(id)
                joined.insert(id)
            }
        }
        return joined
    }

    /// A failed read keeps its part of `current`; the first error is shown.
    private func apply(_ current: PendingSignalsState, _ gen: Int, _ load: SwingLoad) -> PendingSignalsState {
        let now = clock()
        let pending = load.pending
        let approved = load.approved
        joinedStuck.formUnion(foldUncertain(gen, load, now))
        if let approved {
            let ids = Set(approved.map(\.id))
            joinedStuck = joinedStuck.filter { ids.contains($0) }
        }
        func snoozed(_ id: String) -> Bool {
            guard let at = resentAt[id] else { return false }
            return elapsed(at, now) <= stuckAfter
        }
        let base = approved.map { stuckApprovals($0, now, resentAt) } ?? current.stuck
        let listed = Set(base.map(\.id))
        let joinedRows = (approved ?? []).filter {
            joinedStuck.contains($0.id) && !listed.contains($0.id) && !snoozed($0.id)
        }
        foldFollowed(gen, load)
        foldDecided(gen, load, now)
        var next = current
        if let pending {
            let decided = (approved ?? []) + (load.submitted ?? []) + (load.failed ?? [])
            next.signals = withLocalRegrades(visible(gen, pending, nonPending: decided.map(\.id)))
        }
        next.stuck = (base + joinedRows).filter {
            uncertainCard($0.id) == nil && !dismissedStuck.contains($0.id)
        }
        // A card on the stuck list leaves it to the stuck card's Re-send.
        for s in next.stuck where watchMap[s.id] != nil { watchMap[s.id] = nil }
        next.uncertain = uncertainValues
        next.asOf = now
        next.refreshError = load.error.map(swingErrorText)
        return redrawn(next)
    }

    /// The fetch's pending rows minus hidden ids and ids the same fetch saw
    /// with another status. Ends a hide when a newer fetch answers or the id
    /// shows up non-pending.
    private func visible(_ gen: Int, _ rows: [SwingSignal], nonPending: [String]) -> [SwingSignal] {
        let seen = Set(nonPending)
        hidden = hidden.filter { id, at in !(gen > at || seen.contains(id)) }
        return rows.filter { hidden[$0.id] == nil && !seen.contains($0.id) }
    }

    /// One poll cycle. A failure keeps the last good list and says so.
    func refresh() async {
        generation += 1
        let gen = generation
        let load = await fetch()
        if gen < applied { return }
        // Cut off because the caller went away (a poll's screen closed, or
        // its task ended): not a failure, and not a whole answer either.
        if Task.isCancelled || (load.error?.isCancellation ?? false) { return }
        guard let current = state.value else { return }
        if load.pending == nil, load.approved == nil {
            var next = current
            next.refreshError = load.error.map(swingErrorText) ?? "null"
            state = .loaded(next)
            return
        }
        applied = gen
        state = .loaded(apply(current, gen, load))
    }

    // MARK: Decide / re-send

    /// Approve, approve ½ or reject `signal`. A 200 approval keeps the card
    /// in place, decided, and starts its short poll (`pollOrders`): the
    /// card says where the order stands, not that it was sent.
    func decide(_ signal: SwingSignal, _ decision: String, reason: String? = nil) async -> DecisionResult {
        guard let current = state.value,
              !current.deciding.contains(signal.id),
              hidden[signal.id] == nil
        else { return DecisionResult(.ignored, "") }
        let approving = decision != "reject"
        notSentMap[signal.id] = nil
        var next = current
        next.deciding.insert(signal.id)
        if approving { next.approving.insert(signal.id) }
        next.notSent = notSentMap
        state = .loaded(next)
        do {
            let receipt = try await source().decide(
                instanceId, signal.id, decision, reason: reason,
                expectRegradeCount: swingExpectRegradeCount(signal, decision)
            )
            hidden[signal.id] = generation
            forgetStuck(signal.id) // R3-2: a new decision forgets an old dismissal
            if receipt.uncertain {
                drop(signal.id)
                let message = receipt.detail.isEmpty ? uncertainMessage() : receipt.detail
                wait(signal)
                return DecisionResult(.uncertain, message)
            }
            if approving {
                let status = decision == "approve_half" ? "approved_half" : "approved"
                let row = receipt.signal.flatMap { $0.id == signal.id && $0.status != "pending" ? $0 : nil }
                    ?? SwingSignal(signal, status: status, order: nil)
                let order = row.order ?? receipt.order ?? .sending(commandId: receipt.commandId)
                follow(row.order == nil ? SwingSignal(row, status: row.status, order: order) : row, notify: true)
            } else {
                unfollow(signal.id)
                drop(signal.id)
            }
            return DecisionResult(.recorded, decisionSuccessMessage(signal, decision))
        } catch let err as ApiError {
            let code = err.statusCode
            let detail = err.message.trimmingCharacters(in: .whitespacesAndNewlines)
            if code == 412 {
                // Regraded since the operator saw it: re-read the cards so the
                // review can show the new terms. Claim new terms only when the
                // re-read brought a row with another regrade count.
                release(signal.id)
                await refresh()
                let sent = swingExpectRegradeCount(signal, decision)
                let fresh = state.value?.signals.first { $0.id == signal.id }
                guard let fresh, swingExpectRegradeCount(fresh, decision) != sent else {
                    return DecisionResult(.regraded, kRegradedTermsUnavailable)
                }
                return DecisionResult(.regraded, detail.isEmpty ? kRegradedSinceOpened : detail)
            }
            if code == 400 || code == 404 || code == 409 {
                unfollow(signal.id)
                drop(signal.id)
                return DecisionResult(
                    .noLongerPending,
                    detail.isEmpty ? "This signal is no longer pending — it was decided elsewhere." : detail
                )
            }
            let message: String
            if code == 401 {
                message = "Session expired — please sign in again."
            } else if code == 403 {
                message = detail.isEmpty ? "You are not allowed to decide this signal." : detail
            } else if code == 503 {
                // Provably not queued: the signal is pending, so a retry is safe.
                message = detail.isEmpty ? "Not queued — the signal is still pending; try again." : detail
            } else {
                message = detail.isEmpty ? "Could not record that decision." : detail
            }
            release(signal.id, notSent: approving ? message : nil)
            return DecisionResult(.failed, message)
        } catch {
            let message = "Could not record that decision: \(swingErrorText(error))"
            release(signal.id, notSent: approving ? message : nil)
            return DecisionResult(.failed, message)
        }
    }

    /// Re-send a stuck approval (fix wave item 3).
    func resend(_ signal: SwingSignal) async -> DecisionResult {
        guard let current = state.value, !current.resending.contains(signal.id) else {
            return DecisionResult(.ignored, "")
        }
        var next = current
        next.resending.insert(signal.id)
        state = .loaded(next)
        do {
            let receipt = try await source().resend(instanceId, signal.id)
            snooze(signal.id)
            if receipt.uncertain {
                let message = receipt.detail.isEmpty ? uncertainMessage("Re-send") : receipt.detail
                wait(signal)
                return DecisionResult(.uncertain, message)
            }
            // The re-sent approval shows among the decided cards and follows
            // its broker status like a fresh one (its toast is this one).
            let order = receipt.signal?.order ?? receipt.order ?? .sending(commandId: receipt.commandId)
            follow(SwingSignal(receipt.signal ?? signal, status: (receipt.signal ?? signal).status, order: order), notify: false)
            return DecisionResult(.recorded, "Re-sent \(signal.symbol) to the broker.")
        } catch let err as ApiError {
            let code = err.statusCode
            let detail = err.message.trimmingCharacters(in: .whitespacesAndNewlines)
            if code == 404 || code == 409 {
                snooze(signal.id)
                return DecisionResult(.noLongerPending, detail.isEmpty ? "Nothing to re-send for this signal." : detail)
            }
            releaseResend(signal.id)
            if code == 401 {
                return DecisionResult(.failed, "Session expired — please sign in again.")
            }
            if code == 503 {
                return DecisionResult(.failed, detail.isEmpty ? "Not queued — try again." : detail)
            }
            return DecisionResult(.failed, detail.isEmpty ? "Could not re-send that approval." : detail)
        } catch {
            releaseResend(signal.id)
            return DecisionResult(.failed, "Could not re-send that approval: \(swingErrorText(error))")
        }
    }

    // MARK: Broker status after an approval (wheel-approval broker status, 2026-12-03)

    /// Shows `row` (an approval's or a re-send's decided row) on its card in
    /// place and starts the card's short poll. `notify`: the poll ends in a
    /// toast (an approval made here; a re-send already said so).
    private func follow(_ row: SwingSignal, notify: Bool) {
        followed[row.id] = (row, generation)
        if notify { noticeIds.insert(row.id) } else { noticeIds.remove(row.id) }
        var next = state.value ?? PendingSignalsState()
        next.signals.removeAll { $0.id == row.id }
        next.deciding.remove(row.id)
        next.approving.remove(row.id)
        state = .loaded(redrawn(next))
        watch(row.id)
    }

    /// Forgets a card's followed copy and poll (rejected, decided elsewhere).
    private func unfollow(_ id: String) {
        followed[id] = nil
        noticeIds.remove(id)
        watchMap[id] = nil
    }

    /// Starts (or restarts) `id`'s short poll.
    private func watch(_ id: String) {
        watchMap[id] = .polling
        var next = state.value ?? PendingSignalsState()
        next.watching = watchMap
        state = .loaded(next)
        orderPollEpoch += 1
    }

    /// Refresh on a card whose poll ran out: poll its status again.
    func refreshOrder(_ id: String) {
        guard followed[id] != nil, watchMap[id] != .polling else { return }
        watch(id)
    }

    /// The short polls of the cards that are waiting on the broker. The
    /// screen runs this in a task keyed on `orderPollEpoch`, so a new
    /// approval or Refresh restarts it and leaving the screen stops it (an
    /// unfinished poll starts over when the screen is back). `onNotice`
    /// gets one toast per settled approval made here.
    func pollOrders(onNotice: (SwingOrderNotice) -> Void = { _ in }) async {
        let ids = watchMap.filter { $0.value == .polling }.keys.sorted()
        guard !ids.isEmpty else { return }
        await withTaskGroup(of: SwingOrderNotice?.self) { group in
            for id in ids {
                group.addTask { await self.followOrder(id) }
            }
            for await notice in group {
                if let notice { onNotice(notice) }
            }
        }
    }

    /// One card's poll: reads its row on `orderPollDelays` until the broker
    /// has answered (`order.waiting` false, or no `order`), or 404 drops
    /// the card. A failed read is retried on the next delay. When the delays
    /// run out the card says it is still waiting and offers Refresh.
    private func followOrder(_ id: String) async -> SwingOrderNotice? {
        for delay in Self.orderPollDelays {
            do { try await orderSleep(delay) } catch { return nil }
            guard !Task.isCancelled, watchMap[id] == .polling else { return nil }
            generation += 1
            let gen = generation
            do {
                let row = try await source().signal(instanceId, id)
                if row.id == id { answer(row, gen) }
            } catch let err as ApiError where err.statusCode == 404 {
                forget(id)
                return nil
            } catch {
                if Task.isCancelled { return nil }
                continue
            }
            // Cut off (the screen went, or a newer poll took over): that
            // poll reads again and settles it.
            guard !Task.isCancelled, watchMap[id] == .polling else { return nil }
            guard let row = followed[id]?.row else { return nil }
            if let order = row.order, order.waiting { continue }
            endWatch(id)
            guard noticeIds.contains(id), let order = row.order else { return nil }
            return swingOrderNotice(row.symbol, order)
        }
        guard watchMap[id] == .polling else { return nil }
        watchMap[id] = .timedOut
        if let current = state.value { state = .loaded(redrawn(current)) }
        guard noticeIds.contains(id), let symbol = followed[id]?.row.symbol else { return nil }
        return swingOrderTimeoutNotice(symbol)
    }

    /// A poll's answer replaces the card's row, unless a copy from a read
    /// begun later is already on screen. Pending again (a transient refusal)
    /// ends the hide, so Approve again goes through.
    private func answer(_ row: SwingSignal, _ gen: Int) {
        guard let copy = followed[row.id], gen > copy.gen else { return }
        followed[row.id] = (row, gen)
        if row.status == "pending" { hidden[row.id] = nil }
        if let current = state.value { state = .loaded(redrawn(current)) }
    }

    private func endWatch(_ id: String) {
        watchMap[id] = nil
        if let current = state.value { state = .loaded(redrawn(current)) }
    }

    // MARK: Dismiss (swing dismiss, 2026-12-03)

    /// Takes an approved card whose order was not placed off the list for
    /// good (POST .../dismiss). 200 and 404 remove it at once; a 409 or a
    /// failure keeps it and says why. nil: nothing to tell the operator.
    func dismiss(_ id: String) async -> SwingDismissNotice? {
        switch await dismissOne(id) {
        case .conflict(let message)?, .failed(let message)?:
            return SwingDismissNotice(message: message, isError: true)
        case .dismissed?, .notFound?, nil:
            return nil
        }
    }

    /// Dismisses every dismissable card, one after another, and sums up.
    func dismissAll() async -> SwingDismissNotice? {
        guard let current = state.value, !current.dismissingAll else { return nil }
        let ids = current.dismissable(now: clock()).map(\.id)
        guard !ids.isEmpty else { return nil }
        setDismissingAll(true)
        defer { setDismissingAll(false) }
        var done = 0
        var refused: [String] = []
        for id in ids {
            switch await dismissOne(id) {
            case .dismissed?, .notFound?: done += 1
            case .conflict(let message)?, .failed(let message)?: refused.append(message)
            case nil: continue
            }
        }
        guard let first = refused.first else { return SwingDismissNotice(message: "Dismissed \(done)", isError: false) }
        return SwingDismissNotice(message: "Dismissed \(done), \(refused.count) could not be dismissed: \(first)", isError: true)
    }

    private func setDismissingAll(_ on: Bool) {
        var next = state.value ?? PendingSignalsState()
        next.dismissingAll = on
        state = .loaded(next)
    }

    /// One dismiss request; nil when ignored (not a decided card, or one
    /// already in flight).
    private func dismissOne(_ id: String) async -> SwingDismissOutcome? {
        guard let current = state.value,
              !current.dismissing.contains(id),
              current.decided.contains(where: { $0.id == id })
        else { return nil }
        var next = current
        next.dismissing.insert(id)
        state = .loaded(next)
        let outcome = await source().dismissSignal(instanceId: instanceId, signalId: id)
        var after = state.value ?? PendingSignalsState()
        after.dismissing.remove(id)
        switch outcome {
        case .dismissed, .notFound:
            dismissedAt[id] = generation
            unfollow(id)
            decidedCopies[id] = nil
            state = .loaded(redrawn(after))
        case .conflict, .failed:
            state = .loaded(after)
        }
        return outcome
    }

    /// 404: the signal is gone (or another instance's). Drops its card.
    private func forget(_ id: String) {
        unfollow(id)
        decidedCopies[id] = nil
        var next = state.value ?? PendingSignalsState()
        next.signals.removeAll { $0.id == id }
        state = .loaded(redrawn(next))
    }

    // MARK: Card bookkeeping

    /// Round 4 (R3-2): a new decision or 202 on `id` starts it afresh.
    private func forgetStuck(_ id: String) {
        dismissedStuck.remove(id)
        joinedStuck.remove(id)
    }

    /// Follow-up 2: a 202 puts the signal on a waiting card.
    private func wait(_ signal: SwingSignal) {
        forgetStuck(signal.id)
        setUncertain(signal.id, UncertainCard(signal: signal, since: generation, sinceAt: clock()))
        var next = state.value ?? PendingSignalsState()
        next.uncertain = uncertainValues
        next.stuck = next.stuck.filter { $0.id != signal.id }
        state = .loaded(next)
    }

    /// Round 3 FU-1: takes a stuck card off for good on this device.
    func dismissStuck(_ id: String) {
        dismissedStuck.insert(id)
        var next = state.value ?? PendingSignalsState()
        next.stuck = next.stuck.filter { $0.id != id }
        state = .loaded(next)
    }

    /// Removes a waiting card (its Dismiss button).
    func dismissUncertain(_ id: String) {
        removeUncertain(id)
        var next = state.value ?? PendingSignalsState()
        next.uncertain = uncertainValues
        state = .loaded(next)
    }

    /// Takes the stuck card off and holds it back for another `stuckAfter`.
    private func snooze(_ id: String) {
        resentAt[id] = clock()
        var next = state.value ?? PendingSignalsState()
        next.stuck = next.stuck.filter { $0.id != id }
        next.resending.remove(id)
        state = .loaded(next)
    }

    private func releaseResend(_ id: String) {
        var next = state.value ?? PendingSignalsState()
        next.resending.remove(id)
        state = .loaded(next)
    }

    private func drop(_ id: String) {
        var next = state.value ?? PendingSignalsState()
        next.signals = next.signals.filter { $0.id != id }
        next.deciding.remove(id)
        next.approving.remove(id)
        state = .loaded(redrawn(next))
    }

    /// The request is over and the card stays pending. `notSent`: why an
    /// approval request failed, shown on the card above its buttons.
    private func release(_ id: String, notSent: String? = nil) {
        if let notSent { notSentMap[id] = notSent }
        var next = state.value ?? PendingSignalsState()
        next.deciding.remove(id)
        next.approving.remove(id)
        next.notSent = notSentMap
        state = .loaded(next)
    }

    // MARK: Regrade

    /// The wheel cards a regrade can start on now: pending, with no regrade
    /// live or in flight.
    func regradable() -> [SwingSignal] {
        guard let current = state.value else { return [] }
        let now = clock()
        return current.signals.filter {
            $0.canRegrade && !current.regrading.contains($0.id) && swingRegradePhase($0, now: now) != .live
        }
    }

    /// Regrade all: each card's Regrade, one card after another. Each card
    /// shows its own progress and result. Returns what to tell the operator
    /// when any was refused, else nil.
    func regradeAll() async -> String? {
        var refused: [String] = []
        for row in regradable() {
            if let message = await regrade(row) { refused.append(message) }
        }
        guard let first = refused.first else { return nil }
        return refused.count == 1 ? first : "\(refused.count) cards could not be regraded: \(first)"
    }

    /// How often the list is re-read while a regrade is live.
    static let regradePollEvery: Duration = .seconds(4)

    /// A visible card's regrade is queued or running and not stale: the
    /// screen re-reads the list every `regradePollEvery` while this holds.
    var regradeLive: Bool {
        guard let signals = state.value?.signals else { return false }
        let now = clock()
        return signals.contains { swingRegradePhase($0, now: now) == .live }
    }

    /// Re-score one pending wheel card at today's prices. Never changes the
    /// signal's status: the card stays, and the result lands on its row
    /// about a minute later. The 200's row (regrade queued) shows at once.
    /// Returns what to tell the operator when it was not queued, else nil
    /// (also for a second tap, or a card whose regrade is still live).
    func regrade(_ signal: SwingSignal) async -> String? {
        guard let current = state.value,
              let row = current.signals.first(where: { $0.id == signal.id }),
              row.canRegrade,
              !current.regrading.contains(row.id),
              swingRegradePhase(row, now: clock()) != .live
        else { return nil }
        var next = current
        next.regrading.insert(row.id)
        state = .loaded(next)
        do {
            let answer = try await source().regradeSignal(instanceId, row.id)
            endRegrading(row.id, answer: answer.id == row.id ? answer : nil)
            return nil
        } catch {
            endRegrading(row.id, answer: nil)
            if error.isCancellationOrTaskCancelled { return nil }
            // 400/404/409/503 each leave the row saying something new (a
            // regrade under way, a decision, a queue failure): read it.
            if (error as? ApiError)?.statusCode != nil { await refresh() }
            return swingActionErrorText(error, alreadyUnderWay: "A regrade of \(row.symbol) is already under way")
        }
    }

    /// While a regrade is live, re-reads the list every
    /// `regradePollEvery`, waiting out the background as the 30 s poll
    /// does; returns once none is (done, failed or stale) or the calling task
    /// is cancelled (the screen went away).
    func pollRegrades(lifecycle: AppLifecycle? = nil, sleep: @escaping PollingSleep = realPollingSleep) async {
        while regradeLive {
            do { try await sleep(Self.regradePollEvery) } catch { return }
            if let lifecycle { await lifecycle.untilForeground() }
            if Task.isCancelled { return }
            await refresh()
        }
    }

    /// The request landed (or failed): the card takes the answered row,
    /// which is kept until a list shows its regrade.
    private func endRegrading(_ id: String, answer: SwingSignal?) {
        var next = state.value ?? PendingSignalsState()
        next.regrading.remove(id)
        if let answer {
            if answer.regrade?.requestedAt != nil { localRegrades[id] = answer }
            next.signals = next.signals.map { $0.id == id ? answer : $0 }
        }
        state = .loaded(next)
    }

    /// A poll already in flight when a regrade's 200 arrived can carry the
    /// row from before it. Such a row is replaced WHOLE by the answered row
    /// (never patched: its terms and regrade count are one snapshot) until
    /// the server's row says its regrade was asked at the same time or later.
    /// An entry ends once the server catches up or the card is gone.
    private func withLocalRegrades(_ rows: [SwingSignal]) -> [SwingSignal] {
        var keep: [String: SwingSignal] = [:]
        let out = rows.map { row -> SwingSignal in
            guard let mine = localRegrades[row.id], let ours = mine.regrade?.requestedAt else { return row }
            if let theirs = row.regrade?.requestedAt, theirs >= ours { return row }
            keep[row.id] = mine
            return mine
        }
        localRegrades = keep
        return out
    }
}

// MARK: - Wheel snapshot

/// `wheelSnapshotProvider`: the wheel lane's book, loaded on open and on
/// pull-to-refresh / Retry, and its manual "Run wheel now" (start, status,
/// and a 4 s poll while a run is in progress).
@Observable
final class WheelModel {
    let instanceId: String
    private(set) var state: Loadable<WheelSnapshot> = .loading
    /// Recent signals of every status, which the scan rows link to (the scan
    /// log's own status is written at scan time and never updated).
    private(set) var signals: [SwingSignal] = []

    @ObservationIgnored private let source: () -> any SwingSignalsSource

    init(instanceId: String, source: @escaping () -> any SwingSignalsSource) {
        self.instanceId = instanceId
        self.source = source
    }

    /// (Re)loads the book; the previous one stays visible meanwhile.
    func load() async {
        let repo = source()
        let id = instanceId
        async let recent = try? repo.recentSignals(id, limit: 200)
        do {
            state = .loaded(try await repo.wheel(id))
        } catch {
            if !error.isCancellationOrTaskCancelled { state = .failed(error) }
        }
        if let rows = await recent { signals = rows }
    }

    /// Re-reads only the linked signals (after a decision).
    func loadSignals() async {
        if let rows = try? await source().recentSignals(instanceId, limit: 200) { signals = rows }
    }

    /// Retry (`ref.invalidate`): back to loading, then load.
    func retry() async {
        state = .loading
        await load()
    }

    // MARK: Manual run

    /// How often a run in progress is re-read.
    static let runPollEvery: Duration = .seconds(4)

    /// The newest manual run; nil until the first read answers.
    private(set) var run: WheelRunStatus?
    /// The start request is in flight.
    private(set) var runStarting = false
    /// Why the last start was refused; cleared by the next start or when a
    /// run is seen to finish.
    private(set) var runError: String?
    /// The last status read failed (the last good run stays shown).
    private(set) var runReadError: String?
    /// Runs this model saw finish: the screen refreshes the pending cards on
    /// each one.
    private(set) var runsFinished = 0
    /// Each status read takes the next number when it is sent, and a start
    /// takes one when its 200 arrives (the run row exists from then on). An
    /// answer older than the last one applied is dropped, so a read sent
    /// before a start's 200 (or overlapping a newer read) never undoes what
    /// is on screen, and a read answered during the start never drops it.
    @ObservationIgnored private var runSeq = 0
    @ObservationIgnored private var runApplied = 0

    /// The server's `in_progress`.
    var runInProgress: Bool { run?.inProgress ?? false }

    /// GET .../wheel/scan: on open (to resume a run in progress or show the
    /// last one's summary) and on every poll.
    func loadRun() async {
        runSeq += 1
        let seq = runSeq
        do {
            let status = try await source().wheelRunStatus(instanceId)
            guard seq > runApplied else { return }
            runApplied = seq
            let wasRunning = runInProgress
            run = status
            runReadError = nil
            if wasRunning, !status.inProgress {
                runError = nil
                runsFinished += 1
            }
        } catch {
            guard seq > runApplied, !error.isCancellationOrTaskCancelled else { return }
            runReadError = swingErrorText(error)
        }
    }

    /// "Run wheel now", once confirmed. It only makes review cards. A 409
    /// means a run is already going: read it, so its progress shows.
    func startRun() async {
        guard !runStarting, !runInProgress else { return }
        runStarting = true
        runError = nil
        do {
            // Only `in_progress` matters here: the run itself is followed
            // through GET (the instance deletes a duplicate run's row).
            let status = try await source().startWheelRun(instanceId)
            runStarting = false
            runSeq += 1
            runApplied = runSeq
            run = status
            runReadError = nil
        } catch {
            runStarting = false
            if error.isCancellationOrTaskCancelled { return }
            runError = swingActionErrorText(error, alreadyUnderWay: "A wheel run is already under way")
            if (error as? ApiError)?.statusCode == 409 { await loadRun() }
        }
    }

    /// While a run is in progress, re-reads it every `runPollEvery`,
    /// waiting out the background as the 30 s poll does; returns once it is
    /// not, or the calling task is cancelled (the screen went away).
    func pollRun(lifecycle: AppLifecycle? = nil, sleep: @escaping PollingSleep = realPollingSleep) async {
        while runInProgress {
            do { try await sleep(Self.runPollEvery) } catch { return }
            if let lifecycle { await lifecycle.untilForeground() }
            if Task.isCancelled { return }
            await loadRun()
        }
    }
}
