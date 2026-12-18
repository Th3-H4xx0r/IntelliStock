import Foundation
import Testing
@testable import IntelliStock

/// Tennis instances on the wire: the paths, methods and bodies the API
/// takes, the shapes it answers with, and the generic instance routes for
/// start, stop and delete.
struct TennisTradingRepositoryTests {
    private func repo(_ stub: DataStub) -> TennisTradingRepository { TennisTradingRepository(client: stub.client) }

    @Test func strategiesDecodePresetsOverTheDefaults() async throws {
        let stub = DataStub(json: TennisTradingFixtures.strategies)
        let s = try await repo(stub).strategies()
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/strategies")

        #expect(s.defaults == TennisStrategyConfig(
            bankrollDollars: 1000, minEdge: 0.04, kellyFraction: 0.25, maxStakeFrac: 0.05,
            minPriceCents: 1, maxPriceCents: 99, side: .any, minConfidence: 0.5, tours: ["atp", "wta"]
        ))
        #expect(s.presets.map(\.id) == ["edge-quarter-kelly", "underdog-value", "favourites"])
        #expect(s.presets.map(\.name) == ["Edge, quarter Kelly", "Underdog value", "Favourites only"])
        #expect(s.presets[1].about == "Only back the model's underdog, needing a 6-point edge. Smaller stakes: an eighth of Kelly.")
        // A preset's partial settings sit on top of the defaults.
        let underdog = s.presets[1].config
        #expect(underdog.side == .underdog)
        #expect(underdog.minEdge == 0.06)
        #expect(underdog.kellyFraction == 0.125)
        #expect(underdog.maxStakeFrac == 0.05)
        #expect(underdog.tours == ["atp", "wta"])
        #expect(s.presets[0].config == s.defaults)
        #expect(s.preset("favourites")?.config.minConfidence == 0.65)
        #expect(s.preset(nil) == nil)
        #expect(s.strategyName("underdog-value") == "Underdog value")
        #expect(s.strategyName(nil) == "Custom")
    }

    @Test func instancesDecodeEveryField() async throws {
        let stub = DataStub(json: TennisTradingFixtures.instances)
        let list = try await repo(stub).instances()
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/instances")
        #expect(list.map(\.id) == ["t1", "t2"])

        let t1 = list[0]
        #expect(t1.name == "Underdogs")
        #expect(t1.running)
        #expect(!t1.crashed)
        #expect(t1.preset == "underdog-value")
        #expect(t1.account == TennisTradingAccount(id: "d1", name: "Tennis demo"))
        #expect(t1.config.minEdge == 0.06)
        #expect(t1.config.minPriceCents == 5)
        #expect(t1.config.side == .underdog)
        #expect(t1.summary == TennisTradingSummary(
            startCents: 100000, equityCents: 100404, pnlCents: 404, bets: 3, settled: 2, won: 1, open: 1,
            skipped: 4, stakedCents: 7680, roi: 0.0526
        ))
        #expect(t1.lastCycle == "2026-12-20T04:10:00Z")
        #expect(t1.healthError == "demo login failed")

        let t2 = list[1]
        #expect(t2.preset == nil)
        #expect(t2.account == nil)
        #expect(t2.summary.roi == nil)
        #expect(t2.config.tours == ["atp"])
        #expect(t2.config.bankrollDollars == 500)
        #expect(t2.lastCycle == nil)
        #expect(t2.healthError == nil)
    }

    @Test func aBareInstanceDecodesWithSafeDefaults() async throws {
        let stub = DataStub(json: #"{"instances": [{"id": "t3", "name": "Bare"}]}"#)
        let bare = try #require(try await repo(stub).instances().first)
        #expect(bare.name == "Bare")
        #expect(!bare.running)
        #expect(!bare.crashed)
        #expect(bare.preset == nil)
        #expect(bare.account == nil)
        #expect(bare.config == .serverDefaults)
        #expect(bare.summary == TennisTradingSummary(
            startCents: nil, equityCents: nil, pnlCents: nil, bets: 0, settled: 0, won: 0, open: 0,
            skipped: 0, stakedCents: nil, roi: nil
        ))
        #expect(bare.healthError == nil)
    }

    @Test func anUnknownSideReadsAsEither() {
        #expect(TennisStrategyConfig(json: ["side": "both"]).side == .any)
        #expect(TennisStrategyConfig(json: ["tours": []]).tours == ["atp", "wta"])
    }

    @Test func listReadsStrategiesAndInstances() async throws {
        let stub = DataStub()
        stub.handler = { request in
            request.path == "/tennis/strategies" ? (200, TennisTradingFixtures.strategies) : (200, TennisTradingFixtures.instances)
        }
        let list = try await repo(stub).list()
        #expect(Set(stub.requests.map(\.path)) == ["/tennis/strategies", "/tennis/instances"])
        #expect(stub.requests.allSatisfy { $0.method == "GET" })
        #expect(list.instances.count == 2)
        #expect(list.strategies.presets.count == 3)
    }

    @Test func theBookDecodesBetsAndSkipsNewestFirst() async throws {
        let stub = DataStub(json: TennisTradingFixtures.book)
        let book = try await repo(stub).book("t1")
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/instances/t1/trades")
        #expect(book.instance.id == "t1")
        #expect(book.summary.equityCents == 100404)
        #expect(book.trades.map(\.id) == ["trade:t1:f3", "trade:t1:f2", "skip:t1:f1"])

        let open = book.trades[0]
        #expect(open.aName == "Alan Able")
        #expect(open.bName == "Bob Baker")
        #expect(open.tournament == "Doha")
        #expect(open.decidedAt == "2026-12-20T04:10:00Z")
        #expect(open.isBuy)
        #expect(open.status == "open")
        #expect(open.side == "b")
        #expect(open.priceCents == 42)
        #expect(open.contracts == 71)
        #expect(open.stakeCents == 2982)
        #expect(open.feeCents == 122)
        #expect(open.edge == 0.0629)
        #expect(open.won == nil)
        #expect(open.pnlCents == nil)
        #expect(open.demo == TennisDemoOrder(status: "resting", filled: nil, closed: false))

        let won = book.trades[1]
        #expect(won.won == true)
        #expect(won.pnlCents == 3996)
        #expect(won.demo == TennisDemoOrder(status: "executed", filled: 60, closed: true))

        let skip = book.trades[2]
        #expect(!skip.isBuy)
        #expect(skip.status == "skipped")
        #expect(skip.reason == "no_edge")
        #expect(skip.side == nil)
        #expect(skip.priceCents == nil)
        #expect(skip.contracts == nil)
        #expect(skip.stakeCents == nil)
        #expect(skip.demo == nil)
    }

    @Test func anEmptyBookDecodes() async throws {
        let stub = DataStub(json: #"{"instance": {"id": "t2", "name": "New"}, "summary": {}, "trades": []}"#)
        let book = try await repo(stub).book("t2")
        #expect(book.instance.name == "New")
        #expect(book.summary.bets == 0)
        #expect(book.trades.isEmpty)
    }

    @Test func createPostsTheBodyAndReturnsTheNewId() async throws {
        let stub = DataStub(json: TennisTradingFixtures.created)
        let draft = TennisInstanceDraft(name: "Wide net", preset: "wide-net", config: .serverDefaults, brokerageId: nil)
        let id = try await repo(stub).create(draft)
        #expect(id == "t9")
        #expect(stub.last?.method == "POST")
        #expect(stub.last?.path == "/tennis/instances")
        #expect(stub.last?.jsonBody == draft.json)
        #expect(stub.last?.jsonBody["brokerage_id"] == .null)
        #expect(stub.last?.jsonBody["config"]["min_edge"] == 0.04)
    }

    @Test func updatePatchesTheInstance() async throws {
        let stub = DataStub(json: #"{"ok": true, "id": "t1"}"#)
        let draft = TennisInstanceDraft(name: "Underdogs", preset: "underdog-value", config: .serverDefaults, brokerageId: "d1")
        try await repo(stub).update("t1", draft)
        #expect(stub.last?.method == "PATCH")
        #expect(stub.last?.path == "/tennis/instances/t1")
        #expect(stub.last?.jsonBody == draft.json)
        #expect(stub.last?.jsonBody["brokerage_id"] == "d1")
    }

    @Test func startStopAndDeleteUseTheGenericInstanceRoutes() async throws {
        let stub = DataStub(json: #"{"ok": true}"#)
        let r = repo(stub)
        try await r.start("t1")
        #expect(stub.last?.method == "POST")
        #expect(stub.last?.path == "/instances/t1/start")
        try await r.stop("t1")
        #expect(stub.last?.method == "POST")
        #expect(stub.last?.path == "/instances/t1/stop")
        try await r.delete("t1")
        #expect(stub.last?.method == "DELETE")
        #expect(stub.last?.path == "/instances/t1")
        #expect(stub.last?.queryItems == ["force": "true"])
    }

    @Test func demoAccountsComeFromTheBrokerageList() async throws {
        let stub = DataStub(json: TennisTradingFixtures.brokerages)
        let accounts = try await repo(stub).demoAccounts()
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/brokerages")
        #expect(accounts == [TennisDemoAccount(id: "a", name: "Tennis demo"), TennisDemoAccount(id: "d", name: "d")])
    }

    @Test func failuresCarryTheServersMessage() async {
        let stub = DataStub(status: 409, json: #"{"detail": "already running"}"#)
        await #expect(throws: ApiError(message: "already running", statusCode: 409)) {
            try await repo(stub).start("t1")
        }
    }

    @Test func theForecastRepositoryHandsOverItsClient() {
        let stub = DataStub()
        let client = stub.client
        #expect(TennisRepository(client: client).trading.client === client)
    }

    // MARK: Live marks, the value history and the demo account

    /// The fields the live marks added are read when the server sends them.
    @Test func theSummaryReadsTheLiveMarkFields() throws {
        let s = try TennisTradingFixtures.markedSummaryValue()
        #expect(s.cashCents == 82960)
        #expect(s.atRiskCents == 17040)
        #expect(s.unrealizedCents == -2131)
        #expect(s.markedEquityCents == 97869)
        #expect(s.winRate == nil)
        #expect(s.avgEdge == 0.0917)
        #expect(s.expectedCents == 1520)
    }

    /// An older server leaves every new field out: each reads as nil.
    @Test func anOlderSummaryLeavesTheNewFieldsNil() throws {
        let s = try TennisTradingFixtures.bookValue().summary
        #expect(s.cashCents == nil)
        #expect(s.atRiskCents == nil)
        #expect(s.unrealizedCents == nil)
        #expect(s.markedEquityCents == nil)
        #expect(s.winRate == nil)
        #expect(s.avgEdge == nil)
        #expect(s.expectedCents == nil)
        #expect(TennisTradingSummary(json: ["win_rate": 0.5]).winRate == 0.5)
    }

    @Test func aBetReadsItsLiveMark() throws {
        let t = try TennisTradingFixtures.markedBetValue()
        #expect(t.p == 0.8481586843659255)
        #expect(t.fixtureKey == "wta|213889|221354|739964")
        #expect(t.scheduledStart == "2026-12-18T10:30:00Z")
        #expect(t.markCents == 70.5)
        #expect(t.markAt == "2026-12-18T06:50:00Z")
        // Fractional cents round to the nearest cent.
        #expect(t.valueCents == 4865)
        #expect(t.unrealizedCents == -269)
        #expect(t.toWinCents == 1767)
        #expect(t.matchState == "open")
        #expect(t.settledAt == nil)
        #expect(t.demo == TennisDemoOrder(status: "resting", filled: nil, closed: false))
    }

    @Test func aBetFromAnOlderServerHasNoMark() throws {
        let t = try TennisTradingFixtures.bookValue().trades[0]
        #expect(t.p == 0.5)
        #expect(t.markCents == nil)
        #expect(t.markAt == nil)
        #expect(t.valueCents == nil)
        #expect(t.unrealizedCents == nil)
        #expect(t.toWinCents == nil)
        #expect(t.matchState == nil)
        #expect(TennisTrade(json: ["demo": ["status": "rejected", "error": "insufficient funds"]]).demo?.error == "insufficient funds")
    }

    @Test func theBookListsTheMatchesItBetOn() throws {
        let book = try TennisTradingFixtures.bookValue()
        // Skips are not bets.
        #expect(book.betFixtureKeys == ["atp:finals:sinner-alcaraz", "wta:brisbane:cole-diaz"])
    }

    @Test func theValueHistoryDecodesOldestFirst() async throws {
        let stub = DataStub(json: TennisTradingFixtures.equity)
        let equity = try await repo(stub).equity("t1")
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/tennis/instances/t1/equity")
        #expect(equity.startCents == 100000)
        #expect(equity.points.map(\.equityCents) == [99904, 99773])
        #expect(equity.points.map(\.at) == [
            DartDateTime.tryParse("2026-12-18T06:33:56Z")!,
            DartDateTime.tryParse("2026-12-18T07:00:51Z")!,
        ])
    }

    /// A point without a time or a value is left out; an empty history is empty.
    @Test func theValueHistoryDropsUnreadablePoints() {
        let equity = TennisEquity(json: ["points": [
            ["t": "2026-12-18T06:33:56Z", "equity_cents": 99904],
            ["t": "not a time", "equity_cents": 1],
            ["t": "2026-12-18T07:00:51Z"],
        ]])
        #expect(equity.startCents == nil)
        #expect(equity.points.map(\.equityCents) == [99904])
        #expect(TennisEquity(json: ["start_cents": 100000, "points": []]).points.isEmpty)
    }

    @Test func theDemoAccountReadsItsBalanceAndPositions() async throws {
        let stub = DataStub()
        stub.handler = { request in
            request.path.hasSuffix("/positions") ? (200, TennisTradingFixtures.kalshiPositions) : (200, TennisTradingFixtures.kalshiPortfolio)
        }
        let balance = try await repo(stub).demoBalance("d1")
        #expect(Set(stub.requests.map(\.path)) == ["/brokerages/d1/kalshi/portfolio", "/brokerages/d1/kalshi/positions"])
        #expect(stub.requests.allSatisfy { $0.method == "GET" })
        #expect(balance == TennisDemoBalance(value: 1001.4, cash: 1000.83, positions: 1))
    }

    /// The hero's extras load beside the book, and neither failure stops it:
    /// an older server has no value history, and a demo account can be down.
    @Test func extrasReadTheHistoryAndTheDemoAccount() async throws {
        let stub = DataStub()
        stub.handler = { request in
            switch request.path {
            case "/tennis/instances/t1/equity": (200, TennisTradingFixtures.equity)
            case "/brokerages/d1/kalshi/portfolio": (200, TennisTradingFixtures.kalshiPortfolio)
            case "/brokerages/d1/kalshi/positions": (200, TennisTradingFixtures.kalshiPositions)
            default: (404, TennisFixtures.notFound)
            }
        }
        let extras = try await repo(stub).extras("t1", account: "d1")
        #expect(extras.equity?.points.count == 2)
        #expect(extras.demo == TennisDemoBalance(value: 1001.4, cash: 1000.83, positions: 1))
        #expect(extras.demoError == nil)
    }

    @Test func extrasTolerateFailures() async throws {
        let stub = DataStub()
        stub.handler = { request in
            request.path.hasPrefix("/brokerages") ? (502, #"{"detail": "demo login failed"}"#) : (404, TennisFixtures.notFound)
        }
        let extras = try await repo(stub).extras("t1", account: "d1")
        #expect(extras.equity == nil)
        #expect(extras.demo == nil)
        #expect(extras.demoError == "demo login failed")
    }

    @Test func aPaperOnlyInstanceAsksForNoDemoAccount() async throws {
        let stub = DataStub(json: TennisTradingFixtures.equity)
        let extras = try await repo(stub).extras("t2", account: nil)
        #expect(stub.requests.map(\.path) == ["/tennis/instances/t2/equity"])
        #expect(extras.demo == nil)
        #expect(extras.demoError == nil)
    }
}
