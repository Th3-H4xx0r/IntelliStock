import Foundation

// The Tennis screen's words and numbers, as pure functions of the API's
// rows (the web page's `utils/tennis.js`). Every probability the API sends
// is for player A; the screen restates each one for the picked player.

nonisolated enum TennisFormat {
    static let dash = "—"
    static let subtitle = "Match-winner forecasts for ATP and WTA singles, made before play and graded afterwards"
    static let predictionOnly = "Prediction only: nothing here places a trade"
    static let switchedOff = "Tennis forecasts are switched off on this server"
    static let forecastingOff = "Forecasting is switched off; data is still being collected"

    /// Fewer graded matches than this are too few to judge.
    static let minimumSample = 30
    /// A worker heartbeat older than this (against the server's clock) is behind.
    static let behindAfter: TimeInterval = 20 * 60

    private static let skipReasons: [String: String] = [
        "missing_rank": "a player is outside the ranked top 150",
        "ranking_stale": "no ranking list of the right age",
        "surface_unknown": "the tournament is not recognised",
        "history_incomplete": "a player's match history could not be matched",
        "no_model": "no model has been promoted",
        "started": "first seen after the match began",
        "features_invalid": "the inputs were not usable",
    ]

    private static let excludedReasons: [String: String] = [
        "incomplete": "retirement or walkover",
        "void": "market voided",
    ]

    /// A match time in the phone's timezone with the zone named: `Dec 17, 2026, 10:05 PM CST`.
    static func when(_ value: (any DartDateInput)?, in zone: TimeZone = .autoupdatingCurrent) -> String {
        guard let date = parseDateTime(value) else { return dash }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.calendar = Calendar(identifier: .gregorian)
        f.timeZone = zone
        f.dateFormat = "MMM d, yyyy, h:mm a"
        let name = zone.abbreviation(for: date).map { " \($0)" } ?? ""
        return f.string(from: date) + name
    }

    /// `0.675` → `67.5%`; null → an em dash.
    static func pct(_ value: Double?, digits: Int = 1) -> String {
        guard let value, value.isFinite else { return dash }
        return dartToStringAsFixed(value * 100, digits) + "%"
    }

    /// Brier score and log loss: three decimals.
    static func fixed(_ value: Double?, digits: Int = 3) -> String {
        guard let value, value.isFinite else { return dash }
        return dartToStringAsFixed(value, digits)
    }

    static func count(_ value: Int?) -> String {
        value.map(String.init) ?? dash
    }

    /// The accuracy's range: `58.1% to 76.4%`.
    static func interval(low: Double?, high: Double?) -> String {
        guard let low, let high, low.isFinite, high.isFinite else { return dash }
        return "\(pct(low)) to \(pct(high))"
    }

    static func sampleNote(_ n: Int?) -> String {
        guard let n, n > 0 else { return "No graded matches yet" }
        let noun = n == 1 ? "graded match" : "graded matches"
        return n < minimumSample ? "\(n) \(noun): too few to judge" : "\(n) \(noun)"
    }

    /// `Not forecast: <why>`, in plain words where the reason is known.
    static func skipNote(_ reason: String?) -> String {
        guard let reason, !reason.isEmpty else { return "Not forecast: \(dash)" }
        return "Not forecast: \(skipReasons[reason] ?? reason)"
    }

    static func excludedNote(_ excluded: String?) -> String {
        guard let excluded, !excluded.isEmpty else { return "Not graded: \(dash)" }
        return "Not graded: \(excludedReasons[excluded] ?? excluded)"
    }

    static func emptyText(_ tab: TennisTab) -> String {
        switch tab {
        case .upcoming: "No upcoming matches are listed"
        case .results: "No results in the last 30 days"
        case .trading: TennisTradingFormat.emptyList
        case .quality: "No graded matches yet"
        }
    }

    /// Only the first page is shown; say so when there is more.
    static func pageNote(_ page: TennisForecastPage) -> String? {
        page.total > page.rows.count ? "Showing the first \(page.rows.count) of \(page.total)" : nil
    }

    /// A probability for player A, restated for the pick.
    static func forPick(_ pA: Double?, pickIsA: Bool) -> Double? {
        pA.map { pickIsA ? $0 : 1 - $0 }
    }
}

// MARK: - Rows

/// A grade in words, with its dot.
nonisolated struct TennisGradeLabel: Equatable, Sendable {
    let text: String
    let tone: DSStatusTone
}

extension TennisGradeLabel {
    nonisolated init(_ grade: TennisGrade?) {
        guard let grade else {
            self.init(text: "Pending", tone: .off)
            return
        }
        guard grade.graded else {
            self.init(text: TennisFormat.excludedNote(grade.excluded), tone: .off)
            return
        }
        let word = grade.correct ? "Correct" : "Wrong"
        if !grade.isFinal {
            self.init(text: "\(word) (awaiting the match record)", tone: .warn)
        } else {
            self.init(text: word, tone: grade.correct ? .positive : .error)
        }
    }
}

