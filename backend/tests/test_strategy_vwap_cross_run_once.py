"""Wrapper tests for Strategy VWAP Cross: the broker contract at 1-minute
steps, and one synthetic session against the real PortfolioEmulator with
orders filled on the NEXT step, as the engine fills them."""
import math
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# ONLY backend/ goes on the path (see test_strategy_xs_run_once.py for why).
_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

from strategies.strategy_vwap_cross import StrategyVwapCross  # noqa: E402
from strategy_vwap_cross import DEFAULTS  # noqa: E402

NY = ZoneInfo("America/New_York")
PREV, DAY = date(2026, 11, 30), date(2026, 12, 1)
SYMBOLS = ["QQQ", "SQQQ", "TQQQ"]
LEG_PX = {"TQQQ": 50.0, "SQQQ": 20.0}


def ny(day, hhmm, seconds=0):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, seconds, tzinfo=NY)


def utc_naive(dt):
    """The engine's clock: a naive datetime meaning UTC."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def raw(dt, c, rng):
    t = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"t": t, "o": c, "h": c + rng / 2.0, "l": c - rng / 2.0, "c": c,
            "v": 1000.0}


def market(today, step_minutes=1):
    """QQQ 1-minute bars: an hour of yesterday at 100 (warms EMA50/ATR14), then
    today's closes; the legs at flat prices on the same stamps."""
    bars = {s: [] for s in SYMBOLS}
    stamps = [(ny(PREV, "15:00") + timedelta(minutes=i), 100.0, 1.0)
              for i in range(0, 60, step_minutes)]
    stamps += [(ny(DAY, "09:30") + timedelta(minutes=i), c, r)
               for i, (c, r) in enumerate(today)]
    for dt, c, r in stamps:
        bars["QQQ"].append(raw(dt, c, r))
        for leg, px in LEG_PX.items():
            bars[leg].append(raw(dt, px, 0.0))
    return bars


#: 09:30-09:32 flat, 09:33 closes above VWAP and EMA (a long at 09:34).
UP = [(100.0, 1.0)] * 3 + [(100.5, 1.0)]
#: ... closes below both (a short at 09:34).
DOWN = [(100.0, 1.0)] * 3 + [(99.5, 1.0)]


class FakeEmulator:
    def __init__(self, cash=1_000_000.0, positions=None, pending=()):
        self._cash = cash
        self._positions = dict(positions or {})
        self._pending = tuple(pending)

    def get_cash(self):
        return self._cash

    def get_buying_power(self, reserved=0.0, *, prices=None):
        return self._cash

    def get_positions(self):
        return dict(self._positions)

    def get_portfolio_value(self, prices=None):
        px = prices or {}
        return self._cash + sum(q * float(px.get(s, 0.0))
                                for s, q in self._positions.items())

    def pending_execution_symbols(self):
        return self._pending


def cfg(**overrides):
    value = dict(DEFAULTS, strategy_vwap_cross_enabled=True)
    value.update(overrides)
    return value


def run(now, data, emulator, cache, config=None, mode=None, prices=None):
    clock = utc_naive(now)
    if prices is None:
        prices = {}
        for sym, rows in (data or {}).items():
            done = [r for r in rows
                    if datetime.fromisoformat(r["t"].replace("Z", "+00:00"))
                    + timedelta(minutes=1) <= now]
            if done:
                prices[sym] = done[-1]["c"]
    return StrategyVwapCross().run_once(
        list(SYMBOLS), prices, clock, config or cfg(), {}, data=data,
        portfolio_emulator=emulator, strategy_cache=cache,
        time_increment="60", mode=mode)


def test_the_class_name_matches_the_brokers_camel_case_resolution():
    assert "".join(w.capitalize() for w in "strategy_vwap_cross".split("_")) \
        == StrategyVwapCross.__name__


def test_disabled_by_default():
    out = run(ny(DAY, "09:34"), market(UP), FakeEmulator(), {}, config=dict(DEFAULTS))
    assert out == {}


def test_live_or_blind_ticks_refuse():
    data = market(UP)
    for mode in ("FULL", "MONITOR", "IDLE"):
        assert run(ny(DAY, "09:34"), data, FakeEmulator(), {}, mode=mode) == {}
    assert run(ny(DAY, "09:34"), data, FakeEmulator(), {},
               config=cfg(_nexus_is_live_mode=True)) == {}
    assert run(ny(DAY, "09:34"), None, FakeEmulator(), {}) == {}     # live: data=None
    assert run(ny(DAY, "09:34"), data, None, {}) == {}
    assert run(ny(DAY, "09:34"), data, FakeEmulator(), {},
               config=cfg(short_symbol="TQQQ")) == {}


