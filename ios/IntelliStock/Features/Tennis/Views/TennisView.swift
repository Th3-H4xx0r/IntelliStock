import SwiftUI

/// Tennis forecasts (More › Tennis) — the web's Tennis page on a phone: the
/// worker's heartbeat and the promoted model, the view picker (Upcoming,
/// Results, Bets or Model quality), then on every view the tennis instances
/// that bet on the forecasts with paper money, then the view itself: the
/// forecasts for both tours or one (the instance's bets marked), or Bets for
/// the instance tapped in the list: its value, profit and chart, then its
/// bets. Refreshed every 30 s. The forecast views only read; the instances
/// can be created, started, stopped and deleted. A server with its tennis
/// switch off shows a calm empty state, not an error.
struct TennisView: View {
    @Environment(AppServices.self) private var services
    @State private var model: TennisModel?
    @State private var sheet: TennisInstanceSheetRequest?
    @State private var confirm: ConfirmRequest?
    @State private var toast: Toast?

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                TennisPlaceholder()
            }
        }
        .navigationTitle("Tennis")
        .navigationBarTitleDisplayMode(.large)
        .onAppear {
            if model == nil {
                let services = services
                model = TennisModel(repository: { services.tennisRepository })
            }
        }
        .task(id: model == nil) {
            await model?.poll(lifecycle: services.lifecycle)
        }
        .sheet(item: $sheet) { request in
            TennisInstanceSheet(
                request: request,
                repository: { [services] in services.tennisRepository.trading },
                onSaved: { _ in Task { await model?.refreshNow() } }
            )
        }
        .confirmAlert($confirm)
        .toast($toast)
    }

    private func actions(_ model: TennisModel) -> TennisTradingActions {
        TennisTradingActions(
            onNew: { strategies in sheet = TennisInstanceSheetRequest(strategies: strategies) },
            onDetails: { id in services.router.push(.tennisInstance(id)) },
            onStartStop: { instance in
                Task {
                    if let message = await model.startStop(instance) {
                        toast = Toast(message, style: .error)
                    }
                }
            },
            onDelete: { instance in
                confirm = ConfirmRequest(
                    title: TennisTradingFormat.deleteTitle(instance.name),
                    body: TennisTradingFormat.deleteBody,
                    confirmLabel: "Delete",
                    onConfirm: { try await model.delete(instance.id) },
                    onError: { error in
                        if !error.isCancellation { toast = Toast(TennisTradingFormat.errorText(error), style: .error) }
                    }
                )
            }
        )
    }

    @ViewBuilder
    private func content(_ model: TennisModel) -> some View {
        switch model.state {
        case .loading:
            TennisPlaceholder()
        case .loaded(.switchedOff):
            List {
                DSSection {
                    EmptyState(
                        title: TennisFormat.switchedOff,
                        subtitle: "They appear here once the server's tennis switch is on"
                    )
                }
            }
            .dsList()
            .refreshable { await model.refreshNow() }
        case .loaded(.on(let snapshot)):
            List {
                TennisSections(model: model, snapshot: snapshot, actions: actions(model))
            }
            .dsList()
            .refreshable { await model.refreshNow() }
        case .failed:
            List {
                TennisSections(model: model, snapshot: nil, actions: actions(model))
            }
            .dsList()
            .refreshable { await model.refreshNow() }
        }
    }
}

/// What the instances' rows and Bets ask the screen to do.
struct TennisTradingActions {
    let onNew: (TennisStrategies) -> Void
    /// Open an instance's own screen.
    let onDetails: (String) -> Void
    let onStartStop: (TennisTradingInstance) -> Void
    let onDelete: (TennisTradingInstance) -> Void
}

/// The header (purpose, heartbeat, model, the view picker), the instances,
/// the tour control, the selected view, and the prediction-only line under
/// the forecast views — the web page's order. `snapshot` is nil after a
/// failed refresh: the controls stay so another view can still be picked.
private struct TennisSections: View {
    let model: TennisModel
    let snapshot: TennisSnapshot?
    let actions: TennisTradingActions

