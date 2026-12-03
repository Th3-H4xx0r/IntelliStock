import Observation
import SwiftUI

/// The confirmation and in-flight state behind the pending-signal actions.
/// The instance screen owns it and presents its confirmation, so the
/// alert lives on the screen, not on a list row that can scroll away.
@Observable
final class PendingSignalsActions {
    var confirm: ConfirmRequest?
    /// An approval's order review (Approve / Approve ½), shown as a sheet.
    var review: SwingOrderReview?
    /// A confirmed decision or re-send is running: every card's actions stay
    /// inert until it lands (the confirm runner drops a second request).
    var confirmRunning = false
    /// Signal ids whose confirmed action is running (on top of the model's
    /// own deciding/resending guards).
    var inFlight: Set<String> = []
}

/// AI-scored swing and wheel candidates that wait for a human — the web's
/// `PendingSignalsCard` on the instance detail screen — as one `DSSection`
/// card: each signal a row (symbol, lane, score and session; the proposal's
/// figures; the reasoning and risks; Approve, Approve ½ and Reject), today's
/// decided cards among them with their broker status in place of the
/// buttons, then "Waiting for the broker" and "Approved, not yet sent" under
/// their own sub-headers, and the footer under the card.
///
/// Approve / Approve ½ / Reject and Re-send are REAL trading actions: each
/// goes through its confirmation, verbatim, and its buttons stay inert while
/// the request is in flight. The screen runs the poll and presents the
/// confirmation (`actions.confirm`).
struct PendingSignalsSection: View {
    let model: PendingSignalsModel
    let actions: PendingSignalsActions
    /// The account's cash (the wheel book's), for the collateral check.
    var cash: Double?
    /// Shows a result (Dart's SnackBar) on the screen's toast.
    let showToast: (Toast) -> Void
    /// After a confirmed decision lands (the scan rows re-read their links).
    var onDecided: () -> Void = {}
    /// Regrade all is working through the cards.
    @State private var regradingAll = false

    static let title = "Pending AI signals"
    static let footer = "Approval rebuilds the order at the live price: shares, stop and target for swing, strike and expiry for the wheel."

    var body: some View {
        let count = model.state.value?.signals.count
        let subtitle = count.map { "\($0) scored \($0 == 1 ? "candidate" : "candidates") waiting for your review" }
            ?? "Scored candidates waiting for your review"
        switch model.state {
        case .loading:
            DSSection(Self.title, subtitle: subtitle) {
                VStack(alignment: .leading, spacing: 12) {
                    Skeleton.line(width: 160, height: 14)
                    Skeleton.line(width: 240, height: 14)
                }
                .padding(.vertical, 8)
                .accessibilityLabel("Loading")
            } accessory: {
                demoButton
            }
        case .failed:
            DSSection(Self.title, subtitle: subtitle, style: .plain) {
                ErrorRow(message: model.state.errorMessage ?? "") {
                    Task { await model.build() }
                }
                .dsClearRow()
            } accessory: {
                demoButton
            }
        case .loaded(let state):
            loaded(state, subtitle: subtitle)
        }
    }

