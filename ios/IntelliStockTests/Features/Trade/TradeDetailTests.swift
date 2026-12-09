import Foundation
import SwiftUI
import Testing
@testable import IntelliStock

// Trade detail (tap an order, see the whole trade): decoding the contract,
// the request, the model's load and chart rules, and every derived word.

private func utcCalendar() -> Calendar {
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = TimeZone(identifier: "UTC")!
    return cal
}

private func utc(_ y: Int, _ mo: Int, _ d: Int, _ h: Int = 0, _ mi: Int = 0, _ s: Int = 0) -> Date {
    utcCalendar().date(from: DateComponents(year: y, month: mo, day: d, hour: h, minute: mi, second: s))!
}

private let now = utc(2026, 12, 9, 18)
private let cal = utcCalendar()

private func decode(_ body: String) throws -> TradeDetailResponse {
    TradeDetailResponse(json: try JSON(data: Data(body.utf8)))
}

private func trade(_ body: String) throws -> TradeDetail {
    try #require(try decode(body).trade)
}

// MARK: - Decoding

struct TradeDetailDecodingTests {
    @Test func decodesAClosedPut() throws {
        let r = try decode(TradeFixtures.closedPutLoss)
        #expect(r.brokerageId == "b1")
        #expect(r.supported)
        #expect(r.kind == .trade)
        let t = try #require(r.trade)
        #expect(t.symbol == "ARES261218P00130000")
        #expect(t.underlying == "ARES")
        #expect(t.isOption)
        #expect(t.option == TradeOptionTerms(type: "put", strike: 130, expiration: "2026-12-18"))
        #expect(t.title == "ARES $130 Put")
        #expect(t.isShort)
        #expect(t.status == "closed")
        #expect(t.closeReason == "closed")
        #expect(!t.incomplete)
        #expect(t.qty == 1)
        #expect(t.multiplier == 100)
        #expect(t.tappedOrderId == "ord-close-0001-aaaa")
        #expect(t.openedAt == utc(2026, 12, 3, 15, 14, 5))
        #expect(t.closedAt == utc(2026, 12, 7, 14, 31, 40))

        #expect(t.legs.count == 2)
        let close = t.legs[1]
        #expect(close.orderId == "ord-close-0001-aaaa")
        #expect(close.kind == "close")
        #expect(close.side == "buy")
        #expect(close.label == "Buy to close")
        #expect(close.price == 1.7)
        #expect(close.amount == -170)
        #expect(close.limitPrice == 1.75)
        #expect(close.timeInForce == "day")
        #expect(close.submittedAt == utc(2026, 12, 7, 14, 30))
        #expect(close.secondsToFill == 100)
        #expect(close.tapped)
        #expect(close.signedQty == 1)
        #expect(t.legs[0].signedQty == -1)

        #expect(t.attempts.count == 1)
        #expect(t.attempts[0].status == "canceled")
        #expect(t.attempts[0].limitPrice == 1.2)
        #expect(t.attempts[0].endedAt == utc(2026, 12, 5, 20, 59))
        #expect(!t.attempts[0].tapped)

        #expect(t.pnl == TradePnl(realized: -120, total: -120, pct: -240, pctBasis: "premium", final: true))
        #expect(t.math.premiumCollected == 50)
        #expect(t.math.breakeven == 129.5)
        #expect(t.math.costBasis == nil)
        #expect(t.context.touchedStrike == true)
        #expect(t.context.spyChangePct == -0.4)
        #expect(t.reasoning == [TradeReason(at: utc(2026, 12, 3, 15, 13, 30), side: "sell", strategy: "Wheel",
                                           reason: "IV rank 62, 3% cushion to the strike", score: 82, source: "wheel_scan")])
        #expect(t.assigned == nil)
        #expect(t.notes == ["Option prices are indicative, not OPRA."])
    }

    @Test func seriesDropPointsWithoutATimeOrValue() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        let u = try #require(t.series.underlying)
        #expect(u.symbol == "ARES")
        #expect(u.timeframe == "30Min")
        // "garbage" and a null value are dropped; a numeric string is read.
        #expect(u.points.map(\.value) == [134.2, 134.0, 132.0, 129.5, 128.6, 128.9])
        #expect(u.isDrawable)
        #expect(!u.isDaily)
        #expect(u.markers.map(\.label) == ["Sold put $0.50", "Bought back $1.70"])
        #expect(u.markers[0].kind == "open")
        #expect(u.markers[0].side == "sell")
        #expect(u.levels == [
            TradeSeriesLevel(value: 130, label: "Strike $130.00", kind: "strike"),
            TradeSeriesLevel(value: 129.5, label: "Breakeven $129.50", kind: "breakeven"),
        ])
        #expect(u.bands == [TradeSeriesBand(low: nil, high: 130, kind: "risk")])
        let c = try #require(t.series.contract)
        #expect(c.points.count == 4)
        #expect(c.levels.first?.kind == "entry")
    }

    @Test func aContractSeriesCanBeNull() throws {
        let t = try trade(TradeFixtures.expiredPut)
        #expect(t.series.contract == nil)
        #expect(t.series.underlying != nil)
        #expect(t.closeReason == "expired")
        #expect(t.legs[1].orderId == nil)
        #expect(t.legs[1].kind == "expiry")
        #expect(t.legs[1].type == nil)
    }

    @Test func anAssignmentNamesTheShares() throws {
        let t = try trade(TradeFixtures.assignedPut)
        #expect(t.assigned == TradeAssignment(shares: 100, price: 130))
        #expect(t.series.underlying == nil && t.series.contract == nil)
    }

    @Test func aStockTradeHasNoOptionAndAMultiplierOfOne() throws {
        let t = try trade(TradeFixtures.stockLot)
        #expect(!t.isOption)
        #expect(t.option == nil)
        #expect(t.multiplier == 1)
        #expect(t.pnl.pctBasis == "cost")
        #expect(t.math.daysHeld == nil)
        #expect(t.series.underlying?.isDaily == true)
    }

    @Test func anUnfilledOrderHasOnlyItsAttempt() throws {
        let r = try decode(TradeFixtures.unfilledOrder)
        #expect(r.kind == .unfilledOrder)
        let t = try #require(r.trade)
        #expect(t.isUnfilled)
        #expect(t.legs.isEmpty)
        #expect(t.pnl == TradePnl())
        #expect(t.tappedAttempt?.orderId == "ord-unfilled-0006")
        #expect(t.series.underlying?.levels == [TradeSeriesLevel(value: 48, label: "Limit $48.00", kind: "limit")])
    }

    @Test func anIncompleteTradeHasNoProfitFigure() throws {
        let t = try trade(TradeFixtures.incompletePut)
        #expect(t.incomplete)
        #expect(t.pnl.total == nil && t.pnl.realized == nil && t.pnl.pct == nil)
        #expect(t.openedAt == nil)
        // One bar is not a line.
        #expect(t.series.contract?.isDrawable == false)
    }

    @Test func unsupportedAndSparseBodiesDecode() throws {
        let r = try decode(TradeFixtures.unsupported)
        #expect(!r.supported)
        #expect(r.kind == nil)
        #expect(r.trade == nil)

        // Missing everything: falls back instead of failing.
        let bare = try decode(#"{"trade": {"symbol": " qqq261120c00510000 ", "qty": "2"}}"#)
        #expect(bare.supported)
        let t = try #require(bare.trade)
        #expect(t.symbol == "QQQ261120C00510000")
        #expect(t.underlying == "QQQ")
        #expect(t.assetClass == "us_option")
        #expect(t.multiplier == 100)
        #expect(t.qty == 2)
        #expect(t.legs.isEmpty && t.attempts.isEmpty && t.notes.isEmpty)
        #expect(t.pnl == TradePnl())
        #expect(t.series == TradeSeriesPair())
        #expect(TradeDetailResponse(json: .object([:])).trade == nil)
    }
}

