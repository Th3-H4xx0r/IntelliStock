import Foundation

// `GET /brokerages/{id}/trades/{order_id}`: the round trip an order belongs
// to, built on the server (pairing, P&L, both price series, markers). The
// app only draws it.
//
// Decoded leniently, like `BrokerOrder`: a missing or mistyped field falls
// back (nil, "", 0, [], false) rather than failing the whole trade. Numbers
// are read as JSON numbers or numeric strings. Enum words stay as the
// server's raw lowercase strings, so a value the app does not know still
// shows.

/// What the endpoint answered with.
nonisolated enum TradeDetailKind: String, Hashable, Sendable {
    /// The round trip (or FIFO lot, for a stock) the order belongs to.
    case trade
    /// An order that never filled, outside any open trade.
    case unfilledOrder = "unfilled_order"
}

/// The whole response.
nonisolated struct TradeDetailResponse: Hashable, Sendable {
    let brokerageId: String
    /// False for a brokerage without trade detail (anything but Alpaca).
    let supported: Bool
    let kind: TradeDetailKind?
    let trade: TradeDetail?

    init(brokerageId: String = "", supported: Bool = true, kind: TradeDetailKind? = nil, trade: TradeDetail? = nil) {
        self.brokerageId = brokerageId
        self.supported = supported
        self.kind = kind
        self.trade = trade
    }

    /// A missing `supported` reads as true when a trade came with it.
    init(json: JSON) {
        let trade = json["trade"].isObject ? TradeDetail(json: json["trade"]) : nil
        self.init(
            brokerageId: json["brokerage_id"].stringOr(""),
            supported: json["supported"].boolValue ?? (trade != nil),
            kind: tradeWord(json["kind"]).flatMap(TradeDetailKind.init(rawValue:)),
            trade: trade
        )
    }
}

/// An option's terms.
nonisolated struct TradeOptionTerms: Hashable, Sendable {
    /// `put` or `call`.
    let type: String
    let strike: Double?
    /// `YYYY-MM-DD`.
    let expiration: String

    init(type: String, strike: Double?, expiration: String) {
        self.type = type
        self.strike = strike
        self.expiration = expiration
    }

    init(json: JSON) {
        self.init(
            type: tradeWord(json["type"]) ?? "",
            strike: json["strike"].numOrParsedDouble,
            expiration: tradeText(json["expiration"]) ?? ""
        )
    }

    var isPut: Bool { type == "put" }
}