    private func loaded(_ state: PendingSignalsState, subtitle: String) -> some View {
        let now = state.asOf ?? Date()
        let dismissable = state.dismissable(now: now).count
        let regradable = model.regradable().count
        return DSSection(Self.title, subtitle: subtitle, rowMinHeight: 40) {
            if let error = state.refreshError {
                SwingNoteRow(text: "Last refresh failed: \(error)")
            }
            let cards = state.cards
            if cards.isEmpty {
                EmptyState(
                    title: "Nothing waiting for review",
                    subtitle: "Scores from the review threshold up to the auto-approve threshold wait here"
                )
            }
            // Pending and decided cards in one list: an approved card stays
            // where it was and says where its order stands.
            ForEach(cards, id: \.id) { s in
                SwingSignalRows(
                    signal: s,
                    line: state.orderLine(s),
                    busy: state.isDeciding(s.id) || actions.inFlight.contains(s.id) || actions.confirmRunning,
                    sending: state.isDeciding(s.id) || actions.inFlight.contains(s.id),
                    cash: cash,
                    regrading: state.isRegrading(s.id),
                    onDecide: { decide(s, $0) },
                    onRegrade: { regrade(s) },
                    onRefresh: { model.refreshOrder(s.id) },
                    canDismiss: state.canDismiss(s, now: now),
                    dismissing: state.dismissing.contains(s.id) || state.dismissingAll,
                    onDismiss: { dismiss(s) }
                )
            }
            // 202'd approvals and re-sends: the card and its badge stay until a
            // poll settles them.
            if !state.uncertain.isEmpty {
                SwingSubheaderRow(title: "Waiting for the broker", count: state.uncertain.count, warn: true)
                ForEach(state.uncertain, id: \.signal.id) { card in
                    SwingUncertainRow(
                        card: card,
                        canDismiss: card.canDismiss(now),
                        onDismiss: { model.dismissUncertain(card.signal.id) }
                    )
                }
            }
            // Approvals no broker command has claimed for 2+ minutes.
            if !state.stuck.isEmpty {
                SwingSubheaderRow(title: "Approved, not yet sent", count: state.stuck.count, warn: true)
                ForEach(state.stuck) { s in
                    SwingStuckRow(
                        signal: s,
                        label: stuckLabel(s, now),
                        blockedReason: resendBlockedReason(s, nyDate(now)),
                        busy: state.isResending(s.id) || actions.inFlight.contains(s.id) || actions.confirmRunning,
                        onResend: { resend(s) },
                        onDismiss: { model.dismissStuck(s.id) }
                    )
                }
            }
            // Regrade all again under the last card, so a long list needs no
            // scroll back up.
            if regradable >= 1 || regradingAll {
                HStack {
                    Spacer()
                    regradeAllButton(regradable)
                }
            }
        } footer: {
            Text(Self.footer)
        } accessory: {
            if regradable >= 1 || regradingAll {
                regradeAllButton(regradable)
            }
            if dismissable >= 2 {
                Button("Dismiss all (\(dismissable))") { dismissAll() }
                    .buttonStyle(.dsGhost)
                    .disabled(state.dismissingAll)
                    .accessibilityHint("Takes every card whose order was not placed off the list")
            }
            demoButton
        }
    }

    private func regradeAllButton(_ count: Int) -> some View {
        Button(regradingAll ? "Regrading…" : "Regrade all (\(count))") { regradeAll() }
            .buttonStyle(.dsGhost)
            .disabled(regradingAll || count == 0)
            .accessibilityHint("Re-scores every wheel card at today's prices")
    }

    /// Rehearses the order review on a sample order (nothing is sent).
    private var demoButton: some View {
        Button("Demo") { actions.review = .demo() }
            .buttonStyle(.dsGhost)
            .padding(.trailing, -12)
            .accessibilityHint("Shows the order review with a sample order. Nothing is sent.")
    }
    // MARK: Actions

    /// The decision confirm, then the request; the result shows as a toast
    /// unless it was ignored or uncertain (that advice lives on its card).
    private func decide(_ signal: SwingSignal, _ decision: String) {
        let actions = actions
        let model = model
        let showToast = showToast
        let onDecided = onDecided
        if decision != "reject" {
            // Approvals go through the order review and its swipe to send.
            actions.review = SwingOrderReview(
                signal: signal,
                decision: decision,
                // The row the sheet shows when the operator swipes: a wheel
                // approval names its regrade count (412 if it has changed).
                send: { shown in
                    actions.inFlight.insert(signal.id)
                    actions.confirmRunning = true
                    defer {
                        actions.inFlight.remove(signal.id)
                        actions.confirmRunning = false
                    }
                    return await model.decide(shown, decision)
                },
                // No toast for a 200: the card says where the order stands,
                // and its poll ends in the one toast. A failed request says
                // so here as well as on its card ("Not sent").
                finished: { result in
                    if result.outcome == .failed { showToast(Toast(result.message, style: .error)) }
                    onDecided()
                },
                latest: { model.state.value?.signals.first { $0.id == signal.id } }
            )
            return
        }
        actions.confirm = ConfirmRequest(
            title: "\(decisionLabel(decision)) \(signal.symbol)",
            body: decisionConfirmBody(signal, decision),
            confirmLabel: decisionLabel(decision),
            role: decision == "reject" ? .destructive : nil,
            onConfirm: {
                actions.inFlight.insert(signal.id)
                defer { actions.inFlight.remove(signal.id) }
                let result = await model.decide(signal, decision)
                Self.report(result, showToast)
                onDecided()
            },
            onError: { showToast(Toast(swingErrorText($0), style: .error)) }
        )
    }

    /// Re-scores a wheel card at today's prices. No confirmation: it never
    /// changes the signal's status. A refusal shows as a toast; the card
    /// itself shows the regrade's progress and result.
    private func regrade(_ signal: SwingSignal) {
        let model = model
        let showToast = showToast
        Task {
            if let message = await model.regrade(signal) {
                showToast(Toast(message, style: .error))
            }
        }
    }