// MARK: - Repository

struct TradeDetailRepositoryTests {
    @Test func getsTheTradeForTheOrder() async throws {
        let stub = DataStub(json: TradeFixtures.openPut)
        let r = try await TradeDetailRepository(client: stub.client).trade("b1", orderId: "ord-open-0004")
        #expect(r.trade?.title == "ARES $125 Put")
        #expect(stub.last?.method == "GET")
        #expect(stub.last?.path == "/brokerages/b1/trades/ord-open-0004")
        #expect(stub.requests.count == 1)
    }

    @Test func anUnknownOrderAndAnAlpacaFailureThrowTheServersMessage() async {
        let missing = DataStub(status: 404, json: #"{"detail": "Order not found"}"#)
        await #expect(throws: ApiError(message: "Order not found", statusCode: 404)) {
            _ = try await TradeDetailRepository(client: missing.client).trade("b1", orderId: "nope")
        }
        let broker = DataStub(status: 502, json: #"{"detail": "Couldn't load the trade from Alpaca"}"#)
        await #expect(throws: ApiError(message: "Couldn't load the trade from Alpaca", statusCode: 502)) {
            _ = try await TradeDetailRepository(client: broker.client).trade("b1", orderId: "o1")
        }
    }
}

// MARK: - Model

struct TradeDetailModelTests {
    private func model(_ stub: DataStub) -> TradeDetailModel {
        TradeDetailModel(route: TradeRoute(brokerageId: "b1", orderId: "o1"), repository: { TradeDetailRepository(client: stub.client) })
    }

