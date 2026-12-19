import Foundation
import Observation

/// The create and edit form's fields. The four settings it shows are typed
/// as points and percent, beside the news check and its model; every other
/// setting (price range, confidence, tours) comes from the preset or the
/// instance and goes back unchanged.
nonisolated struct TennisInstanceForm: Equatable, Sendable {
    var name: String
    /// Nil: a custom strategy (an instance saved without a preset).
    var presetId: String?
    /// Nil: paper only.
    var brokerageId: String?
    /// Dollars.
    var bankroll: String
    /// Points: `4` is a 0.04 edge.
    var minEdge: String
    /// Percent of the Kelly stake.
    var kelly: String
    /// Percent of the money on one match.
    var maxStake: String
    var side: TennisBetSide
    var newsMode: TennisNewsMode
    /// A saved model's name, id or model id; blank for the server's default.
    var newsModel: String
    /// The settings the form does not show.
    private(set) var base: TennisStrategyConfig

    static let bankrollRange: ClosedRange<Double> = 1...10_000_000
    static let minEdgeRange: ClosedRange<Double> = 0...50
    static let kellyRange: ClosedRange<Double> = 0...100
    static let maxStakeRange: ClosedRange<Double> = 0.1...25

    /// A new instance: the first preset, the server's starting money, paper only.
    init(new strategies: TennisStrategies) {
        let preset = strategies.presets.first
        let config = preset?.config ?? strategies.defaults
        name = ""
        presetId = preset?.id
        brokerageId = nil
        bankroll = TennisTradingFormat.numberText(config.bankrollDollars)
        minEdge = ""
        kelly = ""
        maxStake = ""
        side = .any
        newsMode = .off
        newsModel = ""
        base = config
        fill(config)
    }

    /// An existing instance as it is saved.
    init(editing instance: TennisTradingInstance) {
        name = instance.name
        presetId = instance.preset
        brokerageId = instance.account?.id
        bankroll = TennisTradingFormat.numberText(instance.config.bankrollDollars)
        minEdge = ""
        kelly = ""
        maxStake = ""
        side = .any
        newsMode = .off
        newsModel = ""
        base = instance.config
        fill(instance.config)
    }

    private mutating func fill(_ config: TennisStrategyConfig) {
        base = config
        minEdge = TennisTradingFormat.percentText(config.minEdge)
        kelly = TennisTradingFormat.percentText(config.kellyFraction)
        maxStake = TennisTradingFormat.percentText(config.maxStakeFrac)
        side = config.side
        newsMode = config.newsMode
        newsModel = config.newsModel
    }

    /// Choosing a preset fills every setting from it and keeps the money.
    mutating func applyPreset(_ id: String, from strategies: TennisStrategies) {
        guard let preset = strategies.preset(id) else { return }
        presetId = id
        fill(preset.config)
    }

    /// The first thing wrong with the form, in words; nil when it can be sent.
    var problem: String? {
        if name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return "Name is required" }
        if Self.value(bankroll, in: Self.bankrollRange) == nil { return "Starting paper money must be $1 to $10,000,000" }
        if Self.value(minEdge, in: Self.minEdgeRange) == nil { return "Smallest edge must be 0 to 50 points" }
        if Self.value(kelly, in: Self.kellyRange) == nil { return "Share of Kelly must be 0 to 100%" }
        if Self.value(maxStake, in: Self.maxStakeRange) == nil { return "Most on one match must be 0.1 to 25%" }
        return nil
    }

    /// The body to send; nil while `problem` says why not.
    func draft() -> TennisInstanceDraft? {
        guard problem == nil,
              let money = Self.value(bankroll, in: Self.bankrollRange),
              let edge = Self.value(minEdge, in: Self.minEdgeRange),
              let kellyPct = Self.value(kelly, in: Self.kellyRange),
              let stakePct = Self.value(maxStake, in: Self.maxStakeRange)
        else { return nil }
        var config = base
        config.bankrollDollars = money
        config.minEdge = Self.fraction(edge)
        config.kellyFraction = Self.fraction(kellyPct)
        config.maxStakeFrac = Self.fraction(stakePct)
        config.side = side
        config.newsMode = newsMode
        config.newsModel = newsModel.trimmingCharacters(in: .whitespacesAndNewlines)
        return TennisInstanceDraft(
            name: name.trimmingCharacters(in: .whitespacesAndNewlines),
            preset: presetId,
            config: config,
            brokerageId: brokerageId
        )
    }

    private static func value(_ text: String, in range: ClosedRange<Double>) -> Double? {
        guard let v = TennisTradingFormat.parseNumber(text), range.contains(v) else { return nil }
        return v
    }

    /// Points or percent as a fraction, to six places as the web sends it.
    private static func fraction(_ percent: Double) -> Double {
        (percent / 100 * 1_000_000).rounded() / 1_000_000
    }
}

