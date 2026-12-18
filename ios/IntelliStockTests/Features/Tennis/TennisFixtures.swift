import Foundation

/// Bodies shaped like the read-only tennis API (`backend/tennis_api.py`):
/// `/tennis/health`, one `/tennis/forecasts` page and `/tennis/metrics`.
nonisolated enum TennisFixtures {
    static let health = #"""
    {"enabled": true, "now": "2026-12-18T12:00:00Z",
     "worker": {"last_cycle": "2026-12-18T11:55:00Z", "forecasts_enabled": true,
                "providers": {"espn": {"ok": true, "at": "2026-12-18T11:55:00Z"},
                              "kalshi": {"ok": false, "at": "2026-12-18T11:55:00Z", "error": "timeout"}},
                "summary": {"fixtures": 3}},
     "champion": "tennis-2026-12-01"}
    """#

    /// An issued, provisionally graded forecast that picks B, then a skip.
    static let page = #"""
    {"rows": [
      {"id": "f1", "fixture_key": "atp:finals:sinner-alcaraz", "tour": "atp", "tier": "main",
       "tournament": "ATP Finals", "surface": "Hard", "best_of": 3,
       "a_name": "Jannik Sinner", "b_name": "Carlos Alcaraz",
       "scheduled_start": "2026-11-16T19:00:00Z", "issued_at": "2026-11-16T13:00:00Z",
       "cohort": "h6", "status": "issued", "reason": null, "p_a": 0.31, "pick": "b",
       "p_rank": 0.55, "p_elo": 0.4, "model_id": "tennis-2026-12-01", "rank_day": "2026-11-10", "min_box": 30,
       "top_contributors": [["elo", -0.4], ["rank", 0.1]],
       "grade": {"graded": true, "correct": true, "y": 0, "final": false, "excluded": null, "source": "kalshi"},
       "quotes": {"kalshi": {"mid_a": 0.35, "observed_at": "2026-11-16T12:58:00Z"}, "polymarket": null}},
      {"id": "f2", "fixture_key": "wta:auckland:a-b", "tour": "wta", "tier": "main",
       "tournament": "Auckland", "surface": "Hard", "best_of": 3,
       "a_name": "Player A", "b_name": "Player B",
       "scheduled_start": "2026-11-17T01:00:00Z", "issued_at": "2026-11-16T19:00:00Z",
       "cohort": "h6", "status": "skipped", "reason": "missing_rank", "p_a": null, "pick": null,
       "p_rank": null, "p_elo": null, "model_id": null, "rank_day": null, "min_box": null,
       "top_contributors": [], "grade": null, "quotes": {"kalshi": null, "polymarket": null}}
    ], "total": 2, "next_offset": null}
    """#

    static let metrics = #"""
    {"counts": {"fixtures": 52, "issued": 45, "skipped": 7, "skip_reasons": {"missing_rank": 5, "started": 2},
                "graded": 40, "final": 36, "provisional": 4, "excluded": 2, "pending": 3},
     "model": {"n": 40, "correct": 27, "accuracy": 0.675, "brier": 0.2114, "log_loss": 0.6123, "accuracy_ci": [0.581, 0.764]},
     "ranking": {"n": 40, "correct": 25, "accuracy": 0.625, "brier": 0.23, "log_loss": 0.65, "accuracy_ci": [0.47, 0.76]},
     "elo": {"n": 40, "correct": 26, "accuracy": 0.65, "brier": 0.22, "log_loss": 0.63, "accuracy_ci": [0.5, 0.78]},
     "bands": [
       {"min_confidence": 0.5, "n": 12, "mean_confidence": 0.552, "hit_rate": 0.5833},
       {"min_confidence": 0.6, "n": 20, "mean_confidence": 0.648, "hit_rate": 0.7},
       {"min_confidence": 0.7, "n": 8, "mean_confidence": 0.741, "hit_rate": 0.75},
       {"min_confidence": 0.8, "n": 0, "mean_confidence": null, "hit_rate": null},
       {"min_confidence": 0.9, "n": 0, "mean_confidence": null, "hit_rate": null}],
     "thresholds": [], "calibration": {"slope": 0.9, "intercept": 0.01},
     "venues": {
       "forecast": {"timing": "forecast", "graded": 40,
         "kalshi": {"n": 12, "model": {"n": 12, "correct": 8, "accuracy": 0.6667, "brier": 0.2, "log_loss": 0.6},
                    "venue": {"n": 12, "correct": 7, "accuracy": 0.5833, "brier": 0.21, "log_loss": 0.61},
                    "missing": 28, "coverage": 0.3},
         "polymarket": {"n": 0, "model": {"n": 0, "correct": 0, "accuracy": null, "brier": null, "log_loss": null},
                        "venue": {"n": 0, "correct": 0, "accuracy": null, "brier": null, "log_loss": null},
                        "missing": 40, "coverage": 0.0},
         "both": {"n": 0}},
       "close": {"timing": "close", "graded": 40}},
     "window": {"from": "2025-12-18T00:00:00Z", "to": "2026-12-19T00:00:00Z"},
     "filters": {"tour": null, "cohort": "h6", "final_only": false}}
    """#

    static let emptyPage = #"{"rows": [], "total": 0, "next_offset": null}"#
    static let notFound = #"{"detail": "Not Found"}"#
}
