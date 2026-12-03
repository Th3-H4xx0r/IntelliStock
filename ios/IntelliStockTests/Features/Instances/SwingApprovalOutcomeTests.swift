import Foundation
import Testing
@testable import IntelliStock

// Wheel-approval broker status, 2026-12-03. Approving a card only queues a
// broker command, yet the app said "Sent to the broker" with a green check
// as soon as the POST returned and took the card away; the broker's refusal
// ("Failed") showed only further down the screen. These tests pin the fix:
// the card stays in place, reads its broker status back
// (GET .../swing/signals/{id}) and says where the order stands, and the one
// toast agrees with it.

private extension PendingSignalsModel {
    var s: PendingSignalsState { state.value! }
    func line(_ id: String) -> SwingOrderLine? {
        let row = s.cards.first { $0.id == id }
        return row.flatMap { s.orderLine($0) }
    }
}

private func ids(_ rows: [SwingSignal]) -> [String] { rows.map(\.id) }

/// Thursday 3 Dec 2026, 10:00 ET.
private let now0 = swingUTC(2026, 12, 3, 15, 0, 0)

private let aapl = swingTestSignal("a1", symbol: "AAPL", createdAt: "2026-12-03T14:00:00Z")
private let amd = swingTestSignal("b2", symbol: "AMD", createdAt: "2026-12-03T13:00:00Z")

/// The 200 body of an approval, as the server sends it (an `order` block in
/// state sending on the row and at the top level).
private func approved200(_ s: SwingSignal, command: String = "c1") -> DecisionReceipt {
    let row = orderTestRow(s, "sending", status: "approved", decidedAt: "2026-12-03T15:00:00Z")
    return DecisionReceipt(commandId: command, signal: row, order: row.order)
}

@Suite(.serialized)
struct SwingApprovalOutcomeTests {
    let clock = SwingTestClock(now0)
    let sleeps = SwingSleepLog()

    private func start(_ repo: SwingFakeSource) async -> PendingSignalsModel {
        let sleeps = sleeps
        let model = PendingSignalsModel(
            instanceId: "swing-paper", source: { repo }, clock: { clock.now },
            orderSleep: { sleeps.record($0) }
        )
        await model.build()
        return model
    }

    private func approved(_ repo: SwingFakeSource, _ signal: SwingSignal = aapl) async -> PendingSignalsModel {
        repo.decideReceipt = approved200(signal)
        let model = await start(repo)
        let result = await model.decide(signal, "approve")
        #expect(result.outcome == .recorded)
        return model
    }

    // MARK: The card stays in place

    @Test func anApprovedCardStaysInPlaceSayingItIsSendingToTheBroker() async {
        let repo = SwingFakeSource([aapl, amd])
        let model = await start(repo)
        let epoch = model.orderPollEpoch
        repo.decideReceipt = approved200(aapl)
        let result = await model.decide(aapl, "approve")
        #expect(result.outcome == .recorded)
        #expect(ids(model.s.signals) == ["b2"])
        #expect(ids(model.s.decided) == ["a1"])
        #expect(ids(model.s.cards) == ["a1", "b2"])
        #expect(model.s.decided.first?.status == "approved")
        #expect(model.line("a1") == .sending)
        #expect(model.line("a1")?.text == "Sending to the broker…")
        #expect(model.line("a1")?.inProgress == true)
        #expect(model.s.watching["a1"] == .polling)
        #expect(model.orderPollEpoch == epoch + 1)
        // The poll belongs to the screen's task: nothing was read yet.
        #expect(repo.signalReads.isEmpty)
        #expect(model.s.deciding.isEmpty)
        #expect(model.s.approving.isEmpty)
    }

    @Test func whileTheRequestIsInFlightTheCardSaysSending() async {
        let repo = SwingFakeSource([aapl])
        repo.gate = SwingTestGate()
        let model = await start(repo)
        repo.decideReceipt = approved200(aapl)
        let first = Task { await model.decide(aapl, "approve_half") }
        #expect(await eventually { model.s.approving.contains("a1") })
        #expect(model.line("a1") == .sending)
        #expect(ids(model.s.signals) == ["a1"])
        repo.gate!.open()
        #expect(await first.value.outcome == .recorded)
        #expect(model.s.approving.isEmpty)
    }

    @Test func an200FromAnOlderBuildWithNoRowStillShowsSending() async {
        let repo = SwingFakeSource([aapl])
        repo.decideReceipt = DecisionReceipt(commandId: "c1")
        let model = await start(repo)
        _ = await model.decide(aapl, "approve_half")
        #expect(model.s.decided.first?.status == "approved_half")
        #expect(model.s.decided.first?.order?.state == "sending")
        #expect(model.line("a1") == .sending)
    }

    // MARK: The short poll

    @Test func sendingThenWorkingSettlesWithOneToastAndTheListBringsTheFill() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        repo.signalAnswers = [
            .success(orderTestRow(aapl, "sending", status: "approved")),
            .success(orderTestRow(aapl, "working", qty: 74)),
        ]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(repo.signalReads == ["a1", "a1"])
        #expect(sleeps.durations == Array(PendingSignalsModel.orderPollDelays.prefix(2)))
        #expect(notices == [SwingOrderNotice(message: "AAPL accepted by the broker · working", tone: .success)])
        #expect(model.line("a1")?.text == "Accepted · working at the broker")
        #expect(model.s.watching["a1"] == nil)

