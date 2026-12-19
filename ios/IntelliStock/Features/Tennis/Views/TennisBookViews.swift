import SwiftUI

// How a tennis instance is doing, in the app's portfolio language: the hero
// (value, profit since the start, the value-over-time chart), the stat
// tiles, the linked Kalshi demo account, then the bets (open, settled) and
// the matches passed on. Shared by Bets on the Tennis screen and an
// instance's own screen. Every figure comes from the Model layer's
// `TennisHeroDisplay`, `TennisBookDisplay` and `TennisDemoDisplay`.

/// The instance's sections, in order. `title` heads the hero on the Tennis
/// screen (the instance's name, with Details); an instance's own screen
/// already names it in the navigation bar and passes nil.
struct TennisInstanceSections: View {
    let book: TennisInstanceBook
    let extras: TennisInstanceExtras?
    var title: String?
    var onDetails: (() -> Void)?

    var body: some View {
        let instance = book.instance
        let hero = TennisHeroDisplay(summary: book.summary, equity: extras?.equity)
        let display = TennisBookDisplay(book.trades)
        TennisHeroSection(
            hero: hero,
            title: title,
            running: instance.running,
            problem: TennisTradingFormat.problemNote(instance),
            chartKey: instance.id,
            onDetails: onDetails
        )
        DSSection("Performance") {
            TennisStatGrid(tiles: hero.tiles)
        }
        if let account = instance.account {
            TennisDemoSection(demo: TennisDemoDisplay(account: account, balance: extras?.demo, error: extras?.demoError))
        }
        TennisBookSections(book: display, empty: book.trades.isEmpty)
    }
}

// MARK: - Hero

/// The account value at the live price, its change since the start, and the
/// value over time on the app's scrubbable chart: drag across it and the
/// figures follow the finger.
struct TennisHeroSection: View {
    let hero: TennisHeroDisplay
    var title: String?
    let running: Bool
    var problem: String?
    /// What names the series: a new key draws the chart in again.
    let chartKey: String
    var onDetails: (() -> Void)?

    @State private var scrubIndex: Int?

    var body: some View {
        if let title {
            DSSection(title, subtitle: hero.startNote, action: onDetails.map { DSSectionAction("Details", action: $0) }) {
                content
            }
        } else {
            DSSection {
                content
            }
        }
    }

    private var content: some View {
        let point = scrubIndex.flatMap { hero.scrubbed($0) }
        let change = point.map(\.change) ?? hero.change
        return VStack(alignment: .leading, spacing: 0) {
            Text("Account value")
                .font(DS.Font.bodyMedium)
                .foregroundStyle(DS.Text.soft)
                .padding(.bottom, 12)
            HeroValueHeader(
                point?.value ?? hero.value,
                numericValue: point?.valueDollars ?? hero.valueCents.map { Double($0) / 100 },
                valueAnimation: point == nil ? DSMotion.ease(0.5) : nil,
                change: change?.text,
                direction: change.map { TennisFormat.direction($0.tone) } ?? .flat,
                changeLabel: point.map { dashboardScrubCaption($0.at, range: "1W") } ?? "All time"
            ) {
                HStack(spacing: 8) {
                    StatusDot(running ? "Running" : "Stopped", tone: running ? .live : .off, pulsing: running, font: DS.Font.caption)
                    if title == nil {
                        Text("·").foregroundStyle(DS.Text.faint)
                        Text(hero.startNote)
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                    }
                }
            }
            if let problem {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    DSStatusDot(.warn)
                    Text(problem)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.label)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.top, 8)
                .accessibilityElement(children: .combine)
            }
            chart
                .padding(.top, 16)
        }
        .padding(.vertical, 12)
    }

    @ViewBuilder
    private var chart: some View {
        if let series = hero.series {
            ScrubbableAreaChart(
                timestamps: series.dates,
                values: series.dollars,
                lineColor: series.up ? DS.Palette.gain : DS.Palette.loss,
                height: 180,
                baseline: series.baseline,
                onScrub: { scrubIndex = $0 },
                drawInKey: AnyHashable(chartKey),
                pulsingEndDot: running,
                showsYAxis: true
            )
            .accessibilityLabel("Account value over time")
        } else {
            VStack(spacing: 4) {
                Text("No value history yet")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.secondary)
                Text("The line fills in as the instance runs")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
            }
            .frame(maxWidth: .infinity)
            .frame(height: 120)
            .background(DS.Surface.page.opacity(0.4), in: .rect(cornerRadius: DS.Radius.control, style: .continuous))
            .accessibilityElement(children: .combine)
        }
    }
}

