import Foundation
import Testing
@testable import IntelliStock

/// The screen's words and numbers, as pure functions of the API's rows.
struct TennisFormatTests {
    private func row(_ fields: [String: JSON]) -> TennisForecast {
        var base: [String: JSON] = [
            "id": "f1", "fixture_key": "k", "tour": "atp", "tournament": "ATP Finals", "surface": "Hard",
            "a_name": "Jannik Sinner", "b_name": "Carlos Alcaraz", "scheduled_start": "2026-11-16T19:00:00Z",
            "status": "issued", "p_a": 0.62, "p_rank": 0.55, "p_elo": 0.4,
            "quotes": ["kalshi": ["mid_a": 0.58, "observed_at": "2026-11-16T12:58:00Z"], "polymarket": .null],
        ]
        for (k, v) in fields { base[k] = v }
        return TennisForecast(json: .object(base))
    }

    // MARK: Numbers

    @Test func percentagesAndFixedNumbersUseAnEmDashForNull() {
        #expect(TennisFormat.pct(0.675) == "67.5%")
        #expect(TennisFormat.pct(0.5, digits: 0) == "50%")
        #expect(TennisFormat.pct(nil) == "—")
        #expect(TennisFormat.pct(.nan) == "—")
        #expect(TennisFormat.fixed(0.2114) == "0.211")
        #expect(TennisFormat.fixed(nil) == "—")
        #expect(TennisFormat.count(7) == "7")
        #expect(TennisFormat.count(nil) == "—")
    }

    @Test func theAccuracyRangeNeedsBothEnds() {
        #expect(TennisFormat.interval(low: 0.581, high: 0.764) == "58.1% to 76.4%")
        #expect(TennisFormat.interval(low: nil, high: 0.764) == "—")
        #expect(TennisFormat.interval(low: nil, high: nil) == "—")
    }

    @Test func theSampleNoteWarnsUnderThirty() {
        #expect(TennisFormat.sampleNote(nil) == "No graded matches yet")
        #expect(TennisFormat.sampleNote(0) == "No graded matches yet")
        #expect(TennisFormat.sampleNote(1) == "1 graded match: too few to judge")
        #expect(TennisFormat.sampleNote(29) == "29 graded matches: too few to judge")
        #expect(TennisFormat.sampleNote(30) == "30 graded matches")
    }

    // MARK: Rows

    @Test func pickIsAWhenTheModelGivesAMoreThanHalf() {
        let d = TennisMatchDisplay(row([:]))
        #expect(d.title == "Jannik Sinner v Carlos Alcaraz")
        #expect(d.subtitle == "ATP Finals · Hard")
        #expect(d.pickName == "Jannik Sinner")
        #expect(d.model == "62.0%")
        #expect(d.kalshi == "58.0%")
        #expect(d.polymarket == "—")
        #expect(d.skipNote == nil)
    }

    /// Every number the API sends is for player A; a B pick restates each.
    @Test func aBPickRestatesEveryProbabilityForB() {
        let d = TennisMatchDisplay(row([
            "p_a": 0.31,
            "quotes": ["kalshi": ["mid_a": 0.35], "polymarket": ["mid_a": 0.4]],
        ]))
        #expect(d.pickName == "Carlos Alcaraz")
        #expect(d.model == "69.0%")
        #expect(d.kalshi == "65.0%")
        #expect(d.polymarket == "60.0%")
    }

    @Test func anEvenForecastPicksB() {
        let d = TennisMatchDisplay(row(["p_a": 0.5]))
        #expect(d.pickName == "Carlos Alcaraz")
        #expect(d.model == "50.0%")
        #expect(d.kalshi == "42.0%")
    }

    @Test func aMissingProbabilityHasNoPick() {
        let d = TennisMatchDisplay(row(["p_a": .null, "quotes": .null]))
        #expect(d.pickName == nil)
        #expect(d.model == "—")
        #expect(d.kalshi == "—")
        #expect(d.polymarket == "—")
    }

    @Test func aSkippedRowShowsNoNumbers() {
        let d = TennisMatchDisplay(row(["status": "skipped", "reason": "missing_rank"]))
        #expect(d.skipNote == "Not forecast: a player is outside the ranked top 150")
        #expect(d.pickName == nil)
        #expect(d.model == "—")
        #expect(d.kalshi == "—")
        #expect(d.polymarket == "—")
    }

