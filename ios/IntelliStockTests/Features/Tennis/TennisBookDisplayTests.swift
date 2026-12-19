import Foundation
import Testing
@testable import IntelliStock

/// How an instance is doing, as pure functions of the API's rows: the hero
/// (value, profit, the value-over-time series, the stat tiles), each bet
/// with its live price and profit, each skip in plain words, the forecast
/// rows' edge against Kalshi, and the gaps on Model quality.
struct TennisBookDisplayTests {
    private let minus = "\u{2212}"

    private func date(_ text: String) -> Date { DartDateTime.tryParse(text)! }

    private func trade(_ fields: [String: JSON]) -> TennisTrade {
        var base: [String: JSON] = [
            "id": "trade:t1:f1", "a_name": "Alan Able", "b_name": "Bob Baker", "tournament": "Doha",
            "decided_at": "2026-12-20T04:10:00Z", "action": "buy", "status": "open", "side": "b",
            "price_cents": 42, "contracts": 71, "stake_cents": 2982, "fee_cents": 122, "edge": 0.0629, "p": 0.5,
        ]
        for (k, v) in fields { base[k] = v }
        return TennisTrade(json: .object(base))
    }

    private func forecast(_ fields: [String: JSON]) -> TennisForecast {
        var base: [String: JSON] = [
            "id": "f1", "fixture_key": "k", "tour": "atp", "tournament": "ATP Finals", "surface": "Hard",
            "a_name": "Jannik Sinner", "b_name": "Carlos Alcaraz", "scheduled_start": "2026-11-16T19:00:00Z",
            "status": "issued", "p_a": 0.62,
            "quotes": ["kalshi": ["mid_a": 0.58, "observed_at": "2026-11-16T12:58:00Z"], "polymarket": .null],
        ]
        for (k, v) in fields { base[k] = v }
        return TennisForecast(json: .object(base))
    }

    // MARK: Signed figures

    @Test func percentagesCarryASignAndOneDecimal() {
        #expect(TennisSigned.pct(0.104).text == "+10.4%")
        #expect(TennisSigned.pct(-0.0213).text == "\(minus)2.1%")
        #expect(TennisSigned.pct(0).text == "0.0%")
        // What rounds to zero shows no sign.
        #expect(TennisSigned.pct(0.0004).text == "0.0%")
        #expect(TennisSigned.pct(-0.0004).text == "0.0%")
        #expect(TennisSigned.pct(nil).text == "—")
        #expect(TennisSigned.pct(.nan).text == "—")
    }

    @Test func signedFiguresCarryTheirColour() {
        #expect(TennisSigned.pct(0.104) == TennisSigned(text: "+10.4%", tone: .gain))
        #expect(TennisSigned.pct(-0.0213) == TennisSigned(text: "\(minus)2.1%", tone: .loss))
        #expect(TennisSigned.pct(-0.0004) == TennisSigned(text: "0.0%", tone: .flat))
        #expect(TennisSigned.pct(nil) == TennisSigned(text: "—", tone: .flat))
        #expect(TennisSigned.money(404) == TennisSigned(text: "+$4.04", tone: .gain))
        #expect(TennisSigned.money(-2776) == TennisSigned(text: "\(minus)$27.76", tone: .loss))
        #expect(TennisSigned.money(0) == TennisSigned(text: "$0.00", tone: .flat))
        #expect(TennisSigned.money(nil) == TennisSigned(text: "—", tone: .flat))
        #expect(TennisSigned.points(0.05) == TennisSigned(text: "+5.0 pts", tone: .gain))
        #expect(TennisSigned.points(-0.012) == TennisSigned(text: "\(minus)1.2 pts", tone: .loss))
        #expect(TennisSigned.points(nil) == TennisSigned(text: "—", tone: .flat))
    }

    @Test func pricesInCents() {
        #expect(TennisTradingFormat.cents(73) == "73¢")
        #expect(TennisTradingFormat.cents(58.5) == "58.5¢")
        #expect(TennisTradingFormat.cents(56.99999999999999) == "57¢")
        #expect(TennisTradingFormat.cents(nil) == "—")
        #expect(TennisSigned.cents(1.5) == TennisSigned(text: "+1.5¢", tone: .gain))
        #expect(TennisSigned.cents(-2.5) == TennisSigned(text: "\(minus)2.5¢", tone: .loss))
        #expect(TennisSigned.cents(70) == TennisSigned(text: "+70¢", tone: .gain))
        #expect(TennisSigned.cents(0.01) == TennisSigned(text: "0¢", tone: .flat))
    }

