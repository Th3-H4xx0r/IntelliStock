"""Strategy Lab live on an Alpaca PAPER account: the gate, the live tick grid,
the live bars, flat-by-close and restart safety, funding, and the PDT floor.

Every test drives StrategyLab.run_once the way the live broker does: a
scheduler mode, the broker module's run mode "live", the live adapter as the
emulator, and data=None (the lane fetches its own 15-minute bars)."""
import os
import sys
import types
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

import strategies.strategy_lab as lane  # noqa: E402
import strategy_lab_live as live  # noqa: E402
from strategies.strategy_lab import StrategyLab  # noqa: E402
from strategy_lab import DEFAULTS  # noqa: E402

NY = ZoneInfo("America/New_York")
PRICES = {"QQQ": 100.0, "TQQQ": 50.0, "SQQQ": 20.0, "SPY": 500.0, "UPRO": 80.0}
IID = "strategy-lab-paper"
BID = "bf78ad0c-paper"


def iso(d, minute):
    local = datetime(d.year, d.month, d.day, minute // 60, minute % 60, tzinfo=NY)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(d, hhmm, second=0):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, second, tzinfo=NY).astimezone(timezone.utc)


def day_bars(d, closes=None, open_px=100.0, lows=None):
    closes = [open_px] * 26 if closes is None else list(closes)
    out, prev = [], open_px
    for m in range(240, 570, 15):
        out.append({"t": iso(d, m), "o": open_px, "h": open_px, "l": open_px, "c": open_px, "v": 5.0})
    for i, c in enumerate(closes):
        o = open_px if i == 0 else prev
        lo = min(o, c) if lows is None else lows[i]
        out.append({"t": iso(d, 570 + 15 * i), "o": o, "h": max(o, c), "l": lo, "c": c, "v": 1000.0})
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


def market_data(qqq_today=None, spy_today=None):
    """QQQ breaks out long at 10:00; SPY closes on its low at 15:45 (IBS 0)."""
    qqq = []
    for k, d in enumerate(PRIOR):
        s = 1.0 if k % 2 == 0 else -1.0
        qqq.extend(day_bars(d, closes=[100.0 * (1 + s * 0.005)] * 26))
    if qqq_today is None:
        qqq_today = [99.0] * 26
        qqq_today[0], qqq_today[1] = 100.2, 100.8
        qqq_today[2:5] = [100.9] * 3
        qqq_today[5] = 100.3
        qqq_today[6:9] = [100.0] * 3
        qqq_today[9] = 98.8
    qqq.extend(day_bars(TODAY, closes=qqq_today))
    spy = [b for d in PRIOR for b in day_bars(d, open_px=500.0)]
    if spy_today is None:
        spy_today = [500.0 - i for i in range(26)]          # falls all day: IBS ~0 at 15:45
    spy.extend(day_bars(TODAY, closes=spy_today, open_px=500.0))
    flat = lambda px: [b for d in PRIOR + [TODAY] for b in day_bars(d, open_px=px)]  # noqa: E731
    return {"QQQ": qqq, "SPY": spy, "TQQQ": flat(50.0), "SQQQ": flat(20.0), "UPRO": flat(80.0)}


class FakeAdapter:
    """The live AlpacaAdapter's surface the lane reads: no buying power."""

    def __init__(self, cash=40000.0, positions=None, prices=None, paper=True, ordered=None):
        self._cash = cash
        self._positions = dict(positions or {})
        self._prices = dict(prices or PRICES)
        self._paper = paper
        self._ordered = {k: set(v) for k, v in (ordered or {}).items()}

    def get_cash(self):
        return self._cash

    def get_positions(self):
        return dict(self._positions)

    def get_portfolio_value(self, prices=None):
        px = prices or self._prices
        return self._cash + sum(q * float(px.get(s, 0.0)) for s, q in self._positions.items())

    def ordered_today(self, symbol, side):
        return side in self._ordered.get(symbol, set())

    def orders_today_count(self, symbol, side=None):
        counts = getattr(self, "_counts", None)
        if counts is None:          # one order per side named in _ordered
            counts = {s: {x: 1 for x in sides} for s, sides in self._ordered.items()}
        row = counts.get(symbol, {})
        return sum(row.values()) if side is None else row.get(side, 0)


class OldAdapter(FakeAdapter):
    """An adapter that cannot count orders (no orders_today_count)."""
    orders_today_count = None


PAPER_INSTANCE = {"id": IID, "brokerage_id": BID}
PAPER_BROKERAGE = {"id": BID, "brokerage_type": "alpaca", "alpaca_paper": True,
                   "alpaca_base_url": "https://paper-api.alpaca.markets",
                   "alpaca_account_number": "PA3IBY5S84PG"}


@pytest.fixture
def world(monkeypatch):
    """A live paper broker: run mode live, a verified paper brokerage, and a
    15-minute bar fetcher serving market_data()."""
    state = {"rows": {("Instances", IID): dict(PAPER_INSTANCE),
                      ("BrokerageAccounts", BID): dict(PAPER_BROKERAGE)},
             "data": market_data(), "fetches": []}

    def fetch(symbols, start, end, key=None, secret=None, timeframe=None, db_conn=None, feed=None):
        state["fetches"].append({"symbols": list(symbols), "start": start, "end": end,
                                 "timeframe": timeframe, "db_conn": db_conn, "feed": feed})
        return {s: list(state["data"].get(s, [])) for s in symbols}

    broker = types.SimpleNamespace(mode="live", live_broker_paper=True, instance_id=IID,
                                   fetch_alpaca_historical_bars=fetch)
    monkeypatch.setitem(sys.modules, "broker", broker)
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "live")
    monkeypatch.setattr(lane, "_store_lookup", lambda table, rid: state["rows"].get((table, rid)))
    state["broker"] = broker
    return state


