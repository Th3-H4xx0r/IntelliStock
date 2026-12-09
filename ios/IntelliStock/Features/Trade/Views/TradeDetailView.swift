import SwiftUI

/// The trade behind one order — what opens when an order row is tapped.
///
/// The server pairs the round trip and does the maths
/// (`GET /brokerages/{id}/trades/{order_id}`); this screen only lays it
/// out: the status line and the profit, a chart of the underlying (or the
/// option's own premium, with Stock | Option when both exist) with every
/// fill marked and labelled, then the legs, the maths, the bot's reasons,
/// the order mechanics, the market over the trade, and notes. Rows whose
/// value is missing are left out. An order that never filled gets the same
/// screen, reduced: no profit, no legs, no maths.
///
/// Read-only: nothing here places, changes or cancels an order.
struct TradeDetailView: View {
    let route: TradeRoute

    @Environment(AppServices.self) private var services

    var body: some View {
        TradeDetailContent(route: route, services: services)
    }
}

private struct TradeDetailContent: View {
    let services: AppServices

    @State private var model: TradeDetailModel

    init(route: TradeRoute, services: AppServices) {
        self.services = services
        _model = State(initialValue: TradeDetailModel(
            route: route,
            repository: { [unowned services] in TradeDetailRepository(client: services.apiClient) }
        ))
    }

    var body: some View {
        List {
            content
        }
        .dsList()
        .navigationTitle(model.trade.map(TradeDetailText.title) ?? "Trade")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await model.reload() }
        .task { await model.load() }
    }

    @ViewBuilder
    private var content: some View {
        switch model.state {
        case .loading:
            TradeDetailSkeleton()
        case .failed:
            Section {
                ErrorRow(message: model.state.errorMessage ?? "Couldn't load the trade") {
                    Task { await model.reload() }
                }
                .dsClearRow(top: 8)
            }
        case .loaded(let response):
            if response.supported, let trade = response.trade {
                TradeDetailSections(model: model, trade: trade)
            } else {
                Section {
                    EmptyState(title: TradeDetailText.unsupportedTitle, subtitle: TradeDetailText.unsupportedSubtitle)
                        .dsCardSurface()
                        .dsClearRow(top: 8)
                }
            }
        }
    }
}

/// An order row that opens its trade (`Route.trade`) when the order has an
/// id and an account; otherwise the row as it is.
struct OrderTradeLink<Label: View>: View {
    let brokerageId: String?
    let orderId: String?
    private let label: Label

    init(brokerageId: String?, orderId: String?, @ViewBuilder label: () -> Label) {
        self.brokerageId = brokerageId
        self.orderId = orderId
        self.label = label()
    }

    var body: some View {
        if let brokerageId, !brokerageId.isEmpty, let orderId, !orderId.isEmpty {
            NavigationLink(value: Route.trade(TradeRoute(brokerageId: brokerageId, orderId: orderId))) {
                label
            }
            .accessibilityHint("Opens the trade")
        } else {
            label
        }
    }
}

// MARK: - Sections

private struct TradeDetailSections: View {
    let model: TradeDetailModel
    let trade: TradeDetail

    var body: some View {
        let now = Date()
        let calendar = Calendar.autoupdatingCurrent
        header(now: now, calendar: calendar)
        chartSection
        if !trade.isUnfilled {
            legsSection(now: now, calendar: calendar)
            mathsSection(now: now)
        }
        reasoningSection(now: now, calendar: calendar)
        orderDetailsSection(now: now, calendar: calendar)
        marketSection
        notesSection
    }

    // MARK: Header

