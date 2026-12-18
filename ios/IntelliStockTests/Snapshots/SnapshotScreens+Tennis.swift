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
            case "/tennis/instances/t1/trades": (200, Self.markedBook)
            case "/tennis/instances/t1/equity": (200, Self.equity)
            case "/brokerages/d1/kalshi/portfolio": (200, TennisTradingFixtures.kalshiPortfolio)
            case "/brokerages/d1/kalshi/positions": (200, TennisTradingFixtures.kalshiPositions)
            case "/brokerages": (200, TennisTradingFixtures.brokerages)
            default: SnapshotFixtures.respond(request)
            }
        }
        return env
    }

    /// The book with the live marks: a marked open bet, the fixture's open
    /// bet and settled win, and two skips.
    nonisolated static let markedBook: String = {
        let base = TennisTradingFixtures.book
        let trades = "\"trades\": ["
        return base
            .replacingOccurrences(of: #""summary": {"start_cents": 100000, "equity_cents": 100404"#, with: #""summary": {"cash_cents": 87920, "at_risk_cents": 12484, "unrealized_cents": -169, "marked_equity_cents": 100235, "avg_edge": 0.0712, "expected_cents": 1180, "start_cents": 100000, "equity_cents": 100404"#)
            .replacingOccurrences(of: trades, with: trades + TennisTradingFixtures.markedBet + ",")
            .replacingOccurrences(of: #""edge": 0.0332}"#, with: #""edge": 0.0332}, "# + TennisTradingFixtures.skipSample)
    }()

    /// A day of value points, oldest first.
    nonisolated static let equity: String = {
        let start = DartDateTime.tryParse("2026-12-17T12:00:00Z")!
        let values = [100000, 100000, 99950, 100120, 100380, 100210, 100404, 100290, 100340, 100235]
        let points = values.enumerated().map { i, v in
            #"{"t": "\#(ISO8601DateFormatter().string(from: start.addingTimeInterval(Double(i) * 7200)))", "equity_cents": \#(v)}"#
        }
        return #"{"start_cents": 100000, "points": [\#(points.joined(separator: ", "))]}"#
    }()

    @Test func forecasts() async throws {
        try await Snapshot.capture("tennis-forecasts", environment: Self.tennisServices()) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.tennis])
        }
    }

    /// Results: the grades, the edge against Kalshi and the bet marker.
    @Test func results() async throws {
        let env = Self.tennisServices()
        let page = try await env.services.tennisRepository.forecasts(.results, tour: .both)
        let marks = TennisBetMarks(instance: "Underdogs", fixtureKeys: ["atp:finals:sinner-alcaraz"])
        try await Snapshot.capture("tennis-results", environment: env, pages: 2) { services in
            NavigationStack {
                List { TennisMatchList(page: page, tab: .results, marks: marks) }
                    .dsList()
                    .navigationTitle("Tennis")
            }
            .environment(services)
        }
    }

    /// Model quality: the headline, the tables and the gaps.
    @Test func quality() async throws {
        let env = Self.tennisServices()
        let metrics = try await env.services.tennisRepository.metrics(tour: .both)
        try await Snapshot.capture("tennis-quality", environment: env, pages: 3) { services in
            NavigationStack {
                List { TennisQualitySections(quality: TennisQualityDisplay(metrics)) }
                    .dsList()
                    .navigationTitle("Tennis")
            }
            .environment(services)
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

    /// Bets: the list with the shown instance checked, then its hero, tiles,
    /// demo account, bets and skips.
    @Test func bets() async throws {
        let env = Self.tennisServices()
        let list = try await env.services.tennisRepository.trading.list()
        let book = try await env.services.tennisRepository.trading.book("t1")
        let extras = try await env.services.tennisRepository.trading.extras("t1", account: "d1")
        try await Snapshot.capture("tennis-bets", environment: env, pages: 4) { services in
            NavigationStack {
                List {
                    TennisTradingSections(list: list, busy: false, selected: "t1", onOpen: { _ in }, onNew: {}, onStartStop: { _ in }, onDelete: { _ in })
                    TennisBetsSection(book: book, extras: extras, onDetails: {})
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
