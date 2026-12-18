"""The report over stored forward forecasts.

Counts keep every state apart: issued, skipped (a fixture with no issued
forecast), graded, provisional, excluded and pending. Scores use graded rows
only, with the ranking and Elo baselines on exactly the same matches.
"""
from __future__ import annotations

from collections import Counter

from tennis import compare, metrics


def collect(repo, lo: str, hi: str) -> list:
    """Rows for forecasts scheduled in [lo, hi): {forecast, grade, quotes}."""
    out = []
    for doc in repo.forecasts_between(lo, hi):
        issued = doc.get("status") == "issued"
        out.append({"forecast": doc,
                    "grade": repo.latest_grade(doc["id"]) if issued else None,
                    "quotes": repo.quotes(doc["fixture_key"]) if issued else []})
    return out


def select(rows, tour=None, tier=None, tournament=None, surface=None, cohort=None,
           min_confidence=None, final_only=False) -> list:
    def keep(row):
        f, g = row["forecast"], row["grade"]
        if tour and f.get("tour") != tour:
            return False
        if tier and f.get("tier") != tier:
            return False
        if surface and str(f.get("surface") or "").lower() != surface.lower():
            return False
        if tournament and tournament.lower() not in str(f.get("tournament") or "").lower():
            return False
        if cohort and f.get("status") == "issued" and f.get("cohort") != cohort:
            return False
        if min_confidence is not None and f.get("status") == "issued" \
                and max(f["p_a"], 1 - f["p_a"]) < min_confidence:
            return False
        if final_only and g and g.get("graded") and not g.get("final"):
            return False
        return True

    return [r for r in rows if keep(r)]


def build(rows) -> dict:
    issued = [r for r in rows if r["forecast"].get("status") == "issued"]
    forecast_keys = {r["forecast"]["fixture_key"] for r in issued}
    skipped = {}
    for r in rows:
        f = r["forecast"]
        if f.get("status") == "skipped" and f["fixture_key"] not in forecast_keys:
            skipped.setdefault(f["fixture_key"], f.get("reason"))
    graded = [r for r in issued if r["grade"] and r["grade"].get("graded")]
    excluded = [r for r in issued if r["grade"] and not r["grade"].get("graded")]
    final = sum(1 for r in graded if r["grade"].get("final"))
    y = [r["grade"]["y"] for r in graded]
    p = [r["forecast"]["p_a"] for r in graded]
    rank = [r["forecast"]["p_rank"] for r in graded]
    elo = [r["forecast"]["p_elo"] for r in graded]

    def scored(values):
        block = metrics.score(values, y)
        interval = metrics.wilson(block["correct"], block["n"])
        return {**block, "accuracy_ci": list(interval) if interval else None}

    slope = metrics.calibration_slope(p, y) if len(graded) >= 30 else None
    triples = [(r["forecast"], r["grade"], r["quotes"]) for r in issued]
    return {
        "counts": {"fixtures": len(forecast_keys) + len(skipped), "issued": len(issued),
                   "skipped": len(skipped), "skip_reasons": dict(Counter(skipped.values())),
                   "graded": len(graded), "final": final, "provisional": len(graded) - final,
                   "excluded": len(excluded),
                   "pending": len(issued) - len(graded) - len(excluded)},
        "model": scored(p), "ranking": scored(rank), "elo": scored(elo),
        "bands": metrics.bands(p, y), "thresholds": metrics.thresholds(p, y, {"ranking": rank, "elo": elo}),
        "calibration": {"slope": slope[0], "intercept": slope[1]} if slope else None,
        "venues": {timing: compare.summary(triples, timing) for timing in ("forecast", "close")},
    }
