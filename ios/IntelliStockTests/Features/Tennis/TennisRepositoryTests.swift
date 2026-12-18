import Foundation
import Testing
@testable import IntelliStock

/// The tennis repository on the wire: GETs only, the paths and queries the
/// read-only API takes, and the shapes it answers with.
struct TennisRepositoryTests {
    @Test func healthDecodesTheWorkerAndTheChampion() async throws {
        let stub = DataStub(json: TennisFixtures.health)
        let health = try #require(try await TennisRepository(client: stub.client).health())
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/health")
        #expect(health.now == "2026-12-18T12:00:00Z")
        #expect(health.lastCycle == "2026-12-18T11:55:00Z")
        #expect(health.forecastsEnabled == true)
        #expect(health.champion == "tennis-2026-12-01")
        #expect(health.providers.map(\.name) == ["espn", "kalshi"])
        #expect(health.providers.map(\.ok) == [true, false])
        #expect(health.providers.last?.error == "timeout")
    }

    @Test func healthWithoutAWorkerRowDecodesAsNeverRun() async throws {
        let stub = DataStub(json: #"{"enabled": true, "now": "2026-12-18T12:00:00Z", "worker": {}, "champion": null}"#)
        let health = try #require(try await TennisRepository(client: stub.client).health())
        #expect(health.lastCycle == nil)
        #expect(health.forecastsEnabled == nil)
        #expect(health.providers.isEmpty)
        #expect(health.champion == nil)
    }

    /// TENNIS_ENABLED off: the routes are not mounted, so FastAPI answers 404.
    @Test func healthIsNilWhenTheServerHasNoTennisRoutes() async throws {
        let stub = DataStub(status: 404, json: TennisFixtures.notFound)
        #expect(try await TennisRepository(client: stub.client).health() == nil)
    }

    @Test func otherHealthFailuresStillThrow() async {
        let stub = DataStub(status: 500, json: #"{"detail": "boom"}"#)
        await #expect(throws: ApiError(message: "boom", statusCode: 500)) {
            _ = try await TennisRepository(client: stub.client).health()
        }
    }

    @Test func forecastsAskForTheFirstPageOfFiftyWithTheTour() async throws {
        let stub = DataStub(json: TennisFixtures.emptyPage)
        let repo = TennisRepository(client: stub.client)

        _ = try await repo.forecasts(.upcoming, tour: .both)
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/forecasts")
        #expect(stub.last?.queryItems == ["when": "upcoming", "limit": "50", "offset": "0"])

        _ = try await repo.forecasts(.results, tour: .atp)
        #expect(stub.last?.queryItems == ["when": "results", "limit": "50", "offset": "0", "tour": "atp"])

        _ = try await repo.forecasts(.upcoming, tour: .wta)
        #expect(stub.last?.queryItems == ["when": "upcoming", "limit": "50", "offset": "0", "tour": "wta"])
    }

    @Test func forecastsDecodeARowWithItsGradeAndQuotes() async throws {
        let stub = DataStub(json: TennisFixtures.page)
        let page = try await TennisRepository(client: stub.client).forecasts(.results, tour: .both)
        #expect(page.total == 2)
        #expect(page.nextOffset == nil)
        #expect(page.rows.count == 2)

        let row = try #require(page.rows.first)
        #expect(row.id == "f1")
        #expect(row.tour == "atp")
        #expect(row.tournament == "ATP Finals")
        #expect(row.surface == "Hard")
        #expect(row.aName == "Jannik Sinner")
        #expect(row.bName == "Carlos Alcaraz")
        #expect(row.scheduledStart == "2026-11-16T19:00:00Z")
        #expect(row.status == "issued")
        #expect(row.isSkipped == false)
        #expect(row.pA == 0.31)
        #expect(row.pRank == 0.55)
        #expect(row.pElo == 0.4)
        #expect(row.modelId == "tennis-2026-12-01")
        #expect(row.grade == TennisGrade(graded: true, correct: true, isFinal: false, excluded: nil))
        #expect(row.kalshi?.midA == 0.35)
        #expect(row.kalshi?.observedAt == "2026-11-16T12:58:00Z")
        #expect(row.polymarket == nil)

        let skip = page.rows[1]
        #expect(skip.isSkipped)
        #expect(skip.reason == "missing_rank")
        #expect(skip.pA == nil)
        #expect(skip.grade == nil)
        #expect(skip.kalshi == nil)
    }

    @Test func aPageWithMoreRowsCarriesTheNextOffset() async throws {
        let stub = DataStub(json: #"{"rows": [], "total": 120, "next_offset": 50}"#)
        let page = try await TennisRepository(client: stub.client).forecasts(.upcoming, tour: .both)
        #expect(page.total == 120)
        #expect(page.nextOffset == 50)
    }

    @Test func metricsAskForTheSixHourCohortWithTheTour() async throws {
        let stub = DataStub(json: TennisFixtures.metrics)
        let repo = TennisRepository(client: stub.client)

        _ = try await repo.metrics(tour: .both)
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/metrics")
        #expect(stub.last?.queryItems == ["cohort": "h6"])

        _ = try await repo.metrics(tour: .wta)
        #expect(stub.last?.queryItems == ["cohort": "h6", "tour": "wta"])
    }

    @Test func metricsDecodeScoresBandsAndTheVenueComparison() async throws {
        let stub = DataStub(json: TennisFixtures.metrics)
        let m = try await TennisRepository(client: stub.client).metrics(tour: .both)

        #expect(m.counts.issued == 45)
        #expect(m.counts.skipped == 7)
        #expect(m.counts.final == 36)
        #expect(m.counts.provisional == 4)
        #expect(m.counts.excluded == 2)
        #expect(m.counts.pending == 3)
        #expect(m.counts.skipReasons == [TennisSkipCount(reason: "missing_rank", n: 5), TennisSkipCount(reason: "started", n: 2)])

        #expect(m.model.n == 40)
        #expect(m.model.accuracy == 0.675)
        #expect(m.model.brier == 0.2114)
        #expect(m.model.logLoss == 0.6123)
        #expect(m.model.accuracyLow == 0.581)
        #expect(m.model.accuracyHigh == 0.764)
        #expect(m.ranking.accuracy == 0.625)
        #expect(m.elo.accuracy == 0.65)

        #expect(m.bands.map(\.minConfidence) == [0.5, 0.6, 0.7, 0.8, 0.9])
        #expect(m.bands.first?.n == 12)
        #expect(m.bands.first?.meanConfidence == 0.552)
        #expect(m.bands.first?.hitRate == 0.5833)
        #expect(m.bands.last?.meanConfidence == nil)

        let venues = try #require(m.forecastVenues)
        #expect(venues.graded == 40)
        #expect(venues.kalshi?.n == 12)
        #expect(venues.kalshi?.model.accuracy == 0.6667)
        #expect(venues.kalshi?.venue.accuracy == 0.5833)
        #expect(venues.polymarket?.n == 0)
        #expect(venues.polymarket?.model.accuracy == nil)
    }

    @Test func metricsToleratesNullsAndMissingBlocks() async throws {
        let stub = DataStub(json: #"{"counts": {}, "model": {"n": 0, "accuracy": null, "accuracy_ci": null}, "bands": [], "venues": {"forecast": null}}"#)
        let m = try await TennisRepository(client: stub.client).metrics(tour: .both)
        #expect(m.counts.issued == nil)
        #expect(m.counts.skipReasons.isEmpty)
        #expect(m.model.n == 0)
        #expect(m.model.accuracy == nil)
        #expect(m.model.accuracyLow == nil)
        #expect(m.ranking.accuracy == nil)
        #expect(m.bands.isEmpty)
        #expect(m.forecastVenues == nil)
    }

    /// Display only: nothing on this screen may change server state.
    @Test func everyRequestIsAGet() async throws {
        let stub = DataStub()
        stub.handler = { request in
            switch request.path {
            case "/tennis/health": (200, TennisFixtures.health)
            case "/tennis/metrics": (200, TennisFixtures.metrics)
            default: (200, TennisFixtures.page)
            }
        }
        let repo = TennisRepository(client: stub.client)
        _ = try await repo.health()
        _ = try await repo.forecasts(.upcoming, tour: .atp)
        _ = try await repo.forecasts(.results, tour: .both)
        _ = try await repo.metrics(tour: .wta)
        #expect(stub.requests.count == 4)
        #expect(stub.requests.allSatisfy { $0.method == "GET" && $0.httpBody == nil })
    }
}
