import Foundation
import Observation

/// Which series the trade chart draws.
nonisolated enum TradeChartKind: String, Hashable, Sendable, CaseIterable {
    /// The underlying's price (the stock itself for a stock trade). The default.
    case underlying
    /// The option contract's own premium.
    case contract

    /// The toggle's words.
    var label: String { self == .underlying ? "Stock" : "Option" }
}

nonisolated extension TradeSeriesPair {
    func series(for kind: TradeChartKind) -> TradeSeries? {
        kind == .underlying ? underlying : contract
    }
}

nonisolated extension TradeSeries {
    /// The unbroken run each point belongs to, so the chart never joins
    /// prints across a gap. The web's rule (`isGap` in tradeDetail.js):
    /// inside one New York day, more than three bars missing; across days, a
    /// weekday with no bar (two for daily bars, so a holiday is not a gap).
    /// Nights and weekends are not gaps.
    var runs: [Int] {
        var newYork = Calendar(identifier: .gregorian)
        newYork.timeZone = TimeZone(identifier: "America/New_York") ?? newYork.timeZone
        let step: TimeInterval = switch timeframe.lowercased() {
        case "5min": 300
        case "30min": 1_800
        case "1day": 86_400
        default: 3_600
        }
        var out: [Int] = []
        out.reserveCapacity(points.count)
        var run = 0
        for i in points.indices {
            if i > 0, Self.isGap(points[i - 1].ts, points[i].ts, step: step, daily: isDaily, calendar: newYork) {
                run += 1
            }
            out.append(run)
        }
        return out
    }

    static func isGap(_ a: Date, _ b: Date, step: TimeInterval, daily: Bool, calendar: Calendar) -> Bool {
        let dayA = calendar.startOfDay(for: a)
        let dayB = calendar.startOfDay(for: b)
        if dayA == dayB { return !daily && b.timeIntervalSince(a) > 3 * step }
        var weekdays = 0
        var day = calendar.date(byAdding: .day, value: 1, to: dayA) ?? dayB
        while day < dayB, weekdays <= 1 {
            if !calendar.isDateInWeekend(day) { weekdays += 1 }
            day = calendar.date(byAdding: .day, value: 1, to: day) ?? dayB
        }
        return weekdays > (daily ? 1 : 0)
    }
}

/// One trade's screen: the trade, the chart shown, and the scrub.
///
/// Loads once when the screen opens; pull to refresh asks again. A failed
/// refresh keeps the trade on screen, and a cancellation changes nothing.
/// Read-only: it never places, changes or cancels an order.
@Observable
final class TradeDetailModel {
    let route: TradeRoute
    private(set) var state: Loadable<TradeDetailResponse> = .loading
    /// The chart picked with the toggle; `shownChart` falls back when that
    /// series is missing.
    private(set) var chart: TradeChartKind = .underlying
    var scrubIndex: Int?

    @ObservationIgnored private let repository: () -> TradeDetailRepository

    init(route: TradeRoute, repository: @escaping () -> TradeDetailRepository) {
        self.route = route
        self.repository = repository
    }

    var trade: TradeDetail? { state.value?.trade }

    /// The series that can be drawn (two or more points), underlying first.
    var chartKinds: [TradeChartKind] {
        guard let series = trade?.series else { return [] }
        return TradeChartKind.allCases.filter { series.series(for: $0)?.isDrawable == true }
    }

    /// Stock | Option shows only when both series exist.
    var showsChartToggle: Bool { chartKinds.count > 1 }

    var shownChart: TradeChartKind? {
        let kinds = chartKinds
        return kinds.contains(chart) ? chart : kinds.first
    }

    var shownSeries: TradeSeries? {
        shownChart.flatMap { trade?.series.series(for: $0) }
    }

    func select(_ kind: TradeChartKind) {
        guard kind != chart else { return }
        chart = kind
        scrubIndex = nil
    }

    // MARK: Loading

