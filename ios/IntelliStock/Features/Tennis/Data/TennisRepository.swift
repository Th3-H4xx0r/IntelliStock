import Foundation

// The read-only tennis API (`backend/tennis_api.py`), mounted only while the
// server's TENNIS_ENABLED switch is on. Every call here is a GET: the screen
// shows forecasts and never changes anything on the server.

// MARK: - Request parameters

/// The tour filter: both tours, or one (`tour=atp|wta`).
nonisolated enum TennisTour: String, CaseIterable, Hashable, Sendable {
    case both, atp, wta

    var label: String {
        switch self {
        case .both: "Both"
        case .atp: "ATP"
        case .wta: "WTA"
        }
    }

    /// The `tour` query value; nil asks for both tours.
    var queryValue: String? { self == .both ? nil : rawValue }
}

/// Which forecasts page: matches still to play, or results newest first.
nonisolated enum TennisWhen: String, Hashable, Sendable {
    case upcoming, results
}

// MARK: - Data models

/// A venue's price at forecast time: `midA` is the probability for player A.
nonisolated struct TennisQuote: Hashable, Sendable {
    let midA: Double?
    let observedAt: String?
    /// The venue listed the match after the forecast was issued.
    let late: Bool

    init(json j: JSON) {
        midA = j["mid_a"].double
        observedAt = j["observed_at"].string
        late = j["late"].bool
    }
}

/// A forecast's latest grade. `isFinal` is false while the grade comes from
/// the market result and the match record has not confirmed it yet.
nonisolated struct TennisGrade: Hashable, Sendable {
    let graded: Bool
    let correct: Bool
    let isFinal: Bool
    /// Why an ungraded forecast is left out: `incomplete` (retirement or
    /// walkover) or `void` (market voided).
    let excluded: String?
}

extension TennisGrade {
    nonisolated init(json j: JSON) {
        self.init(graded: j["graded"].bool, correct: j["correct"].bool, isFinal: j["final"].bool, excluded: j["excluded"].string)
    }
}

/// One match on the forecasts page: its forecast, or why it has none.
/// Every probability is for player A.
nonisolated struct TennisForecast: Hashable, Sendable, Identifiable {
    let id: String
    let fixtureKey: String
    let tour: String?
    let tier: String?
    let tournament: String?
    let surface: String?
    let bestOf: Int?
    let aName: String
    let bName: String
    /// UTC, `YYYY-MM-DDTHH:MM:SSZ`.
    let scheduledStart: String?
    /// What the venue says the match is doing now: `open`, `live` or `closed`.
    let state: String?
    let issuedAt: String?
    let cohort: String?
    /// `issued` or `skipped`.
    let status: String
    /// Why a skipped match was not forecast (`missing_rank`, …).
    let reason: String?
    let pA: Double?
    let pRank: Double?
    let pElo: Double?
    /// The server's pick: `a` or `b` (nil on a skip or an older server).
    let pick: String?
    let modelId: String?
    let grade: TennisGrade?
    let kalshi: TennisQuote?
    let polymarket: TennisQuote?

    var isSkipped: Bool { status == "skipped" }

    init(json j: JSON) {
        id = j["id"].stringOr("")
        fixtureKey = j["fixture_key"].stringOr("")
        tour = j["tour"].string
        tier = j["tier"].string
        tournament = j["tournament"].string
        surface = j["surface"].string
        bestOf = j["best_of"].int
        aName = j["a_name"].stringOr("—")
        bName = j["b_name"].stringOr("—")
        scheduledStart = j["scheduled_start"].string
        state = j["state"].string
        issuedAt = j["issued_at"].string
        cohort = j["cohort"].string
        status = j["status"].stringOr("")
        reason = j["reason"].string
        pA = j["p_a"].double
        pRank = j["p_rank"].double
        pElo = j["p_elo"].double
        pick = j["pick"].string.flatMap { $0 == "a" || $0 == "b" ? $0 : nil }
        modelId = j["model_id"].string
        grade = j["grade"].isObject ? TennisGrade(json: j["grade"]) : nil
        kalshi = j["quotes"]["kalshi"].isObject ? TennisQuote(json: j["quotes"]["kalshi"]) : nil
        polymarket = j["quotes"]["polymarket"].isObject ? TennisQuote(json: j["quotes"]["polymarket"]) : nil
    }
}

