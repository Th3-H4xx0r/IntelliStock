"""Cash, causality, exposure and isolation requirements for the ETF study."""
from __future__ import annotations

import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from portfolio_emulator import PortfolioEmulator
from strategies.strategy_etf_allocation import StrategyEtfAllocation
from strategy_etf_allocation import (
    ACTIVE, CONTROLS, EXPLORATORY, SIGNALS, WINDOWED, allocation_weights, etf_universe,
    history_length, needs_rebalance,
)

CFG = {"strategy_etf_allocation_enabled": True, "profile": "guarded_2x"}
STEP = datetime(2026, 6, 2, 14)  # Tuesday, evaluating Monday's completed bar


def completed_days(end=STEP.date() - timedelta(days=1)):
    dates = [end - timedelta(days=i) for i in reversed(range(380))]
    return [{"t": f"{d}T04:00:00Z", "c": 100.0} for d in dates if d.weekday() < 5]


@pytest.fixture
def allocation_tick(monkeypatch):
    monkeypatch.setitem(sys.modules, "broker", SimpleNamespace(mode="backtest"))
    funds = etf_universe("guarded_2x")
    return {"config": dict(CFG), "conditions": {}, "current_time": STEP, "symbols": list(funds),
            "data": {s: completed_days() for s in funds}, "prices": {s: 100 for s in funds},
            "portfolio_emulator": PortfolioEmulator(initial_cash=10000.0),
            "strategy_cache": {}, "time_increment": "86400"}


@pytest.mark.parametrize("profile", ACTIVE + CONTROLS + EXPLORATORY)
def test_exposure_is_capped(profile):
    for slope in (-0.1, 0, 0.1):
        closes = {s: [100 + slope * i for i in range(history_length(profile))] for s in SIGNALS}
        book = allocation_weights(profile, closes)
        assert set(book) <= set(etf_universe(profile))
        assert all(0 < w <= 1 for w in book.values())
        assert math.fsum(book.values()) == pytest.approx(1)


def test_slow_exit():
    closes = {s: [100.0] * 253 for s in SIGNALS}
    closes["SPY"][-1] = 99
    closes["QQQ"][-1] = closes["QQQ"][0] = 98
    assert allocation_weights("slow_2x", closes) == pytest.approx(
        {"GLD": 0.30, "QLD": 0.35, "BIL": 0.35})
    closes["SPY"][0] = 98  # Broken mean alone still allows investment.
    closes["QQQ"][-1], closes["QQQ"][0] = 101, 105
    assert allocation_weights("slow_2x", closes) == pytest.approx(
        {"GLD": 0.30, "QLD": 0.35, "SSO": 0.35})
    closes["SPY"].pop(0)
    with pytest.raises(ValueError, match="253"):
        allocation_weights("slow_2x", closes)


def test_multi_horizon():
    closes = {s: [100.0] * 253 for s in SIGNALS}
    closes["QQQ"][-64] = closes["QQQ"][-127] = 99
    closes["SPY"][-253] = 99
    assert allocation_weights("multi_3x", closes) == pytest.approx(
        {"GLD": 0.30, "TQQQ": 0.7 / 3, "UPRO": 0.35 / 3, "BIL": 0.35})


@pytest.mark.parametrize("profile", ["slow_2x", "multi_2x"])
def test_backtest_followup(allocation_tick, profile):
    tick = allocation_tick
    tick["config"]["profile"] = profile
    for s in tick["symbols"]:
        bars = tick["data"][s][-253:]
        bars[-1]["c"] = 90 if s == "SPY" else 101
        tick["data"][s] = bars + [{"t": "2026-06-02T00:00:00Z", "c": 200.0}]
    out = StrategyEtfAllocation().run_once(**tick)
    assert set(out["_nexus_executable_buys"]) == {"BIL", "QLD", "GLD"}
    tick["strategy_cache"].clear()
    tick["data"]["SPY"].pop(0)
    assert StrategyEtfAllocation().run_once(**tick) == {}


def test_defense_and_release():
    down = [100] * 199 + [99]
    up = [100] * 199 + [101]
    closes = {"SPY": up, "QQQ": down, "IEF": up}
    assert allocation_weights("guarded_2x", closes) == pytest.approx(
        {"GLD": 0.30, "QLD": 0.175, "SSO": 0.35, "IEF": 0.175})
    closes.update(SPY=down, IEF=down)
    assert allocation_weights("guarded_1x", closes) == pytest.approx(
        {"GLD": 0.30, "SPY": 0.175, "QQQ": 0.175, "BIL": 0.35})
    assert allocation_weights("fixed_3x", closes) == {"GLD": 0.30, "UPRO": 0.35, "TQQQ": 0.35}