/// The stat tiles, two to a row, at the web's stat-figure size.
struct TennisStatGrid: View {
    let tiles: [TennisStat]

    var body: some View {
        StatGrid(columns: 2, verticalSpacing: 20) {
            ForEach(tiles, id: \.label) { tile in
                StatCell(label: tile.label, value: tile.value, valueColor: tile.tone.map(\.color), footnote: tile.footnote)
            }
        }
        .statValueStyle(.figure)
        .padding(.vertical, 12)
    }
}

/// The linked Kalshi demo account: its name, value, cash and open
/// positions, and that it holds no real money.
struct TennisDemoSection: View {
    let demo: TennisDemoDisplay

    var body: some View {
        DSSection("Kalshi demo account", subtitle: demo.note) {
            VStack(alignment: .leading, spacing: 16) {
                Text(demo.name)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(DS.Text.soft)
                    .lineLimit(1)
                StatGrid(columns: 3, horizontalSpacing: 16) {
                    StatCell(label: "Value", value: demo.value)
                    StatCell(label: "Cash", value: demo.cash)
                    StatCell(label: "Positions", value: demo.positions)
                }
                .statValueStyle(.medium)
                if let problem = demo.problem {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        DSStatusDot(.warn)
                        Text(problem)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.label)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .padding(.vertical, 12)
        }
    }
}

// MARK: - Bets

/// Open bets, settled bets, then the quieter list of matches passed on.
struct TennisBookSections: View {
    let book: TennisBookDisplay
    /// Nothing decided yet: one calm empty state instead of three sections.
    let empty: Bool

    /// The passed-on list shows this many until Show all.
    static let skipsShown = 8
    @State private var showsAllSkips = false

    var body: some View {
        if empty {
            DSSection("Bets") {
                EmptyState(title: "No bets yet", subtitle: TennisTradingFormat.emptyBook)
            }
        } else {
            DSSection("Open bets", subtitle: book.openNote, footer: TennisTradingFormat.bookNote) {
                if book.open.isEmpty {
                    EmptyState(title: "No open bets")
                } else {
                    ForEach(book.open) { TennisBetRow(bet: $0) }
                }
            }
            if !book.settled.isEmpty {
                DSSection("Settled bets", subtitle: book.settledNote) {
                    ForEach(book.settled) { TennisBetRow(bet: $0) }
                }
            }
            if !book.skipped.isEmpty {
                let shown = showsAllSkips ? book.skipped : Array(book.skipped.prefix(Self.skipsShown))
                DSSection(
                    "Passed on",
                    subtitle: "Matches this strategy looked at and skipped",
                    action: book.skipped.count > Self.skipsShown
                        ? DSSectionAction(showsAllSkips ? "Show fewer" : "Show all \(book.skipped.count)") { showsAllSkips.toggle() }
                        : nil
                ) {
                    ForEach(shown) { TennisSkipRow(skip: $0) }
                }
            }
        }
    }
}

/// One bet as a position card: the backed player and the profit, big; the
/// match's place, time and state; the result, edge and demo order as
/// chips; then the prices and the money in two rows of figures.
struct TennisBetRow: View {
    let bet: TennisBetDisplay

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(bet.backed)
                        .font(DS.Font.baseMedium)
                        .foregroundStyle(DS.Text.primary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("against \(bet.opponent)")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(bet.pnl.text)
                        .font(DS.Font.figure)
                        .foregroundStyle(bet.pnl.tone.color)
                        .monospacedDigit()
                        .lineLimit(1)
                        .minimumScaleFactor(0.7)
                    Text(bet.pnlLabel)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                }
                .layoutPriority(1)
            }