/// The create / edit sheet's state: the form, the Kalshi demo accounts it
/// may link, and the save.
@Observable
final class TennisInstanceFormModel {
    let strategies: TennisStrategies
    /// Set when editing: the save PATCHes this instance.
    let editingId: String?
    var form: TennisInstanceForm
    private(set) var accounts: [TennisDemoAccount] = []
    private(set) var accountsLoaded = false
    private(set) var saving = false
    private(set) var error = ""

    @ObservationIgnored private let editingAccount: TennisTradingAccount?
    @ObservationIgnored private let repository: () -> TennisTradingRepository

    var isEdit: Bool { editingId != nil }

    init(
        strategies: TennisStrategies,
        editing: TennisTradingInstance? = nil,
        repository: @escaping () -> TennisTradingRepository
    ) {
        self.strategies = strategies
        self.editingId = editing?.id
        self.editingAccount = editing?.account
        self.form = editing.map(TennisInstanceForm.init(editing:)) ?? TennisInstanceForm(new: strategies)
        self.repository = repository
    }

    /// Loads the demo accounts. Without them the instance still bets on
    /// paper, so a failure leaves the list empty rather than blocking.
    func start() async {
        do {
            accounts = try await repository().demoAccounts()
        } catch where error.isCancellationOrTaskCancelled {
            return
        } catch {
            accounts = []
        }
        accountsLoaded = true
    }

    func selectPreset(_ id: String) {
        form.applyPreset(id, from: strategies)
    }

    var presetLabel: String { strategies.strategyName(form.presetId) }

    /// The preset's `about`; empty for a custom strategy.
    var presetAbout: String { strategies.preset(form.presetId)?.about ?? "" }

    /// The line under the strategy picker.
    var presetHelp: String {
        presetAbout.isEmpty ? "Adjust any setting below" : "\(presetAbout) Adjust any setting below"
    }

    /// The demo accounts, plus the instance's own when the list no longer has it.
    var accountOptions: [TennisDemoAccount] {
        guard let own = editingAccount, !accounts.contains(where: { $0.id == own.id }) else { return accounts }
        return accounts + [TennisDemoAccount(id: own.id, name: own.name)]
    }

    var accountLabel: String {
        guard let id = form.brokerageId else { return TennisTradingFormat.noAccount }
        return accountOptions.first { $0.id == id }?.name ?? id
    }

    /// Creates or saves. Returns the instance's id on success; nil when the
    /// form or the request failed, with `error` saying why.
    func submit() async -> String? {
        guard !saving else { return nil }
        if let problem = form.problem {
            error = problem
            return nil
        }
        guard let draft = form.draft() else { return nil }
        saving = true
        error = ""
        defer { saving = false }
        do {
            let repo = repository()
            if let editingId {
                try await repo.update(editingId, draft)
                return editingId
            }
            return try await repo.create(draft)
        } catch where error.isCancellationOrTaskCancelled {
            return nil
        } catch {
            self.error = TennisTradingFormat.errorText(error)
            return nil
        }
    }
}
