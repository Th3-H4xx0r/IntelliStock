import Foundation

// Paper trading's words and numbers, as pure functions of the API's rows
// (the web page's `utils/tennisTrading.js`). Money arrives in cents.

nonisolated enum TennisTradingFormat {
    static let explainer = "Each instance bets on the forecasts by its own strategy, with paper money at the real Kalshi price. Orders only ever go to Kalshi's demo exchange"
    static let emptyList = "No tennis instances yet. Create one, pick a strategy and start it"
    static let emptyBook = "Nothing decided yet. A running instance decides each match once a Kalshi price is captured, in the seven hours before it starts"
    static let bookNote = "Newest first. Profit counts the paper bet at the real Kalshi price, less Kalshi's fee"
    static let noDemoAccounts = "No Kalshi demo account is linked yet. The instance still bets on paper; add a demo account under Brokerages to also send its orders to the demo exchange"
    static let paperOnly = "Paper only"
    static let noAccount = "None: paper only"
    static let deleteBody = "Its bets stay in the record but the instance is removed"

    /// U+2212, the minus sign the web page puts before a loss.
    static let minus = "\u{2212}"

    private static let skipReasons: [String: String] = [
        "no_edge": "the price was too close to the model",
        "outside_strategy": "outside this strategy's rules",
        "no_price": "no usable Kalshi price before the start",
        "too_small": "the stake would not buy one contract",
        "no_forecast": "no forecast was issued",
    ]

    private static let demoWords: [String: String] = [
        "no_account": "Paper only",
        "unsent": "Sending",
        "pending": "Sending",
        "rejected": "Order refused",
        "resting": "Order resting",
        "executed": "Order filled",
        "filled": "Order filled",
        "canceled": "Order cancelled",
    ]

    /// Cents as `$1,004.04`. A loss always carries the minus sign; a gain
    /// carries `+` only when `signed`; zero is `$0.00`. Nil is a dash.
    static func dollars(_ cents: Int?, signed: Bool = false) -> String {
        guard let cents else { return TennisFormat.dash }
        let body = "$" + DartNumberFormat.grouped(Double(cents.magnitude) / 100, fractionDigits: 2)
        if cents < 0 { return minus + body }
        return signed && cents > 0 ? "+" + body : body
    }

    /// Why a match was skipped, in plain words; an unknown reason as sent.
    static func skipReason(_ reason: String) -> String {
        skipReasons[reason] ?? reason
    }

    /// `No bet: <why>`.
    static func skipDecision(_ reason: String?) -> String {
        guard let reason, !reason.isEmpty else { return "No bet" }
        return "No bet: " + skipReason(reason)
    }

    /// What the demo exchange did with the bet's order; nil when there is
    /// no order to speak of.
    static func demoLabel(_ demo: TennisDemoOrder?, contracts: Int?) -> String? {
        guard let demo else { return nil }
        if demo.closed, demo.status != "rejected" {
            return "Filled \(demo.filled ?? 0) of \(contracts ?? 0)"
        }
        guard let status = demo.status, !status.isEmpty else { return nil }
        return demoWords[status] ?? "Order \(status)"
    }

    static func deleteTitle(_ name: String) -> String { "Delete \(name)?" }

    /// Bets' heading: `Underdogs: bets and skips`.
    static func betsTitle(_ name: String) -> String { "\(name): bets and skips" }

    /// The note under Bets' heading, with the demo account's problem when it has one.
    static func betsNote(_ instance: TennisTradingInstance) -> String {
        [bookNote, instance.healthError.map { "Demo account problem: \($0)" }]
            .compactMap { $0 }
            .joined(separator: " · ")
    }

    /// The account line on an instance's screen.
    static func accountLine(_ account: TennisTradingAccount?) -> String {
        account.map { "Demo account: \($0.name)" } ?? paperOnly
    }

    /// A fraction as the percent the form shows: `0.125` → `12.5`.
    static func percentText(_ fraction: Double) -> String {
        numberText(fraction * 100)
    }

    /// At most two decimals, none when whole: `1000`, `12.5`, `33.33`.
    static func numberText(_ value: Double) -> String {
        guard value.isFinite else { return "0" }
        var text = dartToStringAsFixed(value, 2)
        if text.contains(".") {
            while text.hasSuffix("0") { text.removeLast() }
            if text.hasSuffix(".") { text.removeLast() }
        }
        return text == "-0" ? "0" : text
    }

    /// A typed number, forgiving spaces, `$`, `%` and thousands commas.
    static func parseNumber(_ text: String) -> Double? {
        let cleaned = text.filter { !$0.isWhitespace && $0 != "," && $0 != "$" && $0 != "%" }
        guard let value = JSON.parseDouble(cleaned), value.isFinite else { return nil }
        return value
    }

    /// A server or network failure in words.
    static func errorText(_ error: any Error) -> String {
        (error as? ApiError)?.message ?? error.localizedDescription
    }
}