    @Test(arguments: [
        ("missing_rank", "Not forecast: a player is outside the ranked top 150"),
        ("ranking_stale", "Not forecast: no ranking list of the right age"),
        ("surface_unknown", "Not forecast: the tournament is not recognised"),
        ("history_incomplete", "Not forecast: a player's match history could not be matched"),
        ("no_model", "Not forecast: no model has been promoted"),
        ("started", "Not forecast: first seen after the match began"),
        ("features_invalid", "Not forecast: the inputs were not usable"),
        ("rain_delay", "Not forecast: rain_delay"),
    ])
    func skipReasonsInPlainWords(reason: String, text: String) {
        #expect(TennisFormat.skipNote(reason) == text)
    }

    @Test func aSkipWithNoReasonSaysSo() {
        #expect(TennisFormat.skipNote(nil) == "Not forecast: —")
    }

    @Test func missingTournamentAndSurfaceAreDashes() {
        let d = TennisMatchDisplay(row(["tournament": .null, "surface": .null]))
        #expect(d.subtitle == "— · —")
    }

    @Test func theStartIsTheUtcStampInLocalTime() {
        let d = TennisMatchDisplay(row([:]))
        let at = Date(timeIntervalSince1970: 1794855600)
        #expect(d.start == "\(fmtDateTime(at)) \(TimeZone.autoupdatingCurrent.abbreviation(for: at) ?? "")")
        #expect(TennisFormat.when(at, in: TimeZone(identifier: "America/Chicago")!).hasSuffix(" CST"))
        #expect(TennisFormat.when(Date(timeIntervalSince1970: 1782930600), in: TimeZone(identifier: "America/New_York")!).hasSuffix(" EDT"))
        let before = at.addingTimeInterval(-3600), after = at.addingTimeInterval(3600)
        #expect(TennisMatchPhase(state: "live", start: at, now: after) == .live)
        #expect(TennisMatchPhase(state: "closed", start: at, now: after) == .finished)
        #expect(TennisMatchPhase(state: "open", start: at, now: after) == .startPassed)
        #expect(TennisMatchPhase(state: "open", start: at, now: before) == .notStarted)
        // The state is the row's phase, apart from the time.
        #expect(TennisMatchDisplay(row(["state": "live"])).start == d.start)
        #expect(TennisMatchDisplay(row(["state": "live"])).phase == .live)
        #expect(TennisMatchDisplay(row(["scheduled_start": .null])).start == "—")
    }

    // MARK: Grades

