import SwiftUI

/// One tennis instance (Tennis › Bets › Details): its strategy and account,
/// the hero (value at the live price, profit since the start, the value
/// over time), the stat tiles and the demo account, then its bets (open,
/// settled) and the matches it passed on. Start / Stop sits in the toolbar;
/// Edit settings and Delete in its More menu, as on a Kalshi instance.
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
        return List {
            // The page subtitle: the strategy and where orders go. The run
            // state, the value and any demo account problem are in the hero.
            Section {
                Text("\(row.strategy) · \(TennisTradingFormat.accountLine(instance.account))")
                    .font(DS.Font.pageSub)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .dsClearRow(top: 0)
            }
            TennisInstanceSections(book: detail.book, extras: detail.extras)
        }
        .dsList()
        .refreshable { await model.refreshNow() }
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
