import SwiftUI

/// The instances at the top of the Tennis screen, on every view: each tennis
/// instance with its run state, strategy, account, value, profit and record.
/// Tap one for its bets and skips (Bets); swipe for Start / Stop and Delete;
/// the header's New instance opens the form. Mirrors the web page's
/// `TennisInstances.vue`.
struct TennisTradingSections: View {
    let list: TennisTradingList
    let busy: Bool
    /// The instance Bets shows, checked in the list; nil off Bets.
    var selected: String?
    let onOpen: (TennisTradingInstance) -> Void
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
                    Button {
                        onOpen(instance)
                    } label: {
                        TennisInstanceRowView(
                            row: TennisInstanceRow(instance, strategies: list.strategies),
                            selected: selected.map { $0 == instance.id }
                        )
                    }
                    .accessibilityAddTraits(instance.id == selected ? .isSelected : [])
                    .accessibilityHint("Shows its bets")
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

/// Bets on the Tennis screen: the picked instance's bets and skips, newest
/// first, as the web page shows them under its list. Details opens the
/// instance's own screen: its money, Start / Stop, Edit settings and Delete.
struct TennisBetsSection: View {
    let book: TennisInstanceBook
    let onDetails: () -> Void

    var body: some View {
        DSSection(
            TennisTradingFormat.betsTitle(book.instance.name),
            subtitle: TennisTradingFormat.betsNote(book.instance),
            action: DSSectionAction("Details", action: onDetails)
        ) {
            if book.trades.isEmpty {
                EmptyState(title: TennisTradingFormat.emptyBook)
            } else {
                ForEach(book.trades) { trade in
                    TennisTradeRowView(row: TennisTradeRow(trade))
                }
            }
        }
    }
}

/// One instance: name and strategy · account on the left, value and signed
/// profit on the right, then the run state and the record. On Bets a check
/// marks the instance whose bets are shown.
private struct TennisInstanceRowView: View {
    let row: TennisInstanceRow
    /// Whether this is the instance Bets shows; nil leaves the check out.
    var selected: Bool?

    var body: some View {
        HStack(spacing: 12) {
            details
            if let selected {
                Image(systemName: Symbol.named("check"))
                    .font(.system(size: 14))
                    .foregroundStyle(DS.Text.secondary)
                    .opacity(selected ? 1 : 0)
                    .accessibilityHidden(true)
            }
        }
        // A list button tints its label; the row reads as text.
        .foregroundStyle(DS.Text.primary)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var details: some View {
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