/// One trade: its legs, attempts, P&L, maths, market context, the bot's
/// reasons and the price series to draw.
nonisolated struct TradeDetail: Hashable, Sendable {
    /// The OCC contract or the ticker, upper case.
    let symbol: String
    /// The ticker (the symbol itself for a stock).
    let underlying: String
    /// `us_option` or `us_equity`.
    let assetClass: String
    let option: TradeOptionTerms?
    /// "ARES $130 Put", "TQQQ".
    let title: String
    /// `long` or `short`.
    let direction: String
    /// `open`, `closed` or `unfilled`.
    let status: String
    /// `closed`, `expired`, `assigned`, `exercised`; nil while open.
    let closeReason: String?
    /// The opening leg was not found: P&L is null rather than a guess.
    let incomplete: Bool
    /// Peak absolute size; matched shares for a stock lot.
    let qty: Double
    /// 100 for an option, 1 for a stock.
    let multiplier: Double
    let tappedOrderId: String
    let openedAt: Date?
    let closedAt: Date?
    let legs: [TradeLeg]
    let attempts: [TradeAttempt]
    let pnl: TradePnl
    let math: TradeMath
    let context: TradeMarketContext
    let reasoning: [TradeReason]
    let assigned: TradeAssignment?
    let series: TradeSeriesPair
    let notes: [String]

    init(
        symbol: String,
        underlying: String = "",
        assetClass: String = "",
        option: TradeOptionTerms? = nil,
        title: String = "",
        direction: String = "",
        status: String = "",
        closeReason: String? = nil,
        incomplete: Bool = false,
        qty: Double = 0,
        multiplier: Double = 1,
        tappedOrderId: String = "",
        openedAt: Date? = nil,
        closedAt: Date? = nil,
        legs: [TradeLeg] = [],
        attempts: [TradeAttempt] = [],
        pnl: TradePnl = TradePnl(),
        math: TradeMath = TradeMath(),
        context: TradeMarketContext = TradeMarketContext(),
        reasoning: [TradeReason] = [],
        assigned: TradeAssignment? = nil,
        series: TradeSeriesPair = TradeSeriesPair(),
        notes: [String] = []
    ) {
        self.symbol = symbol
        self.underlying = underlying
        self.assetClass = assetClass
        self.option = option
        self.title = title
        self.direction = direction
        self.status = status
        self.closeReason = closeReason
        self.incomplete = incomplete
        self.qty = qty
        self.multiplier = multiplier
        self.tappedOrderId = tappedOrderId
        self.openedAt = openedAt
        self.closedAt = closedAt
        self.legs = legs
        self.attempts = attempts
        self.pnl = pnl
        self.math = math
        self.context = context
        self.reasoning = reasoning
        self.assigned = assigned
        self.series = series
        self.notes = notes
    }

    init(json: JSON) {
        let symbol = (tradeText(json["symbol"]) ?? "").uppercased()
        let option = json["option"].isObject ? TradeOptionTerms(json: json["option"]) : nil
        let assetClass = tradeWord(json["asset_class"]) ?? (option != nil || isOccOptionSymbol(symbol) ? "us_option" : "us_equity")
        let multiplier = json["multiplier"].numOrParsedDouble ?? (assetClass == "us_option" ? Double(kOptionMultiplier) : 1)
        self.init(
            symbol: symbol,
            underlying: (tradeText(json["underlying"]) ?? parseOccSymbol(symbol)?.underlying ?? symbol).uppercased(),
            assetClass: assetClass,
            option: option,
            title: tradeText(json["title"]) ?? "",
            direction: tradeWord(json["direction"]) ?? "",
            status: tradeWord(json["status"]) ?? "",
            closeReason: tradeWord(json["close_reason"]),
            incomplete: json["incomplete"].bool,
            qty: json["qty"].numOrParsedDouble ?? 0,
            multiplier: multiplier,
            tappedOrderId: json["tapped_order_id"].stringOr(""),
            openedAt: parseDateTime(json["opened_at"]),
            closedAt: parseDateTime(json["closed_at"]),
            legs: json["legs"].objectElements.map(TradeLeg.init(json:)),
            attempts: json["attempts"].objectElements.map(TradeAttempt.init(json:)),
            pnl: TradePnl(json: json["pnl"]),
            math: TradeMath(json: json["math"]),
            context: TradeMarketContext(json: json["context"]),
            reasoning: json["reasoning"].objectElements.map(TradeReason.init(json:)),
            assigned: json["assigned"].isObject ? TradeAssignment(json: json["assigned"]) : nil,
            series: TradeSeriesPair(json: json["series"]),
            notes: json["notes"].arrayValue.compactMap { tradeText($0) }
        )
    }

    var isOption: Bool { assetClass == "us_option" }
    var isShort: Bool { direction == "short" }
    var isOpen: Bool { status == "open" }
    var isUnfilled: Bool { status == "unfilled" }

    /// The tapped attempt, else the first one.
    var tappedAttempt: TradeAttempt? { attempts.first { $0.tapped } ?? attempts.first }
}

/// One fill inside the trade (or an expiry, assignment or exercise).
nonisolated struct TradeLeg: Hashable, Sendable {
    let orderId: String?
    /// `open`, `add`, `reduce`, `close`, `expiry`, `assignment`, `exercise`.
    let kind: String
    /// `buy` or `sell`.
    let side: String
    /// "Sell to open".
    let label: String
    let qty: Double
    /// Per share.
    let price: Double
    /// Signed cash flow in dollars: + received, - paid.
    let amount: Double
    let at: Date?
    let type: String?
    let limitPrice: Double?
    let timeInForce: String?
    let submittedAt: Date?
    let secondsToFill: Double?
    let tapped: Bool

    init(
        orderId: String? = nil, kind: String, side: String, label: String = "", qty: Double, price: Double,
        amount: Double, at: Date?, type: String? = nil, limitPrice: Double? = nil, timeInForce: String? = nil,
        submittedAt: Date? = nil, secondsToFill: Double? = nil, tapped: Bool = false
    ) {
        self.orderId = orderId
        self.kind = kind
        self.side = side
        self.label = label
        self.qty = qty
        self.price = price
        self.amount = amount
        self.at = at
        self.type = type
        self.limitPrice = limitPrice
        self.timeInForce = timeInForce
        self.submittedAt = submittedAt
        self.secondsToFill = secondsToFill
        self.tapped = tapped
    }

    init(json: JSON) {
        self.init(
            orderId: tradeText(json["order_id"]),
            kind: tradeWord(json["kind"]) ?? "",
            side: tradeWord(json["side"]) ?? "",
            label: tradeText(json["label"]) ?? "",
            qty: json["qty"].numOrParsedDouble ?? 0,
            price: json["price"].numOrParsedDouble ?? 0,
            amount: json["amount"].numOrParsedDouble ?? 0,
            at: parseDateTime(json["at"]),
            type: tradeWord(json["type"]),
            limitPrice: json["limit_price"].numOrParsedDouble,
            timeInForce: tradeWord(json["time_in_force"]),
            submittedAt: parseDateTime(json["submitted_at"]),
            secondsToFill: json["seconds_to_fill"].numOrParsedDouble,
            tapped: json["tapped"].bool
        )
    }

    /// +qty for a buy, -qty for a sell.
    var signedQty: Double { side == "sell" ? -qty : qty }
}

