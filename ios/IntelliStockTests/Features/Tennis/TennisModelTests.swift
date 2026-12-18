import Foundation
import Testing
@testable import IntelliStock

/// The Tennis screen's model: health first, then the selected view's data
/// and the instances that sit above every view; a 404 from /tennis/health is
/// the calm switched-off state; the tour filter reaches every forecast
/// request; the forecast views mark the matches the picked instance bet on;
/// the poller waits 30 s and pauses in the background.
@MainActor
@Suite struct TennisModelTests {
    /// A stub answering every tennis path; `health` overrides /tennis/health
    /// and `instances` /tennis/instances.
    private func routedStub(
        health: (Int, String) = (200, TennisFixtures.health),
        instances: (Int, String) = (200, TennisTradingFixtures.instances),
        book: (Int, String) = (200, TennisTradingFixtures.book),
        slowUpcoming: Bool = false
    ) -> DataStub {
        let stub = DataStub()
        stub.handler = { request in
            switch request.path {
            case "/tennis/health":
                return health
            case "/tennis/forecasts":
                if slowUpcoming, request.queryItems["when"] == "upcoming" { Thread.sleep(forTimeInterval: 0.3) }
                return (200, TennisFixtures.page)
            case "/tennis/metrics":
                return (200, TennisFixtures.metrics)
            case "/tennis/strategies":
                return (200, TennisTradingFixtures.strategies)
            case "/tennis/instances":
                return instances
            case "/tennis/instances/t1/trades":
                return book
            default:
                return (404, TennisFixtures.notFound)
            }
        }
        return stub
    }

    private func make(_ stub: DataStub) -> TennisModel {
        let client = stub.client
        return TennisModel(repository: { TennisRepository(client: client) })
    }

    private func snapshot(_ model: TennisModel) -> TennisSnapshot? {
        if case .on(let s)? = model.state.value { return s }
        return nil
    }

    /// The latest request to `path`: the instances load beside each view,
    /// so the order of the requests after health is not fixed.
    private func last(_ stub: DataStub, _ path: String) -> URLRequest? {
        stub.requests.last { $0.path == path }
    }

    @Test func startsOnUpcomingForBothToursAndRefreshesEveryThirtySeconds() {
        let model = make(routedStub())
        #expect(model.tab == .upcoming)
        #expect(model.tour == .both)
        #expect(model.state.isLoading)
        #expect(TennisModel.interval == .seconds(30))
        #expect(TennisTab.allCases.map(\.label) == ["Upcoming", "Results", "Bets", "Model quality"])
        #expect(TennisTour.allCases.map(\.label) == ["Both", "ATP", "WTA"])
    }

