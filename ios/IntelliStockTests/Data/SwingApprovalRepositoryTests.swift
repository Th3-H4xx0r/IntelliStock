import Foundation
import Testing
@testable import IntelliStock

/// The reads behind an approval's outcome: the decision's command id and
/// broker status, one signal's broker status (wheel-approval broker status,
/// 2026-12-03), the broker's claim time on a returned signal, and the
/// unfiltered signal list the wheel's scan rows link to.
private func encode(_ value: JSON) -> String { (try? value.dartEncoded()) ?? "" }

struct SwingApprovalRepositoryTests {
    @Test func approveSendsExactlyTheDartBytesToTheDecisionRoute() async throws {
        let stub = DataStub(json: #"{"signal": {}, "command_id": "c1"}"#)
        _ = try await SwingRepository(client: stub.client).decide("swing-paper", "a29ea0d7", "approve")
        let request = try #require(stub.last)
        #expect(request.method == "POST")
        #expect(request.path == "/instances/swing-paper/swing/signals/a29ea0d7/decision")
        #expect(request.queryPairs.isEmpty)
        #expect(request.value(forHTTPHeaderField: "Content-Type") == "application/json")
        // Dart's jsonEncode({'decision': 'approve'}), byte for byte.
        #expect(request.bodyBytes == #"{"decision":"approve"}"#)
    }

    @Test func aRecordedDecisionCarriesItsCommandId() async throws {
        let stub = DataStub(json: #"{"signal": {"status": "approved"}, "command_id": "4130d0f5"}"#)
        let receipt = try await SwingRepository(client: stub.client).decide("i1", "a1", "approve")
        #expect(!receipt.uncertain)
        #expect(receipt.commandId == "4130d0f5")
        stub.respond(json: #"{"signal": {}, "command_id": null}"#)
        #expect(try await SwingRepository(client: stub.client).decide("i1", "a1", "reject").commandId == nil)
        stub.respond(json: "")
        #expect(try await SwingRepository(client: stub.client).decide("i1", "a1", "approve").commandId == nil)
        #expect(DecisionReceipt(json: ["command_id": ""]).commandId == nil)
    }

    @Test func a200ApprovalCarriesTheDecidedRowAndItsBrokerStatus() async throws {
        // The shape of backend action_swing_decide_signal's 200.
        let stub = DataStub(json: encode([
            "signal": [
                "id": "a1", "lane": "swing", "symbol": "AAPL", "status": "approved",
                "decided_at": "2026-12-03T15:00:00+00:00",
                "order": ["state": "sending", "waiting": true, "terminal": false, "reason": nil, "qty": nil,
                          "filled_qty": nil, "avg_price": nil, "client_order_id": nil, "broker_order_id": nil,
                          "command_id": "4130d0f5", "updated_at": "2026-12-03T15:00:00+00:00"],
            ],
            "command_id": "4130d0f5",
            "order": ["state": "sending", "waiting": true, "terminal": false, "command_id": "4130d0f5"],
        ]))
        let receipt = try await SwingRepository(client: stub.client).decide("i1", "a1", "approve")
        #expect(receipt.signal?.id == "a1")
        #expect(receipt.signal?.status == "approved")
        #expect(receipt.signal?.order?.state == "sending")
        #expect(receipt.signal?.order?.waiting == true)
        #expect(receipt.signal?.order?.commandId == "4130d0f5")
        #expect(receipt.order?.state == "sending")
        // A rejection's order is null; an older build sends neither.
        stub.respond(json: #"{"signal": {"id": "a1", "status": "rejected", "order": null}, "command_id": null, "order": null}"#)
        let rejected = try await SwingRepository(client: stub.client).decide("i1", "a1", "reject")
        #expect(rejected.order == nil)
        #expect(rejected.signal?.order == nil)
        stub.respond(json: #"{"signal": {}, "command_id": "c1"}"#)
        let old = try await SwingRepository(client: stub.client).decide("i1", "a1", "approve")
        #expect(old.signal == nil)
        #expect(old.order == nil)
    }

    @Test func signalReadsOneSignalWithItsBrokerStatus() async throws {
        let stub = DataStub(json: encode(["signal": [
            "id": "a1", "lane": "swing", "symbol": "AAPL", "status": "submitted",
            "order_client_id": "swing-a1",
            "order": ["state": "partially_filled", "waiting": false, "terminal": false,
                      "reason": nil, "qty": 74, "filled_qty": 30, "avg_price": 100.55,
                      "client_order_id": "swing-a1", "broker_order_id": "b-77", "command_id": "c1",
                      "updated_at": "2026-12-03T15:00:04.5+00:00"],
        ]]))
        let row = try await SwingRepository(client: stub.client).signal("swing-paper", "a1")
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/instances/swing-paper/swing/signals/a1")
        #expect(stub.last?.queryPairs.isEmpty == true)
        let order = try #require(row.order)
        #expect(order.state == "partially_filled")
        #expect(!order.waiting)
        #expect(!order.terminal)
        #expect(order.reason == nil)
        #expect(order.qty == 74)
        #expect(order.filledQty == 30)
        #expect(order.avgPrice == 100.55)
        #expect(order.clientOrderId == "swing-a1")
        #expect(order.brokerOrderId == "b-77")
        #expect(order.commandId == "c1")
        #expect(order.updatedAt != nil)

        // 404: unknown, or another instance's.
        stub.respond(status: 404, json: #"{"detail": "Signal not found: zz"}"#)
        await #expect(throws: ApiError.self) { try await SwingRepository(client: stub.client).signal("swing-paper", "zz") }
        do {
            _ = try await SwingRepository(client: stub.client).signal("swing-paper", "zz")
        } catch let error as ApiError {
            #expect(error.statusCode == 404)
        }
    }

    @Test func aListRowWithoutAnOrderBlockReadsNone() {
        #expect(SwingSignal(json: ["id": "a1", "status": "pending"]).order == nil)
        #expect(SwingSignal(json: ["id": "a1", "status": "pending", "order": nil]).order == nil)
        #expect(SwingSignal(json: ["id": "a1", "status": "pending", "order": "junk"]).order == nil)
        let notSent = SwingSignal(json: ["id": "a1", "status": "pending", "order": [
            "state": "not_sent", "waiting": false, "terminal": true, "reason": "  No live price for AAPL.  ",
        ]])
        #expect(notSent.order?.state == "not_sent")
        #expect(notSent.order?.terminal == true)
        #expect(notSent.order?.reason == "No live price for AAPL.")
    }

    @Test func recentSignalsReadsEveryStatusWithNoFilter() async throws {
        let stub = DataStub(json: encode(["signals": [
            ["id": "w1", "lane": "wheel", "symbol": "WDAY", "status": "rejected"],
            ["id": "w2", "lane": "wheel", "symbol": "QCOM", "status": "pending"],
            ["id": "", "status": "pending"],
            "junk",
        ]]))
        let rows = try await SwingRepository(client: stub.client).recentSignals("swing-paper")
        #expect(rows.map(\.id) == ["w1", "w2"])
        #expect(rows.map(\.status) == ["rejected", "pending"])
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/instances/swing-paper/swing/signals")
        #expect(stub.last?.queryItems == ["limit": "200"])
    }

    @Test func aPendingSignalWithAClaimWasReturnedByTheBroker() throws {
        // QCOM on swing-paper, 2026-10-02: the broker claimed it at 18:39:55
        // and put it back to pending a second later.
        let returned = SwingSignal(json: [
            "id": "a29ea0d7", "lane": "wheel", "symbol": "QCOM", "status": "pending",
            "decided_at": nil, "claimed_at": "2026-10-02T18:39:55.796582+00:00",
            "context": ["stock_price": 188.67, "otm_pct": 2.4],
        ])
        let claimed = try #require(returned.claimedAt)
        #expect(abs(claimed.timeIntervalSince(swingUTC(2026, 10, 2, 18, 39, 55)) - 0.796582) < 0.001)
        #expect(returned.returnedByBroker)
        #expect(returned.stockPrice == 188.67)
        #expect(returned.otmPct == 2.4)

        let fresh = SwingSignal(json: ["id": "x", "status": "pending"])
        #expect(fresh.claimedAt == nil)
        #expect(!fresh.returnedByBroker)
        #expect(fresh.stockPrice == nil)
        let failed = SwingSignal(json: ["id": "u", "status": "failed", "claimed_at": "2026-10-01T15:11:26+00:00"])
        #expect(!failed.returnedByBroker)
    }
}

nonisolated extension URLRequest {
    /// The raw body as UTF-8 text (streamed bodies included).
    var bodyBytes: String {
        guard let httpBody else { return "" }
        return String(decoding: httpBody, as: UTF8.self)
    }
}