/// `{rows, total, next_offset}`.
nonisolated struct TennisForecastPage: Hashable, Sendable {
    let rows: [TennisForecast]
    let total: Int
    let nextOffset: Int?
}

extension TennisForecastPage {
    nonisolated init(json j: JSON) {
        let rows = j["rows"].objectElements.map(TennisForecast.init(json:))
        self.init(rows: rows, total: j["total"].intOr(rows.count), nextOffset: j["next_offset"].int)
    }
}

/// Accuracy, Brier score and log loss over graded matches, with the
/// accuracy's 95% range when the API sends one.
nonisolated struct TennisScore: Hashable, Sendable {
    let n: Int?
    let correct: Int?
    let accuracy: Double?
    let brier: Double?
    let logLoss: Double?
    let accuracyLow: Double?
    let accuracyHigh: Double?

    init(json j: JSON) {
        n = j["n"].int
        correct = j["correct"].int
        accuracy = j["accuracy"].double
        brier = j["brier"].double
        logLoss = j["log_loss"].double
        let ci = j["accuracy_ci"].arrayValue.compactMap(\.double)
        accuracyLow = ci.count == 2 ? ci[0] : nil
        accuracyHigh = ci.count == 2 ? ci[1] : nil
    }
}

nonisolated struct TennisSkipCount: Hashable, Sendable {
    let reason: String
    let n: Int
}

/// Every state kept apart: issued, skipped, graded (final or provisional),
/// excluded and pending.
nonisolated struct TennisCounts: Hashable, Sendable {
    let fixtures: Int?
    let issued: Int?
    let skipped: Int?
    let graded: Int?
    let final: Int?
    let provisional: Int?
    let excluded: Int?
    let pending: Int?
    /// In the server's order.
    let skipReasons: [TennisSkipCount]

    init(json j: JSON) {
        fixtures = j["fixtures"].int
        issued = j["issued"].int
        skipped = j["skipped"].int
        graded = j["graded"].int
        final = j["final"].int
        provisional = j["provisional"].int
        excluded = j["excluded"].int
        pending = j["pending"].int
        skipReasons = j["skip_reasons"].entries.compactMap { entry in
            entry.value.int.map { TennisSkipCount(reason: entry.key, n: $0) }
        }
    }
}

/// One confidence band: forecasts whose confidence is at least
/// `minConfidence` and below the next band's.
nonisolated struct TennisBand: Hashable, Sendable {
    let minConfidence: Double?
    let n: Int?
    let meanConfidence: Double?
    let hitRate: Double?

    init(json j: JSON) {
        minConfidence = j["min_confidence"].double
        n = j["n"].int
        meanConfidence = j["mean_confidence"].double
        hitRate = j["hit_rate"].double
    }
}

/// The model and one venue, scored on the matches where that venue had a
/// usable price.
nonisolated struct TennisVenueBlock: Hashable, Sendable {
    let n: Int?
    let missing: Int?
    let coverage: Double?
    let model: TennisScore
    let venue: TennisScore

    init(json j: JSON) {
        n = j["n"].int
        missing = j["missing"].int
        coverage = j["coverage"].double
        model = TennisScore(json: j["model"])
        venue = TennisScore(json: j["venue"])
    }
}