    @Test func gradeWords() {
        #expect(TennisGradeLabel(nil) == TennisGradeLabel(text: "Pending", tone: .off))
        #expect(TennisGradeLabel(TennisGrade(graded: true, correct: true, isFinal: true, excluded: nil))
            == TennisGradeLabel(text: "Correct", tone: .positive))
        #expect(TennisGradeLabel(TennisGrade(graded: true, correct: false, isFinal: true, excluded: nil))
            == TennisGradeLabel(text: "Wrong", tone: .error))
        #expect(TennisGradeLabel(TennisGrade(graded: true, correct: true, isFinal: false, excluded: nil))
            == TennisGradeLabel(text: "Correct (awaiting the match record)", tone: .warn))
        #expect(TennisGradeLabel(TennisGrade(graded: true, correct: false, isFinal: false, excluded: nil))
            == TennisGradeLabel(text: "Wrong (awaiting the match record)", tone: .warn))
        #expect(TennisGradeLabel(TennisGrade(graded: false, correct: false, isFinal: true, excluded: "incomplete"))
            == TennisGradeLabel(text: "Not graded: retirement or walkover", tone: .off))
        #expect(TennisGradeLabel(TennisGrade(graded: false, correct: false, isFinal: true, excluded: "void"))
            == TennisGradeLabel(text: "Not graded: market voided", tone: .off))
        #expect(TennisGradeLabel(TennisGrade(graded: false, correct: false, isFinal: true, excluded: "abandoned")).text
            == "Not graded: abandoned")
    }

    @Test func aRowCarriesItsGrade() {
        let graded = TennisMatchDisplay(row(["grade": ["graded": true, "correct": false, "y": 0, "final": true]]))
        #expect(graded.grade.text == "Wrong")
        #expect(TennisMatchDisplay(row(["grade": .null])).grade.text == "Pending")
    }

    // MARK: Header

    private func health(_ worker: [String: JSON], now: JSON = "2026-12-18T12:00:00Z", champion: JSON = "m1") -> TennisHealth {
        TennisHealth(json: ["enabled": true, "now": now, "worker": .object(worker), "champion": champion])
    }

    @Test func workerStatusWords() {
        #expect(TennisWorkerStatus(health([:])) == .notRun)
        #expect(TennisWorkerStatus.notRun.label == "Worker has not run")
        #expect(TennisWorkerStatus.notRun.tone == .off)

        let fresh = health(["last_cycle": "2026-12-18T11:45:00Z", "providers": ["espn": ["ok": true]]])
        #expect(TennisWorkerStatus(fresh) == .collecting)
        #expect(TennisWorkerStatus.collecting.label == "Collecting")
        #expect(TennisWorkerStatus.collecting.tone == .live)

        // Exactly 20 minutes is not behind; a second more is.
        #expect(TennisWorkerStatus(health(["last_cycle": "2026-12-18T11:40:00Z"])) == .collecting)
        #expect(TennisWorkerStatus(health(["last_cycle": "2026-12-18T11:39:59Z"])) == .behind)
        #expect(TennisWorkerStatus.behind.label == "Worker is behind")
        #expect(TennisWorkerStatus.behind.tone == .warn)

        let failing = health(["last_cycle": "2026-12-18T11:55:00Z",
                              "providers": ["espn": ["ok": true], "kalshi": ["ok": false, "error": "timeout"], "polymarket": ["ok": false]]])
        #expect(TennisWorkerStatus(failing) == .sourceFailing(["kalshi", "polymarket"]))
        #expect(TennisWorkerStatus.sourceFailing(["kalshi", "polymarket"]).label == "A source is failing: kalshi, polymarket")
        #expect(TennisWorkerStatus.sourceFailing(["kalshi"]).tone == .error)
    }

    @Test func behindOutranksAFailingSource() {
        let h = health(["last_cycle": "2026-12-18T10:00:00Z", "providers": ["kalshi": ["ok": false]]])
        #expect(TennisWorkerStatus(h) == .behind)
    }

    @Test func withoutTheServersClockTheDeviceClockDecides() {
        let h = health(["last_cycle": "2026-12-18T11:55:00Z"], now: .null)
        let device = DartDateTime.tryParse("2026-12-18T13:00:00Z")!
        #expect(TennisWorkerStatus(h, fallbackNow: device) == .behind)
        #expect(TennisWorkerStatus(h, fallbackNow: device.addingTimeInterval(-3600)) == .collecting)
    }

    @Test func theHeaderNamesTheModelAndAForecastingSwitch() {
        let on = TennisHeader(health(["last_cycle": "2026-12-18T11:55:00Z", "forecasts_enabled": true]))
        #expect(on.modelLabel == "Model m1")
        #expect(on.forecastingNote == nil)

        let off = TennisHeader(health(["last_cycle": "2026-12-18T11:55:00Z", "forecasts_enabled": false], champion: .null))
        #expect(off.modelLabel == "Model none promoted")
        #expect(off.forecastingNote == "Forecasting is switched off; data is still being collected")

        #expect(TennisHeader(health([:])).forecastingNote == nil)
    }

    @Test func fixedSentences() {
        #expect(TennisFormat.predictionOnly == "Prediction only: nothing here places a trade")
        #expect(TennisFormat.switchedOff == "Tennis forecasts are switched off on this server")
        #expect(TennisFormat.emptyText(.upcoming) == "No upcoming matches are listed")
        #expect(TennisFormat.emptyText(.results) == "No results in the last 30 days")
    }

    @Test func aLongPageSaysHowMuchIsShown() {
        let rows = (0..<50).map { i in row(["id": .string("f\(i)")]) }
        #expect(TennisFormat.pageNote(TennisForecastPage(rows: rows, total: 120, nextOffset: 50)) == "Showing the first 50 of 120")
        #expect(TennisFormat.pageNote(TennisForecastPage(rows: rows, total: 50, nextOffset: nil)) == nil)
    }

    // MARK: Model quality

    private func metrics() throws -> TennisMetrics {
        TennisMetrics(json: try JSON(data: Data(TennisFixtures.metrics.utf8)))
    }

    @Test func theQualitySummary() throws {
        let q = TennisQualityDisplay(try metrics())
        #expect(q.winners == "67.5%")
        #expect(q.range == "58.1% to 76.4%")
        #expect(q.sample == "40 graded matches")
        #expect(q.baselines == [
            TennisLabelledValue(label: "Higher-ranked player", value: "62.5%"),
            TennisLabelledValue(label: "Higher-rated player", value: "65.0%"),
        ])
        #expect(q.brier == "0.211")
        #expect(q.logLoss == "0.612")
    }

    @Test func theCountsKeepEveryStateApart() throws {
        let q = TennisQualityDisplay(try metrics())
        #expect(q.counts == [
            TennisLabelledValue(label: "Forecast", value: "45"),
            TennisLabelledValue(label: "Not forecast", value: "7"),
            TennisLabelledValue(label: "Confirmed", value: "36"),
            TennisLabelledValue(label: "Awaiting the match record", value: "4"),
            TennisLabelledValue(label: "Not graded", value: "2"),
            TennisLabelledValue(label: "Pending", value: "3"),
        ])
        #expect(q.skipReasons == [
            TennisLabelledValue(label: "Not forecast: a player is outside the ranked top 150", value: "5"),
            TennisLabelledValue(label: "Not forecast: first seen after the match began", value: "2"),
        ])
    }

    @Test func calibrationBands() throws {
        let q = TennisQualityDisplay(try metrics())
        #expect(q.bands == [
            TennisBandRow(band: "50% to 60%", n: "12", stated: "55.2%", actual: "58.3%"),
            TennisBandRow(band: "60% to 70%", n: "20", stated: "64.8%", actual: "70.0%"),
            TennisBandRow(band: "70% to 80%", n: "8", stated: "74.1%", actual: "75.0%"),
            TennisBandRow(band: "80% to 90%", n: "0", stated: "—", actual: "—"),
            TennisBandRow(band: "90% and above", n: "0", stated: "—", actual: "—"),
        ])
    }

    @Test func theVenueComparisonUsesTheForecastTimeBlock() throws {
        let q = TennisQualityDisplay(try metrics())
        #expect(q.venues == [
            TennisVenueRow(venue: "Kalshi", matched: "12 of 40 graded matches", model: "66.7%", market: "58.3%",
                           note: "Too few to judge", gap: TennisSigned(text: "+8.3 pts", tone: .gain)),
            TennisVenueRow(venue: "Polymarket", matched: "0 of 40 graded matches", model: "—", market: "—",
                           note: "Too few to judge"),
        ])
    }

    @Test func aVenueWithEnoughMatchesHasNoWarning() {
        let m = TennisMetrics(json: ["venues": ["forecast": ["graded": 64, "kalshi": ["n": 30, "model": ["accuracy": 0.7], "venue": ["accuracy": 0.72]]]]])
        let kalshi = TennisQualityDisplay(m).venues.first
        #expect(kalshi == TennisVenueRow(venue: "Kalshi", matched: "30 of 64 graded matches", model: "70.0%", market: "72.0%", note: nil,
                                         gap: TennisSigned(text: "\u{2212}2.0 pts", tone: .loss)))
    }

    @Test func bandRowsCountMatches() {
        #expect(TennisBandRow(band: "50% to 60%", n: "12", stated: "", actual: "").matches == "12 matches")
        #expect(TennisBandRow(band: "50% to 60%", n: "1", stated: "", actual: "").matches == "1 match")
    }

    @Test func emptyMetricsRenderDashes() {
        let q = TennisQualityDisplay(TennisMetrics(json: ["counts": [:], "model": ["n": 0], "bands": [], "venues": ["forecast": .null]]))
        #expect(q.winners == "—")
        #expect(q.range == "—")
        #expect(q.sample == "No graded matches yet")
        #expect(q.brier == "—")
        #expect(q.logLoss == "—")
        #expect(q.counts.allSatisfy { $0.value == "—" })
        #expect(q.bands.isEmpty)
        #expect(q.venues.isEmpty)
    }
}