    @Test func loadsOnceAndOffersBothCharts() async {
        let stub = DataStub(json: TradeFixtures.closedPutLoss)
        let m = model(stub)
        #expect(m.state.isLoading)
        await m.load()
        #expect(m.trade?.title == "ARES $130 Put")
        #expect(m.chartKinds == [.underlying, .contract])
        #expect(m.showsChartToggle)
        #expect(m.shownChart == .underlying)
        #expect(m.shownSeries?.symbol == "ARES")
        await m.load()
        #expect(stub.requests.count == 1)
    }

    @Test func theToggleSwitchesTheSeriesAndClearsTheScrub() async {
        let stub = DataStub(json: TradeFixtures.closedPutLoss)
        let m = model(stub)
        await m.load()
        m.scrubIndex = 3
        m.select(.contract)
        #expect(m.shownChart == .contract)
        #expect(m.shownSeries?.symbol == "ARES261218P00130000")
        #expect(m.scrubIndex == nil)
    }

    @Test func withOneSeriesThereIsNoToggle() async {
        let stub = DataStub(json: TradeFixtures.expiredPut)
        let m = model(stub)
        await m.load()
        #expect(m.chartKinds == [.underlying])
        #expect(!m.showsChartToggle)
        // A pick of the missing series falls back to the one there is.
        m.select(.contract)
        #expect(m.shownChart == .underlying)

        let single = DataStub(json: TradeFixtures.incompletePut)
        let m2 = model(single)
        await m2.load()
        #expect(m2.chartKinds == [.underlying])

        let none = DataStub(json: TradeFixtures.assignedPut)
        let m3 = model(none)
        await m3.load()
        #expect(m3.chartKinds.isEmpty)
        #expect(m3.shownSeries == nil)
    }

