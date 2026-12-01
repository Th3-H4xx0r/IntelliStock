"""Wrapper tests for Strategy Lab: the broker contract, the backtest-only
guard, slot dedupe, and order sizing."""
import json
import os
import re
import sys
import types
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

# ONLY backend/ goes on the path (see test_strategy_xs_run_once.py for why).
_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

import strategies.strategy_lab as lane  # noqa: E402
from strategies.strategy_lab import StrategyLab  # noqa: E402
from strategy_lab import DEFAULTS  # noqa: E402

NY = ZoneInfo("America/New_York")
PRICES = {"QQQ": 100.0, "TQQQ": 50.0, "SQQQ": 20.0, "SPY": 500.0, "UPRO": 80.0,
          "SSO": 100.0, "TMF": 50.0, "BIL": 91.0}


@pytest.fixture(autouse=True)
def _in_a_backtest(monkeypatch):
    """Other suites may import broker.py, whose module-level mode is "live"
    until argv says otherwise; every test here states the run mode itself."""
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "backtest")


def iso(d, minute):
    local = datetime(d.year, d.month, d.day, minute // 60, minute % 60, tzinfo=NY)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(d, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=NY).astimezone(timezone.utc).replace(tzinfo=None)


def day_bars(d, closes=None, open_px=100.0):
    closes = [open_px] * 26 if closes is None else list(closes)
    out, prev = [], open_px
    for m in range(240, 570, 15):
        out.append({"t": iso(d, m), "o": open_px, "h": open_px, "l": open_px, "c": open_px, "v": 5.0})
    for i, c in enumerate(closes):
        o = open_px if i == 0 else prev
        out.append({"t": iso(d, 570 + 15 * i), "o": o, "h": max(o, c), "l": min(o, c), "c": c, "v": 1000.0})
        prev = c
    for m in range(960, 1200, 15):
        out.append({"t": iso(d, m), "o": prev, "h": prev, "l": prev, "c": prev, "v": 5.0})
    return out


def sessions_from(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


PRIOR = sessions_from(date(2026, 9, 8), 16)
TODAY = sessions_from(PRIOR[-1] + timedelta(days=1), 1)[0]


def noise_data():
    bars = []
    for k, d in enumerate(PRIOR):
        s = 1.0 if k % 2 == 0 else -1.0
        bars.extend(day_bars(d, closes=[100.0 * (1 + s * 0.005)] * 26))
    closes = [99.0] * 26
    closes[0], closes[1] = 100.2, 100.8
    closes[2:5] = [100.9] * 3
    closes[5] = 100.3
    closes[6:9] = [100.0] * 3
    closes[9] = 98.8
    bars.extend(day_bars(TODAY, closes=closes))
    tq = [b for d in PRIOR + [TODAY] for b in day_bars(d, open_px=50.0)]
    return {"QQQ": bars, "TQQQ": tq}


class FakeEmulator:
    def __init__(self, cash=10000.0, positions=None, prices=None, pending_credit=0.0):
        self._cash = cash
        self._positions = dict(positions or {})
        self._prices = dict(prices or PRICES)
        self._pending_credit = pending_credit

    def get_cash(self):
        return self._cash

    def get_buying_power(self, reserved=0.0, *, prices=None):
        return self._cash + self._pending_credit

    def get_positions(self):
        return dict(self._positions)

    def get_portfolio_value(self, prices=None):
        px = prices or self._prices
        return self._cash + self._pending_credit + sum(q * float(px.get(s, 0.0)) for s, q in self._positions.items())


def cfg(**overrides):
    value = dict(DEFAULTS)
    value["strategy_lab_enabled"] = True
    value.update(overrides)
    return value


def run(config, when, data, emu=None, cache=None, prices=PRICES, mode=None):
    return StrategyLab().run_once(["QQQ"], prices, when, config, {}, data=data,
                                  portfolio_emulator=emu if emu is not None else FakeEmulator(),
                                  strategy_cache=cache if cache is not None else {}, mode=mode)


# ── the contract ──────────────────────────────────────────────────────────

def test_the_class_name_matches_the_brokers_camel_case_resolution():
    assert "".join(w.capitalize() for w in "strategy_lab".split("_")) == StrategyLab.__name__


def _header():
    source = open(os.path.join(_backend, "strategies", "strategy_lab.py")).read()
    match = re.search(r"# INTELLISTOCK_SCHEMA: (.*)", source)
    assert match, "the wrapper lost its INTELLISTOCK_SCHEMA header"
    assert "# INTELLISTOCK_DESCRIPTION:" in source
    return json.loads(match.group(1))


def test_the_header_is_a_run_once_lane_and_its_config_is_exactly_the_module_defaults():
    schema = _header()
    assert schema["strategy"] == "strategy_lab" and schema["execution_scope"] == "run_once"
    assert schema["config"] == DEFAULTS
    assert schema["config"]["strategy_lab_enabled"] is False


def test_the_lane_is_listed_by_strategies_available():
    import strategies_meta
    entry = next((e for e in strategies_meta.get_available_strategies()
                  if "strategy_lab" in json.dumps(e)), None)
    assert entry is not None, "GET /strategies/available would not list the lane"


def test_disabled_by_default_emits_nothing():
    assert run(dict(DEFAULTS), at(TODAY, "10:00"), noise_data()) == {}


def test_no_emulator_emits_nothing():
    out = StrategyLab().run_once(["QQQ"], PRICES, at(TODAY, "10:00"), cfg(), {}, data=noise_data())
    assert out == {}


# ── backtest only ─────────────────────────────────────────────────────────

def test_a_scheduler_mode_means_a_live_tick_and_is_refused(capsys):
    cache = {}
    assert run(cfg(), at(TODAY, "10:00"), noise_data(), cache=cache, mode="FULL") == {}
    assert "REFUSING" in capsys.readouterr().out
    assert cache == {}


def test_the_broker_live_marker_is_refused():
    assert run(cfg(_nexus_is_live_mode=True), at(TODAY, "10:00"), noise_data()) == {}


def test_a_live_broker_process_is_refused(monkeypatch):
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "live")
    assert run(cfg(), at(TODAY, "10:00"), noise_data()) == {}


def test_the_run_mode_is_read_from_the_broker_module(monkeypatch):
    monkeypatch.undo()   # the real reader, not the autouse stub
    monkeypatch.setitem(sys.modules, "broker", types.SimpleNamespace(mode="live"))
    assert lane._engine_run_mode() == "live"
    monkeypatch.setitem(sys.modules, "broker", types.SimpleNamespace(mode="backtest"))
    assert lane._engine_run_mode() == "backtest"
    monkeypatch.delitem(sys.modules, "broker")
    assert lane._engine_run_mode() is None


# ── noise_momentum orders ─────────────────────────────────────────────────

def test_noise_long_buys_tqqq_sized_off_nav():
    cache = {}
    out = run(cfg(), at(TODAY, "10:00"), noise_data(), cache=cache)
    assert out.get("TQQQ") == 1
    assert 6000.0 < out["_nexus_position_sizes"]["TQQQ"]["buy_cash"] < 7000.0
    assert out["_nexus_position_sizes"]["_cash_reserve_floor_pct"] == 0.0
    assert out["_nexus_discovered"] == ["QQQ", "SQQQ", "TQQQ"]
    assert out["_nexus_executable_buys"] == ["TQQQ"]
    last = cache["_strategy_lab_last"]
    assert last["slot"].endswith("|10:00") and set(last["targets"]) == {"TQQQ"}


def test_a_slot_is_acted_on_once():
    cache = {}
    assert run(cfg(), at(TODAY, "10:00"), noise_data(), cache=cache).get("TQQQ") == 1
    assert run(cfg(), at(TODAY, "10:00"), noise_data(), cache=cache) == {}
    assert run(cfg(), at(TODAY, "10:07"), noise_data(), cache=cache) == {}


def test_steps_between_slots_do_nothing():
    cache = {}
    assert run(cfg(), at(TODAY, "10:15"), noise_data(), cache=cache) == {}
    assert cache == {}


def test_flatten_at_15_45_sells_the_whole_leg_with_the_etf_intent():
    emu = FakeEmulator(cash=0.0, positions={"TQQQ": 130.0})
    out = run(cfg(), at(TODAY, "15:45"), noise_data(), emu=emu)
    assert out.get("TQQQ") == -1
    assert out["_nexus_position_sizes"]["TQQQ"]["sell_fraction"] == 1.0
    assert out["_nexus_action_intents"] == {"TQQQ": "etf_sell"}
    assert out["_nexus_sell_enforcement"] == ["TQQQ"]


def test_a_reversal_funds_the_inverse_leg_from_its_own_sell():
    # long TQQQ, no cash; the 12:00 signal is short: sell TQQQ, buy SQQQ. Like
    # the real emulator, buying power does not yet hold the unsubmitted sell.
    emu = FakeEmulator(cash=0.0, positions={"TQQQ": 130.0})
    out = run(cfg(), at(TODAY, "12:00"), noise_data(), emu=emu)
    assert out.get("TQQQ") == -1 and out.get("SQQQ") == 1
    nav = 130.0 * 50.0
    assert 0.6 * nav < out["_nexus_position_sizes"]["SQQQ"]["buy_cash"] < 0.7 * nav


def test_a_held_long_is_not_rebalanced_while_the_signal_stays_long():
    # 10:30 is still long; TQQQ has drifted to 70% of NAV against a ~64% target.
    # The paper trades only on a signal change, so the units bought at entry stay.
    emu = FakeEmulator(cash=3000.0, positions={"TQQQ": 140.0})
    assert run(cfg(), at(TODAY, "10:30"), noise_data(), emu=emu) == {}


def test_intended_cash_does_not_trigger_the_idle_cash_top_up():
    # trend_sleeve with both sleeves off holds 90% SPY and 10% cash by design;
    # SPY at 88% is inside the drift band and must not be topped up
    days = sessions_from(date(2026, 6, 1), 60)
    data = {"SPY": [b for d in days for b in day_bars(d, open_px=500.0)],
            "IBIT": [b for i, d in enumerate(days) for b in day_bars(d, open_px=60.0 - 0.1 * i)],
            "ETHA": [b for i, d in enumerate(days) for b in day_bars(d, open_px=30.0 - 0.1 * i)]}
    emu = FakeEmulator(cash=1200.0, positions={"SPY": 17.6})
    out = run(cfg(mode="trend_sleeve"), at(days[-1], "15:45"), data, emu=emu,
              prices={"SPY": 500.0, "IBIT": 54.1, "ETHA": 24.1})
    assert out == {}


def test_holiday_slot_is_refused_and_remembered(capsys):
    cache = {}
    holiday = date(2026, 11, 26)
    data = noise_data()
    data["QQQ"] = data["QQQ"] + day_bars(date(2026, 11, 25))
    assert run(cfg(), at(holiday, "10:00"), data, cache=cache) == {}
    assert "no regular-session bars" in cache["_strategy_lab_last"]["refused"]
    assert "no trade" in capsys.readouterr().out


def test_missing_broker_prices_fall_back_to_the_last_bar():
    out = run(cfg(), at(TODAY, "10:00"), noise_data(), prices={"QQQ": 100.0},
              emu=FakeEmulator(prices={"QQQ": 100.0}))
    assert out.get("TQQQ") == 1


# ── ibs_overlay and calendar_overlay orders ───────────────────────────────

def ibs_day(d, signal_close):
    closes = [500.0] * 26
    closes[10], closes[18], closes[24] = 505.0, 495.0, signal_close
    return day_bars(d, closes=closes, open_px=500.0)


def test_ibs_swap_sells_a_quarter_of_spy_and_buys_upro_off_that_sale():
    d1 = sessions_from(date(2026, 9, 8), 1)[0]
    emu = FakeEmulator(cash=0.0, positions={"SPY": 20.0})
    out = run(cfg(mode="ibs_overlay"), at(d1, "15:45"), {"SPY": ibs_day(d1, 496.0)}, emu=emu,
              prices=dict(PRICES, SPY=500.0))
    assert out.get("SPY") == -1
    assert out["_nexus_position_sizes"]["SPY"]["sell_fraction"] == pytest.approx(0.25)
    assert out.get("UPRO") == 1
    # 95% of the $2,500 sale, less the 0.6% cost haircut
    assert out["_nexus_position_sizes"]["UPRO"]["buy_cash"] == pytest.approx(0.95 * 2500.0 * 0.994, rel=1e-6)


def test_without_the_broker_gate_flag_a_swap_buys_only_from_cash():
    """broker.py's backtest buy gate counts a same-tick sale only with
    backtest_credit_sell_proceeds_enabled; sizing past it would be clamped."""
    d1 = sessions_from(date(2026, 9, 8), 1)[0]
    emu = FakeEmulator(cash=0.0, positions={"SPY": 20.0})
    out = run(cfg(mode="ibs_overlay", backtest_credit_sell_proceeds_enabled=False), at(d1, "15:45"),
              {"SPY": ibs_day(d1, 496.0)}, emu=emu, prices=dict(PRICES, SPY=500.0))
    assert out.get("SPY") == -1 and "UPRO" not in out


def test_the_swap_is_funded_against_the_real_emulator():
    from portfolio_emulator import PortfolioEmulator
    d1 = sessions_from(date(2026, 9, 8), 1)[0]
    emu = PortfolioEmulator(initial_cash=100000.0)
    emu.credit_pending_sell_proceeds = True
    assert emu.buy("SPY", 198.0, 500.0)              # ~99% of NAV in SPY, ~$900 cash
    nav = emu.get_portfolio_value({"SPY": 500.0})
    out = run(cfg(mode="ibs_overlay"), at(d1, "15:45"), {"SPY": ibs_day(d1, 496.0)}, emu=emu,
              prices=dict(PRICES, SPY=500.0))
    assert out.get("SPY") == -1 and out.get("UPRO") == 1
    # without the same-tick credit this buy was $766 (the cash on hand)
    assert out["_nexus_position_sizes"]["UPRO"]["buy_cash"] > 0.23 * nav


def test_ibs_no_signal_with_the_core_held_is_no_churn():
    d1 = sessions_from(date(2026, 9, 8), 1)[0]
    emu = FakeEmulator(cash=20.0, positions={"SPY": 20.0})
    assert run(cfg(mode="ibs_overlay"), at(d1, "15:45"), {"SPY": ibs_day(d1, 504.0)}, emu=emu) == {}


def test_calendar_month_end_rotates_into_the_overlay_book():
    d = date(2026, 10, 27)
    emu = FakeEmulator(cash=0.0, positions={"SPY": 20.0})
    out = run(cfg(mode="calendar_overlay"), at(d, "15:45"), {"SPY": day_bars(d, open_px=500.0)}, emu=emu)
    assert out.get("SPY") == -1 and out["_nexus_position_sizes"]["SPY"]["sell_fraction"] == 1.0
    assert out.get("SSO") == 1 and out.get("TMF") == 1 and out.get("BIL") == 1
    sizes = out["_nexus_position_sizes"]
    assert sizes["SSO"]["buy_cash"] == pytest.approx(5000.0) and sizes["TMF"]["buy_cash"] == pytest.approx(3300.0)
    assert out["_nexus_discovered"] == ["BIL", "SPY", "SSO", "TMF"]



# ── blend: several modes as fixed-weight sleeves of one account ───────────

NEXT = sessions_from(TODAY + timedelta(days=1), 1)[0]


def blend_data():
    """noise_data() plus a second session (NEXT: long from 10:00) and SPY.
    SPY is flat, so its IBS is 0.5 and the IBS sleeve holds the plain core."""
    data = noise_data()
    nxt = [103.0] * 26
    nxt[0] = 101.0
    data["QQQ"] = data["QQQ"] + day_bars(NEXT, closes=nxt)
    data["TQQQ"] = data["TQQQ"] + day_bars(NEXT, open_px=50.0)
    data["SPY"] = [b for d in PRIOR + [TODAY, NEXT] for b in day_bars(d, open_px=500.0)]
    return data


def fill(emu, out, prices):
    """Apply a payload to a FakeEmulator at the given prices: sells first."""
    sizes = out.get("_nexus_position_sizes", {})
    for sym, d in out.items():
        if not sym.startswith("_") and d == -1:
            qty = emu._positions.get(sym, 0.0) * sizes[sym]["sell_fraction"]
            emu._positions[sym] = emu._positions.get(sym, 0.0) - qty
            emu._cash += qty * prices[sym]
            if emu._positions[sym] <= 1e-9:
                del emu._positions[sym]
    for sym, d in out.items():
        if not sym.startswith("_") and d == 1:
            spend = min(sizes[sym]["buy_cash"], emu._cash)
            emu._positions[sym] = emu._positions.get(sym, 0.0) + spend / prices[sym]
            emu._cash -= spend


def blend_steps(d):
    return [at(d, "%02d:%02d" % divmod(m, 60)) for m in range(8 * 60, 20 * 60, 15)]


def test_blend_disabled_by_default_emits_nothing():
    cache = {}
    assert run(dict(DEFAULTS, mode="blend"), at(TODAY, "15:45"), blend_data(), cache=cache) == {}
    assert cache == {}


def test_blend_refuses_a_live_tick_like_every_mode(capsys, monkeypatch):
    cache = {}
    assert run(cfg(mode="blend"), at(TODAY, "10:00"), blend_data(), cache=cache, mode="FULL") == {}
    assert "REFUSING" in capsys.readouterr().out and cache == {}
    assert run(cfg(mode="blend", _nexus_is_live_mode=True), at(TODAY, "10:00"), blend_data()) == {}
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "live")
    assert run(cfg(mode="blend"), at(TODAY, "10:00"), blend_data(), cache=cache) == {}
    assert cache == {}


