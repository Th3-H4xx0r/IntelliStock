import SwiftUI
import Testing
import UIKit
@testable import IntelliStock

/// The Tennis screen's instances for the snapshot harness (see
/// SnapshotHarness.swift for how to run it): the forecast view with its four
/// view segments and the instances above it, the instance list, Bets, one
/// instance and the create sheet.
/// Every name starts `tennis-`, so `IS_SNAPSHOT_ONLY=tennis-` renders just
/// these.
@Suite(.serialized, .enabled(if: SnapshotConfig.isEnabled))
@MainActor
struct SnapshotScreensTennis {
    /// The shared stub with the tennis routes on top.
    static func tennisServices() -> (services: AppServices, stub: DataStub) {
        let env = Snapshot.makeServices()
        env.stub.handler = { request in
            switch request.path {
            case "/tennis/health": (200, TennisFixtures.health)
            case "/tennis/forecasts": (200, TennisFixtures.page)
            case "/tennis/metrics": (200, TennisFixtures.metrics)
            case "/tennis/strategies": (200, TennisTradingFixtures.strategies)
            case "/tennis/instances": (200, TennisTradingFixtures.instances)
            case "/tennis/instances/t1/trades": (200, TennisTradingFixtures.book)
            case "/brokerages": (200, TennisTradingFixtures.brokerages)
            default: SnapshotFixtures.respond(request)
            }
        }
        return env
    }

    @Test func forecasts() async throws {
        try await Snapshot.capture("tennis-forecasts", environment: Self.tennisServices()) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.tennis])
        }
    }

    @Test func instances() async throws {
        let env = Self.tennisServices()
        let list = try await env.services.tennisRepository.trading.list()
        try await Snapshot.capture("tennis-instances", environment: env) { services in
            NavigationStack {
                List {
                    TennisTradingSections(list: list, busy: false, onOpen: { _ in }, onNew: {}, onStartStop: { _ in }, onDelete: { _ in })
                }
                .dsList()
                .navigationTitle("Tennis")
            }
            .environment(services)
        }
    }

    @Test func emptyInstances() async throws {
        let env = Self.tennisServices()
        let strategies = try await env.services.tennisRepository.trading.strategies()
        try await Snapshot.capture("tennis-instances-empty", environment: env) { services in
            NavigationStack {
                List {
                    TennisTradingSections(
                        list: TennisTradingList(instances: [], strategies: strategies),
                        busy: false, onOpen: { _ in }, onNew: {}, onStartStop: { _ in }, onDelete: { _ in }
                    )
                }
                .dsList()
                .navigationTitle("Tennis")
            }
            .environment(services)
        }
    }

    /// Bets: the list with the shown instance checked, then its bets and skips.
    @Test func bets() async throws {
        let env = Self.tennisServices()
        let list = try await env.services.tennisRepository.trading.list()
        let book = try await env.services.tennisRepository.trading.book("t1")
        try await Snapshot.capture("tennis-bets", environment: env, pages: 2) { services in
            NavigationStack {
                List {
                    TennisTradingSections(list: list, busy: false, selected: "t1", onOpen: { _ in }, onNew: {}, onStartStop: { _ in }, onDelete: { _ in })
                    TennisBetsSection(book: book, onDetails: {})
                }
                .dsList()
                .navigationTitle("Tennis")
            }
            .environment(services)
        }
    }

    @Test func instance() async throws {
        try await Snapshot.capture("tennis-instance", environment: Self.tennisServices(), pages: 2) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.tennis, .tennisInstance("t1")])
        }
    }

    /// The bets and skips, scrolled to the end of the list.
    @Test func instanceBets() async throws {
        try await Snapshot.capture("tennis-instance-bets", environment: Self.tennisServices(), prepare: { window in
            guard let list = Snapshot.find(UICollectionView.self, in: window) else { return }
            let bottom = max(0, list.contentSize.height - list.bounds.height + list.adjustedContentInset.bottom)
            list.setContentOffset(CGPoint(x: 0, y: bottom), animated: false)
        }) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.tennis, .tennisInstance("t1")])
        }
    }

    @Test func instanceSheet() async throws {
        let env = Self.tennisServices()
        let strategies = try await env.services.tennisRepository.trading.strategies()
        try await Snapshot.capture("tennis-instance-sheet", environment: env, pages: 2) { services in
            SnapshotHost.sheet {
                TennisInstanceSheet(
                    request: TennisInstanceSheetRequest(strategies: strategies),
                    repository: { [services] in services.tennisRepository.trading },
                    onSaved: { _ in }
                )
                .environment(services)
            }
        }
    }
}