def cfg(**overrides):
    value = dict(DEFAULTS)
    value.update(strategy_lab_enabled=True, strategy_lab_paper_live_enabled=True, mode="blend",
                 instance_id=IID, alpaca_key="k", alpaca_secret="s", alpaca_data_feed="iex")
    value.update(overrides)
    return value


def tick(config, when, adapter=None, cache=None, mode="FULL", prices=PRICES):
    return StrategyLab().run_once(["QQQ"], prices, when, config, {}, data=None,
                                  portfolio_emulator=adapter if adapter is not None else FakeAdapter(),
                                  strategy_cache=cache if cache is not None else {}, mode=mode)


# ── the paper-only gate ───────────────────────────────────────────────────

def test_a_verified_paper_account_trades_the_10_00_noise_slot(world):
    out = tick(cfg(), at(TODAY, "10:01"))
    assert out.get("TQQQ") == 1
    assert out["_nexus_position_sizes"]["TQQQ"]["buy_cash"] > 0


def test_the_flag_off_refuses_every_live_tick_and_leaves_the_cache(world, capsys):
    cache = {}
    assert tick(cfg(strategy_lab_paper_live_enabled=False), at(TODAY, "10:01"), cache=cache) == {}
    assert "REFUSING" in capsys.readouterr().out
    assert cache == {} and world["fetches"] == []


@pytest.mark.parametrize("patch, why", [
    ({"alpaca_paper": False}, "alpaca_paper"),
    ({"alpaca_paper": None}, "alpaca_paper"),
    ({"alpaca_paper": "true"}, "alpaca_paper"),
    ({"alpaca_base_url": "https://api.alpaca.markets"}, "base URL"),
    ({"alpaca_base_url": ""}, "base URL"),
    ({"alpaca_base_url": "http://paper-api.alpaca.markets"}, "base URL"),
    ({"alpaca_account_number": "123456789"}, "paper account number"),
    ({"brokerage_type": "robinhood"}, "not an Alpaca"),
])
def test_anything_but_an_alpaca_paper_brokerage_is_refused(world, capsys, patch, why):
    world["rows"][("BrokerageAccounts", BID)].update(patch)
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), cache=cache) == {}
    out = capsys.readouterr().out
    assert "REFUSING" in out and why in out
    assert world["fetches"] == [] and "_strategy_lab_blend" not in cache


def test_a_missing_brokerage_or_instance_row_is_refused(world, capsys):
    del world["rows"][("BrokerageAccounts", BID)]
    assert tick(cfg(), at(TODAY, "10:01")) == {}
    del world["rows"][("Instances", IID)]
    assert tick(cfg(), at(TODAY, "10:01")) == {}
    world["broker"].instance_id = ""
    assert tick(cfg(), at(TODAY, "10:01")) == {}
    assert capsys.readouterr().out.count("REFUSING") == 3


