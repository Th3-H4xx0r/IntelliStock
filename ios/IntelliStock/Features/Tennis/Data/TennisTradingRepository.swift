import Foundation

// Tennis instances (`backend/api/tennis_trading_routes.py`): each one bets on
// the forecasts by its own strategy with paper money at the real Kalshi
// price, and may also send its orders to a Kalshi demo account. Mounted with
// the rest of the tennis API. Start, stop and delete use the generic
// instance routes, as Kalshi's instances do.

// MARK: - Strategy settings

/// Which player an instance may back.
nonisolated enum TennisBetSide: String, CaseIterable, Hashable, Sendable {
    case any, favorite, underdog

    var label: String {
        switch self {
        case .any: "Either player"
        case .favorite: "The model's favourite only"
        case .underdog: "The model's underdog only"
        }
    }
}

/// One strategy's settings (the instance's `tennis_config`). The server
/// clamps every value; the app sends them all back as it read them, apart
/// from the ones the form edits.
nonisolated struct TennisStrategyConfig: Hashable, Sendable {
    var bankrollDollars: Double
    /// Model probability minus price minus fee, as a fraction.
    var minEdge: Double
    /// The share of the Kelly stake, as a fraction.
    var kellyFraction: Double
    /// The most of the bankroll on one match, as a fraction.
    var maxStakeFrac: Double
    var minPriceCents: Int
    var maxPriceCents: Int
    var side: TennisBetSide
    /// How sure the model must be of its pick.
    var minConfidence: Double
    var tours: [String]

    /// The server's `DEFAULTS`, for an answer that leaves a key out.
    static let serverDefaults = TennisStrategyConfig(
        bankrollDollars: 1000, minEdge: 0.04, kellyFraction: 0.25, maxStakeFrac: 0.05,
        minPriceCents: 1, maxPriceCents: 99, side: .any, minConfidence: 0.5, tours: ["atp", "wta"]
    )

    init(
        bankrollDollars: Double, minEdge: Double, kellyFraction: Double, maxStakeFrac: Double,
        minPriceCents: Int, maxPriceCents: Int, side: TennisBetSide, minConfidence: Double, tours: [String]
    ) {
        self.bankrollDollars = bankrollDollars
        self.minEdge = minEdge
        self.kellyFraction = kellyFraction
        self.maxStakeFrac = maxStakeFrac
        self.minPriceCents = minPriceCents
        self.maxPriceCents = maxPriceCents
        self.side = side
        self.minConfidence = minConfidence
        self.tours = tours
    }

    /// `j`'s keys over `base`: a preset's partial settings over the
    /// defaults, or a stored config with a key missing.
    init(json j: JSON, over base: TennisStrategyConfig = .serverDefaults) {
        let tours = j["tours"].arrayValue.compactMap(\.string)
        self.init(
            bankrollDollars: j["bankroll_dollars"].double ?? base.bankrollDollars,
            minEdge: j["min_edge"].double ?? base.minEdge,
            kellyFraction: j["kelly_fraction"].double ?? base.kellyFraction,
            maxStakeFrac: j["max_stake_frac"].double ?? base.maxStakeFrac,
            minPriceCents: j["min_price_cents"].int ?? base.minPriceCents,
            maxPriceCents: j["max_price_cents"].int ?? base.maxPriceCents,
            side: j["side"].isNull ? base.side : (j["side"].string.flatMap(TennisBetSide.init(rawValue:)) ?? .any),
            minConfidence: j["min_confidence"].double ?? base.minConfidence,
            // The server reads an empty list as both tours.
            tours: tours.isEmpty ? base.tours : tours
        )
    }

    var json: JSON {
        .object(JSONObject([
            ("bankroll_dollars", .double(bankrollDollars)),
            ("min_edge", .double(minEdge)),
            ("kelly_fraction", .double(kellyFraction)),
            ("max_stake_frac", .double(maxStakeFrac)),
            ("min_price_cents", .int(minPriceCents)),
            ("max_price_cents", .int(maxPriceCents)),
            ("side", .string(side.rawValue)),
            ("min_confidence", .double(minConfidence)),
            ("tours", .array(tours.map(JSON.string))),
        ]))
    }
}

/// A named strategy: its settings are the defaults with the preset's own on top.
nonisolated struct TennisStrategyPreset: Hashable, Sendable, Identifiable {
    let id: String
    let name: String
    let about: String
    let config: TennisStrategyConfig
}