def test_blend_weights_above_one_are_refused_and_logged_once(capsys):
    bad = cfg(mode="blend", blend_sleeves=[{"mode": "ibs_overlay", "weight": 0.7},
                                           {"mode": "noise_momentum", "weight": 0.7}])
    cache = {}
    assert run(bad, at(TODAY, "10:00"), blend_data(), cache=cache) == {}
    assert run(bad, at(TODAY, "10:30"), blend_data(), cache=cache) == {}
    out = capsys.readouterr().out
    assert out.count("REFUSING") == 1 and "> 1" in out
    assert "_strategy_lab_blend" not in cache


def test_a_50_50_blend_buys_the_spy_core_and_the_intraday_tqqq_entry():
    """Two sessions on a $6,000 account. The noise sleeve trades its 30-minute
    grid at half size; the IBS sleeve's first decision (15:45) buys the SPY
    core at half the account; the next session's TQQQ entry leaves SPY alone
    (no daily rebalance)."""
    data = blend_data()
    emu = FakeEmulator(cash=6000.0, positions={})
    cache, orders = {}, []
    for d in (TODAY, NEXT):
        for t in blend_steps(d):
            out = run(cfg(mode="blend"), t, data, emu=emu, cache=cache)
            if out:
                nav = emu.get_portfolio_value(PRICES)
                for sym, side in sorted((s, v) for s, v in out.items() if not s.startswith("_")):
                    size = out["_nexus_position_sizes"][sym]
                    orders.append((d, "%02d:%02d" % (t.hour, t.minute), sym, side,
                                   size.get("buy_cash", 0.0) / nav if side == 1 else size["sell_fraction"]))
                assert out["_nexus_discovered"] == ["QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"]
                fill(emu, out, PRICES)
    by = {(d, sym, side): x for d, _, sym, side, x in orders}
    when = [(d, sym, side) for d, _, sym, side, _ in orders]
    assert when == [(TODAY, "TQQQ", 1), (TODAY, "TQQQ", -1), (TODAY, "SQQQ", 1),
                    (TODAY, "SPY", 1), (TODAY, "SQQQ", -1),
                    (NEXT, "TQQQ", 1), (NEXT, "TQQQ", -1)]
    # half of the standalone ~64% TQQQ entry, and the SPY core at half the account
    assert 0.30 < by[(TODAY, "TQQQ", 1)] < 0.34
    assert 0.30 < by[(TODAY, "SQQQ", 1)] < 0.34
    assert by[(TODAY, "SPY", 1)] == pytest.approx(0.5)
    assert 0.31 < by[(NEXT, "TQQQ", 1)] < 0.36
    assert by[(TODAY, "SQQQ", -1)] == 1.0 and by[(NEXT, "TQQQ", -1)] == 1.0
    # after two sessions the account holds the SPY core and nothing intraday
    assert set(emu._positions) == {"SPY"}
    assert emu._positions["SPY"] * PRICES["SPY"] == pytest.approx(3000.0, rel=0.01)
    state = cache["_strategy_lab_blend"]["sleeves"]
    assert state["0:ibs_overlay"]["slot"] == "ibs_overlay|%s|15:45" % NEXT.isoformat()
    assert state["1:noise_momentum"]["slot"] == "noise_momentum|%s|15:45" % NEXT.isoformat()