def test_a_failing_lookup_is_refused(world, monkeypatch, capsys):
    def boom(table, rid):
        raise RuntimeError("db down")
    monkeypatch.setattr(lane, "_store_lookup", boom)
    assert tick(cfg(), at(TODAY, "10:01")) == {}
    assert "lookup failed" in capsys.readouterr().out


def test_a_trading_client_or_broker_process_not_on_paper_is_refused(world, capsys):
    assert tick(cfg(), at(TODAY, "10:01"), adapter=FakeAdapter(paper=False)) == {}
    assert tick(cfg(), at(TODAY, "10:01"), adapter=FakeAdapter(paper=None)) == {}
    world["broker"].live_broker_paper = False
    assert tick(cfg(), at(TODAY, "10:01")) == {}
    assert capsys.readouterr().out.count("REFUSING") == 3


def test_paper_account_refusal_needs_every_check_to_pass():
    ok = dict(instance=PAPER_INSTANCE, brokerage=PAPER_BROKERAGE, instance_id=IID,
              adapter_paper=True, broker_paper=True)
    assert live.paper_account_refusal(**ok) == ""
    assert live.paper_account_refusal(**{**ok, "brokerage": {**PAPER_BROKERAGE, "alpaca_account_number": ""}}) == ""
    assert live.paper_account_refusal(**{**ok, "instance_id": "other"})
    assert live.paper_account_refusal(**{**ok, "brokerage": {**PAPER_BROKERAGE, "id": "x"}})
    assert live.paper_account_refusal(**{**ok, "instance": {"id": IID}})
    assert live.paper_account_refusal(**{**ok, "adapter_paper": 1})
    assert live.paper_account_refusal(**{**ok, "broker_paper": None})


# ── backtests are unchanged ───────────────────────────────────────────────

class BacktestEmulator(FakeAdapter):
    def get_buying_power(self, reserved=0.0, *, prices=None):
        return self._cash


@pytest.mark.parametrize("mode", ["blend", "noise_momentum", "ibs_overlay"])
def test_the_flag_changes_nothing_in_a_backtest(monkeypatch, mode):
    """A backtest tick (no scheduler mode, run mode backtest) never reaches the
    live path: the same steps give the same payloads and caches, flag or not."""
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "backtest")
    for flag in (False, True):
        c = dict(DEFAULTS, strategy_lab_enabled=True, mode=mode, strategy_lab_paper_live_enabled=flag)
        cache, outs = {}, []
        for hhmm in ("10:00", "11:00", "12:00", "15:45"):
            when = at(TODAY, hhmm).replace(tzinfo=None)
            outs.append(StrategyLab().run_once(["QQQ"], PRICES, when, c, {}, data=market_data(),
                                               portfolio_emulator=BacktestEmulator(
                                                   cash=20000.0, positions={"SPY": 40.0}),
                                               strategy_cache=cache))
        if flag:
            assert (outs, cache) == baseline, mode
        else:
            baseline = (outs, cache)
            assert "_strategy_lab_live" not in cache


# ── the live tick grid ────────────────────────────────────────────────────

def test_the_scheduler_grid_is_five_minutes_one_minute_after_each_bar():
    sched = live.scheduler_config(cfg())
    assert sched["monitor_interval_min"] == 5
    assert sched["open_pt_min"] == 386            # 09:26 ET
    assert sched["full_anchor_pt_min"] == 390 and sched["close_pt_min"] == 1020
    import scheduler
    wakes, now = [], at(TODAY, "15:40", 30)
    for _ in range(4):
        now, _mode = scheduler.get_next_wake(now, None, sched)
        wakes.append(now.astimezone(NY).strftime("%H:%M"))
    assert wakes == ["15:41", "15:46", "15:51", "15:56"]


def test_a_bad_grid_gives_no_schedule_and_refuses_decisions():
    assert live.scheduler_config(cfg(live_tick_minutes=15)) is None
    assert live.scheduler_config(cfg(live_tick_offset_minutes=5)) is None
    assert live.tick_grid_refusal(cfg(live_tick_minutes=7), 601)