def test_no_signal_bars_or_coarse_bars_refuse():
    data = market(UP)
    assert run(ny(DAY, "09:34"), {"TQQQ": data["TQQQ"]}, FakeEmulator(), {}) == {}
    # A run at granularity "300" fetches 5-minute bars: refused, no state.
    coarse = {s: [raw(ny(DAY, "09:30") + timedelta(minutes=5 * i), 100.0 + i, 1.0)
                  for i in range(20)] for s in SYMBOLS}
    cache = {}
    assert run(ny(DAY, "11:30"), coarse, FakeEmulator(), cache) == {}
    assert "_strategy_vwap_cross_state" not in cache
    assert cache["_strategy_vwap_cross_logged"]["interval"] == "2026-12-01"


def test_a_cross_up_buys_the_long_leg_sized_to_the_risk():
    cache = {}
    out = run(ny(DAY, "09:34"), market(UP), FakeEmulator(), cache)
    assert out["TQQQ"] == 1 and "SQQQ" not in out
    sizes = out["_nexus_position_sizes"]
    # ATR14 = 1.0 at QQQ 100.5: notional = 1000 / (2 * 1 / 100.5 * 3).
    assert sizes["TQQQ"]["buy_cash"] == round(1000 / (2 / 100.5 * 3), 2)
    assert sizes["_cash_reserve_floor_pct"] == 0.0
    assert out["_nexus_executable_buys"] == ["TQQQ"]
    assert out["_nexus_discovered"] == SYMBOLS
    assert out["_nexus_sell_enforcement"] == [] and out["_nexus_action_intents"] == {}
    last = cache["_strategy_vwap_cross_last"]["action"]
    assert last["kind"] == "enter" and last["reason"] == "vwap+ema_up"


def test_a_cross_down_buys_the_short_leg():
    out = run(ny(DAY, "09:34"), market(DOWN), FakeEmulator(), {})
    assert out["SQQQ"] == 1 and "TQQQ" not in out


def test_the_size_is_capped_at_the_book():
    out = run(ny(DAY, "09:34"), market(UP), FakeEmulator(cash=10_000.0), {})
    # 16,750 wanted, 10,000 of NAV: the whole book less the cost haircut.
    assert out["_nexus_position_sizes"]["TQQQ"]["buy_cash"] == round(10_000 * 0.994, 2)


def test_the_buy_is_sized_from_buying_power_not_unsettled_cash():
    class Unsettled(FakeEmulator):
        def get_buying_power(self, reserved=0.0, *, prices=None):
            return 12_000.0                    # 5% of a day's sales withheld

    out = run(ny(DAY, "09:34"), market(UP), Unsettled(cash=1_000_000.0), {})
    assert out["_nexus_position_sizes"]["TQQQ"]["buy_cash"] == round(12_000 * 0.994, 2)


def test_an_unclosed_bar_is_invisible():
    data = market(UP)
    cache = {}
    # 09:33:30: the 09:33 bar (the cross) is still forming.
    for t in (ny(DAY, "09:31"), ny(DAY, "09:32"), ny(DAY, "09:33"),
              ny(DAY, "09:33", 30)):
        assert run(t, data, FakeEmulator(), cache) == {}
    assert run(ny(DAY, "09:34"), data, FakeEmulator(), cache)["TQQQ"] == 1


def test_one_position_at_a_time_then_take_profit_sells_with_an_etf_intent():
    today = UP + [(100.6, 0.2), (99.0, 0.2), (101.2, 0.2)]
    data = market(today)
    cache = {}
    assert run(ny(DAY, "09:34"), data, FakeEmulator(), cache)["TQQQ"] == 1
    # The order is pending at the next step: nothing.
    assert run(ny(DAY, "09:35"), data, FakeEmulator(pending=("TQQQ",)), cache) == {}
    held = FakeEmulator(cash=983_250.0, positions={"TQQQ": 335.0})
    # 09:35 bar closes at 99.0, below both lines: ignored while holding.
    assert run(ny(DAY, "09:36"), data, held, cache) == {}
    # 09:36 bar's high reaches the TP (100.5 + 0.5 x 1.0 = 101.0).
    out = run(ny(DAY, "09:37"), data, held, cache)
    assert out["TQQQ"] == -1 and "SQQQ" not in out
    assert out["_nexus_position_sizes"]["TQQQ"] == {"sell_fraction": 1.0}
    assert out["_nexus_action_intents"] == {"TQQQ": "etf_sell"}
    assert out["_nexus_sell_enforcement"] == ["TQQQ"]
    stats = cache["_strategy_vwap_cross_state"]["stats"]
    assert stats == {"entries_long": 1}