def test_one_sleeves_sale_funds_another_sleeves_buy_on_the_same_tick():
    """15:45: the noise sleeve flattens $5,000 of SQQQ while the IBS sleeve
    unswaps (sell $1,250 UPRO, buy $1,250 SPY). With no cash, the SPY buy is
    paid by both sales; the UPRO sale alone would cover only 0.95 x $1,250."""
    d1 = TODAY
    data = noise_data()
    closes = [500.0] * 26
    closes[10], closes[18], closes[24] = 505.0, 495.0, 504.0     # IBS 0.9: unswap
    data["SPY"] = day_bars(d1, closes=closes, open_px=500.0)
    emu = FakeEmulator(cash=0.0, positions={"SPY": 7.5, "UPRO": 15.625, "SQQQ": 250.0})
    prior = (d1 - timedelta(days=1)).isoformat()
    cache = {"_strategy_lab_blend": {"sleeves": {
        "0:ibs_overlay": {"slot": "ibs_overlay|%s|15:45" % prior, "targets": {"SPY": 0.75, "UPRO": 0.25},
                          "weight": 0.5},
        "1:noise_momentum": {"slot": "noise_momentum|%s|15:30" % d1.isoformat(), "targets": {"SQQQ": 1.0},
                             "weight": 0.5}}}}
    out = run(cfg(mode="blend"), at(d1, "15:45"), data, emu=emu, cache=cache)
    assert out.get("SQQQ") == -1 and out.get("UPRO") == -1 and out.get("SPY") == 1
    sizes = out["_nexus_position_sizes"]
    assert sizes["SQQQ"]["sell_fraction"] == 1.0 and sizes["UPRO"]["sell_fraction"] == 1.0
    assert sizes["SPY"]["buy_cash"] == pytest.approx(1250.0)
    assert sizes["SPY"]["buy_cash"] > 0.95 * 1250.0 * 0.994
    assert sizes["_cash_reserve_floor_pct"] == 0.0