    /// The instances sit above every view, so each refresh reads them
    /// beside the view's own data, then the first instance's bets to mark
    /// the matches it bet on.
    @Test func aRefreshReadsHealthThenTheUpcomingPageAndTheInstances() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.refreshNow()
        #expect(stub.requests.first?.path == "/tennis/health")
        #expect(stub.requests.count == 5)
        #expect(Set(stub.requests.dropFirst().map(\.path)) == [
            "/tennis/forecasts", "/tennis/strategies", "/tennis/instances", "/tennis/instances/t1/trades",
        ])
        #expect(stub.requests.last?.path == "/tennis/instances/t1/trades")
        #expect(last(stub, "/tennis/forecasts")?.queryItems == ["when": "upcoming", "limit": "50", "offset": "0"])
        let s = try #require(snapshot(model))
        #expect(s.tab == .upcoming)
        #expect(s.tour == .both)
        #expect(s.health.champion == "tennis-2026-12-01")
        #expect(s.page?.rows.count == 2)
        #expect(s.metrics == nil)
        #expect(s.trading?.instances.map(\.id) == ["t1", "t2"])
        #expect(s.tradingError == nil)
        // Only Bets shows an instance's book; the forecasts only mark its bets.
        #expect(s.book == nil)
        #expect(s.betMarks == TennisBetMarks(instance: "Underdogs", fixtureKeys: ["atp:finals:sinner-alcaraz", "wta:brisbane:cole-diaz"]))
    }

    /// An instance with no bets has nothing to mark: its book is not read.
    @Test func anInstanceWithNoBetsMarksNothing() async throws {
        let stub = routedStub(instances: (200, #"{"instances": [\#(TennisTradingFixtures.fresh)]}"#))
        let model = make(stub)
        await model.refreshNow()
        #expect(!stub.requests.contains { $0.path.hasSuffix("/trades") })
        #expect(try #require(snapshot(model)).betMarks == TennisBetMarks(instance: "New", fixtureKeys: []))
    }

    /// The marks are a nicety: a book that fails leaves the forecasts on screen.
    @Test func aFailedBookLeavesTheForecastsUnmarked() async throws {
        let stub = routedStub(book: (500, #"{"detail": "book down"}"#))
        let model = make(stub)
        await model.refreshNow()
        #expect(model.state.error == nil)
        let s = try #require(snapshot(model))
        #expect(s.page?.rows.count == 2)
        #expect(s.betMarks == nil)
    }

    /// The forecasts do not need the instances: a failed list is said in
    /// its own section and the view still loads.
    @Test func aFailedInstanceListLeavesTheForecastsOnScreen() async throws {
        let stub = routedStub(instances: (500, #"{"detail": "instances down"}"#))
        let model = make(stub)
        await model.refreshNow()
        #expect(model.state.error == nil)
        let s = try #require(snapshot(model))
        #expect(s.page?.rows.count == 2)
        #expect(s.trading == nil)
        #expect(s.tradingError == "instances down")
    }

    @Test func aMissingHealthRouteIsTheSwitchedOffStateNotAnError() async {
        let stub = routedStub(health: (404, TennisFixtures.notFound))
        let model = make(stub)
        await model.refreshNow()
        #expect(model.state.error == nil)
        guard case .switchedOff? = model.state.value else {
            Issue.record("expected the switched-off state, got \(String(describing: model.state.value))")
            return
        }
        // Nothing else is asked of a server with the switch off.
        #expect(stub.requests.map(\.path) == ["/tennis/health"])
    }

    @Test func otherHealthFailuresAreErrors() async {
        let stub = routedStub(health: (500, #"{"detail": "database down"}"#))
        let model = make(stub)
        await model.refreshNow()
        #expect(model.state.errorMessage == "database down")
        #expect(stub.requests.map(\.path) == ["/tennis/health"])
    }

    @Test func resultsReadTheResultsPage() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.setTab(.results)
        #expect(model.tab == .results)
        #expect(last(stub, "/tennis/forecasts")?.queryItems == ["when": "results", "limit": "50", "offset": "0"])
        #expect(try #require(snapshot(model)).tab == .results)
    }

    @Test func modelQualityReadsTheSixHourMetrics() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.setTab(.quality)
        #expect(stub.requests.first?.path == "/tennis/health")
        #expect(Set(stub.requests.dropFirst().map(\.path)) == ["/tennis/metrics", "/tennis/strategies", "/tennis/instances"])
        #expect(last(stub, "/tennis/metrics")?.queryItems == ["cohort": "h6"])
        let s = try #require(snapshot(model))
        #expect(s.metrics?.model.n == 40)
        #expect(s.page == nil)
    }

    @Test func theTourFilterReachesForecastsAndMetrics() async {
        let stub = routedStub()
        let model = make(stub)
        await model.setTour(.atp)
        #expect(model.tour == .atp)
        #expect(last(stub, "/tennis/forecasts")?.queryItems["tour"] == "atp")
        await model.setTab(.quality)
        #expect(last(stub, "/tennis/metrics")?.queryItems == ["cohort": "h6", "tour": "atp"])
        await model.setTour(.wta)
        #expect(last(stub, "/tennis/metrics")?.queryItems == ["cohort": "h6", "tour": "wta"])
        await model.setTour(.both)
        #expect(last(stub, "/tennis/metrics")?.queryItems == ["cohort": "h6"])
        // Instances bet by their own settings: the tour never reaches them.
        #expect(stub.requests.filter { $0.path == "/tennis/instances" }.allSatisfy { $0.queryItems.isEmpty })
    }

    @Test func theScreenKnowsWhichSelectionItsDataBelongsTo() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.refreshNow()
        #expect(stub.requests.count == 5)
        #expect(model.showsCurrentSelection)
        let content = try #require(model.state.value)
        #expect(content.matches(tab: .upcoming, tour: .both))
        // Only Bets depends on the picked instance.
        #expect(content.matches(tab: .upcoming, tour: .both, instance: "t2"))
        #expect(!content.matches(tab: .results, tour: .both))
        #expect(!content.matches(tab: .upcoming, tour: .atp))
        #expect(TennisContent.switchedOff.matches(tab: .quality, tour: .wta))
    }

    /// A slow answer for the old view must not replace the new one.
    @Test func anAnswerForAnEarlierSelectionIsDropped() async throws {
        let stub = routedStub(slowUpcoming: true)
        let model = make(stub)
        let first = Task { await model.refreshNow() }
        #expect(await eventually { stub.requests.contains { $0.queryItems["when"] == "upcoming" } })
        await model.setTab(.results)
        await first.value
        #expect(model.tab == .results)
        #expect(try #require(snapshot(model)).tab == .results)
    }

    @Test func pollWaitsThirtySecondsAndPausesInTheBackground() async {
        let stub = routedStub()
        let model = make(stub)
        let clock = ManualClock()
        let lifecycle = AppLifecycle()
        let poll = Task { await model.poll(lifecycle: lifecycle, sleep: clock.sleep) }

        #expect(await eventually { model.state.value != nil && clock.pendingCount == 1 })
        #expect(clock.requested == [.seconds(30)])
        #expect(stub.requests.count == 5)

        lifecycle.handle(.background)
        #expect(await eventually { clock.pendingCount == 0 })
        await clock.advance(by: .seconds(600))
        #expect(stub.requests.count == 5)

        lifecycle.handle(.active)
        await clock.advance(by: .seconds(30))
        #expect(await eventually { stub.requests.count == 10 })

        poll.cancel()
        await poll.value
    }
}