        // The 30 s poll brings the fill; no second toast.
        repo.pending = []
        repo.submitted = [orderTestRow(aapl, "filled", qty: 74, filled: 74, avg: 100.6, decidedAt: "2026-12-03T15:00:00Z")]
        await model.refresh()
        #expect(model.line("a1")?.text == "Filled · 74 @ $100.60")
        #expect(model.line("a1")?.tone == .gain)
        #expect(ids(model.s.cards) == ["a1"])
        await model.pollOrders { notices.append($0) }
        #expect(notices.count == 1)
    }

    @Test func aRejectionWithItsReasonShowsOnTheCardAndInTheToast() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        repo.signalAnswers = [
            .success(orderTestRow(aapl, "sending", status: "approved")),
            .success(orderTestRow(aapl, "rejected", status: "failed", reason: "Not enough buying power.")),
        ]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(notices == [SwingOrderNotice(message: "AAPL rejected by the broker: Not enough buying power.", tone: .error)])
        let line = model.line("a1")
        #expect(line?.text == "Rejected by the broker")
        #expect(line?.tone == .loss)
        #expect(line?.reason == "Not enough buying power.")
        #expect(line?.keepsButtons == false)
        #expect(ids(model.s.decided) == ["a1"])
    }

    @Test func aMinuteWithoutAnAnswerSaysStillWaitingAndRefreshStartsOver() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        repo.signalAnswers = [.success(orderTestRow(aapl, "sending", status: "approved"))]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(sleeps.durations == PendingSignalsModel.orderPollDelays)
        #expect(PendingSignalsModel.orderPollDelays.reduce(.zero, +) <= .seconds(60))
        #expect(repo.signalReads.count == PendingSignalsModel.orderPollDelays.count)
        #expect(notices == [SwingOrderNotice(message: "AAPL: still waiting for the broker", tone: .neutral)])
        #expect(model.s.watching["a1"] == .timedOut)
        let line = model.line("a1")
        #expect(line?.text == "Still waiting for the broker")
        #expect(line?.tone == .warn)
        #expect(line?.canRefresh == true)

        // Refresh restarts the schedule.
        let epoch = model.orderPollEpoch
        repo.signalAnswers = [.success(orderTestRow(aapl, "filled", qty: 74, filled: 74, avg: 100.6))]
        model.refreshOrder("a1")
        #expect(model.orderPollEpoch == epoch + 1)
        #expect(model.s.watching["a1"] == .polling)
        #expect(model.line("a1") == .sending)
        await model.pollOrders { notices.append($0) }
        #expect(sleeps.durations.count == PendingSignalsModel.orderPollDelays.count + 1)
        #expect(sleeps.durations.last == PendingSignalsModel.orderPollDelays[0])
        #expect(notices.last == SwingOrderNotice(message: "AAPL filled · 74 @ $100.60", tone: .success))
        #expect(model.line("a1")?.text == "Filled · 74 @ $100.60")
    }

    @Test func a404DropsTheCard() async {
        let repo = SwingFakeSource([aapl, amd])
        let model = await approved(repo)
        repo.signalAnswers = []
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(repo.signalReads == ["a1"])
        #expect(ids(model.s.cards) == ["b2"])
        #expect(model.s.decided.isEmpty)
        #expect(model.s.watching.isEmpty)
        #expect(notices.isEmpty)
    }

    @Test func aFailedReadKeepsPolling() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        repo.signalAnswers = [
            .failure(ApiError(message: "Cannot reach the server.")),
            .failure(ApiError(message: "Bad gateway", statusCode: 502)),
            .success(orderTestRow(aapl, "failed", status: "failed", reason: "The market is closed. Approve again after the open.")),
        ]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(repo.signalReads.count == 3)
        #expect(notices == [SwingOrderNotice(message: "AAPL not placed: The market is closed. Approve again after the open.", tone: .error)])
        #expect(model.line("a1")?.text == "Not placed")
        #expect(model.s.refreshError == nil)
    }

    @Test func notSentPutsTheCardBackToPendingWithItsReasonAndButtons() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        let reason = "No live price for AAPL. Approve again after the open."
        repo.signalAnswers = [.success(orderTestRow(aapl, "not_sent", status: "pending", reason: reason))]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(notices == [SwingOrderNotice(message: "AAPL not sent: \(reason)", tone: .neutral)])
        #expect(ids(model.s.signals) == ["a1"])
        #expect(model.s.decided.isEmpty)
        let line = model.line("a1")
        #expect(line?.text == "Not sent")
        #expect(line?.tone == .warn)
        #expect(line?.reason == reason)
        #expect(line?.keepsButtons == true)
        // Approve again goes through (the hide ended with the answer).
        repo.decideReceipt = approved200(aapl, command: "c2")
        let again = await model.decide(model.s.signals[0], "approve")
        #expect(again.outcome == .recorded)
        #expect(repo.decideCalls == ["a1:approve", "a1:approve"])
        #expect(model.line("a1") == .sending)
    }

    @Test func anOlderPollAnswerNeverOverwritesANewerList() async {
        let repo = SwingFakeSource([aapl])
        let model = await approved(repo)
        // The poll's read is answered "sending" but lands late.
        repo.signalAnswers = [.success(orderTestRow(aapl, "sending", status: "approved"))]
        repo.signalGate = SwingTestGate()
        let hold = repo.signalGate!
        var notices: [SwingOrderNotice] = []
        let polling = Task { await model.pollOrders { notices.append($0) } }
        #expect(await eventually { repo.signalReads.count == 1 })
        // A list begun after it already says filled.
        repo.pending = []
        repo.submitted = [orderTestRow(aapl, "filled", qty: 74, filled: 74, avg: 100.6, decidedAt: "2026-12-03T15:00:00Z")]
        await model.refresh()
        #expect(model.line("a1")?.text == "Filled · 74 @ $100.60")
        hold.open()
        await polling.value
        #expect(model.line("a1")?.text == "Filled · 74 @ $100.60")
        #expect(notices == [SwingOrderNotice(message: "AAPL filled · 74 @ $100.60", tone: .success)])
        #expect(repo.signalReads.count == 1)
    }

    @Test func leavingTheScreenStopsThePollAndTheCardKeepsWaiting() async {
        let repo = SwingFakeSource([aapl])
        let manual = ManualClock()
        let model = PendingSignalsModel(instanceId: "swing-paper", source: { repo }, clock: { clock.now }, orderSleep: manual.sleep)
        await model.build()
        repo.decideReceipt = approved200(aapl)
        _ = await model.decide(aapl, "approve")
        repo.signalAnswers = [.success(orderTestRow(aapl, "filled", qty: 74, filled: 74, avg: 100.6))]
        let task = Task { await model.pollOrders() }
        #expect(await eventually { manual.pendingCount == 1 })
        task.cancel()
        await task.value
        await manual.advance(by: .seconds(90))
        #expect(repo.signalReads.isEmpty)
        // Still waiting: the screen's next task starts its poll over.
        #expect(model.s.watching["a1"] == .polling)
        #expect(model.line("a1") == .sending)
    }

    // MARK: A failed request

    @Test func a503SaysNotSentWithTheDetailAndKeepsTheButtons() async {
        let repo = SwingFakeSource([aapl])
        let detail = "Instance swing-paper is not running, so the approval could not reach the broker; the signal stays pending"
        repo.decideError = ApiError(message: detail, statusCode: 503)
        let model = await start(repo)
        let result = await model.decide(aapl, "approve")
        #expect(result.outcome == .failed)
        #expect(result.message == detail)
        #expect(ids(model.s.signals) == ["a1"])
        #expect(model.s.decided.isEmpty)
        let line = model.line("a1")
        #expect(line == .requestFailed(detail))
        #expect(line?.text == "Not sent")
        #expect(line?.tone == .loss)
        #expect(line?.keepsButtons == true)
        #expect(model.s.watching.isEmpty)
        #expect(model.s.approving.isEmpty)

        // A retry that lands clears it.
        repo.decideError = nil
        repo.decideReceipt = approved200(aapl)
        _ = await model.decide(aapl, "approve")
        #expect(model.s.notSent.isEmpty)
        #expect(model.line("a1") == .sending)
    }

    @Test func aNetworkFailureSaysNotSentToo() async {
        let repo = SwingFakeSource([aapl])
        repo.decideError = ApiError(message: "Cannot reach the server. Check your connection.")
        let model = await start(repo)
        let result = await model.decide(aapl, "approve")
        #expect(result.outcome == .failed)
        #expect(model.line("a1") == .requestFailed("Cannot reach the server. Check your connection."))
    }

    @Test func a412KeepsItsBehaviourAndSaysNothingNew() async {
        let repo = SwingFakeSource([aapl])
        repo.decideError = ApiError(message: "This card was regraded since you opened it; review the new terms and approve again.", statusCode: 412)
        let model = await start(repo)
        let result = await model.decide(aapl, "approve")
        #expect(result.outcome == .regraded)
        #expect(ids(model.s.signals) == ["a1"])
        #expect(model.line("a1") == nil)
        #expect(model.s.watching.isEmpty)
    }

    @Test func aRejectionIsUnchanged() async {
        let repo = SwingFakeSource([aapl, amd])
        let model = await start(repo)
        let epoch = model.orderPollEpoch
        let result = await model.decide(aapl, "reject")
        #expect(result.outcome == .recorded)
        #expect(result.message == "Rejected AAPL.")
        #expect(ids(model.s.cards) == ["b2"])
        #expect(model.s.watching.isEmpty)
        #expect(model.orderPollEpoch == epoch)
    }

    @Test func aReSendShowsOnItsCardWithoutASecondToast() async {
        let stuck = approvedTestSignal("a1", "2026-12-03T14:50:00Z", symbol: "AAPL", session: "2026-12-03")
        let repo = SwingFakeSource([], approved: [stuck])
        repo.resendReceipt = DecisionReceipt(commandId: "c9")
        let model = await start(repo)
        #expect(ids(model.s.stuck) == ["a1"])
        #expect(model.s.decided.isEmpty)
        let result = await model.resend(stuck)
        #expect(result.outcome == .recorded)
        #expect(result.message == "Re-sent AAPL to the broker.")
        #expect(model.s.stuck.isEmpty)
        #expect(ids(model.s.decided) == ["a1"])
        #expect(model.line("a1") == .sending)
        repo.signalAnswers = [.success(orderTestRow(stuck, "working"))]
        var notices: [SwingOrderNotice] = []
        await model.pollOrders { notices.append($0) }
        #expect(model.line("a1")?.text == "Accepted · working at the broker")
        #expect(notices.isEmpty)
    }
}

