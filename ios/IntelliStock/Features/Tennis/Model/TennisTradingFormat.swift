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
        "no_kalshi_market": "Kalshi had no market for the match",
        "no_quote": "no usable Kalshi price",
        "stale_quote": "the Kalshi price was too old",
        "started": "the match had already started",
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

    /// Why a match was skipped, as a sentence: `The price was too close to the model`.
    /// The news check's one line: what it read and how far it moved the model
    /// for the player backed, or why it failed. Nil when there is nothing to say.
    static func newsLine(_ news: TennisNewsCheck?, backed: String, backsA: Bool) -> String? {
        guard let news else { return nil }
        guard !news.summary.isEmpty else { return news.error.map { "News check failed: \($0)" } }
        let points = ((backsA ? news.shift : -news.shift) * 1000).rounded() / 10
        guard points != 0 else { return "News: \(news.summary)" }
        let sign = points > 0 ? "+" : minus
        return "News: \(news.summary) Model moved \(sign)\(numberText(abs(points))) pts for \(backed)"
    }

    static func skipSentence(_ reason: String?) -> String {
        guard let reason, !reason.isEmpty else { return "No reason given" }
        let words = skipReason(reason)
        return words.prefix(1).uppercased() + words.dropFirst()
    }

    /// Dollars (a Kalshi balance) as `$1,001.40`; nil is a dash.
    static func dollarAmount(_ dollars: Double?) -> String {
        guard let dollars, dollars.isFinite else { return TennisFormat.dash }
        return self.dollars(Int((dollars * 100).rounded()))
    }

    /// A price per contract: `73¢`, `58.5¢` (one decimal at most); nil is a dash.
    static func cents(_ value: Double?) -> String {
        guard let value, value.isFinite else { return TennisFormat.dash }
        return (value < 0 ? minus : "") + centsNumber(abs(value)) + "¢"
    }

    /// A non-negative price to one decimal, without a trailing `.0`.
    static func centsNumber(_ value: Double) -> String {
        let tenths = (value * 10).rounded() / 10
        return tenths == tenths.rounded() ? String(Int(tenths)) : dartToStringAsFixed(tenths, 1)
    }

    /// The change from `startCents` to `valueCents`: `+$4.04 (+0.4%)`, in
    /// its colour. Nil without both; no percent from a zero start.
    static func change(_ valueCents: Int?, from startCents: Int?) -> TennisSigned? {
        guard let valueCents, let startCents else { return nil }
        let diff = valueCents - startCents
        let money = TennisSigned.money(diff)
        guard startCents != 0 else { return money }
        return TennisSigned(text: "\(money.text) (\(TennisSigned.pct(Double(diff) / Double(startCents)).text))", tone: money.tone)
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

    /// The demo account's last problem, for the hero; nil when it has none.
    static func problemNote(_ instance: TennisTradingInstance) -> String? {
        instance.healthError.map { "Demo account problem: \($0)" }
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

/// A signed figure as the screen shows it, with the colour it reads in:
/// gain for a plus, loss for a minus, quiet grey for what rounds to zero
/// or is missing. Losses carry U+2212.
nonisolated struct TennisSigned: Hashable, Sendable {
    let text: String
    let tone: TennisMoneyTone

    /// A missing figure: a dash, uncoloured.
    static let missing = TennisSigned(text: TennisFormat.dash, tone: .flat)

    /// A fraction as a percent with one decimal: `0.104` → `+10.4%`.
    static func pct(_ fraction: Double?) -> TennisSigned {
        guard let fraction, fraction.isFinite else { return missing }
        return make(fraction, magnitude: dartToStringAsFixed(abs(fraction) * 100, 1), suffix: "%")
    }

    /// A difference of two fractions in percentage points: `0.05` → `+5.0 pts`.
    static func points(_ fraction: Double?) -> TennisSigned {
        guard let fraction, fraction.isFinite else { return missing }
        return make(fraction, magnitude: dartToStringAsFixed(abs(fraction) * 100, 1), suffix: " pts")
    }

    /// A price move per contract: `+1.5¢`.
    static func cents(_ cents: Double?) -> TennisSigned {
        guard let cents, cents.isFinite else { return missing }
        return make(cents, magnitude: TennisTradingFormat.centsNumber(abs(cents)), suffix: "¢")
    }

    /// Profit or loss in cents: `+$4.04`, `−$27.76`, `$0.00`.
    static func money(_ cents: Int?) -> TennisSigned {
        guard let cents else { return missing }
        return TennisSigned(text: TennisTradingFormat.dollars(cents, signed: true), tone: TennisMoneyTone(cents: cents))
    }

    /// `magnitude` is the figure as shown, unsigned: one that reads as zero
    /// carries no sign and no colour.
    private static func make(_ value: Double, magnitude: String, suffix: String) -> TennisSigned {
        let shown = Double(magnitude) ?? 0
        guard shown != 0 else { return TennisSigned(text: magnitude + suffix, tone: .flat) }
        return value > 0
            ? TennisSigned(text: "+" + magnitude + suffix, tone: .gain)
            : TennisSigned(text: TennisTradingFormat.minus + magnitude + suffix, tone: .loss)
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
        // The value at the live price when the server sends it; the profit
        // since the start, open bets included, else the settled profit.
        let value = s.markedEquityCents ?? s.equityCents
        let profit = value.flatMap { v in s.startCents.map { v - $0 } } ?? s.pnlCents
        self.init(
            id: instance.id,
            name: instance.name,
            strategy: strategies?.strategyName(instance.preset) ?? "Custom",
            status: TennisInstanceStatus(instance),
            account: instance.account?.name ?? TennisTradingFormat.paperOnly,
            value: TennisTradingFormat.dollars(value),
            profit: TennisTradingFormat.dollars(profit, signed: true),
            profitTone: TennisMoneyTone(cents: profit),
            record: s.bets > 0 ? "\(s.won) won, \(s.settled - s.won) lost, \(s.open) open" : "No bets yet",
            roi: TennisFormat.pct(s.roi),
            running: instance.running
        )
    }
}