    private func header(now: Date, calendar: Calendar) -> some View {
        Section {
            VStack(alignment: .leading, spacing: 16) {
                Text(TradeDetailText.statusLine(trade, now: now, calendar: calendar))
                    .font(DS.Font.pageSub)
                    .foregroundStyle(DS.Text.muted)
                if let figure = TradeDetailText.pnlFigure(trade.pnl) {
                    HeroValueHeader(
                        figure,
                        numericValue: trade.pnl.total,
                        change: TradeDetailText.pnlPercent(trade.pnl),
                        direction: ChangeDirection(trade.pnl.total),
                        status: TradeDetailText.pnlCaption(trade)
                    )
                } else if let none = TradeDetailText.noPnl(trade) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(none.title)
                            .font(DS.Font.large)
                            .foregroundStyle(DS.Text.label)
                        if let detail = none.detail {
                            Text(detail)
                                .font(DS.Font.body)
                                .foregroundStyle(DS.Text.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .dsClearRow(top: 0)
        }
    }

    // MARK: Chart

    private var chartSection: some View {
        Section {
            VStack(alignment: .leading, spacing: 12) {
                if model.showsChartToggle {
                    DSSegmentedControl(
                        "Chart",
                        selection: Binding(get: { model.shownChart ?? .underlying }, set: { model.select($0) }),
                        options: model.chartKinds,
                        fullWidth: true
                    ) { $0.label }
                }
                if let series = model.shownSeries, let kind = model.shownChart {
                    // Separate views: a scrub re-renders only the readout.
                    TradeChartReadout(model: model, trade: trade, series: series, kind: kind)
                    TradeChartPlot(model: model, series: series, kind: kind)
                } else {
                    Text("No price data for this trade")
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.muted)
                        .frame(maxWidth: .infinity)
                        .frame(height: 120)
                }
            }
            .dsClearRow(top: 16)
        }
    }

    // MARK: Legs

    @ViewBuilder
    private func legsSection(now: Date, calendar: Calendar) -> some View {
        if !trade.legs.isEmpty {
            DSSection("Legs", subtitle: trade.qty > 0 ? TradeDetailText.sizeText(trade) : nil) {
                ForEach(Array(trade.legs.enumerated()), id: \.offset) { _, leg in
                    let text = TradeDetailText.legText(leg, trade: trade, now: now, calendar: calendar)
                    EntityRow(text.title, subtitle: text.subtitle, subtitleLineLimit: 2) {
                        EntityRowValue(text.value, color: tradeToneColor(text.tone))
                    }
                    .entityRowTitleMedium(leg.tapped)
                }
            }
        }
    }

    // MARK: The maths

    @ViewBuilder
    private func mathsSection(now: Date) -> some View {
        let rows = TradeDetailText.mathRows(trade, now: now)
        if !rows.isEmpty {
            DSSection("The maths", rowMinHeight: 44) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    DSKeyValueRow(row.label, row.value, valueColor: tradeToneColor(row.tone))
                }
            }
        }
    }

    // MARK: Why the bot traded

    @ViewBuilder
    private func reasoningSection(now: Date, calendar: Calendar) -> some View {
        if !trade.reasoning.isEmpty {
            DSSection("Why the bot traded") {
                ForEach(Array(trade.reasoning.enumerated()), id: \.offset) { _, reason in
                    TradeReasonRow(reason: reason, meta: TradeDetailText.reasonMeta(reason, now: now, calendar: calendar))
                }
            }
        }
    }

    // MARK: Order details

    @ViewBuilder
    private func orderDetailsSection(now: Date, calendar: Calendar) -> some View {
        let mechanics = trade.legs.compactMap { leg in TradeDetailText.legMechanics(leg).map { (leg, $0) } }
        if !mechanics.isEmpty || !trade.attempts.isEmpty || !trade.tappedOrderId.isEmpty {
            DSSection("Order details") {
                ForEach(Array(mechanics.enumerated()), id: \.offset) { _, item in
                    EntityRow(item.1.title, subtitle: item.1.subtitle, subtitleLineLimit: 2) {
                        EntityRowValue(item.1.value)
                    }
                    .entityRowTitleMedium(item.0.tapped)
                }
                ForEach(Array(trade.attempts.enumerated()), id: \.offset) { _, attempt in
                    TradeAttemptRow(attempt: attempt, trade: trade, now: now, calendar: calendar)
                }
                if !trade.tappedOrderId.isEmpty {
                    DSKeyValueRow("Order id", TradeDetailText.shortId(trade.tappedOrderId))
                        .accessibilityLabel("Order id \(trade.tappedOrderId)")
                }
            }
        }
    }

    // MARK: Market

    @ViewBuilder
    private var marketSection: some View {
        let rows = TradeDetailText.marketRows(trade)
        if !rows.isEmpty {
            DSSection("Market", rowMinHeight: 44) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    DSKeyValueRow(row.label, row.value, valueColor: tradeToneColor(row.tone))
                }
            }
        }
    }

    // MARK: Notes

    @ViewBuilder
    private var notesSection: some View {
        if !trade.notes.isEmpty {
            DSSection("Notes") {
                ForEach(Array(trade.notes.enumerated()), id: \.offset) { _, note in
                    Text(note)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 6)
                }
            }
        }
    }
}

/// A row's value colour: gain, loss, or the plain value colour.
private func tradeToneColor(_ tone: TradeDetailTone) -> Color {
    switch tone {
    case .plain: DS.Text.primary
    case .gain: DS.Palette.gain
    case .loss: DS.Palette.loss
    }
}

// MARK: - Chart

/// The price at the finger (or the last point), its time, and what the
/// position was worth there. Reads the scrub; the plot never does.
private struct TradeChartReadout: View {
    let model: TradeDetailModel
    let trade: TradeDetail
    let series: TradeSeries
    let kind: TradeChartKind

