import numpy as np
import pandas as pd
import pytest

from cash_audit import prefunded_replay


def test_prefunded_orders():
    idx = pd.bdate_range("2024-01-05", periods=12)
    w = pd.DataFrame({"a": [1] * 6 + [0] * 6, "b": [0] * 6 + [1] * 6}, index=idx)
    price = w * 0. + 20
    nav, orders = prefunded_replay(w, price, price, price / 20, np.arange(len(w)) + 2, [], 600)
    assert [x["side"] for x in orders] == ["buy", "sell", "buy"]
    assert [x["decision"] for x in orders] == [idx[1], idx[6], idx[9]]
    assert all(o["filled"] > o["decision"] for o in orders)
    assert nav.unsettled.iloc[7] > 590 and nav.cash.iloc[8] < 1
    assert nav.cash.min() >= 0
    assert np.allclose(nav.nav, nav.cash + nav.unsettled + nav.holdings)
    assert nav.nav.iloc[-1] == pytest.approx(600 - nav.regulatory.sum() - nav.friction.sum())


def test_split_conversion():
    idx = pd.bdate_range("2024-01-05", periods=9)
    w = pd.DataFrame({"a": [1] * 6 + [0] * 3}, index=idx)
    p = w * 0 + 10
    factors = pd.DataFrame({"a": [2] * 4 + [1] * 5}, index=idx)
    nav, trades = prefunded_replay(w, p, p, factors, np.arange(9) + 1, [], 1200, bps=0)
    assert trades[1]["quantity"] == pytest.approx(2 * trades[0]["quantity"])
    assert nav.nav.iloc[3] == nav.nav.iloc[4]
    assert trades[1]["taf"] == 3


def test_causal_tape():
    idx = pd.bdate_range("2020-06-05", periods=30)
    price = pd.DataFrame({"a": np.arange(30) + 80., "b": np.arange(30) + 90.}, index=idx)
    w = price * 0. + .5
    calendar = np.arange(len(w)) + 2
    a, first = prefunded_replay(w, price, price, price / price, calendar, [], 1000)
    other = price.copy()
    other.iloc[2:, 0] *= 4
    b, second = prefunded_replay(w, other, other, price / price, calendar, [], 1000)
    pd.testing.assert_frame_equal(a.iloc[:2], b.iloc[:2])
    assert [o["size"] for o in first[:2]] == [o["size"] for o in second[:2]]
    assert second[0]["quantity"] == pytest.approx(first[0]["quantity"] / 4)


def test_dividend_release():
    idx = pd.bdate_range("2020-06-05", periods=10)
    w = pd.DataFrame({"a": np.ones(10)}, index=idx)
    p = w * 5
    a, orders = prefunded_replay(w, p, p, w, np.arange(10) + 1,
                                 [(1, 4, 0, 10), (2, 6, 0, 1)], 100, bps=0, passive=True)
    assert a.dividends.iloc[4] == 0
    assert a.dividends.iloc[6] == 20
    assert a.unsettled.iloc[5] == 20
    assert orders[1]["decision"] == idx[6] and orders[1]["filled"] == idx[7]


def test_invalid_tape():
    w = pd.DataFrame({"a": np.ones(4)}, index=pd.bdate_range("2024-05-01", periods=4))
    for weight, prices, releases in [(w * 1.1, w, np.arange(4) + 1),
                                       (w, w * 0, np.arange(4) + 1), (w, w, np.arange(4))]:
        with pytest.raises(ValueError):
            prefunded_replay(weight, prices, w, w, releases, [], 100)


def test_open_gap():
    w = pd.DataFrame({"a": np.ones(12)}, index=pd.bdate_range("2024-02-02", periods=12))
    p = w * 10
    p.iloc[2] *= 10
    a, orders = prefunded_replay(w, p, p, w, np.arange(12) + 2, [], 100)
    assert orders[0]["quantity"] < 1
    assert a.cash.min() >= 0
    b, delayed = prefunded_replay(w, p, p, w, np.arange(12) + 2, [], 100, delay=2)
    assert orders[0]["size"] == delayed[0]["size"]
    assert b.fills.iloc[2] == 0 and b.fills.iloc[3] == 1