    @Test func aFailedFirstLoadShowsTheErrorThenRetryRecovers() async {
        let stub = DataStub(status: 502, json: #"{"detail": "Couldn't load the trade from Alpaca"}"#)
        let m = model(stub)
        await m.load()
        #expect(m.state.errorMessage == "Couldn't load the trade from Alpaca")
        stub.respond(json: TradeFixtures.openPut)
        await m.reload()
        #expect(m.trade?.status == "open")
    }

    @Test func aFailedRefreshKeepsTheTrade() async {
        let stub = DataStub(json: TradeFixtures.openPut)
        let m = model(stub)
        await m.load()
        stub.respond(status: 502, json: #"{"detail": "down"}"#)
        await m.reload()
        #expect(m.trade?.title == "ARES $125 Put")
        #expect(m.state.error == nil)
    }

    @Test func anUnsupportedAccountLoadsWithoutATrade() async {
        let stub = DataStub(json: TradeFixtures.unsupported)
        let m = model(stub)
        await m.load()
        #expect(m.state.value?.supported == false)
        #expect(m.trade == nil)
        #expect(m.chartKinds.isEmpty)
    }
}

// MARK: - Header text

struct TradeDetailHeaderTextTests {
    @Test func statusLines() throws {
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.closedPutLoss), now: now, calendar: cal) == "Closed · Dec 3 → Dec 7 · 4 days")
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.expiredPut), now: now, calendar: cal) == "Expired · Nov 20 → Dec 4 · 14 days")
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.assignedPut), now: now, calendar: cal) == "Assigned · Nov 13 → Nov 20 · 7 days")
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.openPut), now: now, calendar: cal) == "Open · Dec 3 → now · 6 days")
        // Another year shows its year; no days_held, so the dates are counted.
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.stockLot), now: now, calendar: cal) == "Closed · Dec 15, 2025 → Jan 6 · 22 days")
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.unfilledOrder), now: now, calendar: cal) == "Not filled · Canceled · Dec 5")
        // No opening date: the close date alone, no length.
        #expect(TradeDetailText.statusLine(try trade(TradeFixtures.incompletePut), now: now, calendar: cal) == "Closed · Dec 1")
    }

    @Test func statusWordsAndDays() {
        #expect(TradeDetailText.statusWord(TradeDetail(symbol: "X", status: "closed", closeReason: "exercised")) == "Exercised")
        #expect(TradeDetailText.statusWord(TradeDetail(symbol: "X", status: "closed")) == "Closed")
        #expect(TradeDetailText.daysText(0.3) == "Under a day")
        #expect(TradeDetailText.daysText(1.2) == "1 day")
        #expect(TradeDetailText.daysText(3.6) == "4 days")
        // An open trade without days_held counts to now.
        let open = TradeDetail(symbol: "X", status: "open", openedAt: utc(2026, 12, 7, 18))
        #expect(TradeDetailText.statusLine(open, now: now, calendar: cal) == "Open · Dec 7 → now · 2 days")
        #expect(TradeDetailText.attemptStatusWord(TradeAttempt(orderId: "a", side: "buy", status: "new")) == "Working")
        #expect(TradeDetailText.attemptStatusWord(TradeAttempt(orderId: "a", side: "buy", status: "expired")) == "Expired")
    }

    @Test func titlesFallBackToTheSymbol() {
        #expect(TradeDetailText.title(TradeDetail(symbol: "TQQQ", title: "TQQQ")) == "TQQQ")
        #expect(TradeDetailText.title(TradeDetail(symbol: "ARES261218P00130000")) == stockDisplayTitle("ARES261218P00130000"))
        #expect(TradeDetailText.title(TradeDetail(symbol: "")) == "Trade")
    }

    @Test func profitFigures() throws {
        let loss = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.pnlFigure(loss.pnl) == "-$120.00")
        #expect(TradeDetailText.pnlPercent(loss.pnl) == "-240.00% of premium")
        #expect(TradeDetailText.pnlCaption(loss) == "Realized")
        #expect(TradeDetailText.noPnl(loss) == nil)

        let open = try trade(TradeFixtures.openPut)
        #expect(TradeDetailText.pnlFigure(open.pnl) == "+$30.00")
        #expect(TradeDetailText.pnlPercent(open.pnl) == "+60.00% of premium")
        #expect(TradeDetailText.pnlCaption(open) == "+$30.00 unrealized · marked at $0.20")

        let stock = try trade(TradeFixtures.stockLot)
        #expect(TradeDetailText.pnlPercent(stock.pnl) == "+10.00% on cost")
        #expect(TradeDetailText.pnlPercent(TradePnl(total: 1, pct: 5)) == "+5.00%")
    }

    @Test func noFigureWhenThereIsNone() throws {
        let incomplete = try trade(TradeFixtures.incompletePut)
        #expect(TradeDetailText.pnlFigure(incomplete.pnl) == nil)
        #expect(TradeDetailText.pnlPercent(incomplete.pnl) == nil)
        #expect(TradeDetailText.pnlCaption(incomplete) == nil)
        #expect(TradeDetailText.noPnl(incomplete)?.title == "Incomplete history")

        let unfilled = try trade(TradeFixtures.unfilledOrder)
        #expect(TradeDetailText.pnlFigure(unfilled.pnl) == nil)
        #expect(TradeDetailText.noPnl(unfilled)?.title == "This order never filled")

        let working = TradeDetail(symbol: "X", status: "unfilled", attempts: [TradeAttempt(orderId: "a", side: "buy", status: "new", tapped: true)])
        #expect(TradeDetailText.noPnl(working)?.title == "Not filled yet")
    }
}

// MARK: - Section text

