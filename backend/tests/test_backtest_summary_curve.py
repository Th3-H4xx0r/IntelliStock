"""get_backtest_summary reads its equity curve as values, whole only where it
shows points, and keeps a finalized curve's figures.

The summary walks every value of the curve (drawdown, volatility, high, low)
but shows 512 points of it. bt 903517's curve is 92k points of ~300 bytes, each
carrying its prices and a positions snapshot: decoding all of them was most of
the 1.8 s the summary took in production after the step-kind narrowing.

Parity: every case is summarized twice, once as before (the whole curve from
assemble(), no cache) and once as now, and the two answers must serialize to
the same bytes.
"""
from __future__ import annotations

import json
import os

import pytest

import backtest_result_store as brs
import interactive_utils as iu
from backtest_risk_metrics import EQUITY_CURVE_POINTS, downsample, downsample_indices

requires_pg = pytest.mark.skipif(not os.environ.get("PG_TEST_DSN"),
                                 reason="PG_TEST_DSN not set (run: ./scripts/dev_pg.sh up)")


def _point(i, **over):
    point = {"timestamp": "2021-01-04T14:%02d:00" % (i % 60), "value": 6000.0 + ((i * 37) % 101) - i * 0.25,
             "cash": 12.5, "prices": {"SPY": 400.0 + i, "TQQQ": 50.0 + i / 7},
             "positions_snapshot": {"SPY": {"qty": 3, "avg": 399.5}}}
    point.update(over)
    return point


def _trades(n):
    return [{"ticker": ("SPY", "TQQQ", "BTC/USD")[i % 3], "action": "buy" if i % 4 < 2 else "sell",
             "total": 100.0 + i, "price": 10.0, "shares": 1.0, "timestamp": "t%d" % i} for i in range(n)]


def _doc(bid, status, curve, trades=None):
    return {"id": bid, "backtest_id": bid, "instance_id": "lab", "status": status, "progress": 100,
            "pnl": 12.5, "pnl_percent": 1.25, "timestamp": "2026-08-20T00:00:00", "tickers": ["SPY", "TQQQ"],
            "start_date": "2021-01-04", "end_date": "2021-03-01", "time_elapsed_seconds": 30,
            "portfolio_value_history": curve, "backtest_trades": _trades(60) if trades is None else trades,
            "backtest_decisions": [{"d": i} for i in range(50)], "logs": ["line"],
            "strategy_schema": {"strategies": [{"config": {"residual_sleeve_enabled": True}}]}}


ODD = [_point(i) for i in range(1300)]
ODD[5] = {k: v for k, v in _point(5).items() if k != "value"}      # no value
ODD[6] = _point(6, value=None)
ODD[7] = _point(7, value="6001.5")                                 # a string
ODD[8] = _point(8, value=6002)                                     # an int
ODD[9] = _point(9, value=0)
ODD[10] = _point(10, value=-3.5)
ODD[11] = _point(11, value=True)
ODD[-1] = _point(1299, value=7000)                                 # an int end value

CASES = {
    830001: ("finished", [_point(i) for i in range(4000)], True),   # > 512 points, both copies
    830002: ("running", [_point(i) for i in range(4000)], False),   # live rows, downsampled to 3000
    830003: ("finished", [_point(i) for i in range(100)], True),    # all points shown
    830004: ("finished", ODD, True),
    830005: ("stopped", [], True),                                  # finalized with nothing in it
    830006: ("running", [], False),                                 # nothing written yet
    830007: ("finished", [_point(i) for i in range(513)], True),    # one past the shown count
}


@pytest.fixture
def seeded(pg_schema):
    from db import schema
    schema.ensure_schema(tables=["BacktestResults", "BacktestSteps", "BacktestProgress", "Instances",
                                 "BacktestInstances", "BrokerageAccounts"])
    for bid, (status, curve, final) in CASES.items():
        doc = _doc(bid, status, curve)
        brs.write_split(doc, final=final)
        if final:   # a finished run keeps its live copy too
            brs.append_steps(bid, "pv", curve, start_seq=0)
    iu._SUMMARY_CURVE_CACHE.clear()
    yield pg_schema
    iu._SUMMARY_CURVE_CACHE.clear()


def _as_before(monkeypatch, bid):
    """The summary as it was: the whole curve, nothing cached."""
    with monkeypatch.context() as m:
        m.setattr(brs, "assemble_curve", lambda b, whole: brs.assemble(b)["portfolio_value_history"])
        m.setattr(brs, "final_curve_identity", lambda b: None)
        return iu.action_summarize_backtest(None, bid)


