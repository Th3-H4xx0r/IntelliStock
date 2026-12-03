"""get_backtest_summary reads two step arrays, not the whole backtest.

The summary uses backtest_trades and portfolio_value_history. assemble() read
every step row -- decisions, refusals, prices and logs too, and for a finished
run both the live and the final copy of each: bt 903517 is 1.39M rows and
395 MB, 30 s per call in production, where the trades and curve are 96k rows.
"""
from __future__ import annotations

import os

import pytest

import backtest_result_store as brs

requires_pg = pytest.mark.skipif(not os.environ.get("PG_TEST_DSN"),
                                 reason="PG_TEST_DSN not set (run: ./scripts/dev_pg.sh up)")

SUMMARY_KEYS = ("backtest_trades", "portfolio_value_history")


def _doc(bid, status):
    return {
        "id": bid, "backtest_id": bid, "instance_id": "lab", "status": status, "progress": 100,
        "pnl": 12.5, "pnl_percent": 1.25, "timestamp": "2026-08-20T00:00:00", "tickers": ["SPY", "TQQQ"],
        "start_date": "2021-01-04", "end_date": "2021-03-01", "time_elapsed_seconds": 30,
        "portfolio_value_history": [{"timestamp": "t%d" % i, "value": 6000.0 + (i % 7) * 13 - i,
                                     "cash": 10.0, "prices": {"SPY": 400.0 + i}} for i in range(4000)],
        "backtest_trades": [{"ticker": "SPY" if i % 2 else "TQQQ", "action": "buy" if i % 4 < 2 else "sell",
                             "total": 100.0 + i, "price": 10.0, "shares": 1.0, "timestamp": "t%d" % i}
                            for i in range(1500)],
        "backtest_decisions": [{"d": i, "why": "x" * 50} for i in range(3000)],
        "backtest_prices": [{"p": i} for i in range(2000)],
        "logs": ["line %d" % i for i in range(900)],
        "strategy_schema": {"strategies": []},
    }


@pytest.fixture
def seeded(pg_schema):
    from db import schema
    schema.ensure_schema(tables=["BacktestResults", "BacktestSteps", "BacktestProgress", "Instances",
                                 "BacktestInstances", "BrokerageAccounts"])
    brs.write_split(_doc(820001, "finished"), final=True)        # finalized: final rows only are read
    brs.write_split(_doc(820002, "running"), final=False)        # running: live rows, capped
    # A finished run also keeps its live rows (both copies exist in production).
    for kind, key in (("trade", "backtest_trades"), ("pv", "portfolio_value_history")):
        brs.append_steps(820001, kind, _doc(820001, "finished")[key], start_seq=0)
    return pg_schema


@requires_pg
@pytest.mark.parametrize("bid", [820001, 820002])
def test_the_named_arrays_are_exactly_what_the_whole_document_carries(seeded, bid):
    whole = brs.assemble(bid)
    narrow = brs.assemble(bid, keys=SUMMARY_KEYS)
    dropped = {"backtest_decisions", "backtest_refusals", "backtest_prices", "logs"}
    assert narrow == {k: v for k, v in whole.items() if k not in dropped}
    assert list(narrow) == sorted(narrow)
    assert len(narrow["portfolio_value_history"]) == (4000 if bid == 820001 else 3000)  # live rows are capped


@requires_pg
@pytest.mark.parametrize("bid", [820001, 820002])
def test_the_summary_is_unchanged(seeded, bid, monkeypatch):
    import interactive_utils as iu
    iu._SUMMARY_CURVE_CACHE.clear()
    narrow = iu.action_summarize_backtest(None, bid)
    real_assemble = brs.assemble
    monkeypatch.setattr(brs, "assemble", lambda b, keys=None: real_assemble(b))
    monkeypatch.setattr(brs, "assemble_curve", lambda b, whole: real_assemble(b)["portfolio_value_history"])
    monkeypatch.setattr(brs, "final_curve_identity", lambda b: None)
    assert narrow == iu.action_summarize_backtest(None, bid)
    iu._SUMMARY_CURVE_CACHE.clear()


@requires_pg
def test_assemble_field_reads_one_kind(seeded):
    assert brs.assemble_field(820001, "logs") == brs.assemble(820001)["logs"]
    assert brs.assemble_field(820002, "portfolio_value_history") == \
        brs.assemble(820002)["portfolio_value_history"]


def test_a_finalized_kind_reads_only_its_final_rows(monkeypatch):
    """No database: the queries themselves. Live rows are read only for a kind
    with no final rows, and no other kind is read at all."""
    queries = []

    def sql(query, params=()):
        queries.append((" ".join(query.split()), params))
        if "AND final" in query:
            return [{"kind": "pv", "seq": 0, "final": True, "doc": None},
                    {"kind": "pv", "seq": 1, "final": True, "doc": {"value": 1}}]
        return [{"kind": "trade", "seq": 1, "final": False, "doc": {"ticker": "SPY"}}]

    monkeypatch.setattr(brs.store, "sql", sql)
    monkeypatch.setattr(brs.store, "coerce_id", lambda table, value: str(value))
    steps = brs._fetch_steps(7, ("pv", "trade"))
    assert steps == {"trade": ([], [{"ticker": "SPY"}], False), "pv": ([{"value": 1}], [], True)}
    assert [params for _q, params in queries] == [("7", ["trade", "pv"]), ("7", ["trade"])]
    assert "AND NOT final" in queries[1][0]
