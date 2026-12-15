"""The weekly ETF allocation lane on an Alpaca PAPER account.

Real money is always refused, the lane sizes off its own positions only, and
the broker registration counts only for a verified paper document.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import strategies.strategy_etf_allocation as lane  # noqa: E402
import strategy_etf_allocation_live as live  # noqa: E402
from live_risk_state import RiskLimits  # noqa: E402
from strategy_etf_allocation import etf_universe  # noqa: E402
from swing_broker_harness import extract, module_assign  # noqa: E402

IID = "etf-slow2x-paper"
UNIVERSE = etf_universe("slow_2x")
CFG = {"strategy_etf_allocation_enabled": True, "profile": "slow_2x",
       "strategy_etf_allocation_paper_live_enabled": True}
TUESDAY_1000 = datetime(2026, 6, 2, 14)  # 10:00 New York, after Monday's close
PAPER_ROW = {"id": "b1", "brokerage_type": "alpaca", "alpaca_paper": True,
             "alpaca_base_url": "https://paper-api.alpaca.markets",
             "alpaca_account_number": "PA0000000000"}


def daily_bars(last=None, end=TUESDAY_1000.date()):
    """Weekday bars through today. The lane must ignore today's forming bar."""
    days = [end - timedelta(days=i) for i in reversed(range(420))]
    bars = [{"t": f"{d}T04:00:00Z", "c": 100.0} for d in days if d.weekday() < 5]
    if last is not None:
        bars[-2] = {**bars[-2], "c": last}  # the last COMPLETED session
    return bars


class Adapter:
    _paper = True
    _instance_id = IID

    def __init__(self, cash=9000.0, positions=None, ordered=()):
        self.cash, self.positions, self.ordered = cash, dict(positions or {}), set(ordered)

    def get_cash(self):
        return self.cash

    def get_positions(self):
        return dict(self.positions)

    def get_portfolio_value(self, prices=None):
        raise AssertionError("the lane must not size off account-wide value")

    def ordered_today(self, symbol, side):
        return (symbol, side) in self.ordered


@pytest.fixture
def world(monkeypatch):
    rows = {"Instances": {IID: {"id": IID, "brokerage_id": "b1"}},
            "BrokerageAccounts": {"b1": dict(PAPER_ROW)}}
    bars = {s: daily_bars() for s in UNIVERSE}
    calls = []

    def fetch(symbols, start, end, key, secret, timeframe=None, db_conn=None, feed=None):
        calls.append((tuple(symbols), timeframe, db_conn))
        return {s: bars[s] for s in symbols}

    broker = SimpleNamespace(mode="live", instance_id=IID, live_broker_paper=True,
                             fetch_alpaca_historical_bars=fetch)
    monkeypatch.setitem(sys.modules, "broker", broker)
    monkeypatch.setattr(lane, "_store_lookup", lambda table, key: rows[table].get(key))
    monkeypatch.setattr(lane, "_log", lambda *a, **k: None)
    state = SimpleNamespace(rows=rows, bars=bars, calls=calls, broker=broker,
                            adapter=Adapter(), cache={})

    def tick(when=TUESDAY_1000, mode="FULL", config=None, **overrides):
        args = {"symbols": list(UNIVERSE), "prices": {s: 100.0 for s in UNIVERSE},
                "current_time": when, "config": dict(CFG if config is None else config),
                "conditions": {}, "data": None, "portfolio_emulator": state.adapter,
                "strategy_cache": state.cache, "time_increment": None, "mode": mode}
        return lane.StrategyEtfAllocation().run_once(**{**args, **overrides})

    state.tick = tick
    return state


def buys(payload):
    return {s: v["buy_cash"] for s, v in payload.get("_nexus_position_sizes", {}).items()
            if isinstance(v, dict) and "buy_cash" in v}


# ── pure pieces ───────────────────────────────────────────────────────────

def test_an_empty_lane_seeds_once_and_never_above_the_cap_or_the_cash():
    assert live.lane_nav({}, {}, 9000.0, CFG, UNIVERSE) == (6000.0, {}, False)
    assert live.lane_nav({}, {}, 2500.0, CFG, UNIVERSE)[0] == 2500.0
    assert live.lane_nav({}, {}, -40.0, CFG, UNIVERSE)[0] == 0.0