    /// Regrade on every card that can take one. No confirmation, as for one
    /// card; only a refusal toasts.
    private func regradeAll() {
        guard !regradingAll else { return }
        regradingAll = true
        let model = model
        let showToast = showToast
        Task {
            let message = await model.regradeAll()
            regradingAll = false
            if let message { showToast(Toast(message, style: .error)) }
        }
    }

    private func resend(_ signal: SwingSignal) {
        let actions = actions
        let model = model
        let showToast = showToast
        actions.confirm = ConfirmRequest(
            title: "Re-send \(signal.symbol)",
            body: resendConfirmBody(signal),
            confirmLabel: "Re-send",
            role: nil,
            onConfirm: {
                actions.inFlight.insert(signal.id)
                defer { actions.inFlight.remove(signal.id) }
                let result = await model.resend(signal)
                Self.report(result, showToast)
            },
            onError: { showToast(Toast(swingErrorText($0), style: .error)) }
        )
    }

    /// Dismiss on an approved card whose order was not placed. No confirm:
    /// it never touches the broker. Only a refusal or a failure toasts.
    private func dismiss(_ signal: SwingSignal) {
        let model = model
        let showToast = showToast
        Task {
            if let notice = await model.dismiss(signal.id) {
                showToast(Toast(notice.message, style: notice.isError ? .error : .success))
            }
        }
    }

    private func dismissAll() {
        let model = model
        let showToast = showToast
        Task {
            if let notice = await model.dismissAll() {
                showToast(Toast(notice.message, style: notice.isError ? .error : .success))
            }
        }
    }

    private static func report(_ result: DecisionResult, _ showToast: (Toast) -> Void) {
        switch result.outcome {
        case .ignored, .uncertain:
            return
        case .recorded:
            showToast(Toast(result.message, style: .success))
        case .noLongerPending, .regraded:
            showToast(Toast(result.message, style: .info))
        case .failed:
            showToast(Toast(result.message, style: .error))
        }
    }
}

extension Toast {
    /// A settled approval's toast; success styling only for an order the
    /// broker took or filled.
    init(_ notice: SwingOrderNotice) {
        let style: Toast.Style = switch notice.tone {
        case .success: .success
        case .error: .error
        case .neutral: .info
        }
        self.init(notice.message, style: style)
    }
}

/// A server label in sentence case ("ENTRY" → "Entry"); acronyms the
/// signal fields use stay upper case.
func swingFieldLabel(_ label: String) -> String {
    let acronyms: Set<String> = ["DTE", "ITM", "P&L"]
    if acronyms.contains(label) { return label }
    return label.lowercased().dsSentenceCased
}

/// "11/12/2026, 12:23:43 PM" — the web's `toLocaleString` of a signal's
/// `created_at`; nil when the timestamp does not parse.
private func swingCreatedText(_ raw: String) -> String? {
    let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
    let whole = Date.ISO8601FormatStyle()
    guard let date = (try? fractional.parse(raw)) ?? (try? whole.parse(raw)) else { return nil }
    return date.formatted(date: .numeric, time: .standard)
}

/// A card's head, as the web's: the symbol (14/500), the lane and a status
/// word (the score, "Approved") in 12 pt, then the session line under them.
private struct SwingSignalHead: View {
    let signal: SwingSignal
    let status: String
    var statusColor: Color = DS.Text.secondary
    let session: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(signal.symbol)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(DS.Text.primary)
                Text(swingLaneLabel(signal))
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.secondary)
                if signal.isManualRun {
                    Text("Manual run")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .lineLimit(1)
                }
                Text(status)
                    .font(DS.Font.caption)
                    .foregroundStyle(statusColor)
                    .monospacedDigit()
                    .lineLimit(1)
            }
            Text(session)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .monospacedDigit()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