// MARK: - Today's decided cards

@Suite(.serialized)
struct SwingDecidedCardsTests {
    let clock = SwingTestClock(now0)

    private func start(_ repo: SwingFakeSource) async -> PendingSignalsModel {
        let model = PendingSignalsModel(instanceId: "swing-paper", source: { repo }, clock: { clock.now }, orderSleep: { _ in })
        await model.build()
        return model
    }

    private func row(_ id: String, _ state: String, status: String, created: String, decided: String) -> SwingSignal {
        orderTestRow(swingTestSignal(id, createdAt: created), state, status: status, decidedAt: decided)
    }

    @Test func todaysDecisionsInNewYorkShowBesideThePendingOnesNewestFirst() async {
        let repo = SwingFakeSource([swingTestSignal("p1", createdAt: "2026-12-03T14:00:00Z")])
        repo.submitted = [
            row("s1", "working", status: "submitted", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:30:00Z"),
            // 15:00 ET on 2 Dec: yesterday.
            row("s0", "filled", status: "submitted", created: "2026-12-02T19:00:00Z", decided: "2026-12-02T20:00:00Z"),
        ]
        repo.failed = [
            // 00:30 ET on 3 Dec: today.
            row("f1", "rejected", status: "failed", created: "2026-12-03T14:30:00Z", decided: "2026-12-03T05:30:00Z"),
            // 23:30 ET on 2 Dec: yesterday.
            row("f0", "failed", status: "failed", created: "2026-12-03T14:40:00Z", decided: "2026-12-03T04:30:00Z"),
        ]
        let model = await start(repo)
        #expect(Set(repo.statusReads) == ["submitted", "failed"])
        #expect(ids(model.s.signals) == ["p1"])
        #expect(ids(model.s.decided) == ["f1", "s1"])
        #expect(ids(model.s.cards) == ["f1", "p1", "s1"])
        #expect(model.s.orderLine(model.s.decided[0])?.text == "Rejected by the broker")
        #expect(model.s.orderLine(model.s.signals[0]) == nil)
    }

    @Test func onlyDecidedCardsStillCountAsSomethingToShow() async {
        let repo = SwingFakeSource([])
        repo.submitted = [row("s1", "working", status: "submitted", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:30:00Z")]
        let model = await start(repo)
        #expect(model.s.signals.isEmpty)
        #expect(ids(model.s.cards) == ["s1"])
    }

    @Test func stuckAndWaitingCardsKeepTheirOwnSections() async {
        let repo = SwingFakeSource([swingTestSignal("p1", createdAt: "2026-12-03T14:00:00Z")])
        repo.approved = [
            row("old", "stalled", status: "approved", created: "2026-12-03T12:00:00Z", decided: "2026-12-03T14:50:00Z"),
            row("new", "sending", status: "approved", created: "2026-12-03T12:30:00Z", decided: "2026-12-03T14:59:30Z"),
        ]
        let model = await start(repo)
        #expect(ids(model.s.stuck) == ["old"])
        #expect(ids(model.s.decided) == ["new"])

        // A 202 puts p1 on a waiting card; once approved it stays there.
        repo.decideReceipt = DecisionReceipt(uncertain: true)
        _ = await model.decide(model.s.signals[0], "approve")
        repo.pending = []
        repo.approved.append(row("p1", "sending", status: "approved", created: "2026-12-03T14:00:00Z", decided: "2026-12-03T15:00:00Z"))
        await model.refresh()
        #expect(model.s.uncertain.map(\.signal.id) == ["p1"])
        #expect(ids(model.s.decided) == ["new"])
        #expect(ids(model.s.stuck) == ["old"])
    }

    @Test func eachDecidedRowKeepsItsNewestCopy() async {
        let repo = SwingFakeSource([])
        repo.approved = [row("r1", "sending", status: "approved", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:59:50Z")]
        let model = await start(repo)
        #expect(model.s.orderLine(model.s.decided[0]) == .sending)
        // The approved read fails; the submitted read has moved it on.
        repo.approvedError = ApiError(message: "Could not load signals (502)")
        repo.approved = []
        repo.submitted = [row("r1", "working", status: "submitted", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:59:50Z")]
        await model.refresh()
        #expect(ids(model.s.decided) == ["r1"])
        #expect(model.s.orderLine(model.s.decided[0])?.text == "Accepted · working at the broker")
        // Both reads answer again: the submitted copy stays the one shown.
        repo.approvedError = nil
        await model.refresh()
        #expect(ids(model.s.decided) == ["r1"])
        #expect(model.s.decided[0].status == "submitted")
    }

    @Test func anOlderListThatLandsAfterANewerOneIsIgnored() async {
        let repo = SwingGatedSource([])
        repo.listGate.open()
        repo.submitted = [row("r1", "working", status: "submitted", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:59:50Z")]
        let model = await start(repo)
        let hold = SwingTestGate()
        repo.nextListGate = hold
        let older = Task { await model.refresh() }
        #expect(await eventually { repo.listCalls == 2 })
        repo.submitted = [row("r1", "filled", status: "submitted", created: "2026-12-03T13:00:00Z", decided: "2026-12-03T14:59:50Z")]
        await model.refresh()
        #expect(model.s.decided[0].order?.state == "filled")
        hold.open()
        await older.value
        #expect(model.s.decided[0].order?.state == "filled")
    }

    @Test func aRowWithoutAnOrderBlockBehavesAsBefore() async {
        let repo = SwingFakeSource([swingTestSignal("p1")])
        let model = await start(repo)
        #expect(model.s.signals[0].order == nil)
        #expect(model.s.orderLine(model.s.signals[0]) == nil)
        let plain = approvedTestSignal("x", "2026-12-03T14:59:50Z")
        #expect(plain.order == nil)
        #expect(model.s.orderLine(plain)?.text == "Approved")
    }
}

// MARK: - Dismiss (swing dismiss, 2026-12-03)

@Suite(.serialized)
struct SwingDismissTests {
    let clock = SwingTestClock(now0)

    private func start(_ repo: SwingFakeSource) async -> PendingSignalsModel {
        let model = PendingSignalsModel(instanceId: "swing-paper", source: { repo }, clock: { clock.now }, orderSleep: { _ in })
        await model.build()
        return model
    }

    private func failedRow(_ id: String, _ state: String = "rejected", filled: Double? = nil) -> SwingSignal {
        orderTestRow(
            swingTestSignal(id, createdAt: "2026-12-03T13:00:00Z"), state, status: "failed",
            reason: "Not enough buying power.", filled: filled, decidedAt: "2026-12-03T14:30:00Z"
        )
    }

    @Test func theRuleTable() {
        func ok(_ state: String, filled: Double? = nil, timedOut: Bool = false, decidedAgo: TimeInterval? = 10) -> Bool {
            swingOrderDismissable(
                SwingOrderStatus(state: state, filledQty: filled), timedOut: timedOut,
                decidedAt: decidedAgo.map { now0.addingTimeInterval(-$0) }, now: now0
            )
        }
        for state in ["rejected", "failed", "stalled", "canceled", "expired"] {
            #expect(ok(state), "\(state)")
            #expect(ok(state, filled: 0), "\(state) 0 filled")
            #expect(!ok(state, filled: 3), "\(state) with fills")
        }
        for state in ["sending", "unknown"] {
            #expect(!ok(state), "\(state) fresh")
            #expect(!ok(state, decidedAgo: nil), "\(state) undated")
            #expect(ok(state, timedOut: true), "\(state) timed out")
            #expect(ok(state, decidedAgo: 61), "\(state) over a minute")
            #expect(!ok(state, filled: 1, timedOut: true), "\(state) with fills")
        }
        for state in ["working", "partially_filled", "filled", "not_sent", "mystery"] {
            #expect(!ok(state, timedOut: true, decidedAgo: 3600), "\(state)")
        }
        #expect(!swingOrderDismissable(nil, timedOut: true, decidedAt: nil, now: now0))
    }

    @Test func a200RemovesTheCardAndAListInFlightCannotBringItBack() async {
        let repo = SwingGatedSource([swingTestSignal("p1", createdAt: "2026-12-03T14:00:00Z")])
        repo.listGate.open()
        repo.failed = [failedRow("f1")]
        let model = await start(repo)
        #expect(model.s.canDismiss(model.s.decided[0], now: now0))
        #expect(!model.s.canDismiss(model.s.signals[0], now: now0))
        // A poll begun before the dismiss still lists the card.
        let hold = SwingTestGate()
        repo.nextListGate = hold
        let older = Task { await model.refresh() }
        #expect(await eventually { repo.listCalls == 2 })
        #expect(await model.dismiss("f1") == nil)
        #expect(repo.dismissCalls == ["f1"])
        #expect(ids(model.s.cards) == ["p1"])
        #expect(model.s.dismissing.isEmpty)
        hold.open()
        await older.value
        #expect(ids(model.s.cards) == ["p1"])
        // A later list without it keeps it gone; one that has it (its order
        // went live after all) shows it again.
        repo.failed = []
        await model.refresh()
        #expect(ids(model.s.cards) == ["p1"])
        repo.submitted = [orderTestRow(swingTestSignal("f1", createdAt: "2026-12-03T13:00:00Z"), "working", decidedAt: "2026-12-03T14:30:00Z")]
        await model.refresh()
        #expect(ids(model.s.cards) == ["p1", "f1"])
    }

    @Test func a409KeepsTheCardAndSaysWhy() async {
        let repo = SwingFakeSource([])
        repo.failed = [failedRow("f1")]
        repo.dismissOutcomes["f1"] = .conflict("The order is working at the broker.")
        let model = await start(repo)
        #expect(await model.dismiss("f1") == SwingDismissNotice(message: "The order is working at the broker.", isError: true))
        #expect(ids(model.s.decided) == ["f1"])
        #expect(model.s.dismissing.isEmpty)
    }

    @Test func a404DropsTheCardQuietly() async {
        let repo = SwingFakeSource([])
        repo.failed = [failedRow("f1")]
        repo.dismissOutcomes["f1"] = .notFound
        let model = await start(repo)
        #expect(await model.dismiss("f1") == nil)
        #expect(model.s.decided.isEmpty)
    }

    @Test func aPendingOrLiveCardIsNeverSent() async {
        let repo = SwingFakeSource([swingTestSignal("p1")])
        repo.submitted = [orderTestRow(swingTestSignal("w1", createdAt: "2026-12-03T13:00:00Z"), "working", decidedAt: "2026-12-03T14:30:00Z")]
        let model = await start(repo)
        #expect(model.s.dismissable(now: now0).isEmpty)
        #expect(await model.dismiss("p1") == nil)
        #expect(await model.dismissAll() == nil)
        #expect(repo.dismissCalls.isEmpty)
        // A live card is never offered, though the server is the guard.
        #expect(!model.s.canDismiss(model.s.decided[0], now: now0))
    }

    @Test func dismissAllGoesOneByOneAndSumsUp() async {
        let repo = SwingFakeSource([swingTestSignal("p1")])
        repo.failed = [failedRow("f1"), failedRow("f2", "failed"), failedRow("f3", "canceled"), failedRow("f4", "canceled", filled: 2)]
        let model = await start(repo)
        #expect(Set(ids(model.s.dismissable(now: now0))) == ["f1", "f2", "f3"])
        #expect(await model.dismissAll() == SwingDismissNotice(message: "Dismissed 3", isError: false))
        #expect(Set(repo.dismissCalls) == ["f1", "f2", "f3"])
        #expect(ids(model.s.decided) == ["f4"])
        #expect(model.s.dismissingAll == false)

        let more = SwingFakeSource([])
        more.failed = [failedRow("f1"), failedRow("f2"), failedRow("f3")]
        more.dismissOutcomes = ["f2": .conflict("The order has filled shares."), "f3": .failed("Could not dismiss that card.")]
        let second = await start(more)
        #expect(await second.dismissAll() == SwingDismissNotice(
            message: "Dismissed 1, 2 could not be dismissed: The order has filled shares.", isError: true
        ))
        #expect(Set(ids(second.s.decided)) == ["f2", "f3"])
    }

    @Test func aSendingCardIsOfferedOnceItsPollTimesOut() async {
        let repo = SwingFakeSource([aapl])
        repo.decideReceipt = approved200(aapl)
        let model = await start(repo)
        _ = await model.decide(aapl, "approve")
        #expect(!model.s.canDismiss(model.s.decided[0], now: now0))
        repo.signalAnswers = [.success(orderTestRow(aapl, "sending", status: "approved"))]
        await model.pollOrders()
        #expect(model.s.watching["a1"] == .timedOut)
        #expect(model.s.canDismiss(model.s.decided[0], now: now0))
        #expect(await model.dismiss("a1") == nil)
        #expect(model.s.cards.isEmpty)
        #expect(model.s.watching.isEmpty)
    }
}

// MARK: - Copy

struct SwingOrderLineTests {
    private func o(_ state: String, reason: String? = nil, qty: Double? = nil, filled: Double? = nil, avg: Double? = nil) -> SwingOrderStatus {
        SwingOrderStatus(state: state, waiting: state == "sending" || state == "unknown", reason: reason, qty: qty, filledQty: filled, avgPrice: avg)
    }

    @Test func everyStateHasOneLineInItsTone() {
        let r = "Not enough buying power."
        let cases: [(SwingOrderStatus, String, SwingOrderTone, String?)] = [
            (o("sending"), "Sending to the broker…", .neutral, nil),
            (o("unknown", reason: r), "Waiting for the broker to confirm", .warn, r),
            (o("stalled", reason: r), "Not picked up by the broker", .warn, r),
            (o("working", qty: 74), "Accepted · working at the broker", .neutral, nil),
            (o("partially_filled", qty: 74, filled: 30, avg: 100.55), "Partially filled · 30 of 74 @ $100.55", .gain, nil),
            (o("filled", qty: 74, filled: 74, avg: 100.6), "Filled · 74 @ $100.60", .gain, nil),
            (o("rejected", reason: r), "Rejected by the broker", .loss, r),
            (o("failed", reason: r), "Not placed", .loss, r),
            (o("not_sent", reason: r), "Not sent", .warn, r),
            (o("canceled", qty: 74, filled: 30, avg: 100.5), "Canceled · 30 of 74 filled", .neutral, nil),
            (o("canceled", reason: "Canceled by the broker."), "Canceled", .neutral, "Canceled by the broker."),
            (o("expired", qty: 74, filled: 0), "Expired unfilled", .neutral, nil),
            (o("expired", qty: 74, filled: 30), "Expired · 30 of 74 filled", .neutral, nil),
            (o("pending_cancel"), "Pending cancel", .neutral, nil),
            (o("expired", reason: "Day order expired."), "Expired unfilled", .neutral, "Day order expired."),
            (o("done_for_day", reason: "Held overnight."), "Done for day", .neutral, "Held overnight."),
        ]
        for (order, text, tone, reason) in cases {
            let line = swingOrderLine(order)
            #expect(line.text == text, "\(order.state)")
            #expect(line.tone == tone, "\(order.state)")
            #expect(line.reason == reason, "\(order.state)")
            #expect(line.inProgress == (order.state == "sending"), "\(order.state)")
            #expect(line.keepsButtons == (order.state == "not_sent"), "\(order.state)")
            // Gain is only for an order the broker took or filled.
            if tone == .gain { #expect(["partially_filled", "filled"].contains(order.state)) }
        }
    }

    @Test func countsAndPricesAreLeftOutWhenTheServerHasNone() {
        #expect(swingOrderLine(o("filled", qty: 74)).text == "Filled · 74")
        #expect(swingOrderLine(o("filled", filled: 12, avg: 148.3)).text == "Filled · 12 @ $148.30")
        #expect(swingOrderLine(o("filled")).text == "Filled")
        #expect(swingOrderLine(o("partially_filled", filled: 30)).text == "Partially filled · 30")
        #expect(swingOrderLine(o("partially_filled", avg: 100)).text == "Partially filled @ $100.00")
        #expect(swingOrderQtyText(74) == "74")
        #expect(swingOrderQtyText(0.5) == "0.5")
        #expect(swingOrderQtyText(1.234567) == "1.2346")
        #expect(swingOrderQtyText(2.10) == "2.1")
        #expect(swingOrderLine(o("filled", qty: 1234, avg: 1234.5)).text == "Filled · 1234 @ $1,234.50")
    }

    @Test func toastsSayWhatTheCardSays() {
        let r = "Not enough buying power."
        let cases: [(SwingOrderStatus, String, SwingNoticeTone)] = [
            (o("filled", qty: 74, filled: 74, avg: 100.6), "AAPL filled · 74 @ $100.60", .success),
            (o("partially_filled", qty: 74, filled: 30, avg: 100.55), "AAPL partially filled · 30 of 74 @ $100.55", .success),
            (o("working"), "AAPL accepted by the broker · working", .success),
            (o("rejected", reason: r), "AAPL rejected by the broker: Not enough buying power.", .error),
            (o("failed", reason: r), "AAPL not placed: Not enough buying power.", .error),
            (o("not_sent", reason: "No live price for AAPL. Approve again after the open."), "AAPL not sent: No live price for AAPL. Approve again after the open.", .neutral),
            (o("canceled"), "AAPL canceled at the broker", .neutral),
            (o("expired", qty: 74, filled: 0), "AAPL expired unfilled", .neutral),
            (o("stalled", reason: r), "AAPL not picked up by the broker", .neutral),
        ]
        for (order, message, tone) in cases {
            #expect(swingOrderNotice("AAPL", order) == SwingOrderNotice(message: message, tone: tone), "\(order.state)")
        }
        #expect(swingOrderNotice("AAPL", o("rejected"))?.message == "AAPL rejected by the broker")
        #expect(swingOrderNotice("AAPL", o("sending")) == nil)
        #expect(swingOrderNotice("AAPL", o("unknown")) == nil)
        #expect(swingOrderNotice("AAPL", o("pending_cancel")) == nil)
        #expect(swingOrderNotice("AAPL", o("expired", qty: 74, filled: 30))?.message == "AAPL expired unfilled")
        #expect(swingOrderTimeoutNotice("AAPL") == SwingOrderNotice(message: "AAPL: still waiting for the broker", tone: .neutral))
        // Success styling only for the broker taking or filling the order.
        #expect(Toast(SwingOrderNotice(message: "x", tone: .success)).style == .success)
        #expect(Toast(SwingOrderNotice(message: "x", tone: .error)).style == .error)
        #expect(Toast(SwingOrderNotice(message: "x", tone: .neutral)).style == .info)
    }

    @Test func theReviewSheetClosesOnA200AndNeverSaysSentToTheBroker() {
        #expect(SwingOrderReviewSheet.dismissesAtOnce(DecisionResult(.recorded, "Approved AAPL.")))
        #expect(!SwingOrderReviewSheet.dismissesAtOnce(DecisionResult(.uncertain, kUncertainApproval)))
        #expect(!SwingOrderReviewSheet.dismissesAtOnce(DecisionResult(.failed, "Not queued")))
        #expect(SwingOrderReviewSheet.closesOnItsOwn(DecisionResult(.uncertain, kUncertainApproval)))
        #expect(!SwingOrderReviewSheet.closesOnItsOwn(DecisionResult(.failed, "Not queued")))
        #expect(swingReviewOutcomeTitle(.uncertain) == "Approval recorded")
        #expect(swingReviewOutcomeTitle(.failed) == "Not sent")
        let all: [DecisionOutcome] = [.recorded, .uncertain, .noLongerPending, .failed, .ignored, .regraded]
        for outcome in all {
            #expect(swingReviewOutcomeTitle(outcome) != "Sent to the broker")
        }
    }
}

/// Records the poll's sleeps and returns at once.
nonisolated final class SwingSleepLog: @unchecked Sendable {
    private let lock = NSLock()
    private var _durations: [Duration] = []
    var durations: [Duration] { lock.withLock { _durations } }

    func record(_ duration: Duration) {
        lock.withLock { _durations.append(duration) }
    }
}

struct SwingApprovalPresentationTests {
    @Test func aReturnedSignalSaysTheBrokerSentNothing() {
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = TimeZone(secondsFromGMT: 0)!
        let note = swingReturnedNote(returnedTestSignal("q1"), calendar: utc)
        #expect(note == "You approved this before, but the broker sent no order and returned it on Oct 2 at 18:39. The live log below says why.")
        #expect(swingReturnedNote(swingTestSignal("a1")) == nil)
    }

    @Test func collateralAboveTheCashIsFlagged() {
        let qcom = returnedTestSignal("q1") // strike 184.15 x 100 = 18,415
        #expect(swingCollateralWarning(qcom, cash: 17_836)
            == "Collateral $18,415.00 is more than the account's $17,836.00 cash. The broker picks the strike again when you approve and refuses the order if the cash can't secure it.")
        #expect(swingCollateralWarning(qcom, cash: 20_000) == nil)
        #expect(swingCollateralWarning(qcom, cash: nil) == nil)
        #expect(swingCollateralWarning(swingTestSignal("a1"), cash: 1) == nil)
    }

    @Test func thePutSellersFiguresLeadTheWheelCard() {
        let qcom = returnedTestSignal("q1") // premium 2.26 a share, 1 contract
        let lead = swingWheelLead(qcom)
        #expect(lead.premium == "$226.00")
        #expect(lead.premiumFootnote == "$2.26 a share")
        #expect(lead.collateral == "$18,415.00")
        #expect(lead.collateralFootnote == "1.23% return")
        #expect(swingWheelDetails(qcom).map(\.label) == ["Strike", "Expiry", "Contracts", "Contract", "Limit"])
        #expect(swingWheelDetails(qcom).map(\.value) == ["$184.15", "2026-10-09", "1", "Picked at approval", "Set at approval"])
        let aph = wheelTestSignal("w1")
        #expect(swingWheelDetails(aph).map(\.value) == ["$130.00", "2026-10-02", "1", "APH261002P00130000", "$1.23"])
        #expect(swingScoreLabel(70) == "Score 70")
        #expect(swingScoreLabel(nil) == "No score")
        #expect(swingLaneLabel(qcom) == "Wheel")
        #expect(swingLaneLabel(swingTestSignal("a1")) == "Swing")
    }

    @Test func aScanRowLinksToItsSignal() {
        let scan = WheelScan(json: ["id": "s1", "session": "2026-09-28", "symbol": "WDAY", "strike": 184.13,
                                    "expiry": "2026-10-09", "status": "pending"])
        let rejected = SwingSignal(json: ["id": "w1", "lane": "wheel", "symbol": "WDAY", "session": "2026-09-28",
                                          "status": "rejected", "proposal": ["strike": 184.13]])
        let otherStrike = SwingSignal(json: ["id": "w2", "lane": "wheel", "symbol": "WDAY", "session": "2026-09-28",
                                             "status": "pending", "proposal": ["strike": 180]])
        let swingLane = SwingSignal(json: ["id": "w3", "lane": "swing", "symbol": "WDAY", "session": "2026-09-28",
                                           "status": "pending"])
        #expect(wheelScanSignal(scan, in: [otherStrike, swingLane, rejected])?.id == "w1")
        #expect(wheelScanSignal(scan, in: [otherStrike, swingLane]) == nil)

        // The scan log still says pending; the signal was rejected.
        #expect(wheelScanStatus(scan, signal: rejected, pendingIds: []) == WheelScanStatus(label: "Rejected", tone: .bad, reviewable: false))
        let pending = SwingSignal(json: ["id": "w1", "lane": "wheel", "symbol": "WDAY", "session": "2026-09-28",
                                         "status": "pending", "proposal": ["strike": 184.13]])
        #expect(wheelScanStatus(scan, signal: pending, pendingIds: ["w1"]) == WheelScanStatus(label: "Pending", tone: .waiting, reviewable: true))
        // Listed pending a moment ago but gone from the live queue: decided.
        #expect(wheelScanStatus(scan, signal: pending, pendingIds: []) == WheelScanStatus(label: "Decided", tone: .neutral, reviewable: false))
        #expect(wheelScanStatus(scan, signal: nil, pendingIds: []) == WheelScanStatus(label: "Pending", tone: .waiting, reviewable: false))
        let skipped = WheelScan(json: ["id": "s2", "symbol": "X", "status": "skipped", "skip_reason": "earnings"])
        #expect(wheelScanStatus(skipped, signal: nil, pendingIds: []) == WheelScanStatus(label: "Skipped", tone: .neutral, reviewable: false))
        let auto = SwingSignal(json: ["id": "w9", "lane": "wheel", "status": "auto_approved"])
        #expect(wheelScanStatus(scan, signal: auto, pendingIds: []).label == "Auto-approved")
        let failed = SwingSignal(json: ["id": "w8", "lane": "wheel", "status": "failed"])
        #expect(wheelScanStatus(scan, signal: failed, pendingIds: []) == WheelScanStatus(label: "Failed", tone: .bad, reviewable: false))
        let submitted = SwingSignal(json: ["id": "w7", "lane": "wheel", "status": "submitted"])
        #expect(wheelScanStatus(scan, signal: submitted, pendingIds: []).tone == .good)
    }

    @Test func theWheelModelLoadsTheSignalsTheScansLinkTo() async {
        let repo = SwingFakeSource([])
        repo.recent = [SwingSignal(json: ["id": "w1", "lane": "wheel", "status": "rejected"])]
        let model = WheelModel(instanceId: "i1", source: { repo })
        await model.load()
        #expect(model.signals.map(\.id) == ["w1"])
        #expect(repo.recentCalls == 1)
        // A failed signal read never fails the book.
        repo.recentError = ApiError(message: "nope", statusCode: 500)
        await model.load()
        #expect(model.state.value != nil)
        #expect(model.signals.map(\.id) == ["w1"])
    }
}