    var body: some View {
        Section {
            header
                .dsClearRow(top: 0)
        }

        // On every view, as on the web page.
        if let snapshot {
            instances(snapshot)
        }

        // Instances bet by their own settings: the tour filter is for forecasts.
        if model.tab != .trading {
            Section {
                tourControl
                    .dsClearRow(top: 0)
            }
        }

        if let message = model.state.errorMessage {
            Section {
                ErrorRow(message: message) { Task { await model.refreshNow() } }
                    .dsClearRow(top: 8)
            }
        } else if let snapshot, model.showsCurrentSelection {
            switch snapshot.tab {
            case .upcoming, .results:
                if let page = snapshot.page {
                    TennisMatchList(page: page, tab: snapshot.tab, marks: snapshot.betMarks)
                }
            case .trading:
                if let book = snapshot.book {
                    TennisBetsSection(book: book, extras: snapshot.extras, onDetails: { actions.onDetails(book.instance.id) })
                }
            case .quality:
                if let metrics = snapshot.metrics {
                    TennisQualitySections(quality: TennisQualityDisplay(metrics))
                }
            }
        } else {
            TennisRowsPlaceholder()
        }

        if model.tab != .trading {
            Section {
                Text(TennisFormat.predictionOnly)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.faint)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .dsClearRow(top: 4, bottom: 8)
            }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 8) {
                Text(TennisFormat.subtitle)
                    .font(DS.Font.pageSub)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if let health = snapshot?.health {
                    TennisHeaderLine(header: TennisHeader(health))
                }
            }
            DSSegmentedControl(
                "View",
                selection: Binding(get: { model.tab }, set: { tab in Task { await model.setTab(tab) } }),
                options: TennisTab.allCases,
                fullWidth: true
            ) { $0.label }
        }
    }

    /// The instances, or why they did not load.
    @ViewBuilder
    private func instances(_ snapshot: TennisSnapshot) -> some View {
        if let trading = snapshot.trading {
            TennisTradingSections(
                list: trading,
                busy: model.busy,
                selected: model.tab == .trading ? model.selectedInstance : nil,
                onOpen: { instance in Task { await model.showBets(instance.id) } },
                onNew: { actions.onNew(trading.strategies) },
                onStartStop: actions.onStartStop,
                onDelete: actions.onDelete
            )
        } else if let message = snapshot.tradingError {
            DSSection("Instances", style: .plain) {
                ErrorRow(message: message) { Task { await model.refreshNow() } }
                    .dsClearRow()
            }
        }
    }

    private var tourControl: some View {
        HStack(spacing: 12) {
            Text("Tour")
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            Spacer(minLength: 8)
            DSSegmentedControl(
                "Tour",
                selection: Binding(get: { model.tour }, set: { tour in Task { await model.setTour(tour) } }),
                options: TennisTour.allCases
            ) { $0.label }
        }
    }
}

