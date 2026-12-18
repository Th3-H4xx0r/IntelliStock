"""Model against venue prices on the same matches."""
import pytest

from tennis import compare


def forecast(i=1, p=0.7, issued="2026-12-17T09:00:00Z", start="2026-12-17T15:00:00Z"):
    return {"id": f"f{i}", "fixture_key": f"k{i}", "p_a": p, "issued_at": issued, "scheduled_start": start}


def quote(venue, at, mid, **over):
    doc = {"venue": venue, "observed_at": at, "mid_a": mid, "valid": True, "flags": []}
    doc.update(over)
    return doc


def grade(y, **over):
    doc = {"graded": True, "y": y, "final": True}
    doc.update(over)
    return doc


def test_the_quote_at_forecast_is_the_latest_valid_one_within_fifteen_minutes():
    quotes = [quote("kalshi", "2026-12-17T08:44:59Z", 0.50),          # too old
              quote("kalshi", "2026-12-17T08:50:00Z", 0.60),
              quote("kalshi", "2026-12-17T08:55:00Z", 0.65, valid=False, flags=["wide"]),
              quote("kalshi", "2026-12-17T09:00:01Z", 0.90),          # after the forecast
              quote("polymarket", "2026-12-17T09:00:00Z", 0.62)]
    got = compare.at_forecast(forecast(), quotes)
    assert got["kalshi"]["mid_a"] == 0.60 and got["polymarket"]["mid_a"] == 0.62


def test_the_closing_quote_is_the_last_valid_one_before_the_start():
    quotes = [quote("kalshi", "2026-12-17T14:55:00Z", 0.70), quote("kalshi", "2026-12-17T15:00:00Z", 0.99),
              quote("polymarket", "2026-12-17T10:00:00Z", 0.66)]
    got = compare.at_close(forecast(), quotes)
    assert got["kalshi"]["mid_a"] == 0.70 and got["polymarket"]["mid_a"] == 0.66


def test_no_usable_quote_means_no_entry():
    assert compare.at_forecast(forecast(), [quote("kalshi", "2026-12-17T08:59:00Z", None, valid=False, flags=["empty"])]) == {}


def triples():
    return [
        (forecast(1, 0.70), grade(1), [quote("kalshi", "2026-12-17T09:00:00Z", 0.60), quote("polymarket", "2026-12-17T09:00:00Z", 0.40)]),
        (forecast(2, 0.30), grade(1), [quote("kalshi", "2026-12-17T09:00:00Z", 0.55)]),
        (forecast(3, 0.80), grade(0), []),
        (forecast(4, 0.90), {"graded": False, "excluded": "incomplete", "final": True}, [quote("kalshi", "2026-12-17T09:00:00Z", 0.9)]),
        (forecast(5, 0.60), None, [quote("kalshi", "2026-12-17T09:00:00Z", 0.6)]),
    ]


def test_each_venue_is_scored_against_the_model_on_identical_matches():
    out = compare.summary(triples(), "forecast")
    assert out["graded"] == 3
    k = out["kalshi"]
    assert (k["n"], k["missing"]) == (2, 1) and k["coverage"] == pytest.approx(2 / 3)
    assert (k["model"]["correct"], k["venue"]["correct"]) == (1, 2)
    assert k["venue"]["brier"] == pytest.approx(((0.6 - 1) ** 2 + (0.55 - 1) ** 2) / 2)
    p = out["polymarket"]
    assert (p["n"], p["model"]["correct"], p["venue"]["correct"]) == (1, 1, 0)
    both = out["both"]
    assert both["n"] == 1 and set(both) == {"n", "model", "kalshi", "polymarket"}


def test_nothing_to_compare_gives_nulls_not_zeros():
    out = compare.summary([], "forecast")
    assert out["graded"] == 0 and out["kalshi"]["n"] == 0
    assert out["kalshi"]["coverage"] is None and out["kalshi"]["model"]["accuracy"] is None


def test_unknown_timing_is_rejected():
    with pytest.raises(ValueError):
        compare.summary([], "whenever")