def test_two_sleeves_on_spy_send_one_net_spy_order():
    """Oct 30 2026: the calendar sleeve leaves the month-end window (buys back
    its SPY) while the IBS sleeve swaps a quarter of its SPY into UPRO: one
    SPY buy of 37.5% of NAV, not a sale and a buy."""
    d = date(2026, 10, 30)
    closes = [500.0] * 26
    closes[10], closes[18], closes[24] = 505.0, 495.0, 496.0     # IBS 0.1: swap
    data = {"SPY": day_bars(d, closes=closes, open_px=500.0)}
    emu = FakeEmulator(cash=0.0, positions={"SPY": 10.0, "SSO": 25.0, "TMF": 33.0, "BIL": 850.0 / 91.0})
    c = cfg(mode="blend", blend_sleeves=[{"mode": "ibs_overlay", "weight": 0.5},
                                         {"mode": "calendar_overlay", "weight": 0.5}])
    cache = {"_strategy_lab_blend": {"sleeves": {
        "0:ibs_overlay": {"slot": "ibs_overlay|2026-10-29|15:45", "targets": {"SPY": 1.0}, "weight": 0.5},
        "1:calendar_overlay": {"slot": "calendar_overlay|2026-10-29|15:45",
                               "targets": {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}, "weight": 0.5}}}}
    out = run(c, at(d, "15:45"), data, emu=emu, cache=cache)
    assert out.get("SPY") == 1 and out.get("UPRO") == 1
    assert out.get("SSO") == -1 and out.get("TMF") == -1 and out.get("BIL") == -1
    assert out["_nexus_position_sizes"]["SPY"]["buy_cash"] == pytest.approx(3750.0)
    assert out["_nexus_sell_enforcement"] == ["BIL", "SSO", "TMF"]