@requires_pg
@pytest.mark.parametrize("bid", sorted(CASES))
def test_the_summary_is_byte_identical(seeded, monkeypatch, bid):
    before = json.dumps(_as_before(monkeypatch, bid))
    assert json.dumps(iu.action_summarize_backtest(None, bid)) == before      # read
    assert json.dumps(iu.action_summarize_backtest(None, bid)) == before      # cached, when finalized


@requires_pg
@pytest.mark.parametrize("bid", sorted(CASES))
def test_the_curve_is_the_whole_curve_where_it_is_shown(seeded, bid):
    whole = brs.assemble(bid)["portfolio_value_history"]
    positions = set()
    curve = brs.assemble_curve(bid, lambda n: positions.update(downsample_indices(n)) or sorted(positions))
    assert len(curve) == len(whole)
    for index, (light, full) in enumerate(zip(curve, whole)):
        if index in positions:
            assert light == full
        else:
            assert light == {"value": full.get("value")}
    assert downsample(curve) == downsample(whole)


@requires_pg
@pytest.mark.parametrize("curve, error", [
    ([_point(0), 7, None, _point(3)], AttributeError),        # a point that is not an object
    ([_point(0), _point(1, value={"nested": 1})], TypeError),  # a value that is not a number
])
def test_a_curve_the_summary_could_not_read_fails_as_it_did(seeded, monkeypatch, curve, error):
    brs.finalize_steps(830003, "pv", curve)
    with pytest.raises(error):
        _as_before(monkeypatch, 830003)
    iu._SUMMARY_CURVE_CACHE.clear()
    with pytest.raises(error):
        iu.action_summarize_backtest(None, 830003)
    assert brs.assemble_curve(830003, lambda n: range(n)) == curve


@requires_pg
def test_only_a_finalized_curve_is_kept(seeded, monkeypatch):
    reads = []
    real = brs.assemble_curve
    monkeypatch.setattr(brs, "assemble_curve", lambda b, whole: reads.append(b) or real(b, whole))
    for _ in range(3):
        iu.action_summarize_backtest(None, 830001)
        iu.action_summarize_backtest(None, 830002)
    assert reads.count(830001) == 1          # finished: read once
    assert reads.count(830002) == 3          # running: read every time
    assert brs.final_curve_identity(830002) is None


@requires_pg
def test_a_rewritten_final_curve_is_read_again(seeded):
    first = iu.action_summarize_backtest(None, 830003)
    identity = brs.final_curve_identity(830003)
    brs.finalize_steps(830003, "pv", [_point(i, value=9000.0 + i) for i in range(100)])
    assert brs.final_curve_identity(830003) != identity
    second = iu.action_summarize_backtest(None, 830003)
    assert first["portfolio_start_value"] != second["portfolio_start_value"] == 9000.0
    assert second["risk_metrics"]["equity_curve"][-1]["value"] == 9099.0


@requires_pg
def test_entries_landing_under_one_marker_change_the_identity(seeded):
    from db import store
    store.sql('DELETE FROM "BacktestSteps" WHERE backtest_id = %s AND kind = %s AND final AND seq > 0',
              (brs._bid(830001), "pv"))
    marker_only = brs.final_curve_identity(830001)
    assert marker_only[1] == 0
    assert iu.action_summarize_backtest(None, 830001)["portfolio_start_value"] is None
    brs.append_steps(830001, "pv", [_point(i) for i in range(10)], start_seq=0, final=True)
    landed = brs.final_curve_identity(830001)
    assert landed[0] == marker_only[0] and landed[1] == 10
    assert iu.action_summarize_backtest(None, 830001)["portfolio_start_value"] == _point(0)["value"]


def _downsample_as_it_was(history, max_points=512):
    points = [p for p in (history or []) if isinstance(p, dict)]
    if max_points <= 0 or len(points) <= max_points:
        return list(points)
    stride = len(points) / float(max_points)
    picked = [points[min(len(points) - 1, int(i * stride))] for i in range(max_points)]
    if picked[0] is not points[0]:
        picked[0] = points[0]
    if picked[-1] is not points[-1]:
        picked[-1] = points[-1]
    return picked


@pytest.mark.parametrize("count", [0, 1, 2, 511, 512, 513, 1000, 1023, 1024, 4097, 92384])
@pytest.mark.parametrize("max_points", [0, 1, 2, 3, EQUITY_CURVE_POINTS])
def test_downsample_indices_pick_what_downsample_picked(count, max_points):
    history = [{"i": i} for i in range(count)]
    assert downsample(history, max_points) == _downsample_as_it_was(history, max_points)
    assert [history[i] for i in downsample_indices(count, max_points)] == \
        _downsample_as_it_was(history, max_points)