/// One signal card (`_SignalCard`), as one row of the card: the head, the
/// proposal's figures, any collateral warning, the reasoning (long reasoning
/// collapsed behind Show more) and risks, then Approve, Approve ½ and
/// Reject. Its broker status line (`line`) stands in for the buttons while an
/// approval is on its way and once it is decided; a decided card keeps only
/// its head and figures. A pending card's line (Not sent) sits above them.
private struct SwingSignalRows: View {
    let signal: SwingSignal
    /// Where its approval stands at the broker; nil for a plain pending card.
    let line: SwingOrderLine?
    let busy: Bool
    /// This card's own decision is in flight.
    let sending: Bool
    let cash: Double?
    /// This card's regrade request is in flight.
    var regrading = false
    let onDecide: (String) -> Void
    var onRegrade: () -> Void = {}
    /// Refresh, once the card's poll gave up waiting for the broker.
    var onRefresh: () -> Void = {}
    /// An approved card whose order was not placed offers Dismiss.
    var canDismiss = false
    var dismissing = false
    var onDismiss: () -> Void = {}

    @State private var expanded = false

    var body: some View {
        let s = signal
        let decided = s.status != "pending"
        let showsButtons = !decided && (line.map { $0.keepsButtons && !$0.inProgress } ?? true)
        let reasoning = s.reasoning.trimmingCharacters(in: .whitespacesAndNewlines)
        let risks = s.keyRisks.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        VStack(alignment: .leading, spacing: 12) {
            SwingSignalHead(
                signal: s,
                status: swingScoreLabel(s.score),
                statusColor: swingScoreColor(s.score),
                session: sessionLine(s)
            )

            if s.isWheel, !decided {
                SwingRegradeRows(signal: s, requesting: regrading, deciding: sending, onRegrade: onRegrade)
                if let cushion = swingStrikeCushion(s) {
                    Text(cushion.text)
                        .font(DS.Font.body)
                        .foregroundStyle(cushion.above ? DS.Palette.gain : DS.Palette.loss)
                        .monospacedDigit()
                        .accessibilityLabel("\(cushion.text), at the price it was scored at")
                }
            }

            StatGrid(columns: 2, horizontalSpacing: 16, verticalSpacing: 12) {
                ForEach(Array(fields(s).enumerated()), id: \.offset) { _, field in
                    StatCell(label: field.label, footnote: field.foot) {
                        Text(field.value)
                            .font(field.mono ? DS.Font.mono : DS.Font.body)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
            }

            if !decided {
                if let warning = swingCollateralWarning(s, cash: cash) {
                    SwingNoteRow(text: warning)
                }

                if !reasoning.isEmpty {
                    reasoningView(reasoning)
                }

                if !risks.isEmpty {
                    Text("\(Text("Risks").foregroundStyle(DS.Text.muted)) \(risks.joined(separator: " · "))")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                // Put back by the broker on an older API build, which sends
                // no broker status to say why.
                if line == nil, let note = swingReturnedNote(s) {
                    SwingWarnCallout(title: "Returned by the broker", text: note)
                }
            }

            if let line {
                SwingOrderLineView(line: line, onRefresh: onRefresh, onDismiss: canDismiss ? onDismiss : nil, dismissing: dismissing)
            }

            if showsButtons {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) {
                        Button(s.returnedByBroker || s.order?.state == "not_sent" ? "Approve again" : decisionLabel("approve")) {
                            onDecide("approve")
                        }
                        if s.allowsHalf {
                            Button(decisionLabel("approve_half")) { onDecide("approve_half") }
                        }
                        Button(decisionLabel("reject"), role: .destructive) { onDecide("reject") }
                    }
                    .buttonStyle(.dsSecondary(size: .medium))
                    if sending {
                        HStack(spacing: 8) {
                            ProgressView()
                                .controlSize(.small)
                            Text("Sending your decision…")
                        }
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                    } else if busy {
                        Text("Working…")
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                    }
                }
                .disabled(busy)
            }
        }
        .padding(.vertical, 8)
        .id(swingSignalAnchor(s.id))
    }

    /// "Session 2026-11-12 · 11/12/2026, 12:23:43 PM".
    private func sessionLine(_ s: SwingSignal) -> String {
        let session = swingSessionText(s).dsSentenceCased
        guard let created = swingCreatedText(s.createdAt) else { return session }
        return "\(session) · \(created)"
    }

    /// The web's proposal rows. A put adds the collateral's return under it
    /// and the cushion to the strike; the broker resolves the contract and
    /// the limit when you approve, which the rows say.
    private func fields(_ s: SwingSignal) -> [(label: String, value: String, foot: String?, mono: Bool)] {
        guard s.isWheel else {
            return swingProposalFields(s).map { (swingFieldLabel($0.label), $0.value, nil, false) }
        }
        let credit = s.creditEst
        var rows: [(label: String, value: String, foot: String?, mono: Bool)] = [
            ("Contract", s.contract.isEmpty ? "Picked at approval" : s.contract, nil, !s.contract.isEmpty),
            ("Strike", fmtMoney(s.strike), nil, false),
            ("Expiry", s.expiry.isEmpty ? "—" : s.expiry, nil, false),
            ("Qty", s.qty.map(String.init) ?? "—", nil, false),
            ("Limit", s.limitPrice == nil ? "Set at approval" : fmtMoney(s.limitPrice), nil, false),
            ("Premium", credit == nil ? fmtMoney(s.premiumEst) : "\(fmtMoney(s.premiumEst)) (\(fmtMoney(credit)))", nil, false),
            ("Collateral", fmtMoney(s.collateral), swingWheelLead(s).collateralFootnote, false),
        ]
        if let otm = s.otmPct { rows.append(("Cushion", fmtItm(-otm), nil, false)) }
        return rows
    }

    @ViewBuilder
    private func reasoningView(_ text: String) -> some View {
        let preview = swingReasoningPreview(text)
        VStack(alignment: .leading, spacing: 4) {
            Text(expanded || !preview.truncated ? text : preview.text)
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.label)
                .lineSpacing(3)
                .fixedSize(horizontal: false, vertical: true)
            if preview.truncated {
                Button(expanded ? "Show less" : "Show more") {
                    withAnimation(DSMotion.standard) { expanded.toggle() }
                }
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.secondary)
                .buttonStyle(.plain)
            }
        }
    }
}

