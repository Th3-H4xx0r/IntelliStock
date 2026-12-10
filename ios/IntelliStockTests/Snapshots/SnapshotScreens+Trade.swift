import SwiftUI
import Testing
import UIKit
@testable import IntelliStock

/// The trade-detail screen over `TradeFixtures`, one PNG set per kind of
/// trade, for the snapshot harness (see SnapshotHarness.swift for how to run
/// it). Every name starts `trade-`, so `IS_SNAPSHOT_ONLY=trade-` renders
/// just these.
@Suite(.serialized, .enabled(if: SnapshotConfig.isEnabled))
@MainActor
struct SnapshotScreensTrade {
    /// `/brokerages/b1/trades/<name>` answers with the fixture of that name;
    /// everything else with the shared stub.
    static func tradeServices() -> (services: AppServices, stub: DataStub) {
        let env = Snapshot.makeServices()
        env.stub.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasPrefix("/brokerages/b1/trades/"), let name = path.split(separator: "/").last,
               let body = fixture(String(name)) {
                return (200, body)
            }
            return SnapshotFixtures.respond(request)
        }
        return env
    }

    nonisolated static func fixture(_ name: String) -> String? {
        switch name {
        case "closed": TradeFixtures.closedPutLoss
        case "option": optionOnly
        case "expired": TradeFixtures.expiredPut
        case "assigned": TradeFixtures.assignedPut
        case "open": TradeFixtures.openPut
        case "stock": TradeFixtures.stockLot
        case "unfilled": TradeFixtures.unfilledOrder
        case "incomplete": TradeFixtures.incompletePut
        case "unsupported": TradeFixtures.unsupported
        default: nil
        }
    }

    /// The closed put without its stock series, so the screen opens on the
    /// option's own chart.
    nonisolated static var optionOnly: String {
        let s = TradeFixtures.closedPutLoss
        guard let a = s.range(of: #""underlying": {"symbol": "ARES""#), let b = s.range(of: #""contract": {"#) else { return s }
        return s.replacingCharacters(in: a.lowerBound..<b.lowerBound, with: #""underlying": null, "#)
    }

    @Test(arguments: ["closed", "option", "expired", "assigned", "open", "stock", "unfilled", "incomplete", "unsupported"])
    func trade(_ name: String) async throws {
        try await Snapshot.capture("trade-\(name)", environment: Self.tradeServices(), pages: 4) { _ in
            NavigationStack {
                TradeDetailView(route: TradeRoute(brokerageId: "b1", orderId: name))
            }
        }
    }
}
