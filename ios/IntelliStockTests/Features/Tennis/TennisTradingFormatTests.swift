import Foundation
import Testing
@testable import IntelliStock

/// Paper trading's words and numbers, as pure functions of the API's rows
/// (the web page's `utils/tennisTrading.js`).
struct TennisTradingFormatTests {
    private func trade(_ fields: [String: JSON]) -> TennisTrade {
        var base: [String: JSON] = [
            "id": "trade:t1:f1", "a_name": "Alan Able", "b_name": "Bob Baker", "tournament": "Doha",
            "decided_at": "2026-12-20T04:10:00Z", "action": "buy", "status": "open", "side": "b",
            "price_cents": 42, "contracts": 71, "stake_cents": 2982, "fee_cents": 122, "edge": 0.0629,
            "demo": ["status": "resting", "order_id": "o1"],
        ]
        for (k, v) in fields { base[k] = v }
        return TennisTrade(json: .object(base))
    }

    private func instance(_ fields: [String: JSON]) -> TennisTradingInstance {
        var base: [String: JSON] = [
            "id": "t1", "name": "Underdogs", "running": true, "crashed": false, "preset": "underdog-value",
            "account": ["id": "d1", "name": "Tennis demo"],
            "summary": ["equity_cents": 100404, "pnl_cents": 404, "bets": 3, "settled": 2, "won": 1, "open": 1,
                        "skipped": 4, "roi": 0.0526],
        ]
        for (k, v) in fields { base[k] = v }
        return TennisTradingInstance(json: .object(base))
    }

    // MARK: Money

    @Test func dollarsFromCentsWithASignOnlyWhenAsked() {
        #expect(TennisTradingFormat.dollars(100404) == "$1,004.04")
        #expect(TennisTradingFormat.dollars(123456789) == "$1,234,567.89")
        #expect(TennisTradingFormat.dollars(5) == "$0.05")
        #expect(TennisTradingFormat.dollars(3180, signed: true) == "+$31.80")
        #expect(TennisTradingFormat.dollars(0, signed: true) == "$0.00")
        #expect(TennisTradingFormat.dollars(nil) == "—")
    }

    /// A loss always carries the minus sign (U+2212), signed or not.
    @Test func lossesUseTheMinusSign() {
        #expect(TennisTradingFormat.dollars(-2776, signed: true) == "\u{2212}$27.76")
        #expect(TennisTradingFormat.dollars(-2776) == "\u{2212}$27.76")
    }

    @Test func moneyTones() {
        #expect(TennisMoneyTone(cents: 404) == .gain)
        #expect(TennisMoneyTone(cents: -1) == .loss)
        #expect(TennisMoneyTone(cents: 0) == .flat)
        #expect(TennisMoneyTone(cents: nil) == .flat)
    }

    // MARK: Instance rows