def test_a_lane_that_holds_anything_is_worth_only_what_it_holds():
    nav, held, seeded = live.lane_nav({"SSO": 20, "GLD": 10, "AAPL": 99},
                                      {"SSO": 100.0, "GLD": 200.0}, 50000.0, CFG, UNIVERSE)
    assert (nav, held, seeded) == (4000.0, {"SSO": 2000.0, "GLD": 2000.0}, True)


@pytest.mark.parametrize("positions, prices", [
    ({"SSO": 5}, {}), ({"SSO": 5}, {"SSO": 0}), ({"SSO": -1}, {"SSO": 100}),
    ({"SSO": float("nan")}, {"SSO": 100}),
])
def test_an_unpriced_or_invalid_holding_refuses(positions, prices):
    assert live.lane_nav(positions, prices, 9000.0, CFG, UNIVERSE)[0] is None


def test_the_plan_never_buys_more_than_it_sells_once_seeded():
    held = {"SSO": 2100.0, "QLD": 2100.0, "GLD": 1800.0}
    sells, wanted = live.rebalance_plan({"QLD": 0.35, "GLD": 0.30, "BIL": 0.35}, 6000.0, held, CFG)
    assert sells == {"SSO": 1.0}
    assert wanted == {"BIL": pytest.approx(2100 * 0.994)}
    assert sum(wanted.values()) <= 2100.0


def test_buys_wait_for_their_funding_sale_then_scale_to_the_cash():
    wanted = {"BIL": 2087.4}
    assert live.buy_stage(wanted, 100.0, CFG, final=False)[0] == {}
    assert live.buy_stage(wanted, 2070.0, CFG, final=False)[0] == {"BIL": 2070.0}
    assert live.buy_stage(wanted, 90000.0, CFG, final=False)[0] == {"BIL": 2087.4}
    assert live.buy_stage(wanted, 500.0, CFG, final=True)[0] == {"BIL": 500.0}
    assert live.buy_stage(wanted, 3.0, CFG, final=True)[0] == {}


@pytest.mark.parametrize("minute, inside", [(599, False), (600, True), (940, True), (941, False)])
def test_the_window(minute, inside):
    assert (live.window_refusal(CFG, minute) == "") is inside


def test_only_slow_2x_may_ask_for_paper_live():
    spec = {"strategy": "strategy_etf_allocation", "config": dict(CFG)}
    assert live.paper_live_config([spec])["profile"] == "slow_2x"
    for change in ({"profile": "slow_3x"}, {"profile": "guarded_2x"},
                   {"strategy_etf_allocation_enabled": False},
                   {"strategy_etf_allocation_paper_live_enabled": False}):
        assert live.paper_live_config([{**spec, "config": {**CFG, **change}}]) is None
    assert live.paper_live_config([{"strategy": "strategy_lab", "config": dict(CFG)}]) is None


# ── the live tick ─────────────────────────────────────────────────────────

def test_the_first_tuesday_tick_seeds_the_frozen_mix_within_the_cap(world):
    payload = world.tick()
    assert buys(payload) == {"SSO": pytest.approx(2087.4), "QLD": pytest.approx(2087.4),
                             "GLD": pytest.approx(1789.2)}
    assert sum(buys(payload).values()) <= 6000.0
    assert payload["_nexus_sell_enforcement"] == []
    assert world.calls == [(UNIVERSE, "1Day", None)]
    assert world.tick(when=TUESDAY_1000 + timedelta(minutes=20)) == {}  # done for the day


def test_a_small_account_seeds_only_its_cash(world):
    world.adapter.cash = 1000.0
    assert sum(buys(world.tick()).values()) == pytest.approx(1000 * 0.994)


@pytest.mark.parametrize("when", [
    datetime(2026, 6, 1, 14),      # Monday: the week's first close is not in yet
    datetime(2026, 6, 3, 14),      # Wednesday
    datetime(2026, 6, 2, 13, 40),  # Tuesday 09:40, before the window
    datetime(2026, 6, 2, 20),      # Tuesday 16:00
])
def test_no_trade_outside_the_weekly_slot(world, when):
    assert world.tick(when=when) == {}


@pytest.mark.parametrize("mode", ["IDLE", None, "backtest", "live"])
def test_only_refreshed_scheduler_ticks_trade(world, mode):
    assert world.tick(mode=mode) == {}
    assert world.cache == {}