def test_stress_compounds():
    closes = {"SPY": [105, 95] * 100, "QQQ": [100] * 200, "IEF": [100] * 200}
    assert allocation_weights("guarded_3x", closes) == pytest.approx(
        {"GLD": 0.30, "UPRO": 0.0875, "TQQQ": 0.175, "BIL": 0.4375})
    assert allocation_weights("stack", closes) == pytest.approx(
        {"GLD": 0.25, "UPRO": 0.125, "TQQQ": 0.125, "BIL": 0.50})
    assert allocation_weights("fixed_stack", closes)["IEF"] == 0.25


def test_trigger_boundary():
    assert not needs_rebalance({"SSO": 0.321}, {"SSO": 0.35})
    assert needs_rebalance({"SSO": 0.32}, {"SSO": 0.35})
    assert needs_rebalance({"BIL": 0.03}, {})


@pytest.mark.parametrize("bad", [0, -1, math.inf, math.nan])
def test_bad_input(bad):
    with pytest.raises(ValueError):
        allocation_weights("guarded_2x", {s: [100] * 199 + [bad] for s in SIGNALS})
    with pytest.raises(ValueError):
        etf_universe("unknown")


@pytest.mark.parametrize("overrides", [
    {"mode": "FULL"}, {"mode": "IDLE"}, {"mode": "MONITOR"}, {"mode": "live"},
    {"config": {}}, {"config": {**CFG, "_nexus_is_live_mode": True}},
    {"config": {**CFG, "profile": "unknown"}}, {"time_increment": "900"},
    {"data": None}, {"portfolio_emulator": None}, {"symbols": ["SPY"]},
    {"strategy_cache": None}, {"config": {"strategy_etf_allocation_enabled": "false"}},
])
def test_live_refused(allocation_tick, overrides):
    assert StrategyEtfAllocation().run_once(**{**allocation_tick, **overrides}) == {}
    assert allocation_tick["strategy_cache"] == {}


@pytest.mark.parametrize("flag", ["live", None])
def test_live_always_inert(allocation_tick, monkeypatch, flag):
    monkeypatch.setitem(sys.modules, "broker", SimpleNamespace(mode=flag))
    assert StrategyEtfAllocation().run_once(mode="backtest", **allocation_tick) == {}


def test_broker_contract(allocation_tick):
    code = Path(__file__).parents[1] / "strategies" / "strategy_etf_allocation.py"
    spec = json.loads(code.read_text().splitlines()[0].split(": ", 1)[1])
    assert "".join(x.capitalize() for x in spec["strategy"].split("_")) == StrategyEtfAllocation.__name__
    assert spec["execution_scope"] == "run_once"
    assert StrategyEtfAllocation().run_once(**{**allocation_tick, "config": spec["config"]}) == {}
    out = StrategyEtfAllocation().run_once(**allocation_tick)
    assert set(out["_nexus_executable_buys"]) == {"GLD", "QLD", "SSO"}
    sizes = out["_nexus_position_sizes"]
    assert sizes["SSO"]["buy_cash"] == 3500
    assert 9900 < sum(sizes[s]["buy_cash"] for s in ("GLD", "QLD", "SSO")) < 10000


def test_current_bar_is_invisible(allocation_tick):
    for symbol, bars in allocation_tick["data"].items():
        bars.append({"t": "2026-06-02T04:00:00Z", "c": 1 if symbol == "SPY" else 1000})
    out = StrategyEtfAllocation().run_once(**allocation_tick)
    assert out["_nexus_position_sizes"]["SSO"]["buy_cash"] == 3500
    assert "BIL" not in out


@pytest.mark.parametrize("before, after", [("04", "00"), ("00", "04")])
def test_mixed_daily_stamps(allocation_tick, before, after):
    for symbol, bars in allocation_tick["data"].items():
        for bar in bars:
            bar["t"] = bar["t"].replace("T04:", f"T{before}:")
        bars.append({"t": f"2026-06-02T{after}:00:00Z", "c": 1 if symbol == "SPY" else 100})
    out = StrategyEtfAllocation().run_once(**allocation_tick)
    assert out["_nexus_position_sizes"]["SSO"]["buy_cash"] == 3500
    assert "BIL" not in out


def test_weekly_scope(allocation_tick):
    lane = StrategyEtfAllocation()
    assert lane.run_once(**allocation_tick)
    assert not lane.run_once(**allocation_tick)
    allocation_tick["current_time"] += timedelta(days=1)
    for bars in allocation_tick["data"].values():
        bars.append({"t": "2026-06-02T04:00:00Z", "c": 25})
    assert not lane.run_once(**allocation_tick)


def test_decline_on_invalid_history(allocation_tick):
    tick = allocation_tick
    lane = StrategyEtfAllocation()
    tick["data"]["IEF"].pop(-5)
    assert not lane.run_once(**tick)
    tick["data"]["IEF"] = completed_days()
    tick["data"]["QLD"].pop()
    assert not lane.run_once(**tick)
    tick["data"]["QLD"] = completed_days()
    tick["current_time"] += timedelta(days=10)
    assert not lane.run_once(**tick)


