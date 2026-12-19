import Foundation

// How an instance is doing, as pure functions of the API's rows: the hero
// (its value, profit and value over time, and the stat tiles under it), the
// linked demo account, each bet with its live price and profit, and each
// skip in plain words. Money arrives in cents.

/// What a match is doing, as a dot and a word.
nonisolated enum TennisMatchPhase: Hashable, Sendable {
    case notStarted, live, finished
    /// Past its start with no word from the venue that it is live.
    case startPassed

    /// `state` is the venue's (`open`, `live`, `closed`); a settled bet's
    /// match is finished whatever the venue last said.
    init(state: String?, start: (any DartDateInput)?, settled: Bool = false, now: Date = Date()) {
        if state == "live" {
            self = .live
        } else if state == "closed" || settled {
            self = .finished
        } else if let date = parseDateTime(start), date <= now {
            self = .startPassed
        } else {
            self = .notStarted
        }
    }

    var label: String {
        switch self {
        case .notStarted: "Not started"
        case .live: "Live"
        case .finished: "Finished"
        case .startPassed: "Start time passed"
        }
    }

    var tone: DSStatusTone {
        switch self {
        case .notStarted: .off
        case .live: .live
        case .finished: .neutral
        case .startPassed: .warn
        }
    }
}

/// One stat tile: a label over a figure, with a footnote. `tone` is nil
/// for a neutral figure, which is never coloured.
nonisolated struct TennisStat: Hashable, Sendable {
    let label: String
    let value: String
    var tone: TennisMoneyTone? = nil
    var footnote: String? = nil

    static func signed(_ label: String, _ figure: TennisSigned, footnote: String?) -> TennisStat {
        TennisStat(label: label, value: figure.text, tone: figure.tone, footnote: footnote)
    }
}

// MARK: - The hero

/// The value over time for the chart, in dollars, oldest first. One point
/// is drawn as a flat line to now; none is no chart.
nonisolated struct TennisValueSeries: Hashable, Sendable {
    let dates: [Date]
    let dollars: [Double]
    /// The starting paper money: the chart's dotted line.
    let baseline: Double?

    /// At or above the start (the first value without one): the line is green.
    var up: Bool {
        guard let last = dollars.last else { return true }
        return last >= (baseline ?? dollars[0])
    }

    init?(equity: TennisEquity?, startCents: Int?, now: Date = Date()) {
        guard let points = equity?.points, let first = points.first else { return nil }
        var dates = points.map(\.at)
        var dollars = points.map { Double($0.equityCents) / 100 }
        if points.count == 1 {
            // A line needs two ends: the one value, held until now.
            dates.append(max(now, first.at.addingTimeInterval(60)))
            dollars.append(dollars[0])
        }
        self.dates = dates
        self.dollars = dollars
        baseline = (startCents ?? equity?.startCents).map { Double($0) / 100 }
    }
}

/// A point of the chart under the finger: its value and the change since the start.
nonisolated struct TennisHeroPoint: Equatable, Sendable {
    let at: Date
    let valueDollars: Double
    let value: String
    let change: TennisSigned?
}

/// The instance's hero: the account value now (open bets at the live
/// Kalshi price), the profit since the start in dollars and percent, the
/// value over time, and the tiles under it.
nonisolated struct TennisHeroDisplay: Equatable, Sendable {
    let valueCents: Int?
    let value: String
    let change: TennisSigned?
    let startNote: String
    let series: TennisValueSeries?
    let tiles: [TennisStat]
    private let startCents: Int?

    init(summary s: TennisTradingSummary, equity: TennisEquity?, now: Date = Date()) {
        let start = s.startCents ?? equity?.startCents
        let valueCents = s.markedEquityCents ?? s.equityCents
        self.valueCents = valueCents
        value = TennisTradingFormat.dollars(valueCents)
        change = TennisTradingFormat.change(valueCents, from: start)
        startNote = start.map { "Started with \(TennisTradingFormat.dollars($0)) of paper money" }
            ?? "Paper money at the real Kalshi price"
        series = TennisValueSeries(equity: equity, startCents: start, now: now)
        startCents = start

        let lost = max(s.settled - s.won, 0)
        let winRate = s.winRate ?? (s.settled > 0 ? Double(s.won) / Double(s.settled) : nil)
        tiles = [
            TennisStat(label: "Cash", value: TennisTradingFormat.dollars(s.cashCents)),
            TennisStat(label: "At risk", value: TennisTradingFormat.dollars(s.atRiskCents), footnote: Self.count(s.open, "open bet")),
            .signed("Open bets P&L", .money(s.unrealizedCents), footnote: "At the live Kalshi price"),
            .signed("Settled P&L", .money(s.pnlCents), footnote: "\(s.settled) settled"),
            TennisStat(
                label: "Record",
                value: "\(s.won)–\(lost)",
                footnote: winRate.map { "Win rate \(TennisFormat.pct($0))" } ?? "No bets settled yet"
            ),
            .signed("Return on stakes", .pct(s.roi), footnote: "On settled bets"),
            .signed("Average edge", .pct(s.avgEdge), footnote: s.bets > 0 ? "Across \(Self.count(s.bets, "bet"))" : "No bets yet"),
            .signed("Model expects", .money(s.expectedCents), footnote: "On open bets"),
        ]
    }

    /// The chart's point `index`, for the hero while a finger scrubs.
    func scrubbed(_ index: Int) -> TennisHeroPoint? {
        guard let series, series.dates.indices.contains(index) else { return nil }
        let dollars = series.dollars[index]
        let cents = Int((dollars * 100).rounded())
        return TennisHeroPoint(
            at: series.dates[index],
            valueDollars: dollars,
            value: TennisTradingFormat.dollars(cents),
            change: TennisTradingFormat.change(cents, from: startCents)
        )
    }

    /// `1 open bet`, `4 open bets`.
    private static func count(_ n: Int, _ noun: String) -> String {
        "\(n) \(noun)\(n == 1 ? "" : "s")"
    }
}