    @Test func theChangeSinceTheStartInDollarsAndPercent() {
        #expect(TennisTradingFormat.change(100404, from: 100000) == TennisSigned(text: "+$4.04 (+0.4%)", tone: .gain))
        #expect(TennisTradingFormat.change(97869, from: 100000) == TennisSigned(text: "\(minus)$21.31 (\(minus)2.1%)", tone: .loss))
        #expect(TennisTradingFormat.change(100000, from: 100000) == TennisSigned(text: "$0.00 (0.0%)", tone: .flat))
        #expect(TennisTradingFormat.change(500, from: 0) == TennisSigned(text: "+$5.00", tone: .gain))
        #expect(TennisTradingFormat.change(nil, from: 100000) == nil)
        #expect(TennisTradingFormat.change(100, from: nil) == nil)
    }

    @Test func dollarAmountsFromKalshi() {
        #expect(TennisTradingFormat.dollarAmount(1001.4) == "$1,001.40")
        #expect(TennisTradingFormat.dollarAmount(0.58) == "$0.58")
        #expect(TennisTradingFormat.dollarAmount(nil) == "—")
    }

    // MARK: The match

    @Test func whatTheMatchIsDoing() {
        let start = "2026-12-18T10:30:00Z"
        let before = date("2026-12-18T07:00:00Z"), after = date("2026-12-18T11:00:00Z")
        #expect(TennisMatchPhase(state: "open", start: start, now: before) == .notStarted)
        #expect(TennisMatchPhase(state: nil, start: start, now: before) == .notStarted)
        #expect(TennisMatchPhase(state: "live", start: start, now: after) == .live)
        #expect(TennisMatchPhase(state: "closed", start: start, now: after) == .finished)
        #expect(TennisMatchPhase(state: nil, start: start, settled: true, now: before) == .finished)
        #expect(TennisMatchPhase(state: "open", start: start, now: after) == .startPassed)
        #expect(TennisMatchPhase(state: nil, start: nil, now: after) == .notStarted)
        let all: [TennisMatchPhase] = [.notStarted, .live, .finished, .startPassed]
        #expect(all.map(\.label) == ["Not started", "Live", "Finished", "Start time passed"])
        #expect(all.map(\.tone) == [.off, .live, .neutral, .warn])
    }

    @Test(arguments: [
        ("no_edge", "The price was too close to the model"),
        ("outside_strategy", "Outside this strategy's rules"),
        ("no_kalshi_market", "Kalshi had no market for the match"),
        ("no_quote", "No usable Kalshi price"),
        ("stale_quote", "The Kalshi price was too old"),
        ("started", "The match had already started"),
        ("too_small", "The stake would not buy one contract"),
        ("no_forecast", "No forecast was issued"),
        ("mystery", "Mystery"),
    ])
    func skipReasonsAsSentences(reason: String, text: String) {
        #expect(TennisTradingFormat.skipSentence(reason) == text)
    }

    @Test func aSkipWithNoReason() {
        #expect(TennisTradingFormat.skipSentence(nil) == "No reason given")
        #expect(TennisTradingFormat.skipSentence("") == "No reason given")
    }

    // MARK: The hero