/// An order on the symbol inside the trade that never filled (or the tapped
/// order itself, for an unfilled order).
nonisolated struct TradeAttempt: Hashable, Sendable {
    let orderId: String
    let side: String
    let type: String?
    /// Alpaca's raw status.
    let status: String
    let qty: Double?
    let limitPrice: Double?
    let stopPrice: Double?
    let timeInForce: String?
    let submittedAt: Date?
    let endedAt: Date?
    let tapped: Bool

    init(
        orderId: String, side: String, type: String? = nil, status: String, qty: Double? = nil,
        limitPrice: Double? = nil, stopPrice: Double? = nil, timeInForce: String? = nil,
        submittedAt: Date? = nil, endedAt: Date? = nil, tapped: Bool = false
    ) {
        self.orderId = orderId
        self.side = side
        self.type = type
        self.status = status
        self.qty = qty
        self.limitPrice = limitPrice
        self.stopPrice = stopPrice
        self.timeInForce = timeInForce
        self.submittedAt = submittedAt
        self.endedAt = endedAt
        self.tapped = tapped
    }

    init(json: JSON) {
        self.init(
            orderId: json["order_id"].stringOr(""),
            side: tradeWord(json["side"]) ?? "",
            type: tradeWord(json["type"]),
            status: tradeWord(json["status"]) ?? "",
            qty: json["qty"].numOrParsedDouble,
            limitPrice: json["limit_price"].numOrParsedDouble,
            stopPrice: json["stop_price"].numOrParsedDouble,
            timeInForce: tradeWord(json["time_in_force"]),
            submittedAt: parseDateTime(json["submitted_at"]),
            endedAt: parseDateTime(json["ended_at"]),
            tapped: json["tapped"].bool
        )
    }

    /// The attempt as an order-book row, so it reads with the same words and
    /// status dot as the Orders section.
    func asOrder(symbol: String) -> BrokerOrder {
        BrokerOrder(
            id: orderId, symbol: symbol, side: side, type: type, status: status, qty: qty,
            limitPrice: limitPrice, stopPrice: stopPrice, timeInForce: timeInForce,
            submittedAt: submittedAt, canceledAt: endedAt
        )
    }
}

/// Profit and loss. Every figure is null for an incomplete trade and for an
/// unfilled order.
nonisolated struct TradePnl: Hashable, Sendable {
    let realized: Double?
    let unrealized: Double?
    let total: Double?
    /// Percent units: 12.5 is 12.5%.
    let pct: Double?
    /// `premium` or `cost`.
    let pctBasis: String?
    /// The trade is over; the figure will not change.
    let final: Bool

    init(realized: Double? = nil, unrealized: Double? = nil, total: Double? = nil, pct: Double? = nil, pctBasis: String? = nil, final: Bool = false) {
        self.realized = realized
        self.unrealized = unrealized
        self.total = total
        self.pct = pct
        self.pctBasis = pctBasis
        self.final = final
    }

    init(json: JSON) {
        self.init(
            realized: json["realized"].numOrParsedDouble,
            unrealized: json["unrealized"].numOrParsedDouble,
            total: json["total"].numOrParsedDouble,
            pct: json["pct"].numOrParsedDouble,
            pctBasis: tradeWord(json["pct_basis"]),
            final: json["final"].bool
        )
    }
}