    var body: some View {
        let readout = TradeDetailText.readout(
            series: series, index: model.scrubIndex, chart: kind, trade: trade,
            now: Date(), calendar: .autoupdatingCurrent
        )
        if let readout {
            let caption = [series.symbol.isEmpty ? nil : series.symbol, TradeDetailText.timeframeText(series.timeframe)]
                .compactMap { $0 }
                .joined(separator: " · ")
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(readout.price)
                        .font(DS.Font.figureLarge)
                        .foregroundStyle(DS.Text.primary)
                    Text(readout.time)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                }
                Text(readout.detail ?? caption)
                    .font(DS.Font.body)
                    .foregroundStyle(readout.detail == nil ? DS.Text.muted : DS.Text.secondary)
            }
            .lineLimit(1)
            .monospacedDigit()
            .accessibilityElement(children: .combine)
        }
    }
}

/// The plot: the series, each fill as a labelled point, the strike,
/// breakeven, entry or limit as dashed levels, and a short put's risk band.
private struct TradeChartPlot: View {
    let model: TradeDetailModel
    let series: TradeSeries
    let kind: TradeChartKind

    var body: some View {
        let model = model
        ScrubbableAreaChart(
            timestamps: series.points.map(\.ts),
            values: series.points.map(\.value),
            lineColor: DS.Chart.lead,
            height: 240,
            markers: series.markers.map(TradeDetailChart.marker),
            onScrub: { model.scrubIndex = $0 },
            animate: true,
            drawInKey: AnyHashable(kind),
            // The stock view skips nights and weekends, as the stock page
            // does; the option's sparse bars keep real time, so a day
            // without trades shows as a gap in time rather than vanishing.
            indexed: kind == .underlying,
            showsBaseline: false,
            levels: series.levels.map(TradeDetailChart.level),
            bands: series.bands.map(TradeDetailChart.band),
            showsYAxis: true,
            // A thin contract's prints are days apart: the line breaks at a
            // gap rather than drawing a price that never traded.
            segments: kind == .contract ? series.runs : nil
        )
        .id(kind)
    }
}

/// The server's markers, levels and bands in the app's chart colours: a buy
/// in gain, a sell in loss, an expiry grey, an assignment or exercise amber;
/// the strike in the accent, a limit amber.
enum TradeDetailChart {
    static func markerColor(side: String, kind: String) -> Color {
        switch kind {
        case "expiry": DS.Text.secondary
        case "assignment", "exercise": DS.Palette.amber
        default: side == "sell" ? DS.Palette.loss : DS.Palette.gain
        }
    }

    static func marker(_ m: TradeSeriesMarker) -> ScrubbableChartMarker {
        ScrubbableChartMarker(
            date: m.ts,
            value: m.value,
            color: markerColor(side: m.side, kind: m.kind),
            label: m.label.isEmpty ? nil : m.label
        )
    }

    static func level(_ l: TradeSeriesLevel) -> ScrubbableChartLevel {
        let color: Color = switch l.kind {
        case "strike": DS.Palette.accent.opacity(0.45)
        case "limit": DS.Palette.amber
        case "breakeven": DS.Text.muted
        default: DS.Text.secondary
        }
        return ScrubbableChartLevel(value: l.value, label: l.label.isEmpty ? fmtMoney(l.value) : l.label, color: color)
    }

    static func band(_ b: TradeSeriesBand) -> ScrubbableChartBand {
        ScrubbableChartBand(low: b.low, high: b.high, color: DS.Palette.loss)
    }
}

// MARK: - Rows

/// One bot decision: "Sell · Wheel" with the score and time, then the reason.
private struct TradeReasonRow: View {
    let reason: TradeReason
    let meta: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 16) {
                Text(TradeDetailText.reasonTitle(reason))
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.primary)
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if let meta {
                    Text(meta)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .monospacedDigit()
                        .lineLimit(1)
                }
            }
            if !reason.reason.isEmpty {
                Text(reason.reason)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.secondary)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let source = reason.source {
                Text(source)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .lineLimit(1)
            }
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }
}

/// An order on the symbol that never filled: "Buy · Limit · 1 ct" over
/// "This order · DAY · sent …", the limit and its status on the right, as
/// the Orders section draws it. The tapped one reads in medium weight.
private struct TradeAttemptRow: View {
    let attempt: TradeAttempt
    let trade: TradeDetail
    let now: Date
    let calendar: Calendar

    var body: some View {
        let order = attempt.asOrder(symbol: trade.symbol)
        let row = OrderRowText(order, now: now, calendar: calendar)
        let lines = TradeDetailText.attemptLines(attempt, trade: trade, now: now, calendar: calendar)
        EntityRow(lines.title, subtitle: lines.subtitle, subtitleLineLimit: 2) {
            OrderFigure(value: row.value, quiet: row.isQuiet, detail: row.detail, tone: orderStatusTone(order))
        }
        .entityRowTitleMedium(attempt.tapped)
    }
}

private struct TradeDetailSkeleton: View {
    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 16) {
                Skeleton(width: 200, height: 14)
                Skeleton(width: 160, height: 40, radius: DS.Radius.small)
                Skeleton(height: 240, radius: DS.Radius.control)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Loading")
            .dsClearRow(top: 8)
        }
    }
}