def test_only_an_enabled_lane_asking_for_paper_live_gets_a_schedule():
    on = {"strategy": "strategy_lab", "config": {"strategy_lab_enabled": True,
                                                 "strategy_lab_paper_live_enabled": True}}
    assert live.scheduler_config_for_specs([on])["monitor_interval_min"] == 5
    for spec in ({"strategy": "strategy_lab", "config": {"strategy_lab_enabled": True}},
                 {"strategy": "strategy_lab", "config": {"strategy_lab_paper_live_enabled": True}},
                 {"strategy": "strategy_eb", "config": {"strategy_lab_enabled": True,
                                                        "strategy_lab_paper_live_enabled": True}}):
        assert live.scheduler_config_for_specs([spec]) is None
    assert live.scheduler_config_for_specs(None) is None


def test_a_tick_off_the_grid_makes_no_decision(world):
    cache = {}
    assert tick(cfg(), at(TODAY, "10:00"), cache=cache) == {}       # the default :00/:20/:40 grid
    assert tick(cfg(), at(TODAY, "10:20"), cache=cache) == {}
    assert "_strategy_lab_blend" not in cache
    assert tick(cfg(), at(TODAY, "10:01"), cache=cache).get("TQQQ") == 1


def test_an_idle_tick_makes_no_decision(world):
    assert tick(cfg(), at(TODAY, "10:01"), mode="IDLE") == {}


def test_outside_the_regular_session_nothing_is_fetched_or_sent(world):
    for when in (at(TODAY, "09:26"), at(TODAY, "16:01"), at(TODAY + timedelta(days=(5 - TODAY.weekday()) % 7 or 7), "10:01")):
        assert tick(cfg(), when, adapter=FakeAdapter(positions={"TQQQ": 10.0})) == {}
    assert world["fetches"] == []


# ── live bars ─────────────────────────────────────────────────────────────

def test_live_bars_are_15_minute_uncached_and_cover_the_noise_lookback(world):
    tick(cfg(), at(TODAY, "10:01"))
    f = world["fetches"][-1]
    assert f["timeframe"] == "15Min" and f["db_conn"] is None and f["feed"] == "iex"
    assert set(f["symbols"]) == {"QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"}
    assert f["end"] - f["start"] >= timedelta(days=45)


def test_no_bars_means_no_decision_but_the_flatten_still_runs(world):
    world["data"] = {}
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), cache=cache) == {}
    assert "_strategy_lab_blend" not in cache
    out = tick(cfg(), at(TODAY, "15:46"), adapter=FakeAdapter(cash=0.0, positions={"TQQQ": 800.0}))
    assert out.get("TQQQ") == -1 and out["_nexus_position_sizes"]["TQQQ"]["sell_fraction"] == 1.0


def test_a_decision_waits_for_its_bar_until_the_last_tick_of_the_slot(world):
    data = world["data"]
    late = iso(TODAY, 585)                          # the 09:45-10:00 bar, not yet published
    world["data"] = {s: [b for b in bars if not (s == "QQQ" and b["t"] == late)] for s, bars in data.items()}
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), cache=cache) == {}
    assert tick(cfg(), at(TODAY, "10:06"), cache=cache) == {}
    assert "_strategy_lab_blend" not in cache
    world["data"] = data                            # published by 10:11
    assert tick(cfg(), at(TODAY, "10:11"), cache=cache).get("TQQQ") == 1


# ── 15:45: the IBS signal and the flatten land before the close ───────────

def test_the_15_46_tick_swaps_into_upro_and_flattens_the_intraday_leg(world):
    adapter = FakeAdapter(cash=20000.0, positions={"SPY": 40.0})     # SPY $20k = the IBS sleeve
    cache = {}
    tick(cfg(), at(TODAY, "10:01"), adapter=adapter, cache=cache)    # noise enters TQQQ
    adapter._positions["TQQQ"] = 400.0
    adapter._cash = 0.0
    out = tick(cfg(), at(TODAY, "15:46"), adapter=adapter, cache=cache)
    assert out.get("TQQQ") == -1 and out.get("SPY") == -1
    # UPRO is funded by this tick's sells, which have not settled: held
    assert "UPRO" not in out
    assert "UPRO" in cache["_strategy_lab_live"]["pending"]
    # 15:51: the sells filled
    adapter._positions = {"SPY": 30.0}
    adapter._cash = 25000.0
    retry = tick(cfg(), at(TODAY, "15:51"), adapter=adapter, cache=cache)
    assert retry.get("UPRO") == 1
    assert 4000.0 < retry["_nexus_position_sizes"]["UPRO"]["buy_cash"] < 6000.0
    # 15:56: the buy filled; nothing more
    adapter._positions["UPRO"] = 62.5
    adapter._ordered = {"UPRO": {"buy"}, "SPY": {"sell"}, "TQQQ": {"buy", "sell"}}
    assert tick(cfg(), at(TODAY, "15:56"), adapter=adapter, cache=cache) == {}
    assert cache["_strategy_lab_live"]["pending"] == {}


