import SwiftUI

/// Tennis forecasts (More › Tennis) — the web's Tennis page on a phone: the
/// worker's heartbeat and the promoted model, the view picker (Upcoming,
/// Results, Bets or Model quality), then on every view the tennis instances
/// that bet on the forecasts with paper money, then the view itself: the
/// forecasts for both tours or one, or Bets for the instance tapped in the
/// list. Refreshed every 60 s. The forecast views only read; the instances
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
                    TennisMatchList(page: page, tab: snapshot.tab)
                }
            case .trading:
                if let book = snapshot.book {
                    TennisBetsSection(book: book, onDetails: { actions.onDetails(book.instance.id) })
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

private struct TennisMatchList: View {
    let page: TennisForecastPage
    let tab: TennisTab

    var body: some View {
        if let note = TennisFormat.pageNote(page) {
            DSSection(footer: note) { rows }
        } else {
            DSSection { rows }
        }
    }

    @ViewBuilder
    private var rows: some View {
        if page.rows.isEmpty {
            EmptyState(title: TennisFormat.emptyText(tab))
        } else {
            ForEach(Array(page.rows.enumerated()), id: \.offset) { _, row in
                TennisMatchRow(match: TennisMatchDisplay(row), showsGrade: tab == .results)
            }
        }
    }
}

/// One match: `A v B`, tournament · surface and the start; the pick and the
/// model's probability for it on the right; the markets' probability for the
/// same player; on Results, the grade. A skipped match says why instead.
private struct TennisMatchRow: View {
    let match: TennisMatchDisplay
    let showsGrade: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(match.title)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.primary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(match.subtitle)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .lineLimit(1)
                    Text(match.start)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .monospacedDigit()
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if let pick = match.pickName {
                    EntityRowValue(match.model, detail: pick)
                }
            }
            if let skip = match.skipNote {
                Text(skip)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text("Kalshi \(match.kalshi) · Polymarket \(match.polymarket)")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                if showsGrade {
                    StatusDot(match.grade.text, tone: match.grade.tone, font: DS.Font.caption)
                }
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Model quality

private struct TennisQualitySections: View {
    let quality: TennisQualityDisplay

    var body: some View {
        let q = quality
        DSSection("Winners picked", subtitle: "Forecasts made six hours before the start") {
            VStack(alignment: .leading, spacing: 0) {
                Text(q.winners)
                    .font(DS.Font.figureLarge)
                    .foregroundStyle(DS.Text.primary)
                    .monospacedDigit()
                Text("Likely range \(q.range)")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                    .padding(.top, 8)
                Text(q.sample)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                    .padding(.top, 2)
            }
            .padding(.vertical, 8)
            .accessibilityElement(children: .combine)
        }

        DSSection("Simple rules on the same matches", rowMinHeight: 44) {
            ForEach(q.baselines, id: \.label) { DSKeyValueRow($0.label, $0.value) }
        }

        DSSection("Probability error", footer: "Lower is better; a coin flip scores 0.250 and 0.693") {
            DSKeyValueRow("Brier score", q.brier)
            DSKeyValueRow("Log loss", q.logLoss)
        }

        DSSection("Matches", rowMinHeight: 44) {
            ForEach(q.counts, id: \.label) { DSKeyValueRow($0.label, $0.value) }
            ForEach(q.skipReasons, id: \.label) { DSKeyValueRow($0.label, $0.value) }
        }

        DSSection("Does stated confidence match results?", subtitle: "A well-calibrated model wins about as often as it says it will") {
            if q.bands.isEmpty {
                EmptyState(title: "No graded matches yet")
            } else {
                ForEach(q.bands, id: \.band) { band in
                    EntityRow(band.band, subtitle: band.matches) {
                        EntityRowValue("Actual \(band.actual)", detail: "Stated \(band.stated)")
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }

        DSSection("Against market prices", subtitle: "At the time of each forecast. Each market is compared only on matches where it had a usable price") {
            if q.venues.isEmpty {
                EmptyState(title: "No market prices yet")
            } else {
                ForEach(q.venues, id: \.venue) { venue in
                    EntityRow(venue.venue, subtitle: [venue.matched, venue.note].compactMap { $0 }.joined(separator: " · "), subtitleLineLimit: 2) {
                        EntityRowValue("Model \(venue.model)", detail: "Market \(venue.market)")
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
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