/// The Kalshi demo account an instance mirrors its orders to.
nonisolated struct TennisDemoDisplay: Equatable, Sendable {
    let name: String
    let value: String
    let cash: String
    /// Open positions on the demo exchange.
    let positions: String
    /// That it is a demo account, in plain words.
    let note: String
    /// Why the balance could not be read.
    let problem: String?

    init(account: TennisTradingAccount, balance: TennisDemoBalance?, error: String?) {
        name = account.name
        value = TennisTradingFormat.dollarAmount(balance?.value)
        cash = TennisTradingFormat.dollarAmount(balance?.cash)
        positions = balance.map { String($0.positions) } ?? TennisFormat.dash
        note = "Kalshi's demo exchange. No real money"
        problem = balance == nil ? error.map { "Could not read the demo account: \($0)" } : nil
    }
}

// MARK: - Bets

/// How a settled bet ended.
nonisolated enum TennisBetResult: Hashable, Sendable {
    case won, lost, void

    var label: String {
        switch self {
        case .won: "Won"
        case .lost: "Lost"
        case .void: "Void"
        }
    }

    var tone: TennisMoneyTone {
        switch self {
        case .won: .gain
        case .lost: .loss
        case .void: .flat
        }
    }
}

/// One bet: who was backed against whom, where and when; its profit (at the
/// live price while open, final once settled); the entry, the price now
/// and its move; the model's probability against the market's; the edge;
/// the money; and the demo exchange's answer.
nonisolated struct TennisBetDisplay: Equatable, Sendable, Identifiable {
    let id: String
    let backed: String
    let opponent: String
    /// `Limoges 125 · Dec 18, 2026, 4:30 AM CST`.
    let place: String
    let phase: TennisMatchPhase
    /// Nil while the bet is open.
    let result: TennisBetResult?
    let pnl: TennisSigned
    /// `At the live price`, `Final` or `Stake returned`.
    let pnlLabel: String
    /// `69 @ 73¢`.
    let entry: String
    /// `Now`, or `Final price` once settled.
    let markLabel: String
    let mark: String
    /// The move since the entry price.
    let markMove: TennisSigned?
    /// The model's probability that the backed player wins.
    let model: String
    /// The price paid, as the market's probability.
    let market: String
    let edge: TennisSigned
    let stake: String
    let fee: String
    /// The profit if the backed player wins, after the fee.
    let toWin: String
    /// `Value now`, or `Paid out` once settled.
    let valueLabel: String
    let value: String
    /// What the demo exchange did with the mirrored order.
    let demo: String?
    /// The news check's one line, when there is one.
    var news: String? = nil
}

