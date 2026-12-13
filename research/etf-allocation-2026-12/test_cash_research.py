"""Funding, causality and market-quality invariants for the offline studies."""

import numpy as np
import pandas as pd
import pytest

from cash_study import allocation_panel, settled_path
from chain_replay import monthly_contracts, quote_value, replay_premiums
from collateral import monthly_sale, replay_collateral


def test_lagged_cash():
    days = pd.bdate_range("2024-07-05", periods=12)
    w = pd.DataFrame({"A": 1.0, "B": 0.0}, index=days)
    w.iloc[6:] = [0, 1]
    px = w * 0 + 100
    log = []
    path = settled_path(w, px, px, np.arange(len(w)) + 1, [(3, 9, 0, 1.0)],
                        1000, bps=0, audit=log)
    assert [(t[1], t[3]) for t in log] == [
        (days[2], "buy"), (days[7], "sell"), (days[9], "buy"), (days[10], "buy")]
    assert path.cash.iloc[7] == 0
    assert path.unsettled.iloc[7] == 1010
    assert path.cash.iloc[9] == 10
    assert path.cash.iloc[10] == 0
    assert log[-1][5] == 10
    assert path.nav.iloc[-1] == pytest.approx(1010)


def test_unfunded():
    days = pd.bdate_range("2024-07-01", periods=8)
    p = pd.DataFrame({"A": np.arange(100, 108)}, index=days)
    w = p * 0 + 1
    with pytest.raises(ValueError):
        settled_path(w * 1.01, p, p, np.arange(1, 9), [], 1000)
    with pytest.raises(ValueError):
        settled_path(w, p, p, np.arange(8), [], 1000)
    path = settled_path(w, p, p, np.arange(1, 9), [], 1000, passive=True, bps=50)
    assert path.cash.min() >= 0
    assert path.turnover.sum() * 1.005 <= 1000


def test_monthly_contract():
    spot = pd.Series(100.0, index=pd.bdate_range("2023-10-02", "2024-02-02"))
    signal = pd.Timestamp("2024-01-02")
    chain = pd.DataFrame({
        "dt": [signal] * 4, "expiry": signal + pd.to_timedelta([41, 43, 41, 60], unit="D"),
        "cp": ["c"] * 4, "strike": [104.0, 103.0, 102.0, 103.0],
    })
    selected = monthly_contracts(spot, chain, "c", early=[pd.Timestamp("2024-01-01")])
    assert selected.at[signal, "strike"] == 102.0
    assert pd.isna(selected.at[pd.Timestamp("2024-02-01"), "strike"])
    for bad in [None, (2, 1, 1, 1), (1, 1.4, 1, 1), (1, 1, 0, 1),
                (1, 1, 1, 0), (np.nan, 1, 1, 1), (1, np.nan, 1, 1)]:
        assert quote_value(bad, True) is None


@pytest.mark.parametrize("limit, annual, count", [(120, 120, 1), (100, 120, 0), (120, 100, 0)])
def test_option_exit(limit, annual, count):
    dates = pd.bdate_range("2024-02-01", periods=37)
    key = (dates[31], 103.0, "c")
    row = pd.DataFrame([key], columns=["expiry", "strike", "cp"], index=dates[1:2])
    book = {(dates[1], *key): (0.62, 0.63, 1, 1), (dates[2], *key): (0.99, 1, 1, 1),
            (dates[22], *key): (2, 2.1, 1, 1)}
    nav, tr, steps = replay_premiums(dates, row, book, 120, ticket=limit, annual=annual)
    assert len(tr) == count
    if count:
        assert tr.cost.iloc[0] == 101 and tr.pnl.iloc[0] == 98
        assert tr.retries.iloc[0] > 0
        assert nav.cash.iloc[22] == 19
        assert nav.unsettled.iloc[22] == 199
        assert nav.cash.iloc[23] == 218
    else:
        assert steps.reason.iloc[0] in ("annual", "ticket")
        assert (nav.value == 120).all()


def test_lost_market():
    dates = pd.bdate_range("2024-02-01", periods=35)
    key = (dates[31], 103, "c")
    row = pd.DataFrame([key], columns=["expiry", "strike", "cp"], index=dates[1:2])
    book = {(day, *key): (1, 1.01, 1, 1) for day in dates[1:3]}
    book[(dates[31], *key)] = (90, 91, 1, 1)
    nav, trades, _ = replay_premiums(dates, row, book, 110)
    assert trades.status.tolist() == ["nonexercise"]
    assert trades.closed.iloc[0] == dates[30]
    assert nav.value.iloc[-1] == 8


@pytest.mark.parametrize("capital, count", [(5000, 0), (5001, 1)])
def test_cash_cover(capital, count):
    days = pd.bdate_range("2025-03-03", periods=10)
    p = pd.DataFrame({"Open": 40.0, "Close": 40.0}, index=days)
    chain = pd.DataFrame([dict(date=days[1], expiration=days[6],
                               call_put="Put", strike=50.0, bid=10.0, ask=10.1)])
    nav, trades, _ = replay_collateral(p, {days[1]: days[6]}, {days[1]: chain},
                                      {}, {}, capital)
    assert len(trades) == count
    assert nav.spendable.min() >= 0
    if count:
        assert nav.shares.iloc[-1] == 100 and nav.nav.iloc[-1] == 4999
        assert pd.isna(nav.nav.iloc[2])


def test_wheel_delivery():
    days = pd.bdate_range("2025-03-03", periods=12)
    p = pd.DataFrame({"Open": 40.0, "Close": [40, 40, 40, 35, 35, 35, 45, 46, 48, 48, 48, 48]},
                     index=days)
    q = {days[i]: pd.DataFrame([dict(date=days[i], expiration=days[e], call_put=side,
                                      strike=k, bid=0.5, ask=0.52)])
         for i, e, side, k in [(1, 3, "Put", 38), (5, 7, "Call", 40)]}
    path, trades, _ = replay_collateral(p, {days[1]: days[3], days[5]: days[7]}, q,
                                      {days[7]: days[8]}, {days[4]: (days[9], 0.10)}, 5000)
    assert trades.assigned.tolist() == [True, True]
    assert path.shares.iloc[3] == 100 and path.shares.iloc[7] == 0
    assert path.receivables.iloc[7] == 4009
    assert path.nav.iloc[-1] == 5306


def test_expiry_selection():
    chain = pd.DataFrame({"expiration": [1, 1], "call_put": ["Put", "Put"],
                          "strike": [38, 37], "bid": [0, 0.9], "ask": [0.2, 0.91]})
    assert monthly_sale(chain, 40, False, 0.05, 0, 1) == (None, "quote")
    with pytest.raises(ValueError):
        monthly_sale(pd.concat([chain, chain]), 40, False, 0.05, 0, 1)


def test_temporal_stability():
    rng = np.random.default_rng(18)
    dates = pd.bdate_range("2023-01-03", periods=380)
    tickers = "SPY QQQ BIL IEF GLD QLD SSO UPRO TQQQ".split()
    hist = pd.DataFrame(100 * np.exp(rng.normal(0, 0.015, (380, 9)).cumsum(axis=0)),
                        index=dates, columns=tickers)
    old = allocation_panel(hist)
    hist.iloc[320:] *= 2
    new = allocation_panel(hist)
    for key, target in old.items():
        pd.testing.assert_frame_equal(target.iloc[:320], new[key].iloc[:320])