def test_a_held_buy_expires_at_its_deadline(world):
    pending = {"UPRO": {"weight": 0.125, "day": TODAY.isoformat(), "until": 958}}
    d, s, left, notes = live.retry_pending(pending, day=TODAY, minute=959, positions={}, prices=PRICES,
                                           nav=40000.0, cash=40000.0, cfg=cfg(), selling=False)
    assert d == {} and left == {} and any("expired" in n for n in notes)


def test_hold_starved_buys_keeps_a_covered_buy_and_clips_a_nearly_covered_one():
    c = cfg()
    dec = {"SPY": -1, "UPRO": 1, "TQQQ": 1}
    sizes = {"SPY": {"sell_fraction": 0.25}, "UPRO": {"buy_cash": 5000.0}, "TQQQ": {"buy_cash": 900.0}}
    d, s, held = live.hold_starved_buys(dec, sizes, positions={}, prices=PRICES, nav=40000.0,
                                        cash=1000.0, cfg=c, day=TODAY)
    assert d == {"SPY": -1, "TQQQ": 1} and set(held) == {"UPRO"}
    assert held["UPRO"]["weight"] == pytest.approx(0.125)
    d, s, held = live.hold_starved_buys(dec, sizes, positions={}, prices=PRICES, nav=40000.0,
                                        cash=6000.0, cfg=c, day=TODAY)
    assert d == {"SPY": -1, "UPRO": 1, "TQQQ": 1} and held == {}
    # 95% covered (above live_min_buy_fill_fraction 0.9): sent at what the cash covers
    d, s, held = live.hold_starved_buys(dec, sizes, positions={}, prices=PRICES, nav=40000.0,
                                        cash=4800.0, cfg=c, day=TODAY)
    assert d["UPRO"] == 1 and s["UPRO"]["buy_cash"] == pytest.approx(4800.0 * 0.994, abs=0.01)
    assert set(held) == {"TQQQ"}
    # no sell in the tick: nothing is held (the broker clips to cash)
    d, s, held = live.hold_starved_buys({"UPRO": 1}, {"UPRO": {"buy_cash": 5000.0}}, positions={},
                                        prices=PRICES, nav=40000.0, cash=10.0, cfg=c, day=TODAY)
    assert d == {"UPRO": 1} and held == {}


# ── restarts and flat-by-close ────────────────────────────────────────────

def test_an_intraday_leg_held_at_or_after_the_flatten_time_is_sold_on_any_tick(world):
    for hhmm in ("15:45", "15:47", "15:58"):
        out = tick(cfg(), at(TODAY, hhmm), adapter=FakeAdapter(cash=0.0, positions={"SQQQ": 100.0}))
        assert out.get("SQQQ") == -1, hhmm
        assert out["_nexus_action_intents"]["SQQQ"] == "etf_sell"


def test_an_intraday_leg_left_over_from_yesterday_is_sold_at_the_open(world):
    out = tick(cfg(), at(TODAY, "09:31"), adapter=FakeAdapter(cash=0.0, positions={"TQQQ": 800.0}))
    assert out.get("TQQQ") == -1


def test_a_restart_with_a_lost_cache_flattens_the_intraday_leg_but_keeps_the_core(world):
    adapter = FakeAdapter(cash=0.0, positions={"TQQQ": 400.0, "SPY": 40.0})
    out = tick(cfg(), at(TODAY, "11:01"), adapter=adapter, cache={})
    assert out.get("TQQQ") == -1
    assert "SPY" not in out


