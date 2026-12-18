import Foundation
import Testing
@testable import IntelliStock

/// The Tennis screen's model: health first, then the selected view's data;
/// a 404 from /tennis/health is the calm switched-off state; the tour
/// filter reaches every request; the poller waits 60 s and pauses in the
/// background.
@MainActor
@Suite struct TennisModelTests {
    /// A stub answering every tennis path; `health` overrides /tennis/health.
    private func routedStub(health: (Int, String) = (200, TennisFixtures.health), slowUpcoming: Bool = false) -> DataStub {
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

    @Test func startsOnUpcomingForBothToursAndRefreshesEverySixtySeconds() {
        let model = make(routedStub())
        #expect(model.tab == .upcoming)
        #expect(model.tour == .both)
        #expect(model.state.isLoading)
        #expect(TennisModel.interval == .seconds(60))
        #expect(TennisTab.allCases.map(\.label) == ["Upcoming", "Results", "Paper trading", "Model quality"])
        #expect(TennisTour.allCases.map(\.label) == ["Both", "ATP", "WTA"])
    }

    @Test func aRefreshReadsHealthThenTheUpcomingPage() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.refreshNow()
        #expect(stub.requests.map(\.path) == ["/tennis/health", "/tennis/forecasts"])
        #expect(stub.requests.last?.queryItems == ["when": "upcoming", "limit": "50", "offset": "0"])
        let s = try #require(snapshot(model))
        #expect(s.tab == .upcoming)
        #expect(s.tour == .both)
        #expect(s.health.champion == "tennis-2026-12-01")
        #expect(s.page?.rows.count == 2)
        #expect(s.metrics == nil)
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
        #expect(stub.requests.last?.path == "/tennis/forecasts")
        #expect(stub.requests.last?.queryItems == ["when": "results", "limit": "50", "offset": "0"])
        #expect(try #require(snapshot(model)).tab == .results)
    }

    @Test func modelQualityReadsTheSixHourMetrics() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.setTab(.quality)
        #expect(stub.requests.map(\.path) == ["/tennis/health", "/tennis/metrics"])
        #expect(stub.requests.last?.queryItems == ["cohort": "h6"])
        let s = try #require(snapshot(model))
        #expect(s.metrics?.model.n == 40)
        #expect(s.page == nil)
    }

    @Test func theTourFilterReachesForecastsAndMetrics() async {
        let stub = routedStub()
        let model = make(stub)
        await model.setTour(.atp)
        #expect(model.tour == .atp)
        #expect(stub.requests.last?.queryItems["tour"] == "atp")
        await model.setTab(.quality)
        #expect(stub.requests.last?.path == "/tennis/metrics")
        #expect(stub.requests.last?.queryItems == ["cohort": "h6", "tour": "atp"])
        await model.setTour(.wta)
        #expect(stub.requests.last?.queryItems == ["cohort": "h6", "tour": "wta"])
        await model.setTour(.both)
        #expect(stub.requests.last?.queryItems == ["cohort": "h6"])
    }

    @Test func theScreenKnowsWhichSelectionItsDataBelongsTo() async throws {
        let stub = routedStub()
        let model = make(stub)
        await model.refreshNow()
        #expect(stub.requests.count == 2)
        #expect(model.showsCurrentSelection)
        let content = try #require(model.state.value)
        #expect(content.matches(tab: .upcoming, tour: .both))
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

    @Test func pollWaitsSixtySecondsAndPausesInTheBackground() async {
        let stub = routedStub()
        let model = make(stub)
        let clock = ManualClock()
        let lifecycle = AppLifecycle()
        let poll = Task { await model.poll(lifecycle: lifecycle, sleep: clock.sleep) }

        #expect(await eventually { model.state.value != nil && clock.pendingCount == 1 })
        #expect(clock.requested == [.seconds(60)])
        #expect(stub.requests.count == 2)

        lifecycle.handle(.background)
        #expect(await eventually { clock.pendingCount == 0 })
        await clock.advance(by: .seconds(600))
        #expect(stub.requests.count == 2)

        lifecycle.handle(.active)
        await clock.advance(by: .seconds(60))
        #expect(await eventually { stub.requests.count == 4 })

        poll.cancel()
        await poll.value
    }
}