struct TradeDetailSectionTextTests {
    @Test func legRows() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        let open = TradeDetailText.legText(t.legs[0], trade: t, now: now, calendar: cal)
        #expect(open == TradeLegText(title: "Sell to open", subtitle: "1 ct · $0.50 · Dec 3, 3:14 PM", value: "+$50.00", tone: .gain))
        let close = TradeDetailText.legText(t.legs[1], trade: t, now: now, calendar: cal)
        #expect(close == TradeLegText(title: "Buy to close", subtitle: "This order · 1 ct · $1.70 · Dec 7, 2:31 PM", value: "-$170.00", tone: .loss))

        let expired = try trade(TradeFixtures.expiredPut)
        let expiry = TradeDetailText.legText(expired.legs[1], trade: expired, now: now, calendar: cal)
        #expect(expiry.value == "$0.00")
        #expect(expiry.tone == .plain)

        let stock = try trade(TradeFixtures.stockLot)
        #expect(TradeDetailText.legText(stock.legs[0], trade: stock, now: now, calendar: cal).subtitle == "10 sh · $50.00 · Dec 15, 2025, 2:35 PM")
    }

    @Test func orderMechanics() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.legMechanics(t.legs[0]) == TradeLegText(title: "Sell to open", subtitle: "Limit · limit $0.50 · DAY · filled in 4s", value: "Filled at $0.50"))
        #expect(TradeDetailText.legMechanics(t.legs[1])?.subtitle == "This order · Limit · limit $1.75 · DAY · filled in 1m 40s")
        // An expiry has no order behind it.
        let expired = try trade(TradeFixtures.expiredPut)
        #expect(TradeDetailText.legMechanics(expired.legs[1]) == nil)

        let lines = TradeDetailText.attemptLines(t.attempts[0], trade: t, now: now, calendar: cal)
        #expect(lines.title == "Buy · Limit · 1 ct")
        #expect(lines.subtitle == "DAY · sent Dec 5, 3:02 PM")
        let row = OrderRowText(t.attempts[0].asOrder(symbol: t.symbol), now: now, calendar: cal)
        #expect(row.value == "$1.20")
        #expect(row.detail == "Canceled · Dec 5")
        #expect(row.isQuiet)

        let unfilled = try trade(TradeFixtures.unfilledOrder)
        let tapped = TradeDetailText.attemptLines(try #require(unfilled.tappedAttempt), trade: unfilled, now: now, calendar: cal)
        #expect(tapped.title == "Buy · Limit · 5 sh")
        #expect(tapped.subtitle == "This order · DAY · sent Dec 5, 3:02 PM")
        #expect(TradeDetailText.shortId("ord-close-0001-aaaa") == "ord-clos…")
        #expect(TradeDetailText.shortId("abc") == "abc")
    }

    @Test func mathRowsHideWhatIsMissing() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.mathRows(t, now: now) == [
            TradeDetailRow(label: "Size", value: "1 contract short"),
            TradeDetailRow(label: "Premium collected", value: "$50.00"),
            TradeDetailRow(label: "Breakeven", value: "$129.50"),
            TradeDetailRow(label: "Collateral", value: "$13,000.00"),
            TradeDetailRow(label: "Return on collateral", value: "-0.92%", tone: .loss),
            TradeDetailRow(label: "Annualized", value: "-84.23%", tone: .loss),
            TradeDetailRow(label: "Share of max profit", value: "-240.00%", tone: .loss),
            TradeDetailRow(label: "Days held", value: "4 days"),
            TradeDetailRow(label: "Days to expiry at open", value: "15 days"),
            TradeDetailRow(label: "Cushion at open", value: "3.23% above strike"),
            TradeDetailRow(label: "Cushion at close", value: "1.08% below strike"),
            TradeDetailRow(label: "Average entry", value: "$0.50"),
            TradeDetailRow(label: "Average exit", value: "$1.70"),
        ])

        let stock = try trade(TradeFixtures.stockLot)
        #expect(TradeDetailText.mathRows(stock, now: now).map(\.label) == ["Size", "Days held", "Average entry", "Average exit", "Cost basis", "Proceeds"])
        #expect(TradeDetailText.mathRows(stock, now: now).first?.value == "10 shares")

        let assigned = try trade(TradeFixtures.assignedPut)
        #expect(TradeDetailText.mathRows(assigned, now: now).last == TradeDetailRow(label: "Assigned", value: "100 sh at $130.00"))

        let open = try trade(TradeFixtures.openPut)
        #expect(TradeDetailText.mathRows(open, now: now).contains(TradeDetailRow(label: "Latest mark", value: "$0.20")))
    }

    @Test func marketRows() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.marketRows(t) == [
            TradeDetailRow(label: "ARES over the trade", value: "-4.17%", tone: .loss),
            TradeDetailRow(label: "SPY over the trade", value: "-0.40%", tone: .loss),
            TradeDetailRow(label: "ARES at open", value: "$134.20"),
            TradeDetailRow(label: "ARES at close", value: "$128.60"),
            TradeDetailRow(label: "ARES high", value: "$135.10"),
            TradeDetailRow(label: "ARES low", value: "$126.80"),
            TradeDetailRow(label: "Reached the strike", value: "Yes", tone: .loss),
        ])
        // A stock trade never says anything about a strike; open says "now".
        let stock = try trade(TradeFixtures.stockLot)
        #expect(!TradeDetailText.marketRows(stock).contains { $0.label == "Reached the strike" })
        let open = try trade(TradeFixtures.openPut)
        #expect(TradeDetailText.marketRows(open).contains(TradeDetailRow(label: "ARES now", value: "$133.20")))
        // Nothing known, nothing shown.
        #expect(TradeDetailText.marketRows(try trade(TradeFixtures.unfilledOrder)).isEmpty)
    }

    @Test func reasons() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.reasonTitle(t.reasoning[0]) == "Sell · Wheel")
        #expect(TradeDetailText.reasonMeta(t.reasoning[0], now: now, calendar: cal) == "Score 82 · Dec 3, 3:13 PM")
        let stock = try trade(TradeFixtures.stockLot)
        #expect(TradeDetailText.reasonTitle(stock.reasoning[0]) == "Buy")
        #expect(TradeDetailText.reasonMeta(stock.reasoning[0], now: now, calendar: cal) == "Dec 15, 2025, 2:34 PM")
    }
}