/// GET /tennis/strategies: the presets, in the server's order, and the defaults.
nonisolated struct TennisStrategies: Hashable, Sendable {
    let presets: [TennisStrategyPreset]
    let defaults: TennisStrategyConfig

    init(json j: JSON) {
        let defaults = TennisStrategyConfig(json: j["defaults"])
        self.defaults = defaults
        presets = j["presets"].objectElements.map { p in
            TennisStrategyPreset(
                id: p["id"].stringOr(""),
                name: p["name"].stringOr(p["id"].stringOr("")),
                about: p["about"].stringOr(""),
                config: TennisStrategyConfig(json: p["config"], over: defaults)
            )
        }
    }

    func preset(_ id: String?) -> TennisStrategyPreset? {
        guard let id else { return nil }
        return presets.first { $0.id == id }
    }

    /// The preset's name, or `Custom` for none (or one no longer offered).
    func strategyName(_ presetId: String?) -> String {
        preset(presetId)?.name ?? "Custom"
    }
}

// MARK: - Instances

/// `summary`: the book in cents.
nonisolated struct TennisTradingSummary: Hashable, Sendable {
    let startCents: Int?
    let equityCents: Int?
    let pnlCents: Int?
    let bets: Int
    let settled: Int
    let won: Int
    let open: Int
    let skipped: Int
    let stakedCents: Int?
    /// Profit over the money staked on settled bets; nil before any settle.
    let roi: Double?
}

extension TennisTradingSummary {
    nonisolated init(json j: JSON) {
        self.init(
            startCents: j["start_cents"].int,
            equityCents: j["equity_cents"].int,
            pnlCents: j["pnl_cents"].int,
            bets: j["bets"].intOr(0),
            settled: j["settled"].intOr(0),
            won: j["won"].intOr(0),
            open: j["open"].intOr(0),
            skipped: j["skipped"].intOr(0),
            stakedCents: j["staked_cents"].int,
            roi: j["roi"].double
        )
    }
}

/// The Kalshi demo account an instance also sends its orders to.
nonisolated struct TennisTradingAccount: Hashable, Sendable {
    let id: String
    let name: String
}

/// One tennis instance from GET /tennis/instances.
nonisolated struct TennisTradingInstance: Hashable, Sendable, Identifiable {
    let id: String
    let name: String
    let running: Bool
    let crashed: Bool
    /// The preset it was made from; nil for a custom strategy.
    let preset: String?
    let config: TennisStrategyConfig
    /// Nil: paper only.
    let account: TennisTradingAccount?
    let summary: TennisTradingSummary
    let lastCycle: String?
    /// The demo account's last problem, if any.
    let healthError: String?

    init(json j: JSON) {
        id = j["id"].stringOr("")
        name = j["name"].stringOr(j["id"].stringOr(""))
        running = j["running"].bool
        crashed = j["crashed"].bool
        preset = j["preset"].string.flatMap { $0.isEmpty ? nil : $0 }
        config = TennisStrategyConfig(json: j["config"])
        account = j["account"].isObject
            ? TennisTradingAccount(id: j["account"]["id"].stringOr(""), name: j["account"]["name"].stringOr(j["account"]["id"].stringOr("")))
            : nil
        summary = TennisTradingSummary(json: j["summary"])
        lastCycle = j["health"]["last_cycle"].string
        healthError = j["health"]["error"].string.flatMap { $0.isEmpty ? nil : $0 }
    }
}

/// What the Kalshi demo exchange did with a bet's mirror order.
nonisolated struct TennisDemoOrder: Hashable, Sendable {
    /// `no_account`, `pending`, `rejected`, `resting`, `executed` or `canceled`.
    let status: String?
    let filled: Int?
    /// The order is done: what filled is all that will.
    let closed: Bool
}

/// One decision: a paper bet (`action` `buy`) or a skip, with why.
nonisolated struct TennisTrade: Hashable, Sendable, Identifiable {
    let id: String
    let aName: String?
    let bName: String?
    let tournament: String?
    let decidedAt: String?
    /// `buy` or `skip`.
    let action: String
    /// `open`, `settled`, `void` or `skipped`.
    let status: String
    /// Why a skip: `no_edge`, `outside_strategy`, `no_price`, `too_small`, `no_forecast`.
    let reason: String?
    /// The player backed: `a` or `b`.
    let side: String?
    let priceCents: Int?
    let contracts: Int?
    let stakeCents: Int?
    let feeCents: Int?
    let edge: Double?
    let won: Bool?
    let pnlCents: Int?
    let demo: TennisDemoOrder?

    var isBuy: Bool { action == "buy" }

    init(json j: JSON) {
        id = j["id"].stringOr("")
        aName = j["a_name"].string
        bName = j["b_name"].string
        tournament = j["tournament"].string
        decidedAt = j["decided_at"].string
        action = j["action"].stringOr("")
        status = j["status"].stringOr("")
        reason = j["reason"].string
        side = j["side"].string
        priceCents = j["price_cents"].int
        contracts = j["contracts"].int
        stakeCents = j["stake_cents"].int
        feeCents = j["fee_cents"].int
        edge = j["edge"].double
        won = j["won"].boolValue
        pnlCents = j["pnl_cents"].int
        demo = j["demo"].isObject
            ? TennisDemoOrder(status: j["demo"]["status"].string, filled: j["demo"]["filled"].int, closed: j["demo"]["closed"].bool)
            : nil
    }
}