/// A wheel card's score and its regrade: when the score was made (and the
/// stock price it was made at) beside Regrade, the progress while a regrade
/// runs, a finished one's before → after lines, and its warning. Regrade
/// never changes the signal's status, so Approve and Reject stay available
/// throughout.
private struct SwingRegradeRows: View {
    let signal: SwingSignal
    /// The regrade request is in flight.
    let requesting: Bool
    /// This card's decision is in flight.
    let deciding: Bool
    let onRegrade: () -> Void

    var body: some View {
        let s = signal
        let now = Date()
        let working = requesting || swingRegradePhase(s, now: now) == .live
        let changes = swingRegradeChanges(s)
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                Text(swingScoredAtText(s))
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .monospacedDigit()
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if s.canRegrade {
                    Button("Regrade", action: onRegrade)
                        .buttonStyle(.dsSecondary)
                        .disabled(working || deciding)
                        .accessibilityHint("Scores this put again at today's prices. The card stays pending.")
                }
            }
            if working {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text(swingRegradeProgressText)
                }
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            }
            if !changes.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(changes, id: \.label) { SwingRegradeChangeRow(change: $0) }
                }
            }
            ForEach(swingRegradeWarnings(s, now: now), id: \.self) { SwingNoteRow(text: $0) }
        }
    }
}

/// "Stock  $140.00 → $151.20  +8.0%".
private struct SwingRegradeChangeRow: View {
    let change: SwingRegradeChange

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(change.label)
                .foregroundStyle(DS.Text.muted)
                .frame(width: 64, alignment: .leading)
            Text("\(change.before) → \(change.after)")
                .foregroundStyle(DS.Text.label)
            if let move = change.move {
                Text(move)
                    .foregroundStyle(DS.Text.secondary)
            }
        }
        .font(DS.Font.caption)
        .monospacedDigit()
        .lineLimit(1)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(change.label) \(change.before) to \(change.after)\(change.move.map { ", \($0)" } ?? "")")
    }
}

/// A warning line inside the card: an amber dot and the words (a stale
/// refresh, collateral above the account's cash).
private struct SwingNoteRow: View {
    let text: String

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            DSStatusDot(.warn)
                .padding(.top, 2)
            Text(text)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.label)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

/// A note that needs a look but is not an error (the broker put an approval
/// back): an amber dot and the title over the words, on the raised surface.
private struct SwingWarnCallout: View {
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                DSStatusDot(.warn)
                Text(title)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(DS.Text.primary)
            }
            Text(text)
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.label)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .dsCardSurface(fill: DS.Surface.raised, radius: DS.Radius.control)
        .accessibilityElement(children: .combine)
    }
}

/// A group's sub-header inside the card (the web's 40 pt rows): an amber
/// dot when the group needs attention, its name, then its count.
private struct SwingSubheaderRow: View {
    let title: String
    let count: Int
    let warn: Bool