def test_no_stale_marks(allocation_tick):
    allocation_tick["current_time"] = datetime(2026, 6, 8, 14)
    assert not StrategyEtfAllocation().run_once(**allocation_tick)


def test_holiday_week(allocation_tick):
    # Tuesday was the first session following Memorial Day.
    bars = [bar for bar in completed_days(date(2026, 5, 26))
            if not bar["t"].startswith("2026-05-25")]
    allocation_tick["data"] = {s: bars for s in allocation_tick["symbols"]}
    allocation_tick["current_time"] = datetime(2026, 5, 27, 14)
    assert StrategyEtfAllocation().run_once(**allocation_tick)
    # A missing Monday in a normal week cannot masquerade as a holiday.
    bars = [bar for bar in completed_days(date(2026, 6, 2))
            if not bar["t"].startswith("2026-06-01")]
    allocation_tick["data"] = {s: bars for s in allocation_tick["symbols"]}
    allocation_tick["current_time"] = datetime(2026, 6, 3, 14)
    assert not StrategyEtfAllocation().run_once(**allocation_tick)


def test_delayed_orders(allocation_tick, monkeypatch):
    tick = allocation_tick
    lane, emu = StrategyEtfAllocation(), tick["portfolio_emulator"]
    emu.buy("BIL", 99, 100, timestamp=STEP - timedelta(days=3))
    with monkeypatch.context() as patch:
        patch.setattr(emu, "pending_execution_symbols", lambda: ("BIL",))
        assert not lane.run_once(**tick)
    first = lane.run_once(**tick)
    assert first["_nexus_action_intents"] == {"BIL": "etf_sell"}
    assert first["_nexus_position_sizes"]["BIL"]["sell_fraction"] == 1.0
    assert sum(first["_nexus_position_sizes"][s]["buy_cash"]
               for s in first["_nexus_executable_buys"]) <= emu.get_cash()
    emu.sell("BIL", 99, 100, timestamp=STEP)
    tick["current_time"] += timedelta(days=1)
    for bars in tick["data"].values():
        bars.append({"t": "2026-06-02T04:00:00Z", "c": 100})
    second = lane.run_once(**tick)
    assert second["_nexus_sell_enforcement"] == []
    assert set(second["_nexus_executable_buys"]) == {"SSO", "QLD", "GLD"}
    assert sum(second["_nexus_position_sizes"][s]["buy_cash"]
               for s in second["_nexus_executable_buys"]) <= emu.get_buying_power()


def test_residual_exits(allocation_tick):
    allocation_tick["portfolio_emulator"].buy("OTHER", 10, 100, timestamp=STEP)
    assert not StrategyEtfAllocation().run_once(**allocation_tick)


@pytest.mark.parametrize("profile", WINDOWED)
def test_extra_profiles(profile):
    required = history_length(profile)
    p = {s: [100.0] * required for s in SIGNALS}
    book = allocation_weights(profile, p)
    assert set(book) <= set(etf_universe(profile))
    assert all(0 < w <= 1 for w in book.values())
    assert math.fsum(book.values()) == pytest.approx(1)
    assert book == allocation_weights(profile, {s: [999] + p[s] for s in SIGNALS})
    with pytest.raises(ValueError):
        allocation_weights(profile, {**p, "QQQ": p["QQQ"][1:]})


def test_band_retains_state():
    p = {s: [100.0] * 315 for s in SIGNALS}
    p["SPY"][-2:] = [98, 100]
    assert allocation_weights("band_2x", p) == pytest.approx(
        {"GLD": 0.30, "QLD": 0.35, "BIL": 0.35})
    p["SPY"][-1] = 102
    assert "SSO" in allocation_weights("band_2x", p)


def test_smooth_weights():
    p = {s: [100.0] * 272 for s in SIGNALS}
    p["SPY"][-10:] = [90] * 10
    assert allocation_weights("smooth_2x", p) == pytest.approx(
        {"GLD": 0.30, "QLD": 0.35, "SSO": 0.175, "BIL": 0.175})
    assert allocation_weights("barbell_2x", p) == pytest.approx(
        {"SPY": 0.175, "QLD": 0.45, "BIL": 0.375})
    assert allocation_weights("reserve_2x", p) == pytest.approx(
        {"GLD": 0.20, "QLD": 0.30, "BIL": 0.50})


@pytest.mark.parametrize("profile", WINDOWED)
def test_extra_rules_do_not_run_in_live_mode(profile, monkeypatch):
    monkeypatch.setitem(sys.modules, "broker", SimpleNamespace(mode="live"))
    config = {**CFG, "profile": profile}
    response = StrategyEtfAllocation().run_once(
        etf_universe(profile), {}, STEP, config, {}, mode=None, time_increment=86400,
        data={}, portfolio_emulator=object(), strategy_cache={},
    )
    assert response == {}