/// GET /tennis/instances/{id}/trades: the instance, its summary and its
/// decisions, newest first.
nonisolated struct TennisInstanceBook: Hashable, Sendable {
    let instance: TennisTradingInstance
    let summary: TennisTradingSummary
    let trades: [TennisTrade]

    init(json j: JSON) {
        instance = TennisTradingInstance(json: j["instance"])
        summary = TennisTradingSummary(json: j["summary"])
        trades = j["trades"].objectElements.map(TennisTrade.init(json:))
    }
}

/// The instance list's data, above every view of the Tennis screen: the
/// instances and the strategies that name their presets and fill the form.
nonisolated struct TennisTradingList: Hashable, Sendable {
    let instances: [TennisTradingInstance]
    let strategies: TennisStrategies
}

/// A Kalshi demo account an instance may send its orders to.
nonisolated struct TennisDemoAccount: Hashable, Sendable, Identifiable {
    let id: String
    let name: String

    /// Only Kalshi's demo exchange: an instance never sends a live order.
    static func demoOnly(_ accounts: [BrokerageAccount]) -> [TennisDemoAccount] {
        accounts
            .filter { $0.brokerageType == "kalshi" && $0.kalshiEnvironment == "demo" }
            .map { TennisDemoAccount(id: $0.id, name: $0.accountName.isEmpty ? $0.id : $0.accountName) }
    }
}

/// The create and edit body.
nonisolated struct TennisInstanceDraft: Hashable, Sendable {
    let name: String
    /// Left out of the body for a custom strategy.
    let preset: String?
    let config: TennisStrategyConfig
    /// Nil sends `null`: paper only.
    let brokerageId: String?

    var json: JSON {
        var pairs: [(String, JSON)] = [("name", .string(name))]
        if let preset { pairs.append(("preset", .string(preset))) }
        pairs.append(("config", config.json))
        pairs.append(("brokerage_id", JSON(brokerageId)))
        return .object(JSONObject(pairs))
    }
}

// MARK: - Repository

nonisolated struct TennisTradingRepository: Sendable {
    let client: ApiClient

    /// GET /tennis/strategies
    func strategies() async throws -> TennisStrategies {
        TennisStrategies(json: try await client.get("/tennis/strategies"))
    }

    /// GET /tennis/instances
    func instances() async throws -> [TennisTradingInstance] {
        try await client.get("/tennis/instances")["instances"].objectElements.map(TennisTradingInstance.init(json:))
    }

    /// The instances and the strategies, together.
    func list() async throws -> TennisTradingList {
        async let strategies = strategies()
        async let instances = instances()
        return TennisTradingList(instances: try await instances, strategies: try await strategies)
    }

    /// GET /tennis/instances/{id}/trades
    func book(_ id: String) async throws -> TennisInstanceBook {
        TennisInstanceBook(json: try await client.get("/tennis/instances/\(id)/trades"))
    }

    /// POST /tennis/instances; returns the new instance's id. It starts stopped.
    func create(_ draft: TennisInstanceDraft) async throws -> String {
        try await client.post("/tennis/instances", body: draft.json)["id"].stringOr("")
    }

    /// PATCH /tennis/instances/{id}
    func update(_ id: String, _ draft: TennisInstanceDraft) async throws {
        _ = try await client.patch("/tennis/instances/\(id)", body: draft.json)
    }

    func start(_ id: String) async throws {
        _ = try await client.post("/instances/\(id)/start")
    }

    func stop(_ id: String) async throws {
        _ = try await client.post("/instances/\(id)/stop")
    }

    /// Its bets stay in the record; the instance is removed.
    func delete(_ id: String) async throws {
        _ = try await client.delete("/instances/\(id)", query: ["force": true])
    }

    /// GET /brokerages, filtered to Kalshi demo accounts.
    func demoAccounts() async throws -> [TennisDemoAccount] {
        let accounts = try await client.get("/brokerages")["accounts"].objectElements.map(BrokerageAccount.init(json:))
        return TennisDemoAccount.demoOnly(accounts)
    }
}

extension TennisRepository {
    /// The instance routes, on the same client.
    nonisolated var trading: TennisTradingRepository { TennisTradingRepository(client: client) }
}