/// The worker's heartbeat as a dot and a few words, the model in use, and
/// a warning line while forecasting is switched off.
private struct TennisHeaderLine: View {
    let header: TennisHeader

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            StatusDot(header.status.label, tone: header.status.tone, font: DS.Font.caption)
            Text(header.modelLabel)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            if let note = header.forecastingNote {
                HStack(spacing: 6) {
                    DSStatusDot(.warn)
                    Text(note)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.label)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

// MARK: - Upcoming and Results

struct TennisMatchList: View {
    let page: TennisForecastPage
    let tab: TennisTab
    /// The selected instance's bets, marked on their matches.
    let marks: TennisBetMarks?

    var body: some View {
        let notes = [
            TennisFormat.pageNote(page),
            marks.flatMap { $0.fixtureKeys.isEmpty ? nil : "Bet placed marks a match \($0.instance) has bet on" },
        ].compactMap { $0 }
        if notes.isEmpty {
            DSSection { rows }
        } else {
            DSSection(footer: notes.joined(separator: ". ")) { rows }
        }
    }

    @ViewBuilder
    private var rows: some View {
        if page.rows.isEmpty {
            EmptyState(title: TennisFormat.emptyText(tab))
        } else {
            ForEach(Array(page.rows.enumerated()), id: \.offset) { _, row in
                let match = TennisMatchDisplay(row)
                TennisMatchRow(
                    match: match,
                    showsGrade: tab == .results,
                    betPlaced: marks?.fixtureKeys.contains(match.fixtureKey) ?? false
                )
            }
        }
    }
}

/// One match: the pick and the model's probability for it, big; who it is
/// against, the tournament, surface and start; what Kalshi and Polymarket
/// gave the same player; then the match's state, the edge against Kalshi,
/// a marker when the selected instance bet on it, and on Results the
/// grade. A skipped match says why instead.
private struct TennisMatchRow: View {
    let match: TennisMatchDisplay
    let showsGrade: Bool
    let betPlaced: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let pick = match.pickName {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(pick)
                            .font(DS.Font.baseMedium)
                            .foregroundStyle(DS.Text.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("to beat \(match.opponent ?? TennisFormat.dash)")
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(match.model)
                            .font(DS.Font.figure)
                            .foregroundStyle(DS.Text.primary)
                            .monospacedDigit()
                        Text("Model")
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                    }
                    .layoutPriority(1)
                }
            } else {
                Text(match.title)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(DS.Text.soft)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Text("\(match.subtitle) · \(match.start)")
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .monospacedDigit()
                .fixedSize(horizontal: false, vertical: true)

            if let skip = match.skipNote {
                Text(skip)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                HStack(alignment: .top, spacing: 12) {
                    venue("Kalshi", match.kalshi, late: match.kalshiLate)
                    venue("Polymarket", match.polymarket, late: match.polymarketLate)
                }
                FlowLayout(spacing: 8, runSpacing: 8) {
                    StatusDot(match.phase.label, tone: match.phase.tone, pulsing: match.phase == .live, font: DS.Font.caption)
                        .padding(.trailing, 4)
                    if let edge = match.edge {
                        TennisChip(edge.text, label: "Edge vs Kalshi", tone: edge.tone)
                    }
                    if betPlaced {
                        TennisChip("Bet placed")
                    }
                    if showsGrade {
                        grade
                    }
                }
            }
        }
        .padding(.vertical, 12)
        .accessibilityElement(children: .combine)
    }

    /// A venue's price for the pick, as a probability.
    private func venue(_ name: String, _ value: String, late: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(name)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            Text(value)
                .font(DS.Font.smallMedium)
                .foregroundStyle(DS.Text.label)
                .monospacedDigit()
            if late {
                Text("Listed after the forecast")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.faint)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// Correct and Wrong as green and red chips; pending and provisional
    /// grades as a quiet dot and word.
    @ViewBuilder
    private var grade: some View {
        switch match.grade.tone {
        case .positive: TennisChip(match.grade.text, tone: .gain)
        case .error: TennisChip(match.grade.text, tone: .loss)
        default: StatusDot(match.grade.text, tone: match.grade.tone, font: DS.Font.caption)
        }
    }
}

// MARK: - Model quality

struct TennisQualitySections: View {
    let quality: TennisQualityDisplay

    var body: some View {
        let q = quality
        DSSection("Winners picked", subtitle: "Forecasts made six hours before the start") {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(q.winners)
                        .dsValueHero()
                        .foregroundStyle(DS.Text.primary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                    Text("Likely range \(q.range)")
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.secondary)
                        .monospacedDigit()
                        .padding(.top, 8)
                    Text(q.sample)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .monospacedDigit()
                        .padding(.top, 4)
                }
                .accessibilityElement(children: .combine)
                StatGrid(columns: 2, verticalSpacing: 16) {
                    StatCell(label: "Model vs higher-ranked player", value: q.vsRanking.text, valueColor: q.vsRanking.tone.color)
                    StatCell(label: "Model vs higher-rated player", value: q.vsRating.text, valueColor: q.vsRating.tone.color)
                }
                .statValueStyle(.figure)
            }
            .padding(.vertical, 12)
        }

        DSSection("Simple rules on the same matches", rowMinHeight: 44) {
            TennisTableRow(title: "Rule", cells: [TennisTableCell("Picked right")], isHeader: true)
            ForEach(q.baselines, id: \.label) { baseline in
                TennisTableRow(title: baseline.label, cells: [TennisTableCell(baseline.value)])
            }
            TennisTableRow(title: "The model", cells: [TennisTableCell(q.winners)])
        }