def test_a_leg_a_sleeve_once_booked_is_not_hidden_by_the_cold_state_filter():
    keep = live.cold_state_filter(cfg(), {"UPRO", "SPY"})
    assert keep({"UPRO": 0.1, "SPY": 0.4, "TQQQ": 0.2, "BIL": 0.3}) == {
        "UPRO": 0.1, "SPY": 0.4, "TQQQ": 0.2, "BIL": 0.3}
    cold = live.cold_state_filter(cfg(), set())
    assert cold({"UPRO": 0.1, "SPY": 0.4, "TQQQ": 0.2, "BIL": 0.3}) == {"TQQQ": 0.2, "BIL": 0.3}


def test_the_live_state_remembers_every_booked_symbol(world):
    adapter = FakeAdapter(cash=20000.0, positions={"SPY": 40.0})
    cache = {}
    tick(cfg(), at(TODAY, "10:01"), adapter=adapter, cache=cache)
    adapter._positions["TQQQ"] = 400.0
    adapter._cash = 0.0
    tick(cfg(), at(TODAY, "15:46"), adapter=adapter, cache=cache)
    assert {"SPY", "UPRO", "TQQQ"} <= set(cache["_strategy_lab_live"]["seen"])


def test_off_grid_and_idle_ticks_fetch_no_bars(world):
    tick(cfg(), at(TODAY, "10:00"))
    tick(cfg(), at(TODAY, "10:01"), mode="IDLE")
    assert world["fetches"] == []


def test_a_restart_with_the_cache_restored_does_not_enter_twice(world):
    adapter = FakeAdapter(cash=20000.0, positions={"SPY": 40.0})
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), adapter=adapter, cache=cache).get("TQQQ") == 1
    adapter._positions["TQQQ"] = 400.0
    adapter._cash = 0.0
    adapter._ordered = {"TQQQ": {"buy"}}
    restored = {k: v for k, v in cache.items()}          # what the broker re-reads from Postgres
    assert tick(cfg(), at(TODAY, "10:06"), adapter=adapter, cache=restored) == {}
    assert tick(cfg(), at(TODAY, "10:11"), adapter=adapter, cache=restored) == {}


def test_an_intraday_leg_is_bought_again_after_an_exit_under_the_ceiling(world):
    adapter = FakeAdapter(cash=40000.0)
    adapter._counts = {"TQQQ": {"buy": 3, "sell": 3}}
    assert tick(cfg(), at(TODAY, "10:01"), adapter=adapter).get("TQQQ") == 1


def test_an_intraday_leg_is_not_bought_when_only_the_exit_slot_is_left(world, capsys):
    adapter = FakeAdapter(cash=40000.0)
    adapter._counts = {"TQQQ": {"buy": 8, "sell": 7}}          # 15 of 16: the last is the exit's
    out = tick(cfg(), at(TODAY, "10:01"), adapter=adapter)
    assert "TQQQ" not in out
    assert "kept for the exit" in capsys.readouterr().out


def test_an_adapter_that_cannot_count_keeps_the_old_no_re_entry_rule(world):
    adapter = OldAdapter(cash=40000.0, ordered={"TQQQ": {"sell"}})
    assert "TQQQ" not in tick(cfg(), at(TODAY, "10:01"), adapter=adapter)


def test_a_symbol_outside_the_intraday_legs_keeps_one_buy_a_day(world):
    adapter = FakeAdapter(cash=20000.0, positions={"SPY": 40.0}, ordered={"UPRO": {"buy"}})
    cache = {}
    tick(cfg(), at(TODAY, "10:01"), adapter=adapter, cache=cache)
    adapter._positions["TQQQ"] = 400.0
    adapter._cash = 30000.0
    out = tick(cfg(), at(TODAY, "15:46"), adapter=adapter, cache=cache)
    assert "UPRO" not in out and "UPRO" not in cache["_strategy_lab_live"]["pending"]


# ── the PDT floor ─────────────────────────────────────────────────────────

def test_a_9_6k_paper_account_trades(world):
    """No $25k PDT floor any more (FINRA retired the rule on 2026-06-04)."""
    assert tick(cfg(), at(TODAY, "10:01"), adapter=FakeAdapter(cash=9600.0)).get("TQQQ") == 1