@pytest.mark.parametrize("change", [
    {"alpaca_paper": False}, {"alpaca_paper": None}, {"brokerage_type": "robinhood"},
    {"alpaca_base_url": "https://api.alpaca.markets"}, {"alpaca_account_number": "123456789"},
])
def test_a_real_money_or_unclassified_account_is_refused(world, change):
    world.rows["BrokerageAccounts"]["b1"].update(change)
    assert world.tick() == {}
    assert world.calls == []
    assert "REFUSING" in world.cache[lane._LIVE]["note"]


def test_every_other_proof_of_paper_must_hold(world):
    world.adapter._paper = False
    assert world.tick() == {}
    world.adapter._paper = True
    world.broker.live_broker_paper = None
    assert world.tick() == {}
    world.broker.live_broker_paper = True
    world.adapter._instance_id = "alpaca-main"
    assert world.tick() == {}
    world.adapter._instance_id = IID
    world.broker.mode = "backtest"
    assert world.tick() == {}
    world.broker.mode = "live"
    assert world.tick(portfolio_emulator=None) == {}
    assert world.calls == []
    assert buys(world.tick())  # and with every proof restored it trades


@pytest.mark.parametrize("change", [
    {"strategy_etf_allocation_paper_live_enabled": False},
    {"strategy_etf_allocation_paper_live_enabled": "no"},
    {"profile": "slow_3x"}, {"profile": "fixed_3x"}, {"_nexus_is_live_mode": True},
    {"strategy_etf_allocation_enabled": False},
])
def test_the_flag_and_the_profile_gate_the_lane(world, change):
    assert world.tick(config={**CFG, **change}) == {}
    assert world.calls == []


def test_missing_instance_stocks_or_stale_history_send_nothing(world):
    assert world.tick(symbols=["SPY", "QQQ"]) == {}
    for symbol in UNIVERSE:
        world.bars[symbol] = world.bars[symbol][:-2]  # Monday's close is missing
    assert world.tick() == {}
    assert world.cache[lane._LIVE]["done"] is False


def test_a_rotation_sells_first_and_buys_only_what_it_sold(world):
    world.bars["SPY"] = daily_bars(last=99.0)  # below its average and its year-ago close
    world.adapter = Adapter(cash=50000.0, positions={"SSO": 21, "QLD": 21, "GLD": 18})
    first = world.tick()
    assert first["_nexus_sell_enforcement"] == ["SSO"]
    assert first["_nexus_position_sizes"]["SSO"] == {"sell_fraction": 1.0}
    assert buys(first) == {}
    world.adapter.positions.pop("SSO")
    world.adapter.ordered.add(("SSO", "sell"))
    second = world.tick(when=TUESDAY_1000 + timedelta(minutes=20))
    assert buys(second) == {"BIL": pytest.approx(2100 * 0.994)}  # not the 50,000 of spare cash
    assert world.tick(when=TUESDAY_1000 + timedelta(minutes=40)) == {}
    assert len(world.calls) == 1


def test_buys_wait_until_the_sale_has_funded_them(world):
    world.bars["SPY"] = daily_bars(last=99.0)
    world.adapter = Adapter(cash=0.0, positions={"SSO": 21, "QLD": 21, "GLD": 18})
    assert world.tick()["_nexus_sell_enforcement"] == ["SSO"]
    world.adapter.positions.pop("SSO")
    assert world.tick(when=TUESDAY_1000 + timedelta(minutes=20)) == {}
    world.adapter.cash = 2095.0
    assert buys(world.tick(when=TUESDAY_1000 + timedelta(minutes=40))) == {"BIL": 2087.4}


def test_a_book_inside_the_band_is_left_alone(world):
    world.adapter = Adapter(cash=50000.0, positions={"SSO": 21.5, "QLD": 20.5, "GLD": 18})
    assert world.tick() == {}
    assert world.cache[lane._LIVE]["done"] is True


def test_a_restart_cannot_repeat_an_order(world):
    assert buys(world.tick())
    world.cache.clear()  # the process restarted and lost its state
    world.adapter = Adapter(cash=3000.0, positions={"SSO": 20.874, "QLD": 20.874},
                            ordered={("SSO", "buy"), ("QLD", "buy")})
    again = world.tick(when=TUESDAY_1000 + timedelta(minutes=20))
    assert set(buys(again)) <= {"GLD"}
    assert sum(buys(again).values()) <= 0.30 * 4174.8 + 0.01


