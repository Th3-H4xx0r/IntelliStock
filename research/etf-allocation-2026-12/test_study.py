"""Executable checks on the independent close-to-close accounting."""
import numpy as np
import pandas as pd
import pytest

from study import (
    FUNDS, SIGNALS, annual_statistics, fund_account, mark_metrics, month_blocks, replay_allocation,
)


@pytest.fixture
def fictional_funds():
    # The first decision is on Monday June 1 with Friday May 29 as base.
    index = pd.bdate_range(end="2026-06-12", periods=270)
    return (pd.DataFrame(100.0, index=index, columns=SIGNALS),
            pd.DataFrame(100.0, index=index, columns=FUNDS))


def test_replay_makes_first_buy_after_signal(fictional_funds):
    close, tr = fictional_funds
    tr.loc["2026-06-02":, "SSO"] = 200
    tr.loc["2026-06-03":, "SSO"] = 220
    book = replay_allocation(close, tr, "guarded_2x", cost_bps=0, start="2026-06-01")
    assert book.loc["2026-06-01", "turnover"] == 0
    assert book.loc["2026-06-02", "turnover"] == pytest.approx(1.0)
    assert book.loc["2026-06-02", "nav"] == pytest.approx(1.0, abs=1e-14)
    assert book.nav.iloc[-1] == pytest.approx(1.035)


@pytest.mark.parametrize("profile", ["slow_2x", "multi_2x"])
def test_supplementary_history(fictional_funds, profile):
    close, tr = fictional_funds
    close.loc["2026-06-01", ["SPY", "QQQ"]] = [99.0, 101.0]
    book = replay_allocation(close, tr, profile, cost_bps=0, start="2026-06-01")
    assert book.loc["2026-06-02", ["BIL", "GLD", "QLD", "SSO"]].tolist() == pytest.approx(
        [0.35, 0.30, 0.35, 0.0])
    prefix = replay_allocation(close.iloc[:-1], tr.iloc[:-1], profile,
                               cost_bps=0, start="2026-06-01")
    pd.testing.assert_frame_equal(book.iloc[:-1], prefix)
    with pytest.raises(ValueError, match="warm-up"):
        replay_allocation(close.iloc[12:], tr.iloc[12:], profile, start="2026-06-01")


def test_costs_do_not_finance_exposure():
    old = np.array([0.5, 0.5, 0])
    new, amount = fund_account(old, np.array([0, 0, 1.0]), 0.005)
    assert amount == pytest.approx(2 / 1.005)
    assert np.abs(new - old).sum() == pytest.approx(amount)
    assert new.sum() + amount * 0.005 == pytest.approx(1)
    with pytest.raises(ValueError):
        fund_account(old, np.array([1, 1, 0]), 0.005)


def test_truncating_history(fictional_funds):
    close, tr = fictional_funds
    rng = np.random.default_rng(561)
    close["SPY"] = np.exp(rng.normal(0, 0.02, len(tr)).cumsum())
    tr["SSO"] = close.SPY ** 2
    a = replay_allocation(close, tr, "guarded_2x", start="2026-06-01")
    b = replay_allocation(close.iloc[:-3], tr.iloc[:-3], "guarded_2x", start="2026-06-01")
    pd.testing.assert_frame_equal(a.loc[:b.index[-1]], b)


def test_bad_history(fictional_funds):
    close, tr = fictional_funds
    tr.loc["2026-06-04", "QLD"] = np.nan
    with pytest.raises(ValueError):
        replay_allocation(close, tr, "guarded_2x", start="2026-06-01")
    with pytest.raises(ValueError):
        replay_allocation(close, tr, "SPY", start="2026-06-01", lag=0)


def test_equity_curve_stats():
    nav = pd.Series([1.0, 0.7, 1.1, 0.99], index=pd.date_range("2021-01-01", periods=4))
    metrics = mark_metrics(nav)
    assert metrics["dd"] == pytest.approx(-0.30)
    assert metrics["total"] == pytest.approx(-0.01)
    assert metrics["underwater_days"] == 2
    up = pd.Series([1, 2, 3], index=pd.bdate_range("2026-06-05", periods=3))
    assert mark_metrics(up)["underwater_days"] == 0
    up.iloc[-1] = 1
    assert mark_metrics(up)["underwater_days"] == 1


def test_block_alignment():
    x = np.linspace(-0.05, 0.10, 48)
    df = pd.DataFrame({name: x for name in ("SPY", "QQQ", "guarded_1x",
                                              "guarded_2x", "guarded_3x", "stack")})
    stats = month_blocks(df, 3, samples=100)
    assert (stats[["annual_log_gap", "low", "high"]] == 0).all().all()
    assert stats.p_family.min() == 1.0


def test_signal_prices_and_total_returns_are_distinct(fictional_funds):
    close, tr = fictional_funds
    close.loc["2026-06-01":, "QQQ"] = 98
    tr.loc["2026-06-03":, "QLD"] = 110
    nav = replay_allocation(close, tr, "guarded_2x", cost_bps=0, start="2026-06-01")
    assert nav.loc["2026-06-02", "BIL"] == pytest.approx(0.175)
    assert nav.loc["2026-06-03", "nav"] == pytest.approx(1.0175)


def test_reference_cost_drag(fictional_funds):
    close, tr = fictional_funds
    for profile in ["guarded_2x", "fixed_2x", "SPY", "half_each"]:
        nav = replay_allocation(close, tr, profile, cost_bps=50, start="2026-06-01")
        assert nav.nav.iloc[-1] == pytest.approx(1 / 1.005)
        assert nav.cost.sum() == pytest.approx(1 - nav.nav.iloc[-1])


def test_equal_dollar_benchmark():
    levels = pd.DataFrame({"SPY": [1, 1, 1], "QQQ": [1, 2, 4], "half_each": [1, 1.5, 2.5]},
                          index=pd.to_datetime(["2024-12-31", "2025-12-31", "2026-12-31"]))
    assert annual_statistics(levels).loc[2026, "half_each"] == pytest.approx(0.50)
