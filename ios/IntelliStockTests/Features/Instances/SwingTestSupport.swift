import Foundation
@testable import IntelliStock

// Ported from test/features/swing/swing_fakes.dart.

/// A one-shot async gate — Dart's `Completer<void>` as the fakes used it.
nonisolated final class SwingTestGate: @unchecked Sendable {
    private let lock = NSLock()
    private var isOpen = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    func wait() async {
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            let resumeNow = lock.withLock { () -> Bool in
                if isOpen { return true }
                waiters.append(c)
                return false
            }
            if resumeNow { c.resume() }
        }
    }

    func open() {
        let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
            isOpen = true
            defer { waiters.removeAll() }
            return waiters
        }
        for c in pending { c.resume() }
    }
}

/// Test double for `SwingRepository` (`FakeSwingRepo`).
nonisolated class SwingFakeSource: SwingSignalsSource, @unchecked Sendable {
    var pending: [SwingSignal]
    /// What `?status=approved` and `?status=approved_half` answer.
    var approved: [SwingSignal]
    var wheelSnapshot: WheelSnapshot
    var decideCalls: [String] = []
    /// The `expect_regrade_count` each decide() carried, in order.
    var decideExpectCounts: [Int?] = []
    var resendCalls: [String] = []
    var decideError: (any Error)?
    var resendError: (any Error)?
    var resendReceipt = DecisionReceipt.recorded
    var listError: (any Error)?
    var wheelError: (any Error)?
    /// When set, decide() and resend() wait on it.
    var gate: SwingTestGate?
    /// Fails only the pending list (follow-up 4); `listError` fails both.
    var pendingError: (any Error)?
    /// What a 2xx decision answers; FW-api-I1's 202 is `uncertain`.
    var decideReceipt = DecisionReceipt.recorded
    /// What `?status=submitted` and `?status=failed` answer.
    var submitted: [SwingSignal] = []
    var failed: [SwingSignal] = []
    var statusReads: [String] = []
    /// Fails only the approved lists; `listError` fails both.
    var approvedError: (any Error)?
    var wheelCalls = 0
    /// What `GET .../swing/signals/{id}` answers, in order; the last one
    /// repeats. Empty: 404.
    var signalAnswers: [Result<SwingSignal, any Error>] = []
    private let signalLock = NSLock()
    private var _signalReads: [String] = []
    /// The ids `signal(_:_:)` was asked for, in order.
    var signalReads: [String] { signalLock.withLock { _signalReads } }
    /// Holds the next `signal(_:_:)` answer only; it is the one current when
    /// the read was sent.
    var signalGate: SwingTestGate?
    /// What the unfiltered signal list answers (the wheel's scan links).
    var recent: [SwingSignal] = []
    var recentError: (any Error)?
    var recentCalls = 0
    var pendingCalls = 0
    /// POST .../regrade: the calls, the answer (nil answers the bare id),
    /// an error, and a gate that holds the answer.
    var regradeCalls: [String] = []
    var regradeAnswer: SwingSignal?
    var regradeError: (any Error)?
    var regradeGate: SwingTestGate?
    /// GET .../wheel/scan answers these in order; the last one repeats.
    var runStatuses: [WheelRunStatus] = [WheelRunStatus()]
    var runStatusError: (any Error)?
    var runStatusCalls = 0
    /// Holds the next status read only; its answer is the one current when
    /// the read was sent.
    var runStatusGate: SwingTestGate?
    /// POST .../wheel/scan.
    var startRunAnswer = WheelRunStatus()
    var startRunError: (any Error)?
    var startRunGate: SwingTestGate?
    var startRunCalls = 0
    /// POST .../dismiss: the ids asked, and the answer per id (default 200).
    var dismissCalls: [String] = []
    var dismissOutcomes: [String: SwingDismissOutcome] = [:]

    init(_ pending: [SwingSignal], wheelSnapshot: WheelSnapshot = .empty, approved: [SwingSignal] = []) {
        self.pending = pending
        self.approved = approved
        self.wheelSnapshot = wheelSnapshot
    }

    func pendingSignals(_ instanceId: String) async throws -> [SwingSignal] {
        pendingCalls += 1
        if let pendingError { throw pendingError }
        if let listError { throw listError }
        return pending
    }

    func decide(_ instanceId: String, _ signalId: String, _ decision: String, reason: String?, expectRegradeCount: Int?) async throws -> DecisionReceipt {
        decideCalls.append("\(signalId):\(decision)")
        decideExpectCounts.append(expectRegradeCount)
        if let gate { await gate.wait() }
        if let decideError { throw decideError }
        return decideReceipt
    }

    /// The submitted and failed reads run in parallel: guard the log.
    private let statusLock = NSLock()

    func signalsWithStatus(_ instanceId: String, _ status: String) async throws -> [SwingSignal] {
        statusLock.withLock { statusReads.append(status) }
        if let listError { throw listError }
        switch status {
        case "submitted": return submitted
        case "failed": return failed
        case "pending": return pending
        default: return approved.filter { $0.status == status }
        }
    }

    func approvedSignals(_ instanceId: String) async throws -> [SwingSignal] {
        if let approvedError { throw approvedError }
        if let listError { throw listError }
        return approved
    }

    func resend(_ instanceId: String, _ signalId: String) async throws -> DecisionReceipt {
        resendCalls.append(signalId)
        if let gate { await gate.wait() }
        if let resendError { throw resendError }
        return resendReceipt
    }

    func wheel(_ instanceId: String) async throws -> WheelSnapshot {
        wheelCalls += 1
        if let wheelError { throw wheelError }
        return wheelSnapshot
    }

    func signal(_ instanceId: String, _ signalId: String) async throws -> SwingSignal {
        let answer = signalLock.withLock { () -> Result<SwingSignal, any Error>? in
            _signalReads.append(signalId)
            return signalAnswers.count > 1 ? signalAnswers.removeFirst() : signalAnswers.first
        }
        if let gate = signalGate {
            signalGate = nil
            await gate.wait()
        }
        guard let answer else { throw ApiError(message: "Signal not found: \(signalId)", statusCode: 404) }
        return try answer.get()
    }

    func recentSignals(_ instanceId: String, limit: Int) async throws -> [SwingSignal] {
        recentCalls += 1
        if let recentError { throw recentError }
        return recent
    }

    func regradeSignal(_ instanceId: String, _ signalId: String) async throws -> SwingSignal {
        regradeCalls.append(signalId)
        if let regradeGate { await regradeGate.wait() }
        if let regradeError { throw regradeError }
        return regradeAnswer ?? SwingSignal(json: ["id": .string(signalId)])
    }

    func dismissSignal(instanceId: String, signalId: String) async -> SwingDismissOutcome {
        dismissCalls.append(signalId)
        return dismissOutcomes[signalId] ?? .dismissed
    }

    func startWheelRun(_ instanceId: String) async throws -> WheelRunStatus {
        startRunCalls += 1
        if let startRunGate { await startRunGate.wait() }
        if let startRunError { throw startRunError }
        return startRunAnswer
    }

    func wheelRunStatus(_ instanceId: String) async throws -> WheelRunStatus {
        runStatusCalls += 1
        if let runStatusError { throw runStatusError }
        let answer = runStatuses.count > 1 ? runStatuses.removeFirst() : (runStatuses.first ?? WheelRunStatus())
        if let gate = runStatusGate {
            runStatusGate = nil
            await gate.wait()
        }
        return answer
    }
}