extension TennisBetDisplay {
    nonisolated init(_ t: TennisTrade, now: Date = Date()) {
        let a = tennisName(t.aName, "Player A")
        let b = tennisName(t.bName, "Player B")
        let backsA = t.side == "a"
        let result: TennisBetResult? = switch t.status {
        case "void": .void
        case "settled": t.won == true ? .won : .lost
        default: nil
        }
        // A settled contract is worth 100¢ if its player won, else nothing.
        let mark: Double? = switch result {
        case .won: 100
        case .lost: 0
        case .void: nil
        case nil: t.markCents
        }
        let markedValue = t.contracts.flatMap { contracts in mark.map { Int((Double(contracts) * $0).rounded()) } }
        let valueCents = result == nil ? (t.valueCents ?? markedValue) : markedValue
        let fee = t.feeCents ?? 0
        let pnlCents: Int? = switch result {
        case .won, .lost: t.pnlCents
        case .void: t.pnlCents ?? 0
        case nil: t.unrealizedCents ?? valueCents.flatMap { v in t.stakeCents.map { v - $0 - fee } }
        }
        let toWin = t.toWinCents ?? t.contracts.flatMap { c in t.stakeCents.map { c * 100 - $0 - fee } }
        let pnlLabel = switch result {
        case nil: pnlCents == nil ? "No live price yet" : "At the live price"
        case .void: "Stake returned"
        case .won, .lost: "Final"
        }
        self.init(
            id: t.id,
            backed: backsA ? a : b,
            opponent: backsA ? b : a,
            place: tennisPlace(t.tournament, t.scheduledStart),
            phase: TennisMatchPhase(state: t.matchState, start: t.scheduledStart, settled: result != nil, now: now),
            result: result,
            pnl: .money(pnlCents),
            pnlLabel: pnlLabel,
            entry: "\(t.contracts.map(String.init) ?? TennisFormat.dash) @ \(TennisTradingFormat.cents(t.priceCents.map(Double.init)))",
            markLabel: result == nil ? "Now" : "Final price",
            mark: TennisTradingFormat.cents(mark),
            markMove: mark.flatMap { m in t.priceCents.map { TennisSigned.cents(m - Double($0)) } },
            model: TennisFormat.pct(t.p ?? TennisFormat.forPick(t.pA, pickIsA: backsA)),
            market: TennisFormat.pct(t.priceCents.map { Double($0) / 100 }),
            edge: .pct(t.edge),
            stake: TennisTradingFormat.dollars(t.stakeCents),
            fee: TennisTradingFormat.dollars(t.feeCents),
            toWin: TennisTradingFormat.dollars(toWin),
            valueLabel: result == nil ? "Value now" : "Paid out",
            value: TennisTradingFormat.dollars(valueCents),
            demo: TennisTradingFormat.demoLabel(t.demo, contracts: t.contracts),
            news: TennisTradingFormat.newsLine(t.news, backed: backsA ? a : b, backsA: backsA)
        )
    }
}

/// A match the instance looked at and passed on: why, in plain words, and
/// the edge it saw.
nonisolated struct TennisSkipDisplay: Equatable, Sendable, Identifiable {
    let id: String
    /// `A v B`.
    let match: String
    let place: String
    let reason: String
    /// `Would have backed Shuai Zhang at 91¢`, when the skip names a side and price.
    let wouldBack: String?
    let edge: TennisSigned
    /// The news check's one line, when there is one.
    var news: String? = nil
}

extension TennisSkipDisplay {
    nonisolated init(_ t: TennisTrade) {
        let a = tennisName(t.aName, "Player A")
        let b = tennisName(t.bName, "Player B")
        let player: String? = switch t.side {
        case "a": a
        case "b": b
        default: nil
        }
        self.init(
            id: t.id,
            match: "\(a) v \(b)",
            place: tennisPlace(t.tournament, t.scheduledStart),
            reason: TennisTradingFormat.skipSentence(t.reason),
            wouldBack: player.flatMap { p in t.priceCents.map { "Would have backed \(p) at \(TennisTradingFormat.cents(Double($0)))" } },
            edge: .pct(t.edge),
            news: TennisTradingFormat.newsLine(t.news, backed: player ?? a, backsA: t.side != "b")
        )
    }
}

/// An instance's book as the screen groups it: open bets, settled bets
/// (void included), then the matches passed on, each newest first.
nonisolated struct TennisBookDisplay: Equatable, Sendable {
    let open: [TennisBetDisplay]
    let settled: [TennisBetDisplay]
    let skipped: [TennisSkipDisplay]

    init(_ trades: [TennisTrade], now: Date = Date()) {
        let bets = trades.filter(\.isBuy).map { TennisBetDisplay($0, now: now) }
        open = bets.filter { $0.result == nil }
        settled = bets.filter { $0.result != nil }
        skipped = trades.filter { !$0.isBuy }.map(TennisSkipDisplay.init)
    }

    /// `2 open bets, valued at the live Kalshi price`.
    var openNote: String {
        "\(open.count) open bet\(open.count == 1 ? "" : "s"), valued at the live Kalshi price"
    }

    /// `1 won, 1 lost`, with the void ones when there are any.
    var settledNote: String {
        let won = settled.filter { $0.result == .won }.count
        let lost = settled.filter { $0.result == .lost }.count
        let void = settled.filter { $0.result == .void }.count
        return "\(won) won, \(lost) lost" + (void > 0 ? ", \(void) void" : "")
    }
}

/// The matches the selected instance bet on, marked on Upcoming and Results.
nonisolated struct TennisBetMarks: Hashable, Sendable {
    /// The instance's name.
    let instance: String
    let fixtureKeys: Set<String>
}

/// A player's name, or `fallback` for none.
nonisolated func tennisName(_ name: String?, _ fallback: String) -> String {
    name.flatMap { $0.isEmpty ? nil : $0 } ?? fallback
}

/// `Limoges 125 · Dec 18, 2026, 4:30 AM CST`: what is known of the two, or a dash.
nonisolated func tennisPlace(_ tournament: String?, _ start: String?) -> String {
    let parts = [tournament.flatMap { $0.isEmpty ? nil : $0 }, start.map { TennisFormat.when($0) }].compactMap { $0 }
    return parts.isEmpty ? TennisFormat.dash : parts.joined(separator: " · ")
}
