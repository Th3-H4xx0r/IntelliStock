"""Black-box checks for the offline daily ETF ledger audit."""
from copy import deepcopy

import numpy as np
import pandas as pd
import pytest

from audit import check_daily_replay, read_reference
from study import etf_universe


def _fixture_ledger():
    dates = ["2024-07-01", "2024-07-02", "2024-07-03", "2024-07-05"]
    funds = list(etf_universe("slow_2x"))
    summary = {
        "id": 7, "status": "finished", "granularity": "86400",
        "initial_cash": 1000, "start_date": dates[0], "end_date": dates[-1],
        "strategy_schema": {"strategies": [{"strategy": "strategy_etf_allocation",
            "config": {"profile": "slow_2x", "strategy_etf_allocation_enabled": True}}]},
        "tickers": funds, "portfolio_end_value": 999.90, "total_trades": 1,
        "pnl_percent": -0.01, "risk_metrics": {"max_drawdown_pct": 0.0001},
    }
    graph = {
        "id": 7,
        "backtest_prices": [{"symbol": s, "timestamp": day + "T04:00:00Z", "close": 100.0}
                            for s in funds for day in dates],
        "backtest_trades": [{"ticker": "GLD", "action": "buy", "price": 100.08,
            "total": 100.10, "shares": 1.0, "fees": 0.02, "slippage_cost": 0.01,
            "spread_cost": 0.07, "timestamp": "2024-07-03T17:00:00Z", "cash_after": 899.90}],
        "portfolio_value_history": [
            {"value": 1000.0 if k < 3 else 999.90, "timestamp": d + "T12:00:00",
             "cash": 1000.0 if k < 3 else 899.90, "prices": {s: 100.0 for s in funds},
             "positions_snapshot": {} if k < 3 else {"GLD": 1.0}}
            for k, d in enumerate(dates)],
    }
    return summary, graph, pd.DataFrame(100.0, index=pd.to_datetime(dates), columns=funds)


def test_valid_delayed_daily_replay():
    summary, graph, prices = _fixture_ledger()
    result = check_daily_replay(summary, graph, prices)
    assert result["sessions"] == 4
    assert result["first_fill"] == "2024-07-03"
    assert result["cost_bps"] == pytest.approx(10.0)
    assert result["native_total"] == pytest.approx(-0.0001)
    assert result["last_mark_session"] == "2024-07-03"
    assert result["last_session"] == "2024-07-05"
    assert abs(result["implicit_income"]) < 1e-7
    assert prices.iloc[0, 0] == 100


def test_no_trades_is_not_a_valid_run():
    summary, graph, prices = _fixture_ledger()
    graph["backtest_trades"] = []
    summary["total_trades"] = 0
    with pytest.raises(ValueError, match="fills"):
        check_daily_replay(summary, graph, prices)


@pytest.mark.parametrize("defect", ["short", "duplicate", "null", "nan", "split", "no_symbol", "gap"])
def test_coverage_failures(defect):
    summary, graph, prices = _fixture_ledger()
    bars = graph["backtest_prices"]
    if defect == "short":
        bars.pop()
    elif defect == "duplicate":
        bars.append(deepcopy(bars[0]))
    elif defect == "null":
        bars[0]["close"] = None
    elif defect == "nan":
        bars[0]["close"] = np.nan
    elif defect == "split":
        bars[0]["close"] /= 8
    elif defect == "no_symbol":
        summary["tickers"].remove("SPY")
    else:
        graph["portfolio_value_history"].pop(0)
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, prices)


@pytest.mark.parametrize("field", ["total", "fees", "spread_cost", "shares", "cash_after", "action", "ticker"])
def test_cost_and_quantity_mismatch(field):
    summary, graph, prices = _fixture_ledger()
    graph["backtest_trades"][0][field] = -123
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, prices)


@pytest.mark.parametrize("time", ["2024-07-04T20:00:00Z", "2024-07-03T20:00:00Z", "2024-07-02T17:00:00Z"])
def test_fill_time_and_session(time):
    summary, graph, prices = _fixture_ledger()
    graph["backtest_trades"][0]["timestamp"] = time
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, prices)


@pytest.mark.parametrize("field,value", [("id", 5), ("status", "stopped"), ("granularity", "900"),
                                         ("pnl_percent", 2), ("portfolio_end_value", 850),
                                         ("initial_cash", 0), ("total_trades", 2)])
def test_rejects_wrong_metadata(field, value):
    summary, graph, prices = _fixture_ledger()
    summary[field] = value
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, prices)


def test_ledger_late_start():
    summary, graph, prices = _fixture_ledger()
    graph["backtest_trades"][0]["timestamp"] = "2024-07-05T20:00:00Z"
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, prices)


def test_check_reference_calendar(tmp_path):
    summary, graph, prices = _fixture_ledger()
    for col in prices:
        prices[col].to_frame("Close").to_csv(tmp_path / f"{col}.csv")
    ref = read_reference(summary, tmp_path)
    pd.testing.assert_frame_equal(ref, prices, check_freq=False)
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, ref.iloc[1:])
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, ref.drop(columns="BIL"))
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, ref*0)
    with pytest.raises(ValueError):
        check_daily_replay(summary, graph, pd.concat([ref, ref.tail(1)]))


def test_off_session_marks_are_separate():
    summary, graph, prices = _fixture_ledger()
    graph["backtest_prices"].append({"symbol": "SPY", "timestamp": "2024-07-04T12:00:00Z", "close": 100})
    result = check_daily_replay(summary, graph, prices)
    assert result["off_session_rows"] == 1
    assert result["sessions"] == 4
