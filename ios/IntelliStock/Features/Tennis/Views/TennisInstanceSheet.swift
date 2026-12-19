import SwiftUI

/// What the create / edit sheet opens on: the strategies, and the instance
/// when editing one.
struct TennisInstanceSheetRequest: Identifiable {
    let id = UUID()
    let strategies: TennisStrategies
    var editing: TennisTradingInstance?
}

/// The create / edit tennis instance sheet, shaped like the web's modal:
/// name, strategy (its about line under it), starting paper money, an
/// optional Kalshi demo account, then the settings the preset filled and
/// the news check.
struct TennisInstanceSheet: View {
    let onSaved: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var model: TennisInstanceFormModel

    init(
        request: TennisInstanceSheetRequest,
        repository: @escaping () -> TennisTradingRepository,
        onSaved: @escaping (String) -> Void
    ) {
        self.onSaved = onSaved
        _model = State(initialValue: TennisInstanceFormModel(
            strategies: request.strategies,
            editing: request.editing,
            repository: repository
        ))
    }

    var body: some View {
        @Bindable var m = model
        FormSheet(
            model.isEdit ? "Edit tennis instance" : "New tennis instance",
            subtitle: "Paper money at the real Kalshi price",
            closeDisabled: model.saving,
            onClose: { dismiss() }
        ) {
            DSField("Name") {
                FormTextField("Underdogs, quarter Kelly", text: $m.form.name)
            }
            FormField("Strategy", help: model.presetHelp) {
                FormSelect(
                    "Strategy",
                    display: model.presetLabel,
                    selection: Binding(
                        get: { model.form.presetId },
                        set: { id in if let id { model.selectPreset(id) } }
                    )
                ) {
                    if model.form.presetId == nil { Text("Custom").tag(String?.none) }
                    ForEach(model.strategies.presets) { preset in
                        Text(preset.name).tag(Optional(preset.id))
                    }
                }
            }
            DSField("Starting paper money") {
                FormTextField("1000", text: $m.form.bankroll, keyboard: .decimalPad, prefix: "$")
                    .monospacedDigit()
            }
            FormField("Kalshi demo account") {
                FormSelect("Kalshi demo account", display: model.accountLabel, selection: $m.form.brokerageId) {
                    Text(TennisTradingFormat.noAccount).tag(String?.none)
                    ForEach(model.accountOptions) { account in
                        Text(account.name).tag(Optional(account.id))
                    }
                }
            }
            if model.accountsLoaded && model.accountOptions.isEmpty {
                FormNote(TennisTradingFormat.noDemoAccounts, tone: .info)
                    .padding(.top, -12)
            }
            FormGrid {
                number("Smallest edge to bet (points)", $m.form.minEdge)
                number("Share of Kelly stake (%)", $m.form.kelly)
                number("Most on one match (% of money)", $m.form.maxStake)
            }
            FormField("Bet on") {
                FormSelect("Bet on", display: model.form.side.label, selection: $m.form.side) {
                    ForEach(TennisBetSide.allCases, id: \.self) { side in
                        Text(side.label).tag(side)
                    }
                }
            }
            FormField("News check", help: "An LLM reads each player's headlines from the last week before a bet") {
                FormSelect("News check", display: model.form.newsMode.label, selection: $m.form.newsMode) {
                    ForEach(TennisNewsMode.allCases, id: \.self) { mode in
                        Text(mode.label).tag(mode)
                    }
                }
            }
            FormField("News model", help: "A saved model's name, id or model id. Blank uses the server default") {
                FormTextField("openai/gpt-5.4-nano", text: $m.form.newsModel)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            }
            if !model.error.isEmpty {
                FormMessage(model.error, tone: .error)
            }
        } footer: {
            FormSheetActions(
                primary: model.isEdit ? "Save" : "Create",
                busyLabel: model.isEdit ? "Saving…" : "Creating…",
                busy: model.saving,
                cancelDisabled: model.saving,
                onPrimary: submit,
                onCancel: { dismiss() }
            )
        }
        .task { await model.start() }
        .presentationDetents([.large])
    }

    private func number(_ label: String, _ text: Binding<String>) -> some View {
        FormField(label) {
            FormTextField("0", text: text, keyboard: .decimalPad)
                .monospacedDigit()
        }
    }

    private func submit() {
        formEndEditing()
        Task {
            if let id = await model.submit() {
                onSaved(id)
                dismiss()
            }
        }
    }
}