    var body: some View {
        HStack(spacing: 8) {
            if warn { DSStatusDot(.warn) }
            Text(title)
                .foregroundStyle(DS.Text.secondary)
            Text("\(count)")
                .foregroundStyle(DS.Text.muted)
                .monospacedDigit()
        }
        .font(DS.Font.caption)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

/// A card's broker status: a dot in the line's tone (a spinner while the
/// approval is on its way) and the words, the reason under them, and Refresh
/// once the card's poll gave up waiting.
private struct SwingOrderLineView: View {
    let line: SwingOrderLine
    let onRefresh: () -> Void
    /// Dismiss, on an approved card whose order was not placed.
    var onDismiss: (() -> Void)?
    var dismissing = false

    /// The dot's (or spinner's) column, so the reason lines up under the words.
    @ScaledMetric(relativeTo: .body) private var lead: CGFloat = 16

    private var dot: DSStatusTone {
        switch line.tone {
        case .gain: .positive
        case .loss: .error
        case .warn: .warn
        case .neutral: .neutral
        }
    }

    private var color: Color {
        if line.inProgress { return DS.Text.secondary }
        switch line.tone {
        case .gain: return DS.Palette.gain
        case .loss: return DS.Palette.loss
        case .warn: return DS.Palette.amber
        case .neutral: return DS.Text.label
        }
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .center, spacing: 8) {
                    Group {
                        if line.inProgress {
                            ProgressView()
                                .controlSize(.mini)
                        } else {
                            DSStatusDot(dot)
                        }
                    }
                    .frame(width: lead)
                    Text(line.text)
                        .font(DS.Font.bodyMedium)
                        .foregroundStyle(color)
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let reason = line.reason, !reason.isEmpty {
                    Text(reason)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.leading, lead + 8)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            if line.canRefresh {
                Button("Refresh", action: onRefresh)
                    .buttonStyle(.dsSecondary)
                    .accessibilityHint("Checks with the broker again")
            }
            if let onDismiss {
                Button("Dismiss", action: onDismiss)
                    .buttonStyle(.dsGhost)
                    .disabled(dismissing)
                    .accessibilityHint("Takes this card off the list")
            }
        }
    }
}

/// The scroll anchor on a signal card's header.
func swingSignalAnchor(_ id: String) -> String { "swing-signal-\(id)" }

/// An approval no broker command has claimed for 2+ minutes (`_StuckCard`).
private struct SwingStuckRow: View {
    let signal: SwingSignal
    let label: String
    let blockedReason: String?
    let busy: Bool
    let onResend: () -> Void
    let onDismiss: () -> Void

    var body: some View {
        let s = signal
        VStack(alignment: .leading, spacing: 8) {
            SwingSignalHead(
                signal: s,
                status: s.status == "approved_half" ? "Approved ½" : "Approved",
                session: swingSessionText(s).dsSentenceCased
            )
            Text(label)
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.label)
            if let blockedReason {
                Text(blockedReason)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
            }
            HStack(spacing: 8) {
                if blockedReason == nil {
                    Button("Re-send", action: onResend)
                        .buttonStyle(.dsSecondary(size: .medium))
                }
                Button("Dismiss", action: onDismiss)
                    .buttonStyle(.dsGhost(size: .medium))
            }
            .disabled(busy)
            if busy {
                Text("Working…")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
            }
        }
        .padding(.vertical, 8)
    }
}

/// A 202'd approval or re-send waiting for the broker (`_UncertainCardView`).
private struct SwingUncertainRow: View {
    let card: UncertainCard
    let canDismiss: Bool
    let onDismiss: () -> Void

    /// The web's `uncertainBadgeClass`: a small warning word until a poll
    /// settles it, then gain or loss.
    private var tone: Color {
        switch card.resolved {
        case "submitted": DS.Palette.gain
        case "failed": DS.Palette.loss
        default: DS.Palette.amber
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            SwingSignalHead(
                signal: card.signal,
                status: card.badge.dsSentenceCased,
                statusColor: tone,
                session: swingSessionText(card.signal).dsSentenceCased
            )
            Text(swingUncertainCopy(card))
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.soft)
                .fixedSize(horizontal: false, vertical: true)
            if canDismiss {
                Button("Dismiss", action: onDismiss)
                    .buttonStyle(.dsGhost)
                    .padding(.leading, -12)
            }
        }
        .padding(.vertical, 8)
    }
}