def test_below_the_floor_no_decision_is_made_but_the_flatten_still_runs(world, capsys):
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), adapter=FakeAdapter(cash=1500.0), cache=cache) == {}
    assert "live_min_equity_usd" in capsys.readouterr().out
    assert "_strategy_lab_blend" not in cache
    out = tick(cfg(), at(TODAY, "15:46"), adapter=FakeAdapter(cash=0.0, positions={"TQQQ": 30.0}))
    assert out.get("TQQQ") == -1
    assert tick(cfg(live_min_equity_usd=25000), at(TODAY, "10:01"),
                adapter=FakeAdapter(cash=9600.0)) == {}


# ── the live log ──────────────────────────────────────────────────────────

@pytest.fixture
def live_log():
    """Every line intellistock_logger fans out: the broker attaches the
    instance's live-trading log file to it as a context sink, and a buffer
    sink sees the same lines."""
    from intellistock_logger import intellistock_logger
    lines = []
    intellistock_logger.set_context_log_buffer("test_strategy_lab_live_log", lines, max_lines=10000)
    yield lines
    intellistock_logger.clear_context_log_buffer("test_strategy_lab_live_log")


def lab_lines(lines, text=""):
    return [ln for ln in lines if "StrategyLab" in ln and text in ln]


def test_lane_lines_reach_the_instance_live_log_file(world, tmp_path):
    """The broker's live-trading log sink (_open_live_trading_log) is a file
    attached to intellistock_logger's "live_trading" context."""
    from intellistock_logger import intellistock_logger
    assert lane._lane_logger is intellistock_logger
    path = tmp_path / "live.log"
    with open(path, "w", encoding="utf-8", buffering=1) as fh:
        intellistock_logger.set_context_log_file("live_trading", fh)
        try:
            assert tick(cfg(), at(TODAY, "10:01")).get("TQQQ") == 1
        finally:
            intellistock_logger.set_context_log_file("live_trading", None)
    text = path.read_text(encoding="utf-8")
    assert "StrategyLab[blend]" in text
    assert "StrategyLab[live] 10:01 |" in text and "orders=TQQQ BUY" in text


def test_without_the_logger_a_lane_line_is_printed(monkeypatch, capsys):
    monkeypatch.setattr(lane, "_lane_logger", None)
    lane._log("StrategyLab[live] hello", "cyan")
    assert capsys.readouterr().out == "StrategyLab[live] hello\n"


def test_a_failing_logger_falls_back_to_print(monkeypatch, capsys):
    class Broken:
        def log(self, *args, **kwargs):
            raise OSError("disk full")
    monkeypatch.setattr(lane, "_lane_logger", Broken())
    lane._log("StrategyLab[live] hello", "cyan")
    assert capsys.readouterr().out == "StrategyLab[live] hello\n"


def test_a_slot_that_trades_nothing_says_so_once(world, live_log):
    world["data"] = market_data(qqq_today=[100.0] * 26)       # QQQ never leaves its band
    c, cache = cfg(mode="noise_momentum"), {}
    for hhmm in ("10:01", "10:06", "10:11", "10:16", "10:31"):
        assert tick(c, at(TODAY, hhmm), cache=cache) == {}, hhmm
    said = lab_lines(live_log, "StrategyLab[live]")
    assert len(said) == 2, said
    assert "StrategyLab[live] 10:01 | 10:00 slot: no trade (FLAT QQQ px 100.0000" in said[0]
    assert "nothing to change) | orders=none" in said[0]
    assert "StrategyLab[live] 10:31 | 10:30 slot: no trade (FLAT QQQ" in said[1]
    assert cache["_strategy_lab_live"]["notes"][0].startswith("10:30 slot: no trade (FLAT QQQ")


def test_a_slot_waiting_for_its_bar_is_logged_once(world, live_log):
    data = world["data"]
    late = iso(TODAY, 585)                          # the 09:45-10:00 bar, not yet published
    world["data"] = {s: [b for b in bars if not (s == "QQQ" and b["t"] == late)] for s, bars in data.items()}
    cache = {}
    assert tick(cfg(), at(TODAY, "10:01"), cache=cache) == {}
    assert tick(cfg(), at(TODAY, "10:06"), cache=cache) == {}
    waiting = lab_lines(live_log, "waiting for the bar of noise_momentum|%s|10:00" % TODAY.isoformat())
    assert len(waiting) == 1 and "StrategyLab[live] 10:01 |" in waiting[0]
    world["data"] = data                            # published by 10:11: the slot trades
    assert tick(cfg(), at(TODAY, "10:11"), cache=cache).get("TQQQ") == 1
    assert len(lab_lines(live_log, "StrategyLab[live] 10:11 |")) == 1