/// `s` as GET .../swing/signals/{id} answers it: `status` and an `order`
/// block in `state` (the backend's `_swing_order_view` shape).
func orderTestRow(
    _ s: SwingSignal, _ state: String, status: String = "submitted", reason: String? = nil,
    qty: Double? = nil, filled: Double? = nil, avg: Double? = nil, decidedAt: String? = nil
) -> SwingSignal {
    var order: JSONObject = [
        "state": .string(state),
        "waiting": .bool(state == "sending" || state == "unknown"),
        "terminal": .bool(["filled", "rejected", "canceled", "expired", "failed", "not_sent"].contains(state)),
        "reason": reason.map(JSON.string) ?? .null,
        "qty": qty.map(JSON.double) ?? .null,
        "filled_qty": filled.map(JSON.double) ?? .null,
        "avg_price": avg.map(JSON.double) ?? .null,
        "client_order_id": .string("swing-\(s.id)"),
        "broker_order_id": .null,
        "command_id": "c1",
        "updated_at": "2026-12-03T15:00:01+00:00",
    ]
    if state == "sending" || state == "not_sent" { order["client_order_id"] = .null }
    var json: JSONObject = [
        "id": .string(s.id),
        "lane": .string(s.lane),
        "symbol": .string(s.symbol),
        "session": .string(s.session),
        "created_at": .string(s.createdAt),
        "score": JSON(s.score),
        "recommendation": .string(s.recommendation),
        "reasoning": .string(s.reasoning),
        "key_risks": .array(s.keyRisks.map(JSON.string)),
        "proposal": .object(s.proposal),
        "status": .string(status),
        "order": .object(order),
    ]
    if let decidedAt { json["decided_at"] = .string(decidedAt) }
    return SwingSignal(json: .object(json))
}