    @Test func anInstanceRowSummarisesOneInstance() throws {
        let strategies = try TennisTradingFixtures.strategiesValue()
        let row = TennisInstanceRow(instance([:]), strategies: strategies)
        #expect(row == TennisInstanceRow(
            id: "t1", name: "Underdogs", strategy: "Underdog value", status: .running, account: "Tennis demo",
            value: "$1,004.04", profit: "+$4.04", profitTone: .gain, record: "1 won, 1 lost, 1 open", roi: "5.3%",
            running: true
        ))
    }

    @Test func aNewInstanceWithNoAccountIsPaperOnly() {
        let row = TennisInstanceRow(instance([
            "running": false, "preset": .null, "account": .null,
            "summary": ["equity_cents": 100000, "pnl_cents": 0, "bets": 0, "settled": 0, "won": 0, "open": 0, "roi": .null],
        ]), strategies: nil)
        #expect(row.account == "Paper only")
        #expect(row.record == "No bets yet")
        #expect(row.strategy == "Custom")
        #expect(row.status == .stopped)
        #expect(row.profit == "$0.00")
        #expect(row.profitTone == .flat)
        #expect(row.roi == "—")
        #expect(!row.running)
    }

    // MARK: Bets

    @Test func betsAreHeadedWithTheInstancesName() {
        #expect(TennisTradingFormat.betsTitle("Underdogs") == "Underdogs: bets and skips")
    }

    /// The note under Bets' heading, and the demo account's problem when it has one.
    @Test func theBetsNoteSaysWhenTheDemoAccountHasAProblem() {
        #expect(TennisTradingFormat.betsNote(instance([:])) == TennisTradingFormat.bookNote)
        #expect(
            TennisTradingFormat.betsNote(instance(["health": ["error": "demo login failed"]]))
                == "Newest first. Profit counts the paper bet at the real Kalshi price, less Kalshi's fee · Demo account problem: demo login failed"
        )
    }

    @Test func aPresetTheServerNoLongerListsReadsAsCustom() throws {
        let row = TennisInstanceRow(instance(["preset": "retired"]), strategies: try TennisTradingFixtures.strategiesValue())
        #expect(row.strategy == "Custom")
    }

    @Test func aLossIsRed() {
        let row = TennisInstanceRow(instance(["summary": ["equity_cents": 97224, "pnl_cents": -2776, "bets": 1, "settled": 1, "won": 0, "open": 0]]), strategies: nil)
        #expect(row.profit == "\u{2212}$27.76")
        #expect(row.profitTone == .loss)
        #expect(row.record == "0 won, 1 lost, 0 open")
    }

    @Test func crashedOutranksRunning() {
        #expect(TennisInstanceStatus(instance(["crashed": true, "running": true])) == .crashed)
        #expect(TennisInstanceStatus(instance(["crashed": false, "running": true])) == .running)
        #expect(TennisInstanceStatus(instance(["crashed": false, "running": false])) == .stopped)
    }

    @Test func statusWordsAndDots() {
        #expect(TennisInstanceStatus.running.label == "Running")
        #expect(TennisInstanceStatus.running.tone == .live)
        #expect(TennisInstanceStatus.stopped.label == "Stopped")
        #expect(TennisInstanceStatus.stopped.tone == .off)
        #expect(TennisInstanceStatus.crashed.label == "Crashed")
        #expect(TennisInstanceStatus.crashed.tone == .error)
    }

    // MARK: Trade rows

    @Test func anOpenBet() {
        let row = TennisTradeRow(trade(["status": "open"]))
        #expect(row.match == "Alan Able v Bob Baker")
        #expect(row.tournament == "Doha")
        #expect(row.decision == "Bought Bob Baker: 71 at 42¢")
        #expect(row.isBet)
        #expect(row.edge == "6.3%")
        #expect(row.stake == "$29.82")
        #expect(row.demo == "Order resting")
        #expect(row.result == "Open")
        #expect(row.resultTone == .flat)
    }

    @Test func aBetOnPlayerANamesA() {
        #expect(TennisTradeRow(trade(["side": "a"])).decision == "Bought Alan Able: 71 at 42¢")
    }

    @Test func settledBetsSayWonOrLostWithTheProfit() {
        let won = TennisTradeRow(trade(["status": "settled", "won": true, "pnl_cents": 3996,
                                        "demo": ["status": "resting", "closed": true, "filled": 30]]))
        #expect(won.result == "Won +$39.96")
        #expect(won.resultTone == .gain)
        #expect(won.demo == "Filled 30 of 71")

        let lost = TennisTradeRow(trade(["status": "settled", "won": false, "pnl_cents": -3104,
                                         "demo": ["status": "rejected", "error": "x"]]))
        #expect(lost.result == "Lost \u{2212}$31.04")
        #expect(lost.resultTone == .loss)
        #expect(lost.demo == "Order refused")
    }

    @Test func aVoidMatchReturnsTheStake() {
        let row = TennisTradeRow(trade(["status": "void", "demo": ["status": "no_account"]]))
        #expect(row.result == "Void, stake returned")
        #expect(row.resultTone == .flat)
        #expect(row.demo == "Paper only")
    }

    @Test func aSkipSaysWhyAndShowsNoStake() {
        let row = TennisTradeRow(trade(["action": "skip", "status": "skipped", "reason": "no_edge", "edge": 0.0332,
                                        "side": .null, "price_cents": .null, "contracts": .null, "stake_cents": .null,
                                        "demo": .null]))
        #expect(row.decision == "No bet: the price was too close to the model")
        #expect(!row.isBet)
        #expect(row.edge == "3.3%")
        #expect(row.stake == nil)
        #expect(row.demo == nil)
        #expect(row.result == nil)
    }

    @Test func missingNamesAndNumbersFallBack() {
        let row = TennisTradeRow(TennisTrade(json: ["id": "x", "action": "skip", "reason": "mystery"]))
        #expect(row.match == "Player A v Player B")
        #expect(row.tournament == nil)
        #expect(row.decided == nil)
        #expect(row.edge == nil)
        #expect(row.decision == "No bet: mystery")
    }

    @Test func theDecisionTimeIsTheUtcStampInLocalTime() {
        let row = TennisTradeRow(trade([:]))
        #expect(row.decided == TennisFormat.when("2026-12-20T04:10:00Z"))
    }

    @Test(arguments: [
        ("no_edge", "the price was too close to the model"),
        ("outside_strategy", "outside this strategy's rules"),
        ("no_price", "no usable Kalshi price before the start"),
        ("too_small", "the stake would not buy one contract"),
        ("no_forecast", "no forecast was issued"),
        ("mystery", "mystery"),
    ])
    func skipReasonsInPlainWords(reason: String, text: String) {
        #expect(TennisTradingFormat.skipReason(reason) == text)
        #expect(TennisTradeRow(trade(["action": "skip", "reason": .string(reason)])).decision == "No bet: \(text)")
    }

    @Test func aSkipWithNoReasonIsJustNoBet() {
        #expect(TennisTradeRow(trade(["action": "skip", "reason": .null])).decision == "No bet")
    }

    @Test(arguments: [
        ("no_account", "Paper only"),
        ("pending", "Sending"),
        ("rejected", "Order refused"),
        ("resting", "Order resting"),
        ("executed", "Order filled"),
        ("filled", "Order filled"),
        ("canceled", "Order cancelled"),
        ("expired", "Order expired"),
    ])
    func demoExchangeWords(status: String, text: String) {
        #expect(TennisTradeRow(trade(["demo": ["status": .string(status)]])).demo == text)
    }

    @Test func aClosedOrderSaysHowMuchFilledUnlessRefused() {
        #expect(TennisTradeRow(trade(["demo": ["status": "canceled", "closed": true]])).demo == "Filled 0 of 71")
        #expect(TennisTradeRow(trade(["demo": ["status": "rejected", "closed": true]])).demo == "Order refused")
        #expect(TennisTradeRow(trade(["demo": .null])).demo == nil)
        #expect(TennisTradeRow(trade(["demo": [:]])).demo == nil)
    }

    @Test func theAccountLineNamesTheDemoAccount() {
        #expect(TennisTradingFormat.accountLine(TennisTradingAccount(id: "d1", name: "Tennis demo")) == "Demo account: Tennis demo")
        #expect(TennisTradingFormat.accountLine(nil) == "Paper only")
        #expect(TennisTradingFormat.deleteTitle("Underdogs") == "Delete Underdogs?")
        #expect(TennisTradingFormat.deleteBody == "Its bets stay in the record but the instance is removed")
    }

    // MARK: Demo accounts

    @Test func onlyKalshiDemoAccountsCanBeLinked() {
        let accounts = [
            BrokerageAccount(id: "a", accountName: "Tennis demo", brokerageType: "kalshi", status: "active", kalshiEnvironment: "demo"),
            BrokerageAccount(id: "b", accountName: "Real money", brokerageType: "kalshi", status: "active", kalshiEnvironment: "live"),
            BrokerageAccount(id: "c", accountName: "Paper Test", brokerageType: "alpaca", status: "active", alpacaPaper: true),
            BrokerageAccount(id: "d", accountName: "", brokerageType: "kalshi", status: "active", kalshiEnvironment: "demo"),
        ]
        #expect(TennisDemoAccount.demoOnly(accounts) == [
            TennisDemoAccount(id: "a", name: "Tennis demo"),
            TennisDemoAccount(id: "d", name: "d"),
        ])
    }

    // MARK: Bet on

    @Test func betOnChoices() {
        #expect(TennisBetSide.allCases.map(\.rawValue) == ["any", "favorite", "underdog"])
        #expect(TennisBetSide.allCases.map(\.label) == ["Either player", "The model's favourite only", "The model's underdog only"])
    }

    // MARK: Sentences

    @Test func fixedSentences() {
        #expect(TennisTradingFormat.explainer == "Each instance bets on the forecasts by its own strategy, with paper money at the real Kalshi price. Orders only ever go to Kalshi's demo exchange")
        #expect(TennisTradingFormat.emptyList == "No tennis instances yet. Create one, pick a strategy and start it")
        #expect(TennisTradingFormat.emptyBook == "Nothing decided yet. A running instance decides each match once a Kalshi price is captured, in the seven hours before it starts")
    }

    /// No em dashes, emoji or exclamation marks in any sentence the feature shows.
    @Test func theWordingFollowsTheHouseStyle() {
        let sentences = [
            TennisTradingFormat.explainer, TennisTradingFormat.emptyList, TennisTradingFormat.emptyBook,
            TennisTradingFormat.bookNote, TennisTradingFormat.noDemoAccounts,
        ] + TennisBetSide.allCases.map(\.label)
        for s in sentences {
            #expect(!s.contains("—"), "\(s)")
            #expect(!s.contains("!"), "\(s)")
            #expect(s.unicodeScalars.allSatisfy { !$0.properties.isEmojiPresentation }, "\(s)")
        }
    }
}