/// `venues.forecast` (or `venues.close`): `graded` matches, and each venue.
nonisolated struct TennisVenueComparison: Hashable, Sendable {
    let timing: String?
    let graded: Int?
    let kalshi: TennisVenueBlock?
    let polymarket: TennisVenueBlock?

    init(json j: JSON) {
        timing = j["timing"].string
        graded = j["graded"].int
        kalshi = j["kalshi"].isObject ? TennisVenueBlock(json: j["kalshi"]) : nil
        polymarket = j["polymarket"].isObject ? TennisVenueBlock(json: j["polymarket"]) : nil
    }
}

/// GET /tennis/metrics: the parts the screen shows.
nonisolated struct TennisMetrics: Hashable, Sendable {
    let counts: TennisCounts
    let model: TennisScore
    let ranking: TennisScore
    let elo: TennisScore
    let bands: [TennisBand]
    /// The venue comparison at forecast time.
    let forecastVenues: TennisVenueComparison?

    init(json j: JSON) {
        counts = TennisCounts(json: j["counts"])
        model = TennisScore(json: j["model"])
        ranking = TennisScore(json: j["ranking"])
        elo = TennisScore(json: j["elo"])
        bands = j["bands"].objectElements.map(TennisBand.init(json:))
        forecastVenues = j["venues"]["forecast"].isObject ? TennisVenueComparison(json: j["venues"]["forecast"]) : nil
    }
}

/// One data source's state after the worker's last cycle.
nonisolated struct TennisProvider: Hashable, Sendable {
    let name: String
    let ok: Bool?
    let at: String?
    let error: String?
}

/// GET /tennis/health: the server's clock, the worker's heartbeat and the
/// promoted model.
nonisolated struct TennisHealth: Hashable, Sendable {
    /// The server's clock, `YYYY-MM-DDTHH:MM:SSZ`.
    let now: String?
    let lastCycle: String?
    let forecastsEnabled: Bool?
    /// In the server's order.
    let providers: [TennisProvider]
    /// The promoted model's id, or nil when none is promoted.
    let champion: String?

    init(json j: JSON) {
        let worker = j["worker"]
        now = j["now"].string
        lastCycle = worker["last_cycle"].string
        forecastsEnabled = worker["forecasts_enabled"].boolValue
        providers = worker["providers"].entries.map { entry in
            TennisProvider(
                name: entry.key,
                ok: entry.value["ok"].boolValue,
                at: entry.value["at"].string,
                error: entry.value["error"].string
            )
        }
        champion = j["champion"].string
    }
}

// MARK: - Repository

nonisolated struct TennisRepository: Sendable {
    let client: ApiClient

    /// One page: the screen shows the first 50 matches.
    static let pageSize = 50

    /// GET /tennis/health. Nil when the server answers 404: its tennis switch
    /// (TENNIS_ENABLED) is off, so none of the tennis routes are mounted.
    func health() async throws -> TennisHealth? {
        do {
            return TennisHealth(json: try await client.get("/tennis/health"))
        } catch let error as ApiError where error.statusCode == 404 {
            return nil
        }
    }

    /// GET /tennis/forecasts?when=&limit=50&offset=[&tour=]
    func forecasts(_ when: TennisWhen, tour: TennisTour, offset: Int = 0) async throws -> TennisForecastPage {
        var query: [String: JSON] = [
            "when": .string(when.rawValue),
            "limit": .string(String(Self.pageSize)),
            "offset": .string(String(offset)),
        ]
        if let tour = tour.queryValue { query["tour"] = .string(tour) }
        return TennisForecastPage(json: try await client.get("/tennis/forecasts", query: query))
    }

    /// GET /tennis/metrics?cohort=h6[&tour=] — forecasts made six hours
    /// before the start, the cohort the model is judged on.
    func metrics(tour: TennisTour) async throws -> TennisMetrics {
        var query: [String: JSON] = ["cohort": "h6"]
        if let tour = tour.queryValue { query["tour"] = .string(tour) }
        return TennisMetrics(json: try await client.get("/tennis/metrics", query: query))
    }
}