/// The wheel lane's book and latest scans (the web's `WheelPanel`), as two
/// sections. The Wheel card leads with open puts, collateral and cash, then
/// each put as a row in the manner of the Dashboard's holdings that opens
/// the option's page; "Buyback due" means the 15:45 ET monitor will buy that
/// put back on its next pass. The Wheel card ends with "Run wheel now" (a
/// manual scan that only makes review cards). The scans show the latest
/// three, the rest behind Show all. The screen runs the loads and polls.
struct WheelSections: View {
    let model: WheelModel
    /// The ids in the live pending queue.
    var pendingIds: Set<String> = []
    /// The account the puts are in, for the option's page.
    var brokerageId: String?
    /// The account's equity, for the option page's share of the portfolio.
    var portfolioTotal: Double?
    /// Scrolls to a pending signal's card.
    var onReview: (String) -> Void = { _ in }

    /// Scans shown before Show all.
    static let scanPreview = 3

    @State private var showAllScans = false
    /// "Run wheel now" is waiting on its confirmation.
    @State private var confirmRun = false

    var body: some View {
        DSSection("Wheel", subtitle: subtitle) {
            switch model.state {
            case .loading:
                VStack(alignment: .leading, spacing: 12) {
                    Skeleton.line(width: 200, height: 14)
                    Skeleton.line(width: 140, height: 14)
                }
                .padding(.vertical, 8)
                .accessibilityLabel("Loading")
            case .failed(let error):
                HStack(spacing: 12) {
                    Text(wheelErrorMessage(error))
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Palette.loss)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                    Button("Retry") { Task { await model.retry() } }
                        .buttonStyle(.dsSecondary)
                }
            case .loaded(let w):
                StatGrid(columns: 3, horizontalSpacing: 12) {
                    StatCell(label: "Open puts", value: "\(w.openPuts.count)")
                    StatCell(label: "Collateral", value: fmtMoney(w.collateralTotal))
                    StatCell(label: "Cash", value: fmtMoney(w.cash))
                }
                .statValueStyle(.medium)
                .padding(.vertical, 8)
                if w.openPuts.isEmpty {
                    EmptyState(title: "No open puts")
                } else {
                    ForEach(Array(w.openPuts.enumerated()), id: \.offset) { _, put in
                        putRow(put)
                    }
                }
            }
            WheelRunRow(model: model) { confirmRun = true }
                .confirmationDialog("Run wheel now?", isPresented: $confirmRun, titleVisibility: .visible) {
                    Button("Run wheel now") {
                        Task { await model.startRun() }
                    }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text(wheelRunConfirmMessage)
                }
        }
        if let w = model.state.value {
            DSSection("Recent scans") {
                if w.recentScans.isEmpty {
                    EmptyState(title: "No scans recorded yet")
                } else {
                    let shown = showAllScans ? w.recentScans : Array(w.recentScans.prefix(Self.scanPreview))
                    ForEach(Array(shown.enumerated()), id: \.offset) { _, scan in
                        scanRow(scan)
                    }
                    if w.recentScans.count > Self.scanPreview {
                        Button {
                            withAnimation(DSMotion.standard) { showAllScans.toggle() }
                        } label: {
                            Text(showAllScans ? "Show less" : "Show all (\(w.recentScans.count))")
                                .font(DS.Font.body)
                                .foregroundStyle(DS.Text.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
            } footer: {
                if !w.recentScans.isEmpty {
                    Text("A scan is a log entry. Approve or reject a put on its pending signal above; tap a pending scan to jump to it.")
                }
            }
        }
    }

    /// "2 open · as of 13:10" once the book has loaded.
    private var subtitle: String? {
        guard let w = model.state.value else { return nil }
        let open = "\(w.openPuts.count) open"
        let asOf = fmtAsOf(w.fetchedAt)
        return asOf.isEmpty ? open : "\(open) · \(asOf)"
    }

    /// A put that opens its option page with the position, as a holding does.
    @ViewBuilder
    private func putRow(_ put: WheelPut) -> some View {
        if let position = wheelPutPosition(put) {
            NavigationLink(value: Route.stock(StockRoute(
                symbol: put.contract,
                position: position,
                brokerageId: brokerageId,
                portfolioTotal: portfolioTotal
            ))) {
                WheelPutRow(put: put)
            }
            .accessibilityHint("Opens the option")
            .contextMenu {
                Button("Copy contract", systemImage: "doc.on.doc") { UIPasteboard.general.string = put.contract }
            }
        } else {
            WheelPutRow(put: put)
        }
    }

    @ViewBuilder
    private func scanRow(_ scan: WheelScan) -> some View {
        let signal = wheelScanSignal(scan, in: model.signals)
        let status = wheelScanStatus(scan, signal: signal, pendingIds: pendingIds)
        if status.reviewable, let signal {
            Button { onReview(signal.id) } label: {
                WheelScanRow(scan: scan, status: status, showsChevron: true)
            }
            .buttonStyle(.plain)
            .accessibilityHint("Shows its pending signal, where you approve or reject it")
        } else {
            WheelScanRow(scan: scan, status: status, showsChevron: false)
        }
    }
}

/// "Run wheel now": the wheel scan on demand, for today's session. It only
/// makes review cards and never places an order. While a run is in
/// progress the button rests and the phase and counts show; afterwards the
/// last run's summary, or its error. The screen runs the poll.
private struct WheelRunRow: View {
    let model: WheelModel
    let onRun: () -> Void

    var body: some View {
        let running = model.runInProgress
        let busy = running || model.runStarting
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Manual run")
                        .font(DS.Font.bodyMedium)
                        .foregroundStyle(DS.Text.primary)
                    Text("Scores today's candidates now. Places no orders")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Button("Run wheel now", action: onRun)
                    .buttonStyle(.dsSecondary)
                    .disabled(busy)
            }
            if busy {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text(running ? (model.run?.run.map(wheelRunProgress) ?? "Starting the run…") : "Starting the run…")
                        .fixedSize(horizontal: false, vertical: true)
                }
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.secondary)
                .monospacedDigit()
            } else if let run = model.run?.run, !wheelRunSummary(run).isEmpty {
                Text(wheelRunSummary(run))
                    .font(DS.Font.caption)
                    .foregroundStyle(run.status == "failed" ? DS.Palette.loss : DS.Text.secondary)
                    .monospacedDigit()
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let error = model.runError {
                Text(error)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if running, let readError = model.runReadError {
                SwingNoteRow(text: "Last refresh failed: \(readError)")
            }
        }
        .padding(.vertical, 8)
    }
}

/// One open put, as a holding row: "QCOM $177.50 Put" over "7 days left ·
/// 4.1% above strike", the P&L on the right over the contract count, or
/// "● Buyback due" when the monitor will close it. The OCC code is read to
/// VoiceOver only.
private struct WheelPutRow: View {
    let put: WheelPut