// MARK: - Chart text

struct TradeDetailChartTextTests {
    @Test func positionFollowsTheLegs() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        #expect(TradeDetailText.positionQty(at: utc(2026, 12, 3, 15), legs: t.legs) == 0)
        #expect(TradeDetailText.positionQty(at: utc(2026, 12, 4), legs: t.legs) == -1)
        #expect(TradeDetailText.positionQty(at: utc(2026, 12, 8), legs: t.legs) == 0)
    }

    @Test func theOptionViewReadsWhatThePositionWasWorth() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        let c = try #require(t.series.contract)
        let held = TradeDetailText.readout(series: c, index: 1, chart: .contract, trade: t, now: now, calendar: cal)
        #expect(held == TradeScrubReadout(price: "$0.90", time: "Dec 4, 4:00 PM", detail: "Cost to close $90.00"))
        // Before the sale and after the buy-back nothing was held.
        #expect(TradeDetailText.readout(series: c, index: 0, chart: .contract, trade: t, now: now, calendar: cal)?.detail == "No position")
        // Not scrubbing: the last point, and no "No position" after the close.
        let idle = TradeDetailText.readout(series: c, index: nil, chart: .contract, trade: t, now: now, calendar: cal)
        #expect(idle?.price == "$1.75")
        #expect(idle?.detail == nil)
        // While open, the idle readout still says what the position is worth.
        let open = try trade(TradeFixtures.openPut)
        let oc = try #require(open.series.contract)
        #expect(TradeDetailText.readout(series: oc, index: nil, chart: .contract, trade: open, now: now, calendar: cal)?.detail == "Cost to close $20.00")
        // An index past the end clamps.
        #expect(TradeDetailText.readout(series: c, index: 99, chart: .contract, trade: t, now: now, calendar: cal)?.time == "Dec 7, 3:00 PM")
    }

    @Test func theStockViewOfAnOptionReadsTheCushion() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        let u = try #require(t.series.underlying)
        let r = TradeDetailText.readout(series: u, index: 4, chart: .underlying, trade: t, now: now, calendar: cal)
        #expect(r == TradeScrubReadout(price: "$128.60", time: "Dec 7, 2:30 PM", detail: "1.08% below strike"))
        // Even with an incomplete history the strike is known.
        let incomplete = try trade(TradeFixtures.incompletePut)
        let iu = try #require(incomplete.series.underlying)
        #expect(TradeDetailText.readout(series: iu, index: 0, chart: .underlying, trade: incomplete, now: now, calendar: cal)?.detail == "0.77% above strike")
    }

    @Test func aStockTradeReadsTheLotsValueOnDailyBars() throws {
        let t = try trade(TradeFixtures.stockLot)
        let u = try #require(t.series.underlying)
        #expect(TradeDetailText.readout(series: u, index: 2, chart: .underlying, trade: t, now: now, calendar: cal)
            == TradeScrubReadout(price: "$52.00", time: "Dec 22, 2025", detail: "Position worth $520.00"))
        // The day's bar starts before the morning fill.
        #expect(TradeDetailText.readout(series: u, index: 1, chart: .underlying, trade: t, now: now, calendar: cal)?.detail == "No position")
    }

    @Test func noPositionValueWithoutTheWholeHistory() throws {
        let t = try trade(TradeFixtures.incompletePut)
        let point = TradeSeriesPoint(ts: utc(2026, 12, 1, 14), value: 1.0)
        #expect(TradeDetailText.readoutDetail(point, chart: .contract, trade: t) == nil)
        let unfilled = try trade(TradeFixtures.unfilledOrder)
        #expect(TradeDetailText.readoutDetail(point, chart: .underlying, trade: unfilled) == nil)
    }

    @Test func timeframes() {
        #expect(TradeDetailText.timeframeText("30Min") == "30-minute bars")
        #expect(TradeDetailText.timeframeText("1Day") == "Daily bars")
        #expect(TradeDetailText.timeframeText("") == nil)
        #expect(TradeChartKind.underlying.label == "Stock")
        #expect(TradeChartKind.contract.label == "Option")
    }

    @Test func markersLevelsAndBandsTakeTheAppsColours() throws {
        let t = try trade(TradeFixtures.closedPutLoss)
        let u = try #require(t.series.underlying)
        let markers = u.markers.map(TradeDetailChart.marker)
        #expect(markers.map(\.label) == ["Sold put $0.50", "Bought back $1.70"])
        #expect(markers[0].color == DS.Palette.loss)
        #expect(markers[1].color == DS.Palette.gain)
        #expect(markers[0].date == utc(2026, 12, 3, 15, 14, 5))
        #expect(TradeDetailChart.markerColor(side: "buy", kind: "expiry") == DS.Text.secondary)
        #expect(TradeDetailChart.markerColor(side: "buy", kind: "assignment") == DS.Palette.amber)

        let levels = u.levels.map(TradeDetailChart.level)
        #expect(levels.map(\.label) == ["Strike $130.00", "Breakeven $129.50"])
        #expect(levels[0].color == DS.Palette.accent.opacity(0.45))
        #expect(TradeDetailChart.level(TradeSeriesLevel(value: 48, label: "", kind: "limit")).label == "$48.00")

        let bands = u.bands.map(TradeDetailChart.band)
        #expect(bands == [ScrubbableChartBand(low: nil, high: 130, color: DS.Palette.loss)])
    }

    @Test func markerLabelsAreOptionalAndPartOfIdentity() {
        let at = Date(timeIntervalSince1970: 1_700_000_000)
        let plain = ScrubbableChartMarker(date: at, value: 10, color: .green)
        #expect(plain.label == nil)
        let labelled = ScrubbableChartMarker(date: at, value: 10, color: .green, label: "Sold $0.50")
        #expect(labelled.label == "Sold $0.50")
        #expect(plain != labelled)
        #expect(labelled == ScrubbableChartMarker(date: at, value: 10, color: .green, label: "Sold $0.50"))
    }
}

// MARK: - Route

struct TradeRouteTests {
    @Test func parsesAndPrintsTheTradePath() {
        #expect(Route(path: "/brokerages/b1/trades/o1") == .trade(TradeRoute(brokerageId: "b1", orderId: "o1")))
        #expect(Route.trade(TradeRoute(brokerageId: "b1", orderId: "o/1")).path == "/brokerages/b1/trades/o%2F1")
        // Other four-part paths are not trades.
        #expect(Route(path: "/brokerages/b1/orders/o1") == nil)
    }
}