def test_a_leg_still_to_flatten_is_logged_once_not_every_tick(world, live_log):
    adapter = FakeAdapter(cash=0.0, positions={"TQQQ": 400.0})     # the sell has not filled
    c, cache = cfg(mode="noise_momentum"), {}
    for hhmm in ("15:46", "15:51", "15:56"):
        assert tick(c, at(TODAY, hhmm), adapter=adapter, cache=cache).get("TQQQ") == -1, hhmm
    flat = lab_lines(live_log, "flat by the close")
    assert len(flat) == 1 and "StrategyLab[live] 15:46 |" in flat[0] and "orders=TQQQ SELL" in flat[0]
    assert cache["_strategy_lab_live"]["notes"] == ["flat by the close: TQQQ held at 15:56"]


def test_a_slot_whose_orders_the_live_guards_drop_says_why(world, live_log):
    adapter = FakeAdapter(cash=40000.0)
    adapter._counts = {"TQQQ": {"buy": 8, "sell": 7}}          # 15 of 16: the last is the exit's
    assert "TQQQ" not in tick(cfg(), at(TODAY, "10:01"), adapter=adapter)
    line, = lab_lines(live_log, "StrategyLab[live] 10:01 |")
    assert "10:00 slot: no trade (" in line and "its orders were not sent)" in line
    assert "not buying TQQQ: 15 of 16 orders sent today" in line and "orders=none" in line


def test_the_slot_summary_names_the_slot_and_why_it_sent_nothing():
    row = {"slot": "noise_momentum|2026-09-30|12:30", "refused": "",
           "notes": ["FLAT QQQ px 100.0000 band [99.0000, 101.0000]"]}
    assert live.slot_summary(row) == (
        "12:30 slot: no trade (FLAT QQQ px 100.0000 band [99.0000, 101.0000]; nothing to change)")
    assert live.slot_summary(row, had_orders=True).endswith("; its orders were not sent)")
    refused = {"slot": "ibs_overlay|2026-09-30|15:45", "notes": [],
               "refused": "no regular-session bars for SPY on 2026-09-30"}
    assert live.slot_summary(refused) == (
        "15:45 slot: no trade (no regular-session bars for SPY on 2026-09-30)")
    blend = {"slot": "blend|0:ibs_overlay|2026-09-30|15:45, 1:noise_momentum|2026-09-30|15:45",
             "refused": "no sleeve decided", "notes": ["ibs: no trade - no bars"]}
    assert live.slot_summary(blend) == "15:45 slot: no trade (no sleeve decided | ibs: no trade - no bars)"


def test_the_log_signature_ignores_moving_numbers_but_not_the_slot_or_the_orders():
    day, slot = TODAY.isoformat(), "noise_momentum|%s|15:45" % TODAY.isoformat()
    sig = live.log_signature(day, slot, ["flat by the close: TQQQ held at 15:46"], {"TQQQ": -1})
    assert sig == live.log_signature(day, slot, ["flat by the close: TQQQ held at 15:51"], {"TQQQ": -1})
    assert sig == live.log_signature(day, slot, ["flat by the close: TQQQ held at 15:46"], {"TQQQ": -1})
    for other in (live.log_signature(day, "noise_momentum|x|15:15", ["flat by the close: TQQQ held at 15:46"], {"TQQQ": -1}),
                  live.log_signature(day, slot, ["flat by the close: SQQQ held at 15:46"], {"SQQQ": -1}),
                  live.log_signature(day, slot, ["flat by the close: TQQQ held at 15:46"], {"TQQQ": -1, "UPRO": 1}),
                  live.log_signature("2099-01-02", slot, ["flat by the close: TQQQ held at 15:46"], {"TQQQ": -1})):
        assert other != sig
    assert live.log_signature(day, slot, [], {}) == ""