        DSSection("Probability error", footer: "Lower is better; a coin flip scores 0.250 and 0.693") {
            DSKeyValueRow("Brier score", q.brier)
            DSKeyValueRow("Log loss", q.logLoss)
        }

        DSSection("Matches", rowMinHeight: 44) {
            ForEach(q.counts, id: \.label) { DSKeyValueRow($0.label, $0.value) }
            ForEach(q.skipReasons, id: \.label) { DSKeyValueRow($0.label, $0.value) }
        }

        DSSection("Does stated confidence match results?", subtitle: "A well-calibrated model wins about as often as it says it will", rowMinHeight: 44) {
            if q.bands.isEmpty {
                EmptyState(title: "No graded matches yet")
            } else {
                TennisTableRow(
                    title: "Confidence",
                    cells: [TennisTableCell("Matches"), TennisTableCell("Stated"), TennisTableCell("Actual")],
                    isHeader: true
                )
                ForEach(q.bands, id: \.band) { band in
                    TennisTableRow(
                        title: band.band,
                        cells: [TennisTableCell(band.n), TennisTableCell(band.stated), TennisTableCell(band.actual)]
                    )
                }
            }
        }

        DSSection("Against market prices", subtitle: "At the time of each forecast. Each market is compared only on matches where it had a usable price", rowMinHeight: 44) {
            if q.venues.isEmpty {
                EmptyState(title: "No market prices yet")
            } else {
                TennisTableRow(
                    title: "Market",
                    cells: [TennisTableCell("Model"), TennisTableCell("Market"), TennisTableCell("Lead")],
                    isHeader: true
                )
                ForEach(q.venues, id: \.venue) { venue in
                    TennisTableRow(
                        title: venue.venue,
                        subtitle: [venue.matched, venue.note].compactMap { $0 }.joined(separator: " · "),
                        cells: [
                            TennisTableCell(venue.model),
                            TennisTableCell(venue.market),
                            TennisTableCell(venue.gap?.text ?? TennisFormat.dash, color: (venue.gap?.tone ?? .flat).color),
                        ]
                    )
                }
            }
        }
    }
}

/// One cell of a `TennisTableRow`, right-aligned.
private struct TennisTableCell {
    let text: String
    var color: Color = DS.Text.primary

    init(_ text: String, color: Color = DS.Text.primary) {
        self.text = text
        self.color = color
    }
}

/// A table row in a card (`ui-th` / `ui-row`): a label on the left, then
/// right-aligned figures in equal columns. The header row is 12 pt zinc-500.
private struct TennisTableRow: View {
    let title: String
    var subtitle: String?
    let cells: [TennisTableCell]
    var isHeader = false

    @ScaledMetric(relativeTo: .body) private var column: CGFloat = 64

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(isHeader ? DS.Font.caption : DS.Font.body)
                    .foregroundStyle(isHeader ? DS.Text.muted : DS.Text.primary)
                    .fixedSize(horizontal: false, vertical: true)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                Text(cell.text)
                    .font(isHeader ? DS.Font.caption : DS.Font.body)
                    .foregroundStyle(isHeader ? DS.Text.muted : cell.color)
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                    .frame(width: min(column, 96), alignment: .trailing)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isHeader ? .isHeader : [])
    }
}

// MARK: - Loading

/// The first load: the header lines, the controls and a few rows.
private struct TennisPlaceholder: View {
    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 12) {
                    Skeleton(width: 280, height: 14)
                    Skeleton(width: 160, height: 12)
                    Skeleton(height: 32, radius: DS.Radius.control)
                }
                .dsClearRow(top: 0)
            }
            TennisRowsPlaceholder()
        }
        .dsList()
        .allowsHitTesting(false)
        .accessibilityLabel("Loading tennis forecasts")
    }
}

/// Rows while a view or tour switch loads.
private struct TennisRowsPlaceholder: View {
    var body: some View {
        DSSection(rowMinHeight: 96) {
            ForEach(0..<3, id: \.self) { _ in
                VStack(alignment: .leading, spacing: 8) {
                    Skeleton(width: 220, height: 14)
                    Skeleton(width: 140, height: 12)
                    Skeleton(width: 180, height: 12)
                }
            }
        }
        .accessibilityLabel("Loading")
    }
}
