import Foundation
import Testing
@testable import IntelliStock

/// The instances' state: the Tennis screen lists them above every view, and
/// Bets shows the picked one's bets and skips; Start / Stop / Delete reload
/// it; one instance's screen loads its bets and skips; the form sheet loads
/// the demo accounts and creates or saves.
@MainActor
@Suite struct TennisTradingModelTests {
    /// A stub answering every path the instances use; `write` answers the
    /// start, stop, delete, create and edit routes.
    private func routedStub(
        write: (Int, String) = (200, #"{"ok": true}"#),
        book: (Int, String) = (200, TennisTradingFixtures.book),
        instances: String = TennisTradingFixtures.instances
    ) -> DataStub {
        let stub = DataStub()
        stub.handler = { request in
            switch (request.method, request.path) {
            case ("GET", "/tennis/health"): return (200, TennisFixtures.health)
            case ("GET", "/tennis/forecasts"): return (200, TennisFixtures.page)
            case ("GET", "/tennis/strategies"): return (200, TennisTradingFixtures.strategies)
            case ("GET", "/tennis/instances"): return (200, instances)
            case ("GET", "/tennis/instances/t1/trades"): return book
            case ("GET", "/tennis/instances/t2/trades"): return (200, TennisTradingFixtures.freshBook)
            case ("GET", "/tennis/instances/t1/equity"): return (200, TennisTradingFixtures.equity)
            case ("GET", "/brokerages/d1/kalshi/portfolio"): return (200, TennisTradingFixtures.kalshiPortfolio)
            case ("GET", "/brokerages/d1/kalshi/positions"): return (200, TennisTradingFixtures.kalshiPositions)
            case ("GET", "/brokerages"): return (200, TennisTradingFixtures.brokerages)
            case ("POST", "/tennis/instances"): return write.0 == 200 ? (200, TennisTradingFixtures.created) : write
            case ("GET", _): return (404, TennisFixtures.notFound)
            default: return write
            }
        }
        return stub
    }

    private func screen(_ stub: DataStub) -> TennisModel {
        let client = stub.client
        return TennisModel(repository: { TennisRepository(client: client) })
    }

    private func trading(_ model: TennisModel) -> TennisTradingList? {
        if case .on(let s)? = model.state.value { return s.trading }
        return nil
    }

    private func book(_ model: TennisModel) -> TennisInstanceBook? {
        if case .on(let s)? = model.state.value { return s.book }
        return nil
    }

    private func extras(_ model: TennisModel) -> TennisInstanceExtras? {
        if case .on(let s)? = model.state.value { return s.extras }
        return nil
    }

    // MARK: The list and Bets

    /// The web page calls the view Bets: the picked instance's bets.
    @Test func betsIsTheThirdView() {
        #expect(TennisTab.allCases == [.upcoming, .results, .trading, .quality])
        #expect(TennisTab.trading.label == "Bets")
    }

    /// Until one is picked, Bets shows the first instance's, as the web page
    /// does, with its value over time and its demo account for the hero.
    @Test func betsReadsTheInstancesThenTheFirstInstancesBets() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.setTab(.trading)
        #expect(stub.requests.first?.path == "/tennis/health")
        #expect(Set(stub.requests.dropFirst().prefix(2).map(\.path)) == ["/tennis/strategies", "/tennis/instances"])
        #expect(Set(stub.requests.dropFirst(3).map(\.path)) == [
            "/tennis/instances/t1/trades", "/tennis/instances/t1/equity",
            "/brokerages/d1/kalshi/portfolio", "/brokerages/d1/kalshi/positions",
        ])
        #expect(extras(model)?.equity?.points.count == 2)
        #expect(extras(model)?.demo == TennisDemoBalance(value: 1001.4, cash: 1000.83, positions: 1))
        // The tour filter does not apply to instances.
        #expect(stub.requests.allSatisfy { $0.queryItems.isEmpty })
        let list = try #require(trading(model))
        #expect(list.instances.map(\.id) == ["t1", "t2"])
        #expect(list.strategies.presets.count == 3)
        #expect(book(model)?.instance.id == "t1")
        #expect(book(model)?.trades.count == 3)
        #expect(model.selectedInstance == "t1")
        #expect(model.showsCurrentSelection)
    }

    /// Tapping an instance on any view opens Bets on its bets and skips.
    @Test func tappingAnInstanceOpensItsBets() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.refreshNow()
        #expect(model.tab == .upcoming)
        // Upcoming reads only the first instance's bets, to mark its matches.
        #expect(stub.requests.filter { $0.path.hasSuffix("/trades") }.map(\.path) == ["/tennis/instances/t1/trades"])

        let before = stub.requests.count
        await model.showBets("t2")
        #expect(model.tab == .trading)
        #expect(stub.requests.dropFirst(before).contains { $0.path == "/tennis/instances/t2/trades" })
        // A paper-only instance has no demo account to read.
        #expect(!stub.requests.dropFirst(before).contains { $0.path.hasPrefix("/brokerages") })
        #expect(book(model)?.instance.id == "t2")
        #expect(book(model)?.trades.isEmpty == true)
        #expect(model.selectedInstance == "t2")
        #expect(model.showsCurrentSelection)
        let content = try #require(model.state.value)
        #expect(content.matches(tab: .trading, tour: .both, instance: "t2"))
        #expect(!content.matches(tab: .trading, tour: .both, instance: "t1"))
    }

    /// A picked instance deleted since: Bets falls back to the first.
    @Test func aPickedInstanceThatIsGoneFallsBackToTheFirst() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.showBets("t9")
        #expect(stub.requests.contains { $0.path == "/tennis/instances/t1/trades" })
        #expect(!stub.requests.contains { $0.path == "/tennis/instances/t9/trades" })
        #expect(book(model)?.instance.id == "t1")
        #expect(model.selectedInstance == "t1")
    }

    @Test func betsWithNoInstancesReadsNoBook() async throws {
        let stub = routedStub(instances: TennisTradingFixtures.noInstances)
        let model = screen(stub)
        await model.setTab(.trading)
        #expect(!stub.requests.contains { $0.path.hasSuffix("/trades") })
        #expect(trading(model)?.instances.isEmpty == true)
        #expect(book(model) == nil)
        #expect(model.selectedInstance == nil)
    }

    @Test func aFailedBookIsAnError() async {
        let stub = routedStub(book: (500, #"{"detail": "book down"}"#))
        let model = screen(stub)
        await model.setTab(.trading)
        #expect(model.state.errorMessage == "book down")
    }

    @Test func betsOnAServerWithTennisOffIsTheSwitchedOffState() async {
        let stub = DataStub(status: 404, json: TennisFixtures.notFound)
        let model = screen(stub)
        await model.setTab(.trading)
        guard case .switchedOff? = model.state.value else {
            Issue.record("expected the switched-off state")
            return
        }
        #expect(stub.requests.map(\.path) == ["/tennis/health"])
    }

    @Test func stopThenReload() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.setTab(.trading)
        let t1 = try #require(trading(model)?.instances.first)
        let before = stub.requests.count

        let message = await model.startStop(t1)
        #expect(message == nil)
        let after = Array(stub.requests.dropFirst(before))
        #expect(after.first?.method == "POST")
        #expect(after.first?.path == "/instances/t1/stop")
        #expect(after.dropFirst().map(\.path).contains("/tennis/instances"))
        #expect(!model.busy)
    }

    @Test func startAStoppedInstance() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.setTab(.trading)
        let t2 = try #require(trading(model)?.instances.last)
        _ = await model.startStop(t2)
        #expect(stub.requests.contains { $0.method == "POST" && $0.path == "/instances/t2/start" })
    }

    @Test func aRefusedStartSaysWhy() async throws {
        let stub = routedStub(write: (409, #"{"detail": "another instance holds the demo account"}"#))
        let model = screen(stub)
        await model.setTab(.trading)
        let t2 = try #require(trading(model)?.instances.last)
        let message = await model.startStop(t2)
        #expect(message == "another instance holds the demo account")
        #expect(!model.busy)
    }

    @Test func deleteForcesThenReloads() async throws {
        let stub = routedStub()
        let model = screen(stub)
        await model.setTab(.trading)
        let before = stub.requests.count
        try await model.delete("t2")
        let after = Array(stub.requests.dropFirst(before))
        #expect(after.first?.method == "DELETE")
        #expect(after.first?.path == "/instances/t2")
        #expect(after.first?.queryItems == ["force": "true"])
        #expect(after.dropFirst().map(\.path).contains("/tennis/instances"))
    }

    @Test func aFailedDeleteThrows() async throws {
        let stub = routedStub(write: (500, #"{"detail": "boom"}"#))
        let model = screen(stub)
        await model.setTab(.trading)
        await #expect(throws: ApiError(message: "boom", statusCode: 500)) {
            try await model.delete("t2")
        }
        #expect(!model.busy)
    }

    // MARK: One instance

    private func detail(_ stub: DataStub, id: String = "t1") -> TennisInstanceModel {
        let client = stub.client
        return TennisInstanceModel(instanceId: id, repository: { TennisTradingRepository(client: client) })
    }

    @Test func anInstanceLoadsItsBookAndTheStrategies() async throws {
        let stub = routedStub()
        let model = detail(stub)
        #expect(model.state.isLoading)
        #expect(TennisInstanceModel.interval == .seconds(30))
        await model.refreshNow()
        #expect(Set(stub.requests.map(\.path)) == [
            "/tennis/instances/t1/trades", "/tennis/strategies", "/tennis/instances/t1/equity",
            "/brokerages/d1/kalshi/portfolio", "/brokerages/d1/kalshi/positions",
        ])
        let loaded = try #require(model.state.value)
        #expect(loaded.book.trades.count == 3)
        #expect(loaded.extras.equity?.points.count == 2)
        #expect(loaded.extras.demo?.positions == 1)
        #expect(loaded.strategies.presets.count == 3)
        #expect(loaded.book.instance.name == "Underdogs")
    }

    @Test func aFailedFirstLoadIsAnError() async {
        let stub = routedStub(book: (404, #"{"detail": "No such tennis instance"}"#))
        let model = detail(stub)
        await model.refreshNow()
        #expect(model.state.errorMessage == "No such tennis instance")
    }

    @Test func aFailedRefreshKeepsTheBookOnScreen() async throws {
        let stub = routedStub()
        let model = detail(stub)
        await model.refreshNow()
        stub.respond(status: 500, json: #"{"detail": "down"}"#)
        await model.refreshNow()
        #expect(model.state.value?.book.trades.count == 3)
    }

    @Test func theInstanceScreenStopsARunningInstance() async {
        let stub = routedStub()
        let model = detail(stub)
        await model.refreshNow()
        let message = await model.startStop()
        #expect(message == nil)
        #expect(stub.requests.contains { $0.method == "POST" && $0.path == "/instances/t1/stop" })
        #expect(stub.requests.last?.path != "/instances/t1/stop")
        #expect(!model.busy)
    }

    @Test func theInstanceScreenDeletes() async throws {
        let stub = routedStub()
        let model = detail(stub)
        await model.refreshNow()
        try await model.delete()
        #expect(stub.last?.method == "DELETE")
        #expect(stub.last?.path == "/instances/t1")
        #expect(stub.last?.queryItems == ["force": "true"])
    }

    @Test func theInstanceScreenPollsEveryThirtySecondsAndPausesInTheBackground() async {
        let stub = routedStub()
        let model = detail(stub)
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

    // MARK: The form sheet

    private func form(_ stub: DataStub, editing: TennisTradingInstance? = nil) throws -> TennisInstanceFormModel {
        let client = stub.client
        return TennisInstanceFormModel(
            strategies: try TennisTradingFixtures.strategiesValue(),
            editing: editing,
            repository: { TennisTradingRepository(client: client) }
        )
    }

    @Test func theSheetOffersOnlyDemoAccounts() async throws {
        let stub = routedStub()
        let model = try form(stub)
        #expect(!model.isEdit)
        await model.start()
        #expect(stub.requests.map(\.path) == ["/brokerages"])
        #expect(model.accounts.map(\.id) == ["a", "d"])
        #expect(model.accountLabel == "None: paper only")
        model.form.brokerageId = "a"
        #expect(model.accountLabel == "Tennis demo")
    }

    @Test func aBrokerageListThatFailsLeavesPaperOnly() async throws {
        let stub = routedStub()
        stub.respond(status: 500, json: #"{"detail": "down"}"#)
        let model = try form(stub)
        await model.start()
        #expect(model.accounts.isEmpty)
        #expect(model.error == "")
    }

    @Test func thePresetsAboutTextFollowsThePick() throws {
        let model = try form(routedStub())
        #expect(model.presetLabel == "Edge, quarter Kelly")
        #expect(model.presetAbout.hasPrefix("Bet whenever the model beats the price by 4 points"))
        model.selectPreset("underdog-value")
        #expect(model.presetLabel == "Underdog value")
        #expect(model.form.kelly == "12.5")
        #expect(model.presetAbout.hasPrefix("Only back the model's underdog"))
    }

    @Test func anInvalidFormSendsNothing() async throws {
        let stub = routedStub()
        let model = try form(stub)
        let id = await model.submit()
        #expect(id == nil)
        #expect(model.error == "Name is required")
        #expect(stub.requests.isEmpty)
    }

    @Test func creatingPostsAndReturnsTheNewId() async throws {
        let stub = routedStub()
        let model = try form(stub)
        model.form.name = "Wide net"
        model.selectPreset("underdog-value")
        let id = await model.submit()
        #expect(id == "t9")
        #expect(stub.last?.method == "POST")
        #expect(stub.last?.path == "/tennis/instances")
        #expect(stub.last?.jsonBody["name"] == "Wide net")
        #expect(stub.last?.jsonBody["preset"] == "underdog-value")
        #expect(stub.last?.jsonBody["config"]["kelly_fraction"] == 0.125)
        #expect(!model.saving)
        #expect(model.error == "")
    }

    @Test func editingPatchesTheInstance() async throws {
        let stub = routedStub()
        let t1 = try #require(try TennisTradingFixtures.instancesValue().first)
        let model = try form(stub, editing: t1)
        #expect(model.isEdit)
        #expect(model.accountLabel == "Tennis demo")
        model.form.minEdge = "8"
        let id = await model.submit()
        #expect(id == "t1")
        #expect(stub.last?.method == "PATCH")
        #expect(stub.last?.path == "/tennis/instances/t1")
        #expect(stub.last?.jsonBody["config"]["min_edge"] == 0.08)
        #expect(stub.last?.jsonBody["brokerage_id"] == "d1")
    }

    @Test func aRefusedSaveShowsTheServersMessage() async throws {
        let stub = routedStub(write: (400, #"{"detail": "Name is taken"}"#))
        let model = try form(stub)
        model.form.name = "Underdogs"
        let id = await model.submit()
        #expect(id == nil)
        #expect(model.error == "Name is taken")
        #expect(!model.saving)
    }
}