/// Which colour a sum of money reads in.
nonisolated enum TennisMoneyTone: Hashable, Sendable {
    case gain, loss, flat

    init(cents: Int?) {
        guard let cents else {
            self = .flat
            return
        }
        self = cents > 0 ? .gain : cents < 0 ? .loss : .flat
    }
}

/// An instance's run state. A crash outranks the running flag.
nonisolated enum TennisInstanceStatus: Hashable, Sendable {
    case running, stopped, crashed

    init(_ instance: TennisTradingInstance) {
        self = instance.crashed ? .crashed : instance.running ? .running : .stopped
    }

    var label: String {
        switch self {
        case .running: "Running"
        case .stopped: "Stopped"
        case .crashed: "Crashed"
        }
    }

    var tone: DSStatusTone {
        switch self {
        case .running: .live
        case .stopped: .off
        case .crashed: .error
        }
    }
}

// MARK: - Rows

/// One instance in the list.
nonisolated struct TennisInstanceRow: Equatable, Sendable {
    let id: String
    let name: String
    /// The preset's name, or `Custom`.
    let strategy: String
    let status: TennisInstanceStatus
    /// The demo account's name, or `Paper only`.
    let account: String
    let value: String
    /// Signed.
    let profit: String
    let profitTone: TennisMoneyTone
    /// `1 won, 1 lost, 1 open` or `No bets yet`.
    let record: String
    /// Return on stakes.
    let roi: String
    let running: Bool
}

extension TennisInstanceRow {
    nonisolated init(_ instance: TennisTradingInstance, strategies: TennisStrategies?) {
        let s = instance.summary
        self.init(
            id: instance.id,
            name: instance.name,
            strategy: strategies?.strategyName(instance.preset) ?? "Custom",
            status: TennisInstanceStatus(instance),
            account: instance.account?.name ?? TennisTradingFormat.paperOnly,
            value: TennisTradingFormat.dollars(s.equityCents),
            profit: TennisTradingFormat.dollars(s.pnlCents, signed: true),
            profitTone: TennisMoneyTone(cents: s.pnlCents),
            record: s.bets > 0 ? "\(s.won) won, \(s.settled - s.won) lost, \(s.open) open" : "No bets yet",
            roi: TennisFormat.pct(s.roi),
            running: instance.running
        )
    }
}

/// One decision in an instance's book. A skip has no stake, order or result.
nonisolated struct TennisTradeRow: Equatable, Sendable {
    let id: String
    /// `A v B`.
    let match: String
    let tournament: String?
    /// When it was decided, in local time.
    let decided: String?
    /// `Bought Bob Baker: 71 at 42¢` or `No bet: <why>`.
    let decision: String
    let isBet: Bool
    let edge: String?
    let stake: String?
    /// What the demo exchange did with the order.
    let demo: String?
    /// `Open`, `Won +$39.96`, `Lost −$31.04` or `Void, stake returned`.
    let result: String?
    let resultTone: TennisMoneyTone
}

extension TennisTradeRow {
    nonisolated init(_ t: TennisTrade) {
        let a = t.aName.flatMap { $0.isEmpty ? nil : $0 } ?? "Player A"
        let b = t.bName.flatMap { $0.isEmpty ? nil : $0 } ?? "Player B"
        let match = "\(a) v \(b)"
        let tournament = t.tournament.flatMap { $0.isEmpty ? nil : $0 }
        let decided = t.decidedAt.map { TennisFormat.when($0) }
        let edge = t.edge.map { TennisFormat.pct($0) }
        guard t.isBuy else {
            self.init(
                id: t.id, match: match, tournament: tournament, decided: decided,
                decision: TennisTradingFormat.skipDecision(t.reason), isBet: false, edge: edge,
                stake: nil, demo: nil, result: nil, resultTone: .flat
            )
            return
        }
        let player = t.side == "a" ? a : b
        let result: String
        let tone: TennisMoneyTone
        switch t.status {
        case "settled":
            let won = t.won == true
            result = "\(won ? "Won" : "Lost") \(TennisTradingFormat.dollars(t.pnlCents, signed: true))"
            tone = won ? .gain : .loss
        case "void":
            result = "Void, stake returned"
            tone = .flat
        default:
            result = "Open"
            tone = .flat
        }
        self.init(
            id: t.id, match: match, tournament: tournament, decided: decided,
            decision: "Bought \(player): \(t.contracts ?? 0) at \(t.priceCents ?? 0)¢", isBet: true, edge: edge,
            stake: TennisTradingFormat.dollars(t.stakeCents),
            demo: TennisTradingFormat.demoLabel(t.demo, contracts: t.contracts),
            result: result, resultTone: tone
        )
    }
}