def test_a_failed_bar_fetch_is_a_skipped_tick(world):
    def boom(*args, **kwargs):
        raise RuntimeError("401")
    world.broker.fetch_alpaca_historical_bars = boom
    assert world.tick() == {}
    assert world.cache[lane._LIVE]["done"] is False


# ── broker.py registration ────────────────────────────────────────────────

PAPER_DOC = [{"strategy": "strategy_etf_allocation", "config": {**live.DEFAULTS, **CFG}}]
BACKTEST_DOC = [{"strategy": "strategy_etf_allocation",
                 "config": {"strategy_etf_allocation_enabled": True, "profile": "slow_2x",
                            "honour_single_position_cap": True,
                            "broker_max_single_position_pct": 1}}]
EB_DOC_200 = [{"strategy": "strategy_eb",
               "config": {"strategy_eb_enabled": True, "honour_single_position_cap": True,
                          "broker_max_single_position_pct": 0.95}}]


def _limits(**globals_):
    names = {"mode": "live", "MODE_LIVE": "live", "live_broker_type": "alpaca",
             "live_broker_paper": True, **globals_}
    return extract(("_strategy_eb_risk_limits", "_strategy_eb_single_position_pct", "_truthy",
                    "_merged_strategy_settings", "_strategy_etf_allocation_paper_live_cfg",
                    "_strategy_etf_allocation_paper_live_verified"),
                   assigns=("_LANE_ENABLE_FLAGS",),
                   namespace={"_log": lambda *a, **k: None, "_live_risk_limits_last_reason": "",
                              "_core_sleeve_cfg_raw": lambda specs: {}, **names})


def test_the_lane_is_registered_under_its_paper_flag_only():
    flags = module_assign("_LANE_ENABLE_FLAGS")
    assert (flags["strategy_etf_allocation"] == flags["strategyetfallocation"]
            == live.LIVE_FLAG)


def test_the_verified_paper_document_gets_its_envelope_and_cap():
    ns = _limits()
    assert ns["_strategy_eb_risk_limits"](PAPER_DOC) == RiskLimits(
        max_order_fraction=1.0, max_symbol_fraction=1.0, max_leveraged_fraction=1.0,
        soft=0.35, hard=0.50, kill=0.60)
    assert ns["_strategy_eb_single_position_pct"](PAPER_DOC) == 1.0


@pytest.mark.parametrize("globals_", [
    {"live_broker_paper": False}, {"live_broker_paper": None}, {"live_broker_type": "robinhood"},
    {"mode": "backtest"},
])
def test_a_real_money_or_backtest_broker_keeps_its_limits(globals_):
    ns = _limits(**globals_)
    assert ns["_strategy_eb_risk_limits"](PAPER_DOC) is None
    assert ns["_strategy_eb_single_position_pct"](PAPER_DOC) is None


@pytest.mark.parametrize("doc", [
    BACKTEST_DOC,
    [{"strategy": "strategy_etf_allocation", "config": {**live.DEFAULTS, **CFG, "profile": "slow_3x"}}],
    [{"strategy": "strategy_etf_allocation",
      "config": {**live.DEFAULTS, **CFG, "strategy_etf_allocation_enabled": False}}],
])
def test_other_etf_documents_are_untouched_even_on_paper(doc):
    ns = _limits()
    assert ns["_strategy_eb_risk_limits"](doc) is None
    assert ns["_strategy_eb_single_position_pct"](doc) is None


def test_the_eb_document_is_unchanged_by_an_etf_sibling():
    ns = _limits(live_broker_paper=False)
    alone = ns["_strategy_eb_risk_limits"](EB_DOC_200)
    assert alone is not None
    assert ns["_strategy_eb_risk_limits"](EB_DOC_200 + PAPER_DOC) == alone
    assert ns["_strategy_eb_single_position_pct"](EB_DOC_200 + PAPER_DOC) == 0.95


def test_functions_lifted_without_the_check_read_unregistered():
    ns = extract(("_strategy_eb_single_position_pct", "_truthy", "_merged_strategy_settings"),
                 assigns=("_LANE_ENABLE_FLAGS",),
                 namespace={"_log": lambda *a, **k: None, "_core_sleeve_cfg_raw": lambda specs: {}})
    assert ns["_strategy_eb_single_position_pct"](PAPER_DOC) is None