/// One match row. The pick is A when `p_a > 0.5`, otherwise B, and every
/// probability shown is restated for the pick. A skipped match shows no
/// numbers, only why it was not forecast.
nonisolated struct TennisMatchDisplay: Equatable, Sendable {
    let fixtureKey: String
    /// `A v B`.
    let title: String
    /// `tournament · surface`.
    let subtitle: String
    /// The start in local time with the zone named.
    let start: String
    /// What the match is doing now.
    let phase: TennisMatchPhase
    /// `Not forecast: …` for a skipped match.
    let skipNote: String?
    let pickName: String?
    /// The player the pick is against.
    let opponent: String?
    let model: String
    let kalshi: String
    let polymarket: String
    /// The model's probability for the pick minus Kalshi's; nil without both.
    let edge: TennisSigned?
    /// The venue listed the match after the forecast was issued.
    let kalshiLate: Bool
    let polymarketLate: Bool
    let grade: TennisGradeLabel

    init(_ f: TennisForecast, now: Date = Date()) {
        let dash = TennisFormat.dash
        fixtureKey = f.fixtureKey
        title = "\(f.aName) v \(f.bName)"
        subtitle = "\(f.tournament ?? dash) · \(f.surface ?? dash)"
        start = f.scheduledStart.map { TennisFormat.when($0) } ?? dash
        phase = TennisMatchPhase(state: f.state, start: f.scheduledStart, now: now)
        grade = TennisGradeLabel(f.grade)
        kalshiLate = f.kalshi?.late ?? false
        polymarketLate = f.polymarket?.late ?? false
        if f.isSkipped {
            skipNote = TennisFormat.skipNote(f.reason)
        } else {
            skipNote = nil
        }
        guard !f.isSkipped, let pA = f.pA else {
            pickName = nil
            opponent = nil
            model = dash
            kalshi = dash
            polymarket = dash
            edge = nil
            return
        }
        // The server's pick when it sends one; else A when the model gives A more than half.
        let pickIsA = f.pick.map { $0 == "a" } ?? (pA > 0.5)
        pickName = pickIsA ? f.aName : f.bName
        opponent = pickIsA ? f.bName : f.aName
        let pModel = TennisFormat.forPick(pA, pickIsA: pickIsA)
        let pKalshi = TennisFormat.forPick(f.kalshi?.midA, pickIsA: pickIsA)
        model = TennisFormat.pct(pModel)
        kalshi = TennisFormat.pct(pKalshi)
        polymarket = TennisFormat.pct(TennisFormat.forPick(f.polymarket?.midA, pickIsA: pickIsA))
        edge = pModel.flatMap { m in pKalshi.map { TennisSigned.pct(m - $0) } }
    }
}

// MARK: - Header

/// The worker's heartbeat in a few words.
nonisolated enum TennisWorkerStatus: Equatable, Sendable {
    case notRun
    case behind
    case sourceFailing([String])
    case collecting

    /// `fallbackNow` stands in for the server's clock when the answer has none.
    init(_ health: TennisHealth, fallbackNow: Date = Date()) {
        guard let last = health.lastCycle.flatMap({ DartDateTime.tryParse($0) }) else {
            self = .notRun
            return
        }
        let now = health.now.flatMap { DartDateTime.tryParse($0) } ?? fallbackNow
        if now.timeIntervalSince(last) > TennisFormat.behindAfter {
            self = .behind
            return
        }
        let failing = health.providers.filter { $0.ok == false }.map(\.name)
        self = failing.isEmpty ? .collecting : .sourceFailing(failing)
    }

    var label: String {
        switch self {
        case .notRun: "Worker has not run"
        case .behind: "Worker is behind"
        case .sourceFailing(let names): "A source is failing: \(names.joined(separator: ", "))"
        case .collecting: "Collecting"
        }
    }

    var tone: DSStatusTone {
        switch self {
        case .notRun: .off
        case .behind: .warn
        case .sourceFailing: .error
        case .collecting: .live
        }
    }
}

/// The header line under the title.
nonisolated struct TennisHeader: Equatable, Sendable {
    let status: TennisWorkerStatus
    /// `Model <id>` or `Model none promoted`.
    let modelLabel: String
    /// Set only when the worker says forecasting is off.
    let forecastingNote: String?

    init(_ health: TennisHealth, fallbackNow: Date = Date()) {
        status = TennisWorkerStatus(health, fallbackNow: fallbackNow)
        let champion = health.champion.flatMap { $0.isEmpty ? nil : $0 }
        modelLabel = "Model \(champion ?? "none promoted")"
        forecastingNote = health.forecastsEnabled == false ? TennisFormat.forecastingOff : nil
    }
}

