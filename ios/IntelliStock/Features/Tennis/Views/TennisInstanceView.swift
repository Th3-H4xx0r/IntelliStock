import SwiftUI

/// One tennis instance (Tennis › Bets › Details): its run state,
/// strategy and account, the money, and every decision newest first, each
/// bet with its stake, the demo exchange's answer and the result, each skip
/// with why. Start / Stop sits in the toolbar; Edit settings and Delete in
/// its More menu, as on a Kalshi instance.
struct TennisInstanceView: View {
    let instanceId: String

    @Environment(AppServices.self) private var services
    @State private var model: TennisInstanceModel?
    @State private var toast: Toast?
    @State private var confirm: ConfirmRequest?
    @State private var sheet: TennisInstanceSheetRequest?

    var body: some View {
        Group {
            if let model, let detail = model.state.value {
                content(model, detail: detail)
            } else if let model, let message = model.state.errorMessage {
                List {
                    Section {
                        ErrorRow(message: message) { Task { await model.refreshNow() } }
                            .dsClearRow(top: 8)
                    }
                }
                .dsList()
                .refreshable { await model.refreshNow() }
            } else {
                TennisInstancePlaceholder()
            }
        }
        .navigationTitle(model?.state.value?.book.instance.name ?? "Tennis instance")
        .navigationBarTitleDisplayMode(.large)
        .toolbar { toolbar }
        .toast($toast)
        .confirmAlert($confirm)
        .sheet(item: $sheet) { request in
            TennisInstanceSheet(
                request: request,
                repository: { [services] in services.tennisRepository.trading },
                onSaved: { _ in Task { await model?.refreshNow() } }
            )
        }
        .task(id: instanceId) {
            // Reused on reappear: the book stays on screen while it refreshes.
            if model?.instanceId != instanceId {
                let services = services
                model = TennisInstanceModel(instanceId: instanceId, repository: { services.tennisRepository.trading })
            }
            await model?.poll(lifecycle: services.lifecycle)
        }
    }

    // MARK: Toolbar

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        if let model, let detail = model.state.value {
            let instance = detail.book.instance
            ToolbarItem(placement: .topBarTrailing) {
                ToolbarMenu {
                    Section {
                        Button {
                            sheet = TennisInstanceSheetRequest(strategies: detail.strategies, editing: instance)
                        } label: {
                            Label("Edit settings", systemImage: Symbol.named("tune"))
                        }
                        .disabled(model.busy)
                    }
                    Section {
                        Button(role: .destructive) {
                            confirm = ConfirmRequest(
                                title: TennisTradingFormat.deleteTitle(instance.name),
                                body: TennisTradingFormat.deleteBody,
                                confirmLabel: "Delete",
                                onConfirm: {
                                    try await model.delete()
                                    services.router.pop()
                                },
                                onError: { error in
                                    if !error.isCancellation { toast = Toast(TennisTradingFormat.errorText(error), style: .error) }
                                }
                            )
                        } label: {
                            Label("Delete", systemImage: Symbol.named("delete"))
                        }
                        .disabled(model.busy)
                    }
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    Task {
                        if let message = await model.startStop() {
                            toast = Toast(message, style: .error)
                        }
                    }
                } label: {
                    Text(model.running ? "Stop" : "Start")
                }
                .disabled(model.busy)
            }
        }
    }

    // MARK: Content

    private func content(_ model: TennisInstanceModel, detail: TennisInstanceDetail) -> some View {
        let instance = detail.book.instance
        let row = TennisInstanceRow(instance, strategies: detail.strategies)
        let summary = instance.summary
        return List {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) {
                        StatusDot(row.status.label, tone: row.status.tone, pulsing: row.status == .running, font: DS.Font.pageSub)
                        Text("·").foregroundStyle(DS.Text.faint)
                        Text(row.strategy)
                    }
                    Text(TennisTradingFormat.accountLine(instance.account))
                    if let problem = instance.healthError {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            DSStatusDot(.warn)
                            Text("Demo account problem: \(problem)")
                                .font(DS.Font.caption)
                                .foregroundStyle(DS.Text.label)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                .font(DS.Font.pageSub)
                .foregroundStyle(DS.Text.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .dsClearRow(top: 0)
            }

            DSSection("Money", rowMinHeight: 44) {
                DSKeyValueRow("Value", row.value)
                DSKeyValueRow("Profit", row.profit, valueColor: row.profitTone.color)
                DSKeyValueRow("Starting paper money", TennisTradingFormat.dollars(summary.startCents))
                // No return until a bet settles: the row waits rather than show a dash.
                if summary.roi != nil {
                    DSKeyValueRow("Return on stakes", row.roi)
                }
                DSKeyValueRow("Bets", row.record)
            }

            DSSection("Bets and skips", subtitle: TennisTradingFormat.bookNote) {
                if detail.book.trades.isEmpty {
                    EmptyState(title: TennisTradingFormat.emptyBook)
                } else {
                    ForEach(detail.book.trades) { trade in
                        TennisTradeRowView(row: TennisTradeRow(trade))
                    }
                }
            }
        }
        .dsList()
        .refreshable { await model.refreshNow() }
    }
}

/// One decision: the match, where and when; the decision; edge, stake and
/// what the demo exchange did; the result on the right. Also Bets' rows on
/// the Tennis screen.
struct TennisTradeRowView: View {
    let row: TennisTradeRow

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.match)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.primary)
                        .fixedSize(horizontal: false, vertical: true)
                    let place = [row.tournament, row.decided].compactMap { $0 }.joined(separator: " · ")
                    if !place.isEmpty {
                        Text(place)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .monospacedDigit()
                            .lineLimit(1)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if let result = row.result {
                    Text(result)
                        .font(DS.Font.body)
                        .foregroundStyle(row.resultTone == .flat ? DS.Text.secondary : row.resultTone.color)
                        .monospacedDigit()
                        .multilineTextAlignment(.trailing)
                }
            }
            Text(row.decision)
                .font(DS.Font.caption)
                .foregroundStyle(row.isBet ? DS.Text.label : DS.Text.muted)
                .fixedSize(horizontal: false, vertical: true)
            let facts = [row.edge.map { "Edge \($0)" }, row.stake.map { "Stake \($0)" }, row.demo].compactMap { $0 }
            if !facts.isEmpty {
                Text(facts.joined(separator: " · "))
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

/// The first load: the header lines, the money and a few rows.
private struct TennisInstancePlaceholder: View {
    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    Skeleton(width: 200, height: 14)
                    Skeleton(width: 120, height: 14)
                }
                .dsClearRow(top: 0)
            }
            DSSection(rowMinHeight: 96) {
                ForEach(0..<3, id: \.self) { _ in
                    VStack(alignment: .leading, spacing: 8) {
                        Skeleton(width: 220, height: 14)
                        Skeleton(width: 140, height: 12)
                        Skeleton(width: 180, height: 12)
                    }
                }
            }
        }
        .dsList()
        .allowsHitTesting(false)
        .accessibilityLabel("Loading tennis instance")
    }
}
