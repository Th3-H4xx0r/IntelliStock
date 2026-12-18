import SwiftUI

/// Paper trading on the Tennis screen: every tennis instance with its run
/// state, account, value, profit and record. Tap one for its bets and skips;
/// swipe for Start / Stop and Delete; the header's New instance opens the
/// form. Mirrors the web page's `TennisInstances.vue`.
struct TennisTradingSections: View {
    let list: TennisTradingList
    let busy: Bool
    let onNew: () -> Void
    let onStartStop: (TennisTradingInstance) -> Void
    let onDelete: (TennisTradingInstance) -> Void

    var body: some View {
        DSSection(
            "Instances",
            action: DSSectionAction("New instance", systemImage: Symbol.named("add"), action: onNew),
            rowMinHeight: 68
        ) {
            if list.instances.isEmpty {
                EmptyState(title: TennisTradingFormat.emptyList, actionLabel: "New instance", onAction: onNew)
            } else {
                ForEach(list.instances) { instance in
                    NavigationLink(value: Route.tennisInstance(instance.id)) {
                        TennisInstanceRowView(row: TennisInstanceRow(instance, strategies: list.strategies))
                    }
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                        Button {
                            onDelete(instance)
                        } label: {
                            Label("Delete", systemImage: Symbol.named("delete"))
                        }
                        .tint(DS.Swipe.destructive)
                        .disabled(busy)
                        Button {
                            onStartStop(instance)
                        } label: {
                            Label(instance.running ? "Stop" : "Start", systemImage: Symbol.named(instance.running ? "stop" : "play_arrow"))
                        }
                        .tint(DS.Swipe.neutral)
                        .disabled(busy)
                    }
                    .contextMenu {
                        Button {
                            onStartStop(instance)
                        } label: {
                            Label(instance.running ? "Stop" : "Start", systemImage: Symbol.named(instance.running ? "stop" : "play_arrow"))
                        }
                        .disabled(busy)
                        Button(role: .destructive) {
                            onDelete(instance)
                        } label: {
                            Label("Delete", systemImage: Symbol.named("delete"))
                        }
                        .disabled(busy)
                    }
                }
            }
        } footer: {
            Text(TennisTradingFormat.explainer)
        }
    }
}

/// One instance: name and strategy · account on the left, value and signed
/// profit on the right, then the run state and the record.
private struct TennisInstanceRowView: View {
    let row: TennisInstanceRow

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(row.name)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.primary)
                        .lineLimit(2)
                    Text("\(row.strategy) · \(row.account)")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                EntityRowValue(row.value, detail: row.profit, detailColor: row.profitTone.color)
            }
            HStack(spacing: 8) {
                StatusDot(row.status.label, tone: row.status.tone, pulsing: row.status == .running, font: DS.Font.caption)
                Text("·")
                    .foregroundStyle(DS.Text.faint)
                Text(row.record)
                    .foregroundStyle(DS.Text.muted)
                    .lineLimit(1)
            }
            .font(DS.Font.caption)
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

extension TennisMoneyTone {
    /// Gain green, loss red, zero or unknown in quiet grey.
    var color: Color {
        switch self {
        case .gain: DS.Palette.gain
        case .loss: DS.Palette.loss
        case .flat: DS.Text.muted
        }
    }
}