    /// The first load; nothing when the trade is already here.
    func load() async {
        if state.value != nil { return }
        await fetch()
    }

    /// Pull to refresh and Retry: always asks.
    func reload() async {
        await fetch()
    }

    private func fetch() async {
        do {
            let value = try await repository().trade(route.brokerageId, orderId: route.orderId)
            state = .loaded(value)
            if let i = scrubIndex, i >= (shownSeries?.points.count ?? 0) { scrubIndex = nil }
        } catch {
            if error.isCancellationOrTaskCancelled { return }
            if state.value == nil { state = .failed(error) }
        }
    }
}

// MARK: - Text

/// A label and value for a key-value row, with the value's colour.
nonisolated struct TradeDetailRow: Hashable, Sendable {
    let label: String
    let value: String
    var tone: TradeDetailTone = .plain
}

nonisolated enum TradeDetailTone: Hashable, Sendable {
    case plain, gain, loss

    /// Gain at or above zero, loss below; plain for nil.
    init(_ v: Double?) {
        guard let v, !v.isNaN else {
            self = .plain
            return
        }
        self = v >= 0 ? .gain : .loss
    }
}

/// A leg row: "Sell to open" over "1 ct · $0.50 · Dec 3, 10:14 AM", the
/// cash flow on the right.
nonisolated struct TradeLegText: Hashable, Sendable {
    let title: String
    let subtitle: String?
    let value: String
    var tone: TradeDetailTone = .plain
}

/// The line over the chart: the price, its time, and what the position was
/// worth (option view) or how far the price sat from the strike.
nonisolated struct TradeScrubReadout: Hashable, Sendable {
    let price: String
    let time: String
    let detail: String?
}