    @Test func theHeroLeadsWithTheValueAtTheLivePrice() throws {
        let hero = TennisHeroDisplay(summary: try TennisTradingFixtures.markedSummaryValue(), equity: try TennisTradingFixtures.equityValue())
        #expect(hero.valueCents == 97869)
        #expect(hero.value == "$978.69")
        #expect(hero.change == TennisSigned(text: "\(minus)$21.31 (\(minus)2.1%)", tone: .loss))
        #expect(hero.startNote == "Started with $1,000.00 of paper money")
        #expect(hero.tiles == [
            TennisStat(label: "Cash", value: "$829.60"),
            TennisStat(label: "At risk", value: "$170.40", footnote: "4 open bets"),
            TennisStat(label: "Open bets P&L", value: "\(minus)$21.31", tone: .loss, footnote: "At the live Kalshi price"),
            TennisStat(label: "Settled P&L", value: "$0.00", tone: .flat, footnote: "0 settled"),
            TennisStat(label: "Record", value: "0–0", footnote: "No bets settled yet"),
            TennisStat(label: "Return on stakes", value: "—", tone: .flat, footnote: "On settled bets"),
            TennisStat(label: "Average edge", value: "+9.2%", tone: .gain, footnote: "Across 4 bets"),
            TennisStat(label: "Model expects", value: "+$15.20", tone: .gain, footnote: "On open bets"),
        ])
    }

    /// An older server sends no live marks: the value is the book value and
    /// the record's win rate is worked out from the counts.
    @Test func anOlderSummaryStillFillsTheHero() throws {
        let hero = TennisHeroDisplay(summary: try TennisTradingFixtures.bookValue().summary, equity: nil)
        #expect(hero.value == "$1,004.04")
        #expect(hero.change == TennisSigned(text: "+$4.04 (+0.4%)", tone: .gain))
        #expect(hero.series == nil)
        #expect(hero.tiles == [
            TennisStat(label: "Cash", value: "—"),
            TennisStat(label: "At risk", value: "—", footnote: "1 open bet"),
            TennisStat(label: "Open bets P&L", value: "—", tone: .flat, footnote: "At the live Kalshi price"),
            TennisStat(label: "Settled P&L", value: "+$4.04", tone: .gain, footnote: "2 settled"),
            TennisStat(label: "Record", value: "1–1", footnote: "Win rate 50.0%"),
            TennisStat(label: "Return on stakes", value: "+5.3%", tone: .gain, footnote: "On settled bets"),
            TennisStat(label: "Average edge", value: "—", tone: .flat, footnote: "Across 3 bets"),
            TennisStat(label: "Model expects", value: "—", tone: .flat, footnote: "On open bets"),
        ])
    }

    @Test func theServersWinRateWins() {
        let s = TennisTradingSummary(json: ["start_cents": 1000, "equity_cents": 1000, "bets": 4, "settled": 4, "won": 3, "win_rate": 0.7])
        let record = TennisHeroDisplay(summary: s, equity: nil).tiles.first { $0.label == "Record" }
        #expect(record == TennisStat(label: "Record", value: "3–1", footnote: "Win rate 70.0%"))
    }

    @Test func aBareSummaryIsDashes() {
        let hero = TennisHeroDisplay(summary: TennisTradingSummary(json: [:]), equity: nil)
        #expect(hero.valueCents == nil)
        #expect(hero.value == "—")
        #expect(hero.change == nil)
        #expect(hero.startNote == "Paper money at the real Kalshi price")
    }

    @Test func theValueSeriesIsInDollarsAgainstTheStart() throws {
        let series = try #require(TennisValueSeries(equity: try TennisTradingFixtures.equityValue(), startCents: 100000))
        #expect(series.dates == [date("2026-12-18T06:33:56Z"), date("2026-12-18T07:00:51Z")])
        #expect(series.dollars == [999.04, 997.73])
        #expect(series.baseline == 1000)
        #expect(!series.up)
    }

    /// One point draws a flat line to now; none draws no chart.
    @Test func oneValueIsAFlatLineAndNoneIsNoChart() throws {
        let one = TennisEquity(json: ["start_cents": 100000, "points": [["t": "2026-12-18T06:33:56Z", "equity_cents": 100120]]])
        let now = date("2026-12-18T07:33:56Z")
        let series = try #require(TennisValueSeries(equity: one, startCents: nil, now: now))
        #expect(series.dates == [date("2026-12-18T06:33:56Z"), now])
        #expect(series.dollars == [1001.2, 1001.2])
        // The history's own start stands in for the summary's.
        #expect(series.baseline == 1000)
        #expect(series.up)
        // A clock behind the point still draws a line.
        let early = try #require(TennisValueSeries(equity: one, startCents: 100000, now: date("2026-12-18T06:00:00Z")))
        #expect(early.dates == [date("2026-12-18T06:33:56Z"), date("2026-12-18T06:34:56Z")])
        #expect(TennisValueSeries(equity: TennisEquity(json: ["points": []]), startCents: 100000) == nil)
        #expect(TennisValueSeries(equity: nil, startCents: 100000) == nil)
    }

    @Test func scrubbingShowsThatPointsValueAndChange() throws {
        let hero = TennisHeroDisplay(summary: try TennisTradingFixtures.markedSummaryValue(), equity: try TennisTradingFixtures.equityValue())
        #expect(hero.scrubbed(0) == TennisHeroPoint(
            at: date("2026-12-18T06:33:56Z"), valueDollars: 999.04, value: "$999.04",
            change: TennisSigned(text: "\(minus)$0.96 (\(minus)0.1%)", tone: .loss)
        ))
        #expect(hero.scrubbed(2) == nil)
        #expect(hero.scrubbed(-1) == nil)
    }

    // MARK: The demo account

    @Test func theDemoAccountCard() {
        let account = TennisTradingAccount(id: "d1", name: "Kalshi Tennis")
        let d = TennisDemoDisplay(account: account, balance: TennisDemoBalance(value: 1001.4, cash: 1000.83, positions: 1), error: nil)
        #expect(d.name == "Kalshi Tennis")
        #expect(d.value == "$1,001.40")
        #expect(d.cash == "$1,000.83")
        #expect(d.positions == "1")
        #expect(d.note == "Kalshi's demo exchange. No real money")
        #expect(d.problem == nil)

        let down = TennisDemoDisplay(account: account, balance: nil, error: "demo login failed")
        #expect(down.value == "—")
        #expect(down.cash == "—")
        #expect(down.positions == "—")
        #expect(down.problem == "Could not read the demo account: demo login failed")
    }

    // MARK: Bets

    @Test func anOpenBetAtTheLivePrice() throws {
        let bet = TennisBetDisplay(try TennisTradingFixtures.markedBetValue(), now: date("2026-12-18T07:00:00Z"))
        #expect(bet == TennisBetDisplay(
            id: "trade:2c53:forward:wta|213889|221354|739964:primary",
            backed: "Greet Minnen",
            opponent: "Lisa Pigato",
            place: "Limoges 125 · \(TennisFormat.when("2026-12-18T10:30:00Z"))",
            phase: .notStarted,
            result: nil,
            pnl: TennisSigned(text: "\(minus)$2.69", tone: .loss),
            pnlLabel: "At the live price",
            entry: "69 @ 73¢",
            markLabel: "Now",
            mark: "70.5¢",
            markMove: TennisSigned(text: "\(minus)2.5¢", tone: .loss),
            model: "84.8%",
            market: "73.0%",
            edge: TennisSigned(text: "+10.4%", tone: .gain),
            stake: "$50.37",
            fee: "$0.96",
            toWin: "$17.67",
            valueLabel: "Value now",
            value: "$48.65",
            demo: "Order resting"
        ))
    }

    /// Before the live marks, an open bet still shows what it can: the
    /// profit if it wins is worked out, the live figures are dashes.
    @Test func anOpenBetWithoutAMark() {
        let bet = TennisBetDisplay(trade([:]))
        #expect(bet.backed == "Bob Baker")
        #expect(bet.opponent == "Alan Able")
        #expect(bet.place == "Doha")
        #expect(bet.phase == .notStarted)
        #expect(bet.pnl == TennisSigned(text: "—", tone: .flat))
        #expect(bet.pnlLabel == "No live price yet")
        #expect(bet.mark == "—")
        #expect(bet.markMove == nil)
        #expect(bet.toWin == "$39.96")
        #expect(bet.value == "—")
        #expect(bet.model == "50.0%")
        #expect(bet.market == "42.0%")
        #expect(bet.demo == nil)
    }

    /// The mark alone is enough to value the bet.
    @Test func theMarkValuesTheBetWhenTheServerSendsNoProfit() {
        let bet = TennisBetDisplay(trade(["mark_cents": 50]))
        // 71 × 50¢ − $29.82 − $1.22
        #expect(bet.value == "$35.50")
        #expect(bet.pnl == TennisSigned(text: "+$4.46", tone: .gain))
        #expect(bet.markMove == TennisSigned(text: "+8¢", tone: .gain))
    }

    @Test func theModelsProbabilityFallsBackToPlayerAs() {
        #expect(TennisBetDisplay(trade(["p": .null, "p_a": 0.3])).model == "70.0%")
        #expect(TennisBetDisplay(trade(["p": .null, "p_a": 0.3, "side": "a"])).model == "30.0%")
        #expect(TennisBetDisplay(trade(["p": .null])).model == "—")
    }

    @Test func aWonBetPaysAHundredCentsAContract() {
        let bet = TennisBetDisplay(trade([
            "side": "a", "price_cents": 30, "contracts": 60, "stake_cents": 1800, "fee_cents": 90,
            "status": "settled", "won": true, "pnl_cents": 4110, "state": "closed",
            "demo": ["status": "executed", "filled": 60, "closed": true],
        ]))
        #expect(bet.backed == "Alan Able")
        #expect(bet.phase == .finished)
        #expect(bet.result == .won)
        #expect(bet.pnl == TennisSigned(text: "+$41.10", tone: .gain))
        #expect(bet.pnlLabel == "Final")
        #expect(bet.markLabel == "Final price")
        #expect(bet.mark == "100¢")
        #expect(bet.markMove == TennisSigned(text: "+70¢", tone: .gain))
        #expect(bet.valueLabel == "Paid out")
        #expect(bet.value == "$60.00")
        #expect(bet.demo == "Filled 60 of 60")
    }

    @Test func aLostBetPaysNothing() {
        let bet = TennisBetDisplay(trade(["status": "settled", "won": false, "pnl_cents": -3104]))
        #expect(bet.result == .lost)
        #expect(bet.pnl == TennisSigned(text: "\(minus)$31.04", tone: .loss))
        #expect(bet.mark == "0¢")
        #expect(bet.markMove == TennisSigned(text: "\(minus)42¢", tone: .loss))
        #expect(bet.value == "$0.00")
    }

    @Test func aVoidBetReturnsTheStake() {
        let bet = TennisBetDisplay(trade(["status": "void"]))
        #expect(bet.result == .void)
        #expect(bet.pnl == TennisSigned(text: "$0.00", tone: .flat))
        #expect(bet.pnlLabel == "Stake returned")
        #expect(bet.mark == "—")
        #expect(bet.value == "—")
    }

    @Test func resultWordsAndColours() {
        let all: [TennisBetResult] = [.won, .lost, .void]
        #expect(all.map(\.label) == ["Won", "Lost", "Void"])
        #expect(all.map(\.tone) == [.gain, .loss, .flat])
    }

    @Test func theNewsCheckReadsAsOneLine() {
        let news: JSON = [
            "assessment": [
                "a": ["concern": "major", "kind": "injury", "evidence": "Able retires hurt"],
                "b": ["concern": "none", "kind": "", "evidence": ""],
                "summary": "Able retired hurt last week.", "model": "openai/gpt-5.4-nano",
            ],
            "shift": -0.08, "headlines": ["a": [], "b": []],
        ]
        // Backing Baker (side b): a move of -8 points for Able is +8 for Baker.
        #expect(TennisBetDisplay(trade(["news": news])).news == "News: Able retired hurt last week. Model moved +8 pts for Bob Baker")
        #expect(TennisBetDisplay(trade(["news": news, "side": "a"])).news
            == "News: Able retired hurt last week. Model moved \(minus)8 pts for Alan Able")
        #expect(TennisBetDisplay(trade([:])).news == nil)
        let failed = trade(["action": "skip", "status": "skipped", "reason": "no_edge",
                            "news": ["error": "RuntimeError: 401 unauthorized"]])
        #expect(TennisSkipDisplay(failed).news == "News check failed: RuntimeError: 401 unauthorized")
        let quiet = trade(["action": "skip", "status": "skipped", "news": ["assessment": ["summary": ""], "shift": 0]])
        #expect(TennisSkipDisplay(quiet).news == nil)
        #expect(TennisSkipDisplay(trade(["action": "skip", "news": ["assessment": ["summary": "Nothing new."], "shift": 0]])).news
            == "News: Nothing new.")
    }

    @Test func aSkipInPlainWords() throws {
        let skip = TennisSkipDisplay(try TennisTradingFixtures.skipValue())
        #expect(skip == TennisSkipDisplay(
            id: "trade:2c53:forward:wta|201533|247647|739964:primary",
            match: "Shuai Zhang v Jenny Lim",
            place: "Limoges 125 · \(TennisFormat.when("2026-12-18T13:00:00Z"))",
            reason: "The price was too close to the model",
            wouldBack: "Would have backed Shuai Zhang at 91¢",
            edge: TennisSigned(text: "+0.7%", tone: .gain)
        ))
    }

    @Test func aSkipWithoutAPriceSaysLess() throws {
        let skip = TennisSkipDisplay(try TennisTradingFixtures.bookValue().trades[2])
        #expect(skip.match == "Eve Ellis v Fay Fox")
        #expect(skip.place == "Brisbane")
        #expect(skip.wouldBack == nil)
        #expect(skip.edge == TennisSigned(text: "+3.3%", tone: .gain))
    }

    /// Open bets first, then settled ones, then the skips, each newest first.
    @Test func theBookGroupsOpenSettledAndSkipped() {
        let trades = [
            trade(["id": "s1", "status": "settled", "won": true, "pnl_cents": 100]),
            trade(["id": "o1"]),
            trade(["id": "k1", "action": "skip", "status": "skipped", "reason": "no_edge"]),
            trade(["id": "o2"]),
            trade(["id": "v1", "status": "void"]),
            trade(["id": "s2", "status": "settled", "won": false, "pnl_cents": -100]),
        ]
        let book = TennisBookDisplay(trades)
        #expect(book.open.map(\.id) == ["o1", "o2"])
        #expect(book.settled.map(\.id) == ["s1", "v1", "s2"])
        #expect(book.skipped.map(\.id) == ["k1"])
        #expect(book.openNote == "2 open bets, valued at the live Kalshi price")
        #expect(book.settledNote == "1 won, 1 lost, 1 void")
        #expect(TennisBookDisplay([trade([:])]).openNote == "1 open bet, valued at the live Kalshi price")
        #expect(TennisBookDisplay([trade(["status": "settled", "won": true])]).settledNote == "1 won, 0 lost")
        #expect(TennisBookDisplay([]).open.isEmpty)
    }

    // MARK: Forecasts

    @Test func theEdgeAgainstKalshiIsForThePick() {
        let a = TennisMatchDisplay(forecast([:]))
        #expect(a.opponent == "Carlos Alcaraz")
        #expect(a.fixtureKey == "k")
        #expect(a.edge == TennisSigned(text: "+4.0%", tone: .gain))

        let b = TennisMatchDisplay(forecast(["p_a": 0.31, "quotes": ["kalshi": ["mid_a": 0.35]]]))
        #expect(b.pickName == "Carlos Alcaraz")
        #expect(b.opponent == "Jannik Sinner")
        #expect(b.edge == TennisSigned(text: "+4.0%", tone: .gain))

        let dearer = TennisMatchDisplay(forecast(["quotes": ["kalshi": ["mid_a": 0.7]]]))
        #expect(dearer.edge == TennisSigned(text: "\(minus)8.0%", tone: .loss))

        #expect(TennisMatchDisplay(forecast(["quotes": .null])).edge == nil)
        #expect(TennisMatchDisplay(forecast(["status": "skipped", "reason": "missing_rank"])).edge == nil)
    }

    /// The server's pick decides when it sends one.
    @Test func theServersPickWins() {
        let d = TennisMatchDisplay(forecast(["pick": "b"]))
        #expect(d.pickName == "Carlos Alcaraz")
        #expect(d.model == "38.0%")
        #expect(d.kalshi == "42.0%")
    }

    @Test func aVenueThatListedAfterTheForecastIsMarked() {
        let d = TennisMatchDisplay(forecast(["quotes": ["kalshi": ["mid_a": 0.58, "late": true], "polymarket": ["mid_a": 0.6]]]))
        #expect(d.kalshiLate)
        #expect(!d.polymarketLate)
        #expect(!TennisMatchDisplay(forecast([:])).kalshiLate)
    }

    @Test func theStartIsATimeAndTheStateIsAPhase() {
        let before = date("2026-11-16T18:00:00Z")
        let d = TennisMatchDisplay(forecast([:]), now: before)
        #expect(d.start == TennisFormat.when("2026-11-16T19:00:00Z"))
        #expect(d.phase == .notStarted)
        #expect(TennisMatchDisplay(forecast(["state": "live"]), now: before).phase == .live)
        #expect(TennisMatchDisplay(forecast(["state": "closed"]), now: before).phase == .finished)
    }

    // MARK: Model quality

    @Test func theModelAgainstTheSimpleRulesAndTheMarkets() throws {
        let q = TennisQualityDisplay(TennisMetrics(json: try JSON(data: Data(TennisFixtures.metrics.utf8))))
        #expect(q.vsRanking == TennisSigned(text: "+5.0 pts", tone: .gain))
        #expect(q.vsRating == TennisSigned(text: "+2.5 pts", tone: .gain))
        #expect(q.venues.map(\.gap) == [TennisSigned(text: "+8.3 pts", tone: .gain), nil])
    }
}