            Text(bet.place)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .monospacedDigit()
                .fixedSize(horizontal: false, vertical: true)

            FlowLayout(spacing: 8, runSpacing: 8) {
                StatusDot(bet.phase.label, tone: bet.phase.tone, pulsing: bet.phase == .live, font: DS.Font.caption)
                    .padding(.trailing, 4)
                if let result = bet.result {
                    TennisChip(result.label, tone: result.tone)
                }
                TennisChip(bet.edge.text, label: "Edge", tone: bet.edge.tone)
                if let demo = bet.demo {
                    TennisChip(demo)
                }
            }

            DSDivider()

            HStack(alignment: .top, spacing: 12) {
                TennisFigure(label: "Bought", value: bet.entry)
                TennisFigure(label: bet.markLabel, value: bet.mark, move: bet.markMove)
                TennisFigure(label: "Model", value: bet.model)
                TennisFigure(label: "Market", value: bet.market)
            }
            HStack(alignment: .top, spacing: 12) {
                TennisFigure(label: "Stake", value: bet.stake)
                TennisFigure(label: "Fee", value: bet.fee)
                TennisFigure(label: "To win", value: bet.toWin)
                TennisFigure(label: bet.valueLabel, value: bet.value)
            }
            if let news = bet.news {
                Text(news)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.label)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 12)
        .accessibilityElement(children: .combine)
    }
}

/// A match passed on, quieter than a bet: the match, why in plain words,
/// and the edge it saw.
struct TennisSkipRow: View {
    let skip: TennisSkipDisplay

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(skip.match)
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.soft)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                Text("Edge \(Text(skip.edge.text).foregroundStyle(skip.edge.tone.color))")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                    .lineLimit(1)
                    .layoutPriority(1)
            }
            Text(skip.reason)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.label)
                .fixedSize(horizontal: false, vertical: true)
            if let news = skip.news {
                Text(news)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text([skip.place, skip.wouldBack].compactMap { $0 }.joined(separator: " · "))
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .monospacedDigit()
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Pieces

/// One figure under a bet: a 12 pt label over a 13 pt value (the app's
/// position card), with an optional coloured move under it.
struct TennisFigure: View {
    let label: String
    let value: String
    var move: TennisSigned?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
            Text(value)
                .font(DS.Font.smallMedium)
                .foregroundStyle(DS.Text.label)
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            if let move {
                Text(move.text)
                    .font(DS.Font.caption)
                    .foregroundStyle(move.tone.color)
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A short flag beside a row: a result, an edge, an order's state. A gain
/// or loss reads in its colour on a faint tint of it with a hairline of it
/// (the error box's treatment); anything else is the neutral chip.
struct TennisChip: View {
    let text: String
    var label: String?
    var tone: TennisMoneyTone?

    init(_ text: String, label: String? = nil, tone: TennisMoneyTone? = nil) {
        self.text = text
        self.label = label
        self.tone = tone
    }

    var body: some View {
        let hue: Color? = switch tone {
        case .gain: DS.Palette.gain
        case .loss: DS.Palette.loss
        case .flat, nil: nil
        }
        Group {
            if let label {
                Text("\(Text(label).foregroundStyle(DS.Text.muted)) \(text)")
            } else {
                Text(text)
            }
        }
        .font(DS.Font.captionMedium)
        .foregroundStyle(hue ?? DS.Text.soft)
        .monospacedDigit()
        .lineLimit(1)
        .padding(.horizontal, 8)
        .frame(minHeight: 24)
        .background(hue.map { $0.opacity(DS.tintFill) } ?? DS.Surface.raised, in: .rect(cornerRadius: DS.Radius.small, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: DS.Radius.small, style: .continuous)
                .strokeBorder(hue.map { $0.opacity(DS.tintBorder) } ?? DS.Line.divider, lineWidth: DS.Line.width)
        }
    }
}

extension TennisFormat {
    /// The hero's change direction for a tone: flat stays grey.
    static func direction(_ tone: TennisMoneyTone) -> ChangeDirection {
        switch tone {
        case .gain: .up
        case .loss: .down
        case .flat: .flat
        }
    }
}
