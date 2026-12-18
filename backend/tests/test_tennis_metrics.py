"""Metrics: hand-computed on six forecasts."""
import math

import numpy as np
import pytest

from tennis.metrics import bands, calibration_slope, score, thresholds, wilson

P = np.array([0.9, 0.8, 0.7, 0.6, 0.55, 0.5])
Y = np.array([1, 0, 1, 1, 0, 0])
RANK = np.array([0.6, 0.6, 0.4, 0.6, 0.6, 0.4])


def test_score_counts_a_pick_for_b_at_exactly_one_half():
    s = score(P, Y)
    assert (s["n"], s["correct"]) == (6, 4)
    assert s["accuracy"] == pytest.approx(4 / 6)
    assert s["brier"] == pytest.approx(1.4525 / 6)
    assert s["log_loss"] == pytest.approx(
        -(math.log(0.9) + math.log(0.2) + math.log(0.7) + math.log(0.6) + math.log(0.45) + math.log(0.5)) / 6)


def test_score_of_nothing_is_null_not_zero():
    assert score(np.array([]), np.array([])) == {
        "n": 0, "correct": 0, "accuracy": None, "brier": None, "log_loss": None}


def test_score_survives_a_certain_wrong_forecast():
    s = score(np.array([1.0]), np.array([0]))
    assert math.isfinite(s["log_loss"]) and s["log_loss"] > 20


@pytest.mark.parametrize("fn", [score, bands, thresholds])
def test_ungraded_rows_are_rejected_not_counted_as_correct(fn):
    with pytest.raises(ValueError, match="0 or 1"):
        fn(np.array([0.4, 0.7]), np.array([-1, 1]))


def test_wilson_interval():
    lo, hi = wilson(4, 6)
    z, p, n = 1.96, 4 / 6, 6
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    assert (lo, hi) == pytest.approx((centre - half, centre + half))
    assert wilson(0, 0) is None


def test_bands_do_not_overlap():
    b = bands(P, Y)
    assert [r["min_confidence"] for r in b] == [0.5, 0.6, 0.7, 0.8, 0.9]
    assert [r["n"] for r in b] == [2, 1, 1, 1, 1]
    assert b[0]["mean_confidence"] == pytest.approx(0.525)
    assert [r["hit_rate"] for r in b] == pytest.approx([0.5, 1, 1, 0, 1])
    assert sum(r["n"] for r in b) == 6


def test_an_empty_band_reports_null():
    b = bands(np.array([0.95]), np.array([1]))
    assert b[0] == {"min_confidence": 0.5, "n": 0, "mean_confidence": None, "hit_rate": None}


def test_thresholds_are_cumulative_and_carry_coverage_and_baselines():
    t = thresholds(P, Y, {"rank": RANK})
    assert [r["n"] for r in t] == [6, 4, 3, 2, 1]
    assert [r["correct"] for r in t] == [4, 3, 2, 1, 1]
    assert t[1]["accuracy"] == pytest.approx(0.75)
    assert t[1]["coverage"] == pytest.approx(4 / 6)
    assert t[0]["baselines"]["rank"] == pytest.approx(0.5)
    assert t[1]["baselines"]["rank"] == pytest.approx(0.5)


def test_calibration_slope_is_one_for_calibrated_forecasts_and_below_for_overconfident():
    rng = np.random.default_rng(1)
    p = rng.uniform(0.05, 0.95, 40000)
    y = (rng.random(40000) < p).astype(int)
    slope, intercept = calibration_slope(p, y)
    assert slope == pytest.approx(1, abs=0.05) and intercept == pytest.approx(0, abs=0.05)
    sharp = 1 / (1 + np.exp(-2 * np.log(p / (1 - p))))
    assert calibration_slope(sharp, y)[0] == pytest.approx(0.5, abs=0.05)


def test_calibration_slope_needs_both_outcomes():
    assert calibration_slope(np.array([0.6, 0.7]), np.array([1, 1])) is None