/// A pending wheel signal the broker claimed and put back (QCOM, 2026-10-02).
func returnedTestSignal(_ id: String, symbol: String = "QCOM", claimedAt: String = "2026-10-02T18:39:55+00:00") -> SwingSignal {
    SwingSignal(json: [
        "id": .string(id),
        "lane": "wheel",
        "symbol": .string(symbol),
        "session": "2026-09-28",
        "created_at": "2026-09-28T14:45:33Z",
        "score": 70,
        "recommendation": "REVIEW",
        "reasoning": "r",
        "key_risks": [],
        "proposal": ["contract": nil, "strike": 184.15, "expiry": "2026-10-09", "qty": 1, "limit_price": nil, "premium_est": 2.26],
        "status": "pending",
        "decided_at": nil,
        "claimed_at": .string(claimedAt),
    ])
}

/// Holds every pendingSignals() call on `listGate` and counts the calls.
/// `nextListGate`, when set, holds only the next poll: its pending list
/// answers with the rows as they were when it began, and its approved list
/// with the rows as they are when the gate opens (`_GatedListRepo`).
nonisolated final class SwingGatedSource: SwingFakeSource, @unchecked Sendable {
    let listGate = SwingTestGate()
    var nextListGate: SwingTestGate?
    private var approvedHold: SwingTestGate?
    private var pendingStarted = 0
    private var approvedStarted = 0
    var listCalls = 0

    override func pendingSignals(_ instanceId: String) async throws -> [SwingSignal] {
        let snapshot = try await super.pendingSignals(instanceId)
        let hold = nextListGate
        nextListGate = nil
        approvedHold = hold
        pendingStarted += 1
        listCalls += 1
        await listGate.wait()
        if let hold { await hold.wait() }
        return snapshot
    }

    override func approvedSignals(_ instanceId: String) async throws -> [SwingSignal] {
        approvedStarted += 1
        let mine = approvedStarted
        // After pendingSignals began (Dart's Future.delayed(Duration.zero)).
        while pendingStarted < mine { await Task.yield() }
        let hold = approvedHold
        approvedHold = nil
        if let hold { await hold.wait() }
        return try await super.approvedSignals(instanceId)
    }
}

/// A clock the tests move.
final class SwingTestClock {
    var now: Date

    init(_ now: Date) {
        self.now = now
    }
}

func swingUTC(_ y: Int, _ mo: Int, _ d: Int, _ h: Int = 0, _ mi: Int = 0, _ s: Int = 0) -> Date {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = TimeZone(secondsFromGMT: 0)!
    return c.date(from: DateComponents(year: y, month: mo, day: d, hour: h, minute: mi, second: s))!
}

func swingTestSignal(
    _ id: String,
    symbol: String = "AAPL",
    createdAt: String = "2026-09-24T13:15:00Z",
    reasoning: String = "Pullback to the 50-day in an uptrend."
) -> SwingSignal {
    SwingSignal(json: [
        "id": .string(id),
        "lane": "swing",
        "symbol": .string(symbol),
        "session": "2026-09-24",
        "created_at": .string(createdAt),
        "score": 62,
        "recommendation": "REVIEW",
        "reasoning": .string(reasoning),
        "key_risks": ["earnings in 9 days"],
        "proposal": ["entry": 200.0, "stop": 188.0, "target": 218.0, "shares": 6],
        "status": "pending",
    ])
}