// MARK: - Model quality

nonisolated struct TennisLabelledValue: Hashable, Sendable {
    let label: String
    let value: String
}

/// A calibration band: what the model said against how often it was right.
nonisolated struct TennisBandRow: Hashable, Sendable {
    let band: String
    let n: String
    let stated: String
    let actual: String

    /// `12 matches`, `1 match`.
    var matches: String { n == "1" ? "1 match" : "\(n) matches" }
}

/// The model against one market, on the matches where it had a price.
nonisolated struct TennisVenueRow: Hashable, Sendable {
    let venue: String
    /// `12 of 40 graded matches`.
    let matched: String
    let model: String
    let market: String
    /// `Too few to judge` under 30 matches with a price.
    let note: String?
    /// The model's accuracy minus the market's, in points; nil without both.
    var gap: TennisSigned? = nil
}

nonisolated struct TennisQualityDisplay: Equatable, Sendable {
    let winners: String
    let range: String
    let sample: String
    /// The higher-ranked and higher-rated player, on the same matches.
    let baselines: [TennisLabelledValue]
    /// The model's accuracy over each simple rule's, in points.
    let vsRanking: TennisSigned
    let vsRating: TennisSigned
    let brier: String
    let logLoss: String
    let counts: [TennisLabelledValue]
    let skipReasons: [TennisLabelledValue]
    let bands: [TennisBandRow]
    let venues: [TennisVenueRow]

    init(_ m: TennisMetrics) {
        winners = TennisFormat.pct(m.model.accuracy)
        range = TennisFormat.interval(low: m.model.accuracyLow, high: m.model.accuracyHigh)
        sample = TennisFormat.sampleNote(m.model.n)
        baselines = [
            TennisLabelledValue(label: "Higher-ranked player", value: TennisFormat.pct(m.ranking.accuracy)),
            TennisLabelledValue(label: "Higher-rated player", value: TennisFormat.pct(m.elo.accuracy)),
        ]
        vsRanking = .points(Self.gap(m.model.accuracy, m.ranking.accuracy))
        vsRating = .points(Self.gap(m.model.accuracy, m.elo.accuracy))
        brier = TennisFormat.fixed(m.model.brier)
        logLoss = TennisFormat.fixed(m.model.logLoss)

        let c = m.counts
        counts = [
            TennisLabelledValue(label: "Forecast", value: TennisFormat.count(c.issued)),
            TennisLabelledValue(label: "Not forecast", value: TennisFormat.count(c.skipped)),
            TennisLabelledValue(label: "Confirmed", value: TennisFormat.count(c.final)),
            TennisLabelledValue(label: "Awaiting the match record", value: TennisFormat.count(c.provisional)),
            TennisLabelledValue(label: "Not graded", value: TennisFormat.count(c.excluded)),
            TennisLabelledValue(label: "Pending", value: TennisFormat.count(c.pending)),
        ]
        skipReasons = c.skipReasons.map {
            TennisLabelledValue(label: TennisFormat.skipNote($0.reason), value: String($0.n))
        }

        bands = m.bands.enumerated().map { i, b in
            let low = TennisFormat.pct(b.minConfidence, digits: 0)
            let next = i + 1 < m.bands.count ? m.bands[i + 1].minConfidence : nil
            return TennisBandRow(
                band: next.map { "\(low) to \(TennisFormat.pct($0, digits: 0))" } ?? "\(low) and above",
                n: TennisFormat.count(b.n),
                stated: TennisFormat.pct(b.meanConfidence),
                actual: TennisFormat.pct(b.hitRate)
            )
        }

        if let comparison = m.forecastVenues {
            let graded = TennisFormat.count(comparison.graded)
            venues = [("Kalshi", comparison.kalshi), ("Polymarket", comparison.polymarket)].map { name, block in
                let n = block?.n ?? 0
                return TennisVenueRow(
                    venue: name,
                    matched: "\(n) of \(graded) graded matches",
                    model: TennisFormat.pct(block?.model.accuracy),
                    market: TennisFormat.pct(block?.venue.accuracy),
                    note: n < TennisFormat.minimumSample ? "Too few to judge" : nil,
                    gap: Self.gap(block?.model.accuracy, block?.venue.accuracy).map { TennisSigned.points($0) }
                )
            }
        } else {
            venues = []
        }
    }

    /// `a − b`, or nil without both.
    private static func gap(_ a: Double?, _ b: Double?) -> Double? {
        guard let a, let b, a.isFinite, b.isFinite else { return nil }
        return a - b
    }
}