/// The trade's maths; a field that does not apply is nil.
nonisolated struct TradeMath: Hashable, Sendable {
    var premiumCollected: Double?
    var breakeven: Double?
    var collateral: Double?
    var returnOnCollateralPct: Double?
    var annualizedPct: Double?
    var daysHeld: Double?
    var dteAtOpen: Double?
    var pctOfMaxProfit: Double?
    var cushionAtOpenPct: Double?
    var cushionAtClosePct: Double?
    var avgEntryPrice: Double?
    var avgExitPrice: Double?
    var costBasis: Double?
    var proceeds: Double?
    var markPrice: Double?

    init() {}

    init(json: JSON) {
        premiumCollected = json["premium_collected"].numOrParsedDouble
        breakeven = json["breakeven"].numOrParsedDouble
        collateral = json["collateral"].numOrParsedDouble
        returnOnCollateralPct = json["return_on_collateral_pct"].numOrParsedDouble
        annualizedPct = json["annualized_pct"].numOrParsedDouble
        daysHeld = json["days_held"].numOrParsedDouble
        dteAtOpen = json["dte_at_open"].numOrParsedDouble
        pctOfMaxProfit = json["pct_of_max_profit"].numOrParsedDouble
        cushionAtOpenPct = json["cushion_at_open_pct"].numOrParsedDouble
        cushionAtClosePct = json["cushion_at_close_pct"].numOrParsedDouble
        avgEntryPrice = json["avg_entry_price"].numOrParsedDouble
        avgExitPrice = json["avg_exit_price"].numOrParsedDouble
        costBasis = json["cost_basis"].numOrParsedDouble
        proceeds = json["proceeds"].numOrParsedDouble
        markPrice = json["mark_price"].numOrParsedDouble
    }
}

/// The underlying and the market over the trade.
nonisolated struct TradeMarketContext: Hashable, Sendable {
    var underlyingAtOpen: Double?
    var underlyingAtClose: Double?
    var underlyingChangePct: Double?
    var spyChangePct: Double?
    var underlyingHigh: Double?
    var underlyingLow: Double?
    var touchedStrike: Bool?

    init() {}

    init(json: JSON) {
        underlyingAtOpen = json["underlying_at_open"].numOrParsedDouble
        underlyingAtClose = json["underlying_at_close"].numOrParsedDouble
        underlyingChangePct = json["underlying_change_pct"].numOrParsedDouble
        spyChangePct = json["spy_change_pct"].numOrParsedDouble
        underlyingHigh = json["underlying_high"].numOrParsedDouble
        underlyingLow = json["underlying_low"].numOrParsedDouble
        touchedStrike = json["touched_strike"].boolValue
    }
}

/// One of the bot's decisions behind a leg.
nonisolated struct TradeReason: Hashable, Sendable {
    let at: Date?
    let side: String
    let strategy: String?
    let reason: String
    let score: Double?
    let source: String?

    init(at: Date? = nil, side: String, strategy: String? = nil, reason: String, score: Double? = nil, source: String? = nil) {
        self.at = at
        self.side = side
        self.strategy = strategy
        self.reason = reason
        self.score = score
        self.source = source
    }

    init(json: JSON) {
        self.init(
            at: parseDateTime(json["at"]),
            side: tradeWord(json["side"]) ?? "",
            strategy: tradeText(json["strategy"]),
            reason: tradeText(json["reason"]) ?? "",
            score: json["score"].numOrParsedDouble,
            source: tradeText(json["source"])
        )
    }
}

/// The stock an assignment left behind.
nonisolated struct TradeAssignment: Hashable, Sendable {
    let shares: Double
    let price: Double

    init(shares: Double, price: Double) {
        self.shares = shares
        self.price = price
    }

    init(json: JSON) {
        self.init(shares: json["shares"].numOrParsedDouble ?? 0, price: json["price"].numOrParsedDouble ?? 0)
    }
}

/// The two price series: the underlying (or the stock itself) and the
/// option contract's own premium. Either may be nil.
nonisolated struct TradeSeriesPair: Hashable, Sendable {
    let underlying: TradeSeries?
    let contract: TradeSeries?

    init(underlying: TradeSeries? = nil, contract: TradeSeries? = nil) {
        self.underlying = underlying
        self.contract = contract
    }

    init(json: JSON) {
        self.init(
            underlying: json["underlying"].isObject ? TradeSeries(json: json["underlying"]) : nil,
            contract: json["contract"].isObject ? TradeSeries(json: json["contract"]) : nil
        )
    }
}