    var body: some View {
        let pl = put.unrealizedPl
        EntityRow(wheelPutTitle(put), subtitle: wheelPutSubtitle(put)) {
            VStack(alignment: .trailing, spacing: 2) {
                Text(fmtPnl(pl))
                    .font(DS.Font.body)
                    .foregroundStyle(pl == nil ? DS.Text.muted : pnlColor(pl))
                if put.monitorWillBuyBack {
                    StatusDot("Buyback due", tone: .warn, font: DS.Font.caption)
                } else if let qty = put.qty {
                    Text(qty == 1 ? "1 contract" : "\(qty) contracts")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                }
            }
            .monospacedDigit()
            .lineLimit(1)
        }
        .entityRowTitleMedium()
        .accessibilityValue("Contract \(put.contract)")
    }
}

/// One scan: "XLE $88.00 P · 2026-11-20" over its score, session and skip
/// reason, its status as a dot and a word, and a chevron when it jumps to
/// its pending signal.
private struct WheelScanRow: View {
    let scan: WheelScan
    let status: WheelScanStatus
    let showsChevron: Bool

    /// The web's scan tones: placed or approved a zinc-300 dot, pending
    /// amber, rejected or failed loss, the rest stopped grey.
    private var tone: DSStatusTone {
        switch status.tone {
        case .good: .neutral
        case .waiting: .warn
        case .bad: .error
        case .neutral: .off
        }
    }

    private var subtitle: String {
        var parts: [String] = []
        if let score = scan.score { parts.append("Score \(score)") }
        if !scan.session.isEmpty { parts.append("Scanned \(scan.session)") }
        if !scan.skipReason.isEmpty { parts.append(scan.skipReason) }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        HStack(spacing: 8) {
            EntityRow(
                "\(scan.symbol) \(fmtMoney(scan.strike)) P · \(scan.expiry.isEmpty ? "—" : scan.expiry)",
                subtitle: subtitle.isEmpty ? nil : subtitle,
                subtitleLineLimit: 2
            ) {
                StatusDot(status.label, tone: tone, font: DS.Font.caption)
            }
            if showsChevron {
                Image(systemName: "chevron.forward")
                    .font(.system(size: 13, weight: .regular))
                    .foregroundStyle(DS.Text.faint)
                    .accessibilityHidden(true)
            }
        }
        .contentShape(Rectangle())
    }
}