/// A swing signal that reads approved (or approved_half) since `decidedAt`.
func approvedTestSignal(
    _ id: String,
    _ decidedAt: String,
    status: String = "approved",
    symbol: String = "AAPL",
    session: String = "2026-09-25"
) -> SwingSignal {
    SwingSignal(json: [
        "id": .string(id),
        "lane": "swing",
        "symbol": .string(symbol),
        "session": .string(session),
        "created_at": "2026-09-25T13:15:00Z",
        "score": 62,
        "recommendation": "REVIEW",
        "reasoning": "r",
        "key_risks": [],
        "proposal": ["entry": 200.0, "stop": 188.0, "target": 218.0, "shares": 6],
        "status": .string(status),
        "decided_by": "pranav",
        "decided_at": .string(decidedAt),
    ])
}

/// `s` as the server would list it with `status` (and the order key the
/// broker writes once it sent the order).
func withTestStatus(_ s: SwingSignal, _ status: String, orderClientId: String? = nil) -> SwingSignal {
    var json: JSONObject = [
        "id": .string(s.id),
        "lane": .string(s.lane),
        "symbol": .string(s.symbol),
        "session": .string(s.session),
        "created_at": .string(s.createdAt),
        "score": JSON(s.score),
        "recommendation": .string(s.recommendation),
        "reasoning": .string(s.reasoning),
        "key_risks": .array(s.keyRisks.map(JSON.string)),
        "proposal": .object(s.proposal),
        "status": .string(status),
    ]
    if let at = s.decidedAt { json["decided_at"] = .string(ISO8601DateFormatter().string(from: at)) }
    if let orderClientId { json["order_client_id"] = .string(orderClientId) }
    return SwingSignal(json: .object(json))
}

/// A pending APH wheel card as the list returns it (created Mon 16 Nov,
/// 10:42 ET), with `regrade` and `source` when given.
func regradeTestSignal(
    _ id: String = "w1",
    regrade: JSON? = nil,
    source: JSON? = nil,
    createdAt: String = "2026-11-16T15:42:00.123456+00:00",
    score: Int = 55,
    stock: Double? = 140,
    strike: Double = 130,
    premium: Double = 1.3
) -> SwingSignal {
    var json: JSONObject = [
        "id": .string(id),
        "lane": "wheel",
        "symbol": "APH",
        "session": "2026-11-16",
        "created_at": .string(createdAt),
        "score": JSON(score),
        "recommendation": "REVIEW",
        "reasoning": "IV rank is high.",
        "key_risks": [],
        "proposal": [
            "contract": nil, "strike": JSON(strike), "expiry": "2026-11-20", "qty": 1,
            "limit_price": nil, "premium_est": JSON(premium),
        ],
        "context": ["stock_price": JSON(stock), "otm_pct": 7.1],
        "status": "pending",
    ]
    if let regrade { json["regrade"] = regrade }
    if let source { json["source"] = source }
    return SwingSignal(json: .object(json))
}

/// A manual wheel run as GET/POST .../wheel/scan answers it.
func wheelRunTestStatus(_ phase: String, inProgress: Bool, status: String = "running", _ fields: JSONObject = [:]) -> WheelRunStatus {
    var run: JSONObject = [
        "id": "r1", "status": .string(status), "phase": .string(phase), "requested_by": "pranav",
        "started_at": "2026-11-20T15:00:00+00:00", "heartbeat_at": "2026-11-20T15:00:00+00:00",
        "finished_at": nil, "session": "2026-11-20", "scanned": 0, "passed_screen": 0, "to_score": 0,
        "scored": 0, "new_pending": 0, "rejected": 0, "skipped_existing": 0, "errors": 0, "error": nil,
    ]
    for (key, value) in fields { run[key] = value }
    return WheelRunStatus(json: ["run": .object(run), "in_progress": .bool(inProgress)])
}

func wheelTestSignal(_ id: String) -> SwingSignal {
    SwingSignal(json: [
        "id": .string(id),
        "lane": "wheel",
        "symbol": "APH",
        "session": "2026-09-21",
        "created_at": "2026-09-21T14:30:00Z",
        "score": 55,
        "recommendation": "REVIEW",
        "reasoning": "IV rank is high.",
        "key_risks": [],
        "proposal": [
            "contract": "APH261002P00130000",
            "strike": 130,
            "expiry": "2026-10-02",
            "qty": 1,
            "limit_price": 1.23,
            "premium_est": 1.3,
        ],
        "status": "pending",
    ])
}