/// Every word and figure the trade screen shows, as pure functions of the
/// trade, so the screen only lays them out. Dates read in `calendar`'s
/// time zone; a year shows only when it is not `now`'s.
nonisolated enum TradeDetailText {
    static let unsupportedTitle = "Trade details aren't available for this account"
    static let unsupportedSubtitle = "Only Alpaca accounts show the trade behind an order"

    // MARK: Header

    /// "ARES $130 Put"; the symbol when the server sent no title.
    static func title(_ t: TradeDetail) -> String {
        if !t.title.isEmpty { return t.title }
        return t.symbol.isEmpty ? "Trade" : stockDisplayTitle(t.symbol)
    }

    /// "Closed", "Expired", "Assigned", "Exercised", "Open", "Not filled".
    static func statusWord(_ t: TradeDetail) -> String {
        switch t.status {
        case "open": return "Open"
        case "unfilled": return "Not filled"
        case "closed":
            switch t.closeReason {
            case "expired": return "Expired"
            case "assigned": return "Assigned"
            case "exercised": return "Exercised"
            default: return "Closed"
            }
        case "": return "Trade"
        default: return OrderRowText.sentenceCase(t.status)
        }
    }

    /// "Closed · Dec 3 → Dec 7 · 4 days", "Open · Dec 3 → now · 6 days",
    /// "Not filled · Canceled · Dec 5".
    static func statusLine(_ t: TradeDetail, now: Date, calendar: Calendar) -> String {
        if t.isUnfilled { return unfilledStatusLine(t, now: now, calendar: calendar) }
        var parts = [statusWord(t)]
        let opened = t.openedAt.map { day($0, now: now, calendar: calendar) }
        let closed = t.isOpen ? "now" : t.closedAt.map { day($0, now: now, calendar: calendar) }
        switch (opened, closed) {
        case let (o?, c?): parts.append("\(o) → \(c)")
        case let (o?, nil): parts.append("Since \(o)")
        case let (nil, c?) where c != "now": parts.append(c)
        default: break
        }
        if let held = heldDays(t, now: now) { parts.append(daysText(held)) }
        return parts.joined(separator: " · ")
    }

    /// "Not filled · Canceled · Dec 5", from the tapped order.
    static func unfilledStatusLine(_ t: TradeDetail, now: Date, calendar: Calendar) -> String {
        var parts = ["Not filled"]
        if let a = t.tappedAttempt {
            parts.append(attemptStatusWord(a))
            if let when = a.endedAt ?? a.submittedAt { parts.append(day(when, now: now, calendar: calendar)) }
        }
        return parts.joined(separator: " · ")
    }

    /// An unfilled order's status: "Working" while it can still fill, else
    /// the order book's word ("Canceled", "Expired", "Rejected").
    static func attemptStatusWord(_ a: TradeAttempt) -> String {
        if isWorking(a.status) { return "Working" }
        return OrderRowText.statusText(BrokerOrder(id: a.orderId, symbol: "", side: a.side, status: a.status))
    }

    static func isWorking(_ status: String) -> Bool {
        ["", "new", "accepted", "pending_new", "accepted_for_bidding", "calculated", "partially_filled", "held", "pending_replace"].contains(status)
    }

    /// Days the trade ran: the server's `days_held`, else opened → closed
    /// (or now, while open).
    static func heldDays(_ t: TradeDetail, now: Date) -> Double? {
        if let d = t.math.daysHeld { return d }
        guard let opened = t.openedAt, let end = t.closedAt ?? (t.isOpen ? now : nil) else { return nil }
        return max(end.timeIntervalSince(opened), 0) / 86_400
    }

    /// "Under a day", "1 day", "4 days".
    static func daysText(_ days: Double) -> String {
        if days < 1 { return "Under a day" }
        let n = Int(days.rounded())
        return n == 1 ? "1 day" : "\(n) days"
    }

    // MARK: P&L

    /// "+$50.00", "-$120.00"; nil when there is no figure.
    static func pnlFigure(_ p: TradePnl) -> String? {
        p.total.map { fmtPnl($0) }
    }

    /// "-240.00% of premium", "+12.50% on cost".
    static func pnlPercent(_ p: TradePnl) -> String? {
        guard let pct = p.pct, !pct.isNaN else { return nil }
        switch p.pctBasis {
        case "premium": return "\(fmtPct(pct)) of premium"
        case "cost": return "\(fmtPct(pct)) on cost"
        default: return fmtPct(pct)
        }
    }

    /// Under the figure: "Realized" for a finished trade; for an open one,
    /// what is unrealized and the mark it uses.
    static func pnlCaption(_ t: TradeDetail) -> String? {
        let p = t.pnl
        guard p.total != nil else { return nil }
        if p.final { return "Realized" }
        var parts: [String] = []
        if let r = p.realized, r != 0 { parts.append("\(fmtPnl(r)) realized") }
        if let u = p.unrealized { parts.append("\(fmtPnl(u)) unrealized") }
        if let mark = t.math.markPrice { parts.append("marked at \(fmtMoney(mark))") }
        return parts.isEmpty ? "Not final" : parts.joined(separator: " · ")
    }

    /// What shows instead of a figure, with its explanation; nil when there
    /// is a figure.
    static func noPnl(_ t: TradeDetail) -> (title: String, detail: String?)? {
        guard t.pnl.total == nil else { return nil }
        if t.isUnfilled {
            let working = t.tappedAttempt.map { isWorking($0.status) } ?? false
            return working
                ? ("Not filled yet", "The order is still working")
                : ("This order never filled", "Nothing was bought or sold")
        }
        if t.incomplete {
            return ("Incomplete history", "The order that opened this trade wasn't found, so there is no profit figure")
        }
        return ("No profit figure", nil)
    }

    // MARK: Quantities

    /// "1 ct", "3 ct", "100 sh".
    static func qtyShort(_ qty: Double, isOption: Bool) -> String {
        "\(OrderRowText.qtyNumber(qty)) \(isOption ? "ct" : "sh")"
    }

    /// "1 contract short", "2 contracts", "100 shares".
    static func sizeText(_ t: TradeDetail) -> String {
        let n = OrderRowText.qtyNumber(t.qty)
        let unit = t.isOption ? (t.qty == 1 ? "contract" : "contracts") : (t.qty == 1 ? "share" : "shares")
        return "\(n) \(unit)\(t.isShort ? " short" : "")"
    }

    // MARK: Legs

    static func legText(_ leg: TradeLeg, trade: TradeDetail, now: Date, calendar: Calendar) -> TradeLegText {
        let title = leg.label.isEmpty ? OrderRowText.sentenceCase(leg.kind) : leg.label
        var parts: [String] = []
        if leg.tapped { parts.append("This order") }
        parts.append(qtyShort(leg.qty, isOption: trade.isOption))
        parts.append(fmtMoney(leg.price))
        if let at = leg.at { parts.append(dayTime(at, now: now, calendar: calendar)) }
        return TradeLegText(
            title: title,
            subtitle: parts.joined(separator: " · "),
            value: leg.amount == 0 ? fmtMoney(0.0) : fmtPnl(leg.amount),
            tone: leg.amount == 0 ? .plain : TradeDetailTone(leg.amount)
        )
    }

    /// A filled order's mechanics: "Limit · limit $0.55 · DAY · filled in 4s",
    /// the fill price on the right. nil for a leg with no order behind it
    /// (an expiry or assignment).
    static func legMechanics(_ leg: TradeLeg) -> TradeLegText? {
        guard leg.orderId != nil || leg.type != nil else { return nil }
        let title = leg.label.isEmpty ? OrderRowText.sentenceCase(leg.kind) : leg.label
        var parts: [String] = []
        if leg.tapped { parts.append("This order") }
        if let type = leg.type { parts.append(OrderRowText.sentenceCase(type)) }
        if let limit = leg.limitPrice { parts.append("limit \(fmtMoney(limit))") }
        if let tif = leg.timeInForce { parts.append(tif.uppercased()) }
        if let s = leg.secondsToFill, s >= 0 { parts.append("filled in \(fmtDuration(s.rounded()))") }
        return TradeLegText(title: title, subtitle: parts.joined(separator: " · "), value: "Filled at \(fmtMoney(leg.price))")
    }

    /// An attempt's left-hand lines: "Buy · Limit · 1 ct" over "This order ·
    /// DAY · sent Dec 5, 10:02 AM". The right-hand figure and status come
    /// from `OrderRowText` on `TradeAttempt.asOrder`.
    static func attemptLines(_ a: TradeAttempt, trade: TradeDetail, now: Date, calendar: Calendar) -> (title: String, subtitle: String?) {
        let row = OrderRowText(a.asOrder(symbol: trade.symbol), now: now, calendar: calendar)
        var parts: [String] = []
        if a.tapped { parts.append("This order") }
        if let tif = a.timeInForce { parts.append(tif.uppercased()) }
        if let sent = a.submittedAt { parts.append("sent \(dayTime(sent, now: now, calendar: calendar))") }
        return (row.subtitle ?? row.title, parts.isEmpty ? nil : parts.joined(separator: " · "))
    }

    /// "Order 1a2b3c4d…": the tapped order's id, shortened.
    static func shortId(_ id: String) -> String {
        id.count > 8 ? "\(id.prefix(8))…" : id
    }

    // MARK: The maths

    static func mathRows(_ t: TradeDetail, now: Date) -> [TradeDetailRow] {
        let m = t.math
        var rows: [TradeDetailRow] = []
        func money(_ label: String, _ v: Double?) {
            if let v { rows.append(TradeDetailRow(label: label, value: fmtMoney(v))) }
        }
        func pct(_ label: String, _ v: Double?) {
            if let v, !v.isNaN { rows.append(TradeDetailRow(label: label, value: fmtPct(v), tone: TradeDetailTone(v))) }
        }
        func cushion(_ label: String, _ v: Double?) {
            if let v, !v.isNaN { rows.append(TradeDetailRow(label: label, value: cushionText(v))) }
        }
        if t.qty > 0 { rows.append(TradeDetailRow(label: "Size", value: sizeText(t))) }
        money("Premium collected", m.premiumCollected)
        money("Breakeven", m.breakeven)
        money("Collateral", m.collateral)
        pct("Return on collateral", m.returnOnCollateralPct)
        pct("Annualized", m.annualizedPct)
        pct("Share of max profit", m.pctOfMaxProfit)
        if let held = heldDays(t, now: now) { rows.append(TradeDetailRow(label: "Days held", value: daysText(held))) }
        if let dte = m.dteAtOpen, !dte.isNaN {
            let n = Int(dte.rounded())
            rows.append(TradeDetailRow(label: "Days to expiry at open", value: n == 1 ? "1 day" : "\(n) days"))
        }
        cushion("Cushion at open", m.cushionAtOpenPct)
        cushion("Cushion at close", m.cushionAtClosePct)
        money("Average entry", m.avgEntryPrice)
        money("Average exit", m.avgExitPrice)
        money("Cost basis", m.costBasis)
        money("Proceeds", m.proceeds)
        money(t.isOpen ? "Latest mark" : "Mark", m.markPrice)
        if let a = t.assigned {
            rows.append(TradeDetailRow(label: "Assigned", value: "\(OrderRowText.qtyNumber(a.shares)) sh at \(fmtMoney(a.price))"))
        }
        return rows
    }

    /// "4.17% above strike", "1.20% below strike".
    static func cushionText(_ pct: Double) -> String {
        "\(DartNumberFormat.toStringAsFixed(abs(pct), 2))% \(pct >= 0 ? "above" : "below") strike"
    }

    // MARK: Market

    static func marketRows(_ t: TradeDetail) -> [TradeDetailRow] {
        let c = t.context
        let u = t.underlying.isEmpty ? "Underlying" : t.underlying
        var rows: [TradeDetailRow] = []
        if let v = c.underlyingChangePct, !v.isNaN {
            rows.append(TradeDetailRow(label: "\(u) over the trade", value: fmtPct(v), tone: TradeDetailTone(v)))
        }
        if let v = c.spyChangePct, !v.isNaN {
            rows.append(TradeDetailRow(label: "SPY over the trade", value: fmtPct(v), tone: TradeDetailTone(v)))
        }
        if let v = c.underlyingAtOpen { rows.append(TradeDetailRow(label: "\(u) at open", value: fmtMoney(v))) }
        if let v = c.underlyingAtClose { rows.append(TradeDetailRow(label: t.isOpen ? "\(u) now" : "\(u) at close", value: fmtMoney(v))) }
        if let v = c.underlyingHigh { rows.append(TradeDetailRow(label: "\(u) high", value: fmtMoney(v))) }
        if let v = c.underlyingLow { rows.append(TradeDetailRow(label: "\(u) low", value: fmtMoney(v))) }
        if t.isOption, let touched = c.touchedStrike {
            rows.append(TradeDetailRow(label: "Reached the strike", value: touched ? "Yes" : "No", tone: touched ? .loss : .plain))
        }
        return rows
    }

    // MARK: Bot reasoning

    /// "Sell · Wheel", "Buy".
    static func reasonTitle(_ r: TradeReason) -> String {
        let side = r.side.isEmpty ? "Decision" : OrderRowText.sentenceCase(r.side)
        guard let strategy = r.strategy else { return side }
        return "\(side) · \(strategy)"
    }

    /// "Score 82 · Dec 3, 10:13 AM".
    static func reasonMeta(_ r: TradeReason, now: Date, calendar: Calendar) -> String? {
        var parts: [String] = []
        if let s = r.score, !s.isNaN { parts.append("Score \(OrderRowText.qtyNumber(s))") }
        if let at = r.at { parts.append(dayTime(at, now: now, calendar: calendar)) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    // MARK: Chart

    /// "30-minute bars": the idle caption under the chart's readout.
    static func timeframeText(_ timeframe: String) -> String? {
        switch timeframe.lowercased() {
        case "5min": return "5-minute bars"
        case "30min": return "30-minute bars"
        case "1hour": return "Hourly bars"
        case "1day": return "Daily bars"
        case "": return nil
        default: return timeframe
        }
    }

    /// The position's signed size just after `date`: the sum of the legs
    /// filled at or before it (+ bought, - sold).
    static func positionQty(at date: Date, legs: [TradeLeg]) -> Double {
        legs.reduce(0) { sum, leg in
            guard let at = leg.at, at <= date else { return sum }
            return sum + leg.signedQty
        }
    }

    static let noPosition = "No position"

    /// The readout at point `index` (the last point while not scrubbing).
    /// While not scrubbing, "No position" (a closed trade's last bar) gives
    /// way to the series caption. Daily bars read as New York dates, the
    /// day Alpaca stamps them with.
    static func readout(
        series: TradeSeries, index: Int?, chart: TradeChartKind, trade: TradeDetail,
        now: Date, calendar: Calendar
    ) -> TradeScrubReadout? {
        guard !series.points.isEmpty else { return nil }
        let i = min(max(index ?? series.points.count - 1, 0), series.points.count - 1)
        let point = series.points[i]
        let time: String
        if series.isDaily {
            var newYork = calendar
            newYork.timeZone = TimeZone(identifier: "America/New_York") ?? calendar.timeZone
            time = day(point.ts, now: now, calendar: newYork)
        } else {
            time = dayTime(point.ts, now: now, calendar: calendar)
        }
        let detail = readoutDetail(point, chart: chart, trade: trade)
        return TradeScrubReadout(
            price: fmtMoney(point.value),
            time: time,
            detail: index == nil && detail == noPosition ? nil : detail
        )
    }

    /// On the option view, and for a stock trade, what the position was
    /// worth at that point; on an option's stock view, the distance to the
    /// strike. nil for an incomplete trade (its starting size is unknown).
    static func readoutDetail(_ point: TradeSeriesPoint, chart: TradeChartKind, trade: TradeDetail) -> String? {
        if chart == .underlying, trade.isOption {
            guard let strike = trade.option?.strike, strike > 0 else { return nil }
            return cushionText((point.value - strike) / strike * 100)
        }
        guard !trade.incomplete, !trade.isUnfilled else { return nil }
        let held = positionQty(at: point.ts, legs: trade.legs)
        if abs(held) < 1e-9 { return noPosition }
        let value = abs(held) * point.value * trade.multiplier
        return held < 0 ? "Cost to close \(fmtMoney(value))" : "Position worth \(fmtMoney(value))"
    }

    // MARK: Dates

    /// "Dec 3"; "Dec 3, 2025" in another year.
    static func day(_ date: Date, now: Date, calendar: Calendar) -> String {
        formatter(sameYear(date, now, calendar) ? "MMM d" : "MMM d, yyyy", calendar).string(from: date)
    }

    /// "Dec 3, 10:14 AM"; "Dec 3, 2025, 10:14 AM" in another year.
    static func dayTime(_ date: Date, now: Date, calendar: Calendar) -> String {
        formatter(sameYear(date, now, calendar) ? "MMM d, h:mm a" : "MMM d, yyyy, h:mm a", calendar).string(from: date)
    }

    private static func sameYear(_ a: Date, _ b: Date, _ calendar: Calendar) -> Bool {
        calendar.component(.year, from: a) == calendar.component(.year, from: b)
    }

    private static func formatter(_ pattern: String, _ calendar: Calendar) -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.calendar = Calendar(identifier: .gregorian)
        f.timeZone = calendar.timeZone
        f.dateFormat = pattern
        return f
    }
}