def test_flat_at_1555():
    today = UP + [(100.5, 0.2)] * (6 * 60 + 21)          # 09:34 .. 15:54 bars
    data = market(today)
    cache = {}
    assert run(ny(DAY, "09:34"), data, FakeEmulator(), cache)["TQQQ"] == 1
    held = FakeEmulator(cash=983_250.0, positions={"TQQQ": 335.0})
    assert run(ny(DAY, "15:54"), data, held, cache) == {}
    out = run(ny(DAY, "15:55"), data, held, cache)
    assert out["TQQQ"] == -1
    assert cache["_strategy_vwap_cross_last"]["action"]["reason"] == "flatten"


def test_a_leg_the_broker_did_not_quote_is_priced_from_its_last_closed_bar():
    data = market(UP)
    out = run(ny(DAY, "09:34"), data, FakeEmulator(), {}, prices={"QQQ": 100.5})
    assert out["TQQQ"] == 1


# -- one session against the real PortfolioEmulator --------------------------

def _session(seed):
    """A random-walk QQQ day with TQQQ / SQQQ moving 3x / -3x its minute
    return, plus an hour of the previous afternoon for warm-up."""
    rng = random.Random(seed)
    bars = {s: [] for s in SYMBOLS}
    q, t3, s3 = 500.0, 50.0, 20.0
    stamps = [ny(PREV, "15:00") + timedelta(minutes=i) for i in range(60)]
    stamps += [ny(DAY, "08:00") + timedelta(minutes=i) for i in range(60 * 12)]
    for dt in stamps:
        local = dt.astimezone(NY)
        rth = (9 * 60 + 30) <= local.hour * 60 + local.minute < 16 * 60
        r = rng.gauss(0.0, 0.0006) if rth or local.date() == PREV else 0.0
        q, t3, s3 = q * (1 + r), t3 * (1 + 3 * r), s3 * (1 - 3 * r)
        wick = abs(rng.gauss(0.0, 0.0004))
        for sym, px in (("QQQ", q), ("TQQQ", t3), ("SQQQ", s3)):
            bars[sym].append({"t": dt.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"), "o": px, "h": px * (1 + wick),
                "l": px * (1 - wick), "c": px, "v": 1000.0, "_dt": dt})
    return bars


def test_a_session_at_one_minute_steps_trades_one_position_at_a_time_and_ends_flat():
    from portfolio_emulator import PortfolioEmulator

    bars = _session(seed=11)
    emu = PortfolioEmulator(initial_cash=1_000_000.0)
    cache, queued, entries, exits = {}, [], 0, 0
    now = ny(DAY, "08:01")
    while now <= ny(DAY, "16:30"):
        visible = {s: [{k: v for k, v in b.items() if k != "_dt"}
                       for b in rows if b["_dt"] + timedelta(minutes=1) <= now]
                   for s, rows in bars.items()}
        prices = {s: rows[-1]["c"] for s, rows in visible.items() if rows}
        # The engine fills the previous step's orders before the lane runs.
        for sym, score, size in queued:
            if score == -1 and emu.get_positions().get(sym):
                emu.sell(sym, emu.get_positions()[sym] * size["sell_fraction"],
                         prices[sym], timestamp=utc_naive(now))
            elif score == 1:
                shares = math.floor(size["buy_cash"] / prices[sym])
                emu.buy(sym, shares, prices[sym], timestamp=utc_naive(now))
        queued = []
        held = {s for s, q in emu.get_positions().items() if q > 0}
        assert len(held) <= 1, (now, held)          # never both legs
        out = StrategyVwapCross().run_once(
            list(SYMBOLS), prices, utc_naive(now), cfg(), {}, data=visible,
            portfolio_emulator=emu, strategy_cache=cache, time_increment="60")
        sizes = out.get("_nexus_position_sizes") or {}
        for sym in SYMBOLS:
            if out.get(sym) == 1:
                assert not held, (now, "entry while holding", held)
                entries += 1
            elif out.get(sym) == -1:
                exits += 1
            if out.get(sym) in (1, -1):
                queued.append((sym, out[sym], sizes[sym]))
        now += timedelta(minutes=1)
    assert entries >= 3, "anti-vacuity: the session must trade"
    assert exits == entries
    assert not any(q > 0 for q in emu.get_positions().values())
    stats = cache["_strategy_vwap_cross_state"]["stats"]
    closed = sum(v for k, v in stats.items() if k.startswith("exit_"))
    assert closed == stats.get("entries_long", 0) + stats.get("entries_short", 0)
    # Every trade is a same-day round trip that ends by the 15:55 flatten.
    last_sell = max(t["timestamp"] for t in emu.get_trade_history()
                    if t["action"].lower() == "sell")
    assert last_sell <= utc_naive(ny(DAY, "15:56"))