/// One series with its fill markers, dashed levels and tinted bands.
nonisolated struct TradeSeries: Hashable, Sendable {
    let symbol: String
    /// `5Min`, `30Min`, `1Hour` or `1Day`.
    let timeframe: String
    /// Oldest first; a point without a readable time or value is dropped.
    let points: [TradeSeriesPoint]
    let markers: [TradeSeriesMarker]
    let levels: [TradeSeriesLevel]
    let bands: [TradeSeriesBand]

    init(symbol: String, timeframe: String = "", points: [TradeSeriesPoint], markers: [TradeSeriesMarker] = [], levels: [TradeSeriesLevel] = [], bands: [TradeSeriesBand] = []) {
        self.symbol = symbol
        self.timeframe = timeframe
        self.points = points
        self.markers = markers
        self.levels = levels
        self.bands = bands
    }

    init(json: JSON) {
        self.init(
            symbol: (tradeText(json["symbol"]) ?? "").uppercased(),
            timeframe: tradeText(json["timeframe"]) ?? "",
            points: json["points"].objectElements.compactMap(TradeSeriesPoint.init(json:)),
            markers: json["markers"].objectElements.compactMap(TradeSeriesMarker.init(json:)),
            levels: json["levels"].objectElements.compactMap(TradeSeriesLevel.init(json:)),
            bands: json["bands"].objectElements.map(TradeSeriesBand.init(json:))
        )
    }

    /// Enough points to draw a line.
    var isDrawable: Bool { points.count >= 2 }

    /// Daily bars: times read as dates only.
    var isDaily: Bool { timeframe.lowercased().hasSuffix("day") }
}

nonisolated struct TradeSeriesPoint: Hashable, Sendable {
    let ts: Date
    let value: Double

    init(ts: Date, value: Double) {
        self.ts = ts
        self.value = value
    }

    init?(json: JSON) {
        guard let ts = parseDateTime(json["ts"]), let value = json["value"].numOrParsedDouble, value.isFinite else { return nil }
        self.init(ts: ts, value: value)
    }
}

nonisolated struct TradeSeriesMarker: Hashable, Sendable {
    let ts: Date
    let value: Double
    /// A leg kind: `open`, `close`, `expiry`, `assignment`, …
    let kind: String
    let side: String
    /// "Sold put $0.50".
    let label: String

    init(ts: Date, value: Double, kind: String, side: String, label: String) {
        self.ts = ts
        self.value = value
        self.kind = kind
        self.side = side
        self.label = label
    }

    init?(json: JSON) {
        guard let ts = parseDateTime(json["ts"]), let value = json["value"].numOrParsedDouble, value.isFinite else { return nil }
        self.init(
            ts: ts,
            value: value,
            kind: tradeWord(json["kind"]) ?? "",
            side: tradeWord(json["side"]) ?? "",
            label: tradeText(json["label"]) ?? ""
        )
    }
}

nonisolated struct TradeSeriesLevel: Hashable, Sendable {
    let value: Double
    /// "Strike $130.00".
    let label: String
    /// `strike`, `breakeven`, `entry` or `limit`.
    let kind: String

    init(value: Double, label: String, kind: String) {
        self.value = value
        self.label = label
        self.kind = kind
    }

    init?(json: JSON) {
        guard let value = json["value"].numOrParsedDouble, value.isFinite else { return nil }
        self.init(value: value, label: tradeText(json["label"]) ?? "", kind: tradeWord(json["kind"]) ?? "")
    }
}

nonisolated struct TradeSeriesBand: Hashable, Sendable {
    /// nil runs to the bottom of the plot.
    let low: Double?
    /// nil runs to the top of the plot.
    let high: Double?
    /// `risk`.
    let kind: String

    init(low: Double?, high: Double?, kind: String) {
        self.low = low
        self.high = high
        self.kind = kind
    }

    init(json: JSON) {
        self.init(low: json["low"].numOrParsedDouble, high: json["high"].numOrParsedDouble, kind: tradeWord(json["kind"]) ?? "")
    }
}

/// A trimmed string; nil when absent or blank.
nonisolated private func tradeText(_ v: JSON) -> String? {
    guard let s = v.string?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty else { return nil }
    return s
}

/// A trimmed, lowercased enum word; nil when absent or blank.
nonisolated private func tradeWord(_ v: JSON) -> String? {
    tradeText(v)?.lowercased()
}

/// Reads one trade (`GET /brokerages/{id}/trades/{order_id}`). Read-only:
/// nothing here places, changes or cancels an order.
nonisolated struct TradeDetailRepository: Sendable {
    let client: ApiClient

    /// A 404 (unknown brokerage or order) and a 502 (Alpaca failed) throw
    /// the server's message.
    func trade(_ brokerageId: String, orderId: String) async throws -> TradeDetailResponse {
        let data = try await client.get(
            "/brokerages/\(TradeRepository.segment(brokerageId))/trades/\(TradeRepository.segment(orderId))"
        )
        return TradeDetailResponse(json: data)
    }
}
