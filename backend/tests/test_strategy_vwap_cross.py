"""Pure tests for Strategy VWAP Cross: indicators, crosses, sizing, exits,
brakes and the entry/exit state machine."""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

from strategy_vwap_cross import (  # noqa: E402
    DEFAULTS, brake_reason, brake_usd, cross_direction, entry_signal,
    exit_trigger, lane_symbols, line_crosses, new_closed_bars, new_indicators,
    new_state, open_trade, position_notional, position_weight, rth_bar,
    session_times, step, strategy_vwap_cross_universe, symbols_refusal,
    update_indicators,
)

NY = ZoneInfo("America/New_York")
DAY = date(2026, 12, 1)          # a Tuesday
NEXT = date(2026, 12, 2)
EARLY = date(2026, 11, 27)       # the day after Thanksgiving: 13:00 close


def cfg(**overrides):
    value = dict(DEFAULTS)
    value.update(overrides)
    return value


def ny(day, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=NY)


def plus(hhmm, minutes):
    h, m = (int(x) for x in hhmm.split(":"))
    total = h * 60 + m + minutes
    return "%02d:%02d" % divmod(total, 60)


def raw(day, hhmm, c, rng=0.2, v=1000.0, hl=True):
    """A raw Alpaca 1-minute bar stamped at its OPEN (NY time hhmm)."""
    t = ny(day, hhmm).astimezone(timezone.utc)
    bar = {"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": c, "c": c, "v": v}
    if hl:
        bar.update(h=c + rng / 2.0, l=c - rng / 2.0)
    return bar


def bar(day, hhmm, c, **kw):
    out = rth_bar(raw(day, hhmm, c, **kw))
    assert out is not None, (day, hhmm)
    return out


def feed(ind, day, start, closes, c=None, **kw):
    for i, close in enumerate(closes):
        update_indicators(ind, bar(day, plus(start, i), close, **kw), c or DEFAULTS)
    return ind


# -- defaults, symbols, schema -------------------------------------------------

def test_the_defaults_are_the_recovered_rules_and_the_lane_is_off():
    assert DEFAULTS["strategy_vwap_cross_enabled"] is False
    assert lane_symbols(DEFAULTS) == ("QQQ", "TQQQ", "SQQQ")
    assert (DEFAULTS["ema_period"], DEFAULTS["atr_period"]) == (50, 14)
    assert (DEFAULTS["tp_atr_mult"], DEFAULTS["sl_atr_mult"]) == (0.5, 2.0)
    assert DEFAULTS["risk_per_trade_usd"] == 1000.0
    assert DEFAULTS["leverage"] == 3.0
    assert (DEFAULTS["entry_start_et"], DEFAULTS["entry_end_et"],
            DEFAULTS["flatten_et"]) == ("09:31", "15:45", "15:55")
    assert DEFAULTS["daily_profit_brake_usd"] is None
    assert DEFAULTS["daily_loss_brake_usd"] is None
    assert DEFAULTS["use_vwap"] is True and DEFAULTS["use_ema"] is True
    assert DEFAULTS["max_position_pct"] == 1.0


def test_the_header_config_is_exactly_the_module_defaults():
    wrapper = os.path.join(_backend, "strategies", "strategy_vwap_cross.py")
    text = open(wrapper, encoding="utf-8").read()
    match = re.search(r"# INTELLISTOCK_SCHEMA: (.*)", text)
    assert match, "the wrapper lost its INTELLISTOCK_SCHEMA header"
    schema = json.loads(match.group(1))
    assert schema["strategy"] == "strategy_vwap_cross"
    assert schema["execution_scope"] == "run_once"
    assert schema["config"] == json.loads(json.dumps(DEFAULTS))
    assert "# INTELLISTOCK_DESCRIPTION: " in text


def test_symbols_are_upper_cased_and_must_have_two_distinct_legs():
    c = cfg(signal_symbol=" spy ", long_symbol="upro", short_symbol="")
    assert lane_symbols(c) == ("SPY", "UPRO", "SQQQ")
    assert strategy_vwap_cross_universe(DEFAULTS) == ["QQQ", "SQQQ", "TQQQ"]
    assert symbols_refusal(DEFAULTS) == ""
    assert symbols_refusal(cfg(long_symbol="TQQQ", short_symbol="tqqq"))
    # The signal may also be a traded leg (QQQ long, PSQ short, leverage 1).
    assert symbols_refusal(cfg(long_symbol="QQQ", short_symbol="PSQ")) == ""


# -- bars and the point-in-time boundary --------------------------------------

def test_only_regular_hours_bars_count():
    assert rth_bar(raw(DAY, "09:29", 100.0)) is None        # pre-market
    first = rth_bar(raw(DAY, "09:30", 100.0))
    assert first["end_min"] == 9 * 60 + 31 and first["day"] == "2026-12-01"
    assert rth_bar(raw(DAY, "15:59", 100.0))["end_min"] == 16 * 60
    assert rth_bar(raw(DAY, "16:00", 100.0)) is None        # after hours
    assert rth_bar(raw(date(2026, 12, 5), "10:00", 100.0)) is None  # Saturday
    assert rth_bar(raw(EARLY, "12:59", 100.0)) is not None
    assert rth_bar(raw(EARLY, "13:00", 100.0)) is None      # early close
    assert rth_bar(raw(DAY, "10:00", 0.0)) is None          # no close
    close_only = rth_bar(raw(DAY, "10:00", 100.0, hl=False))
    assert close_only["h"] is None and close_only["l"] is None


def test_a_bar_is_visible_only_after_it_has_closed():
    bars = [raw(DAY, plus("09:28", i), 100.0 + i) for i in range(7)]  # 09:28-09:34
    # At 09:33:00 the 09:32 bar has just closed; the 09:33 bar is forming.
    seen, last = new_closed_bars(bars, None, ny(DAY, "09:33"))
    assert [b["end_min"] for b in seen] == [571, 572, 573]       # 09:30-09:32
    assert seen[-1]["c"] == 104.0
    # 30 s later nothing new has closed.
    again, last2 = new_closed_bars(bars, last, ny(DAY, "09:33") + timedelta(seconds=30))
    assert again == [] and last2 == last
    # At 09:35 only the two newly closed bars come back.
    more, _ = new_closed_bars(bars, last, ny(DAY, "09:35"))
    assert [b["end_min"] for b in more] == [574, 575]


def test_extended_hours_bars_advance_the_cursor_but_are_not_used():
    bars = [raw(DAY, "15:59", 100.0), raw(DAY, "16:00", 101.0), raw(DAY, "16:01", 102.0)]
    seen, last = new_closed_bars(bars, None, ny(DAY, "16:05"))
    assert [b["c"] for b in seen] == [100.0]
    assert last == int(ny(DAY, "16:01").timestamp())


def test_the_first_call_reads_at_most_the_seed():
    bars = [raw(DAY, plus("09:30", i), 100.0) for i in range(30)]
    seen, _ = new_closed_bars(bars, None, ny(DAY, "11:00"), seed=10)
    assert len(seen) == 10 and seen[-1]["end_min"] == 9 * 60 + 60


# -- indicators ----------------------------------------------------------------

def test_vwap_is_volume_weighted_typical_price_and_resets_each_session():
    ind = new_indicators()
    update_indicators(ind, bar(DAY, "09:30", 100.0, rng=2.0, v=100.0), DEFAULTS)
    update_indicators(ind, bar(DAY, "09:31", 103.0, rng=0.0, v=300.0), DEFAULTS)
    # typical prices 100 and 103 -> (100*100 + 103*300) / 400
    assert ind["vwap"] == pytest.approx((100 * 100 + 103 * 300) / 400)
    assert ind["vwap_source"] == "volume"
    assert ind["prev_vwap"] == pytest.approx(100.0)
    update_indicators(ind, bar(NEXT, "09:30", 90.0, v=50.0), DEFAULTS)
    assert ind["vwap"] == pytest.approx(90.0)
    assert ind["prev_vwap"] is None        # no VWAP cross on a session's first bar


def test_vwap_falls_back_to_a_time_weighted_mean_without_volume():
    ind = new_indicators()
    feed(ind, DAY, "09:30", [100.0, 102.0, 107.0], v=0.0)
    assert ind["vwap"] == pytest.approx(103.0)
    assert ind["vwap_source"] == "time"


def test_ema_matches_the_recursion_and_runs_across_sessions():
    c = cfg(ema_period=3)
    ind = new_indicators()
    feed(ind, DAY, "15:57", [10.0, 11.0, 12.0], c=c)
    alpha = 2.0 / 4.0
    e = 10.0
    for x in (11.0, 12.0):
        e += alpha * (x - e)
    assert ind["ema"] == pytest.approx(e)
    feed(ind, NEXT, "09:30", [20.0], c=c)                  # no reset overnight
    assert ind["ema"] == pytest.approx(e + alpha * (20.0 - e))
    assert ind["prev_ema"] == pytest.approx(e)


def test_the_ema_is_not_a_line_until_it_has_its_period():
    c = cfg(ema_period=3, use_vwap=False)
    ind = new_indicators()
    feed(ind, DAY, "09:30", [10.0, 10.0], c=c)
    assert line_crosses(ind, c) == {"ema": 0}
    feed(ind, DAY, "09:32", [10.0], c=c)                   # ready, prev not yet
    assert ind["prev_ema"] is None
    feed(ind, DAY, "09:33", [12.0], c=c)
    assert line_crosses(ind, c) == {"ema": 1}


def test_atr_is_the_mean_high_low_range_with_a_close_only_fallback():
    c = cfg(atr_period=3)
    ind = new_indicators()
    update_indicators(ind, bar(DAY, "09:30", 100.0, rng=1.0), c)
    update_indicators(ind, bar(DAY, "09:31", 100.0, rng=2.0), c)
    assert ind["atr"] is None                              # warming up
    update_indicators(ind, bar(DAY, "09:32", 100.0, rng=3.0), c)
    assert ind["atr"] == pytest.approx(2.0)
    update_indicators(ind, bar(DAY, "09:33", 100.0, rng=6.0), c)
    assert ind["atr"] == pytest.approx((2.0 + 3.0 + 6.0) / 3)
    # A close-only bar contributes abs(close - previous close).
    update_indicators(ind, bar(DAY, "09:34", 104.0, hl=False), c)
    assert ind["ranges"][-1] == pytest.approx(4.0)


# -- crosses -------------------------------------------------------------------

@pytest.mark.parametrize("prev_close, close, prev_line, line, want", [
    (99.0, 101.0, 100.0, 100.0, 1),     # crosses above
    (100.0, 100.5, 100.0, 100.2, 1),    # from ON the line counts (<=)
    (101.0, 99.0, 100.0, 100.0, -1),    # crosses below
    (100.0, 99.5, 100.0, 99.8, -1),     # from ON the line counts (>=)
    (101.0, 102.0, 100.0, 100.0, 0),    # stays above
    (99.0, 98.0, 100.0, 100.0, 0),      # stays below
    (99.0, 100.0, 100.0, 100.0, 0),     # touches, does not cross
    (None, 101.0, 100.0, 100.0, 0),
    (99.0, 101.0, None, 100.0, 0),
])
def test_cross_direction(prev_close, close, prev_line, line, want):
    assert cross_direction(prev_close, close, prev_line, line) == want


def _ind(prev_close, close, prev_vwap, vwap, prev_ema, ema):
    ind = new_indicators()
    ind.update(prev_close=prev_close, close=close, prev_vwap=prev_vwap,
               vwap=vwap, prev_ema=prev_ema, ema=ema, ema_n=10_000)
    return ind


def test_either_line_fires_in_both_directions():
    up_vwap = _ind(99.0, 101.0, 100.0, 100.0, 90.0, 90.0)
    up_ema = _ind(99.0, 101.0, 80.0, 80.0, 100.0, 100.0)
    down_vwap = _ind(101.0, 99.0, 100.0, 100.0, 110.0, 110.0)
    down_ema = _ind(101.0, 99.0, 120.0, 120.0, 100.0, 100.0)
    assert entry_signal(up_vwap, DEFAULTS) == 1
    assert entry_signal(up_ema, DEFAULTS) == 1
    assert entry_signal(down_vwap, DEFAULTS) == -1
    assert entry_signal(down_ema, DEFAULTS) == -1
    both_up = _ind(99.0, 101.0, 100.0, 100.0, 100.5, 100.5)
    assert entry_signal(both_up, DEFAULTS) == 1
    assert line_crosses(both_up, DEFAULTS) == {"vwap": 1, "ema": 1}


def test_a_disabled_line_never_fires():
    up_vwap = _ind(99.0, 101.0, 100.0, 100.0, 90.0, 90.0)
    assert entry_signal(up_vwap, cfg(use_vwap=False)) == 0
    up_ema = _ind(99.0, 101.0, 80.0, 80.0, 100.0, 100.0)
    assert entry_signal(up_ema, cfg(use_ema=False)) == 0
    assert entry_signal(up_ema, cfg(use_ema=False, use_vwap=False)) == 0


def test_lines_crossing_in_opposite_directions_is_no_signal():
    # VWAP fell from 100 to 99 and the EMA rose from 99 to 101 while the
    # close went 99.5 -> 100: above the VWAP now, below the EMA now.
    mixed = _ind(99.5, 100.0, 100.0, 99.0, 99.0, 101.0)
    assert line_crosses(mixed, DEFAULTS) == {"vwap": 1, "ema": -1}
    assert entry_signal(mixed, DEFAULTS) == 0


# -- sizing ---------------------------------------------------------------------

def test_size_risks_the_configured_dollars_at_the_stop():
    # QQQ 500, ATR 0.30: a 2 x ATR stop is 0.12% of QQQ, 0.36% of a 3x leg.
    notional = position_notional(500.0, 0.30, DEFAULTS)
    assert notional == pytest.approx(1000.0 / (2 * 0.30 / 500.0 * 3))
    assert notional * 3 * (2 * 0.30 / 500.0) == pytest.approx(1000.0)
    assert position_weight(1_000_000.0, 500.0, 0.30, DEFAULTS) == pytest.approx(
        notional / 1_000_000.0)
    # Half the ATR doubles the size; double the risk doubles it too.
    assert position_notional(500.0, 0.15, DEFAULTS) == pytest.approx(2 * notional)
    assert position_notional(500.0, 0.30, cfg(risk_per_trade_usd=2000)) == \
        pytest.approx(2 * notional)
    # Leverage 1 (QQQ itself) needs three times the notional.
    assert position_notional(500.0, 0.30, cfg(leverage=1.0)) == pytest.approx(3 * notional)


def test_size_is_capped_at_max_position_pct_and_never_above_the_book():
    assert position_weight(100_000.0, 500.0, 0.30, DEFAULTS) == 1.0
    assert position_weight(100_000.0, 500.0, 0.30, cfg(max_position_pct=0.4)) == 0.4
    assert position_weight(100_000.0, 500.0, 0.30, cfg(max_position_pct=3.0)) == 1.0


@pytest.mark.parametrize("nav, price, atr", [
    (0.0, 500.0, 0.3), (100_000.0, 0.0, 0.3), (100_000.0, 500.0, 0.0),
    (100_000.0, 500.0, float("nan")), (100_000.0, None, 0.3), (None, 500.0, 0.3),
])
def test_size_is_zero_when_it_cannot_be_measured(nav, price, atr):
    assert position_weight(nav, price, atr, DEFAULTS) == 0.0


# -- exits ----------------------------------------------------------------------

def _trade(side, ref=100.0, atr=1.0, c=None):
    ind = new_indicators()
    ind.update(close=ref, atr=atr, bar_day="2026-12-01", bar_ts=0)
    return open_trade(side, ind, 0.5, "TQQQ" if side > 0 else "SQQQ", c or DEFAULTS)


def test_levels_hang_off_the_signal_close_and_atr_at_entry():
    long_, short = _trade(1), _trade(-1)
    assert (long_["tp"], long_["sl"]) == (100.5, 98.0)
    assert (short["tp"], short["sl"]) == (99.5, 102.0)


def test_take_profit_and_stop_for_both_sides():
    long_, short = _trade(1), _trade(-1)
    assert exit_trigger(long_, bar(DAY, "10:00", 100.45, rng=0.2), DEFAULTS) == "take_profit"
    assert exit_trigger(long_, bar(DAY, "10:00", 98.05, rng=0.2), DEFAULTS) == "stop"
    assert exit_trigger(long_, bar(DAY, "10:00", 100.2, rng=0.2), DEFAULTS) is None
    assert exit_trigger(short, bar(DAY, "10:00", 99.55, rng=0.2), DEFAULTS) == "take_profit"
    assert exit_trigger(short, bar(DAY, "10:00", 101.95, rng=0.2), DEFAULTS) == "stop"
    assert exit_trigger(short, bar(DAY, "10:00", 99.8, rng=0.2), DEFAULTS) is None


def test_a_bar_through_both_levels_is_a_stop():
    assert exit_trigger(_trade(1), bar(DAY, "10:00", 100.0, rng=6.0), DEFAULTS) == "stop"
    assert exit_trigger(_trade(-1), bar(DAY, "10:00", 100.0, rng=6.0), DEFAULTS) == "stop"


def test_close_mode_ignores_the_wicks():
    c = cfg(exit_on_bar_extremes=False)
    wick = bar(DAY, "10:00", 100.2, rng=1.0)               # high 100.7 > TP
    assert exit_trigger(_trade(1), wick, DEFAULTS) == "take_profit"
    assert exit_trigger(_trade(1, c=c), wick, c) is None
    assert exit_trigger(_trade(1, c=c), bar(DAY, "10:00", 100.5, rng=1.0), c) == "take_profit"


def test_session_times_move_with_an_early_close():
    assert session_times(DAY, DEFAULTS) == (9 * 60 + 31, 15 * 60 + 45, 15 * 60 + 55)
    assert session_times(EARLY, DEFAULTS) == (9 * 60 + 31, 12 * 60 + 45, 12 * 60 + 55)
    custom = cfg(entry_start_et="10:00", entry_end_et="15:00", flatten_et="15:30")
    assert session_times(DAY, custom) == (600, 900, 930)
    assert session_times(DAY, cfg(flatten_et="garbage")) == (571, 945, 955)


# -- brakes ---------------------------------------------------------------------

@pytest.mark.parametrize("value, want", [
    (None, None), (0, None), (-5, None), ("x", None), (True, None),
    (float("inf"), None), (750, 750.0), ("1200", 1200.0),
])
def test_brake_thresholds_parse_to_dollars_or_off(value, want):
    assert brake_usd({"daily_loss_brake_usd": value}, "daily_loss_brake_usd") == want


def test_brake_reasons():
    c = cfg(daily_profit_brake_usd=2000, daily_loss_brake_usd=1500)
    assert brake_reason(1999.0, c) is None
    assert brake_reason(2000.0, c) == "profit_brake"
    assert brake_reason(-1500.0, c) == "loss_brake"
    assert brake_reason(-1e9, DEFAULTS) is None and brake_reason(1e9, DEFAULTS) is None


# -- the state machine ----------------------------------------------------------

FLAT = {"long": 0.0, "short": 0.0, "pending": False}
PENDING = {"long": 0.0, "short": 0.0, "pending": True}
LONG = {"long": 100.0, "short": 0.0, "pending": False}
SHORT = {"long": 0.0, "short": 100.0, "pending": False}
NAV = 100_000.0
VWAP_ONLY = cfg(use_ema=False, atr_period=3)


def tick(state, day, hhmm, close, book=FLAT, nav=NAV, c=VWAP_ONLY, **kw):
    """One engine step at the close of the bar that opened at hhmm."""
    b = bar(day, hhmm, close, **kw)
    return step(state, [b], ny(day, plus(hhmm, 1)), book, nav, c)


def opened_long(c=VWAP_ONLY, nav=NAV):
    """Three flat bars, then a close above the VWAP: a long entry at 09:34."""
    state = new_state()
    for hhmm in ("09:30", "09:31", "09:32"):
        assert tick(state, DAY, hhmm, 100.0, rng=1.0, c=c, nav=nav)["kind"] == "none"
    action = tick(state, DAY, "09:33", 100.5, rng=1.0, c=c, nav=nav)
    return state, action


def test_a_cross_above_the_vwap_buys_the_long_leg():
    state, action = opened_long()
    assert action["kind"] == "enter" and action["side"] == 1
    assert action["symbol"] == "TQQQ" and action["reason"] == "vwap_up"
    # ATR 1.0 at QQQ 100.5: notional = 1000 / (2 * 1 / 100.5 * 3).
    assert action["weight"] == pytest.approx(1000 / (2 / 100.5 * 3) / NAV)
    trade = state["trade"]
    assert (trade["tp"], trade["sl"], trade["phase"]) == (101.0, 98.5, "entering")
    assert state["stats"] == {"entries_long": 1}


def test_a_cross_below_the_vwap_buys_the_short_leg():
    state = new_state()
    for hhmm in ("09:30", "09:31", "09:32"):
        tick(state, DAY, hhmm, 100.0, rng=1.0)
    action = tick(state, DAY, "09:33", 99.5, rng=1.0)
    assert action["kind"] == "enter" and action["side"] == -1
    assert action["symbol"] == "SQQQ" and action["reason"] == "vwap_down"
    assert (state["trade"]["tp"], state["trade"]["sl"]) == (99.0, 101.5)


def test_no_second_entry_while_an_order_is_in_flight_or_a_position_is_open():
    state, _ = opened_long()
    # Order still pending at the next step: nothing, whatever the bar does.
    assert tick(state, DAY, "09:34", 100.6, book=PENDING)["kind"] == "none"
    # Filled: a fresh cross DOWN through the VWAP is ignored (no reversal).
    action = tick(state, DAY, "09:35", 99.0, book=LONG)
    assert action == {"kind": "none", "reason": "holding"}
    assert state["trade"]["phase"] == "open"
    assert state["stats"] == {"entries_long": 1}


def test_take_profit_exits_then_the_lane_can_trade_again():
    state, _ = opened_long()
    tick(state, DAY, "09:34", 100.6, book=LONG)
    action = tick(state, DAY, "09:35", 100.95, book=LONG)     # high 101.05 >= 101
    assert action == {"kind": "exit", "reason": "take_profit", "symbol": "TQQQ"}
    # The sell has not filled yet: the exit is asked for again.
    assert tick(state, DAY, "09:36", 101.0, book=LONG)["kind"] == "exit"
    # Flat: the trade is closed and counted once.
    tick(state, DAY, "09:37", 101.0, book=FLAT)
    assert state["trade"] is None
    assert state["stats"] == {"entries_long": 1, "exit_take_profit": 1}


def test_a_stop_exits_a_short():
    state = new_state()
    for hhmm in ("09:30", "09:31", "09:32"):
        tick(state, DAY, hhmm, 100.0, rng=1.0)
    assert tick(state, DAY, "09:33", 99.5, rng=1.0)["side"] == -1
    action = tick(state, DAY, "09:34", 101.45, book=SHORT)    # high 101.55 >= 101.5
    assert action == {"kind": "exit", "reason": "stop", "symbol": "SQQQ"}


def test_an_exit_touched_while_the_entry_is_pending_still_counts():
    state, _ = opened_long()
    assert tick(state, DAY, "09:34", 101.2, book=PENDING)["kind"] == "none"
    assert state["trade"]["exit_reason"] == "take_profit"
    assert tick(state, DAY, "09:35", 101.2, book=LONG)["reason"] == "take_profit"


def test_the_signal_bar_itself_cannot_trigger_its_own_exit():
    state, _ = opened_long()
    assert state["trade"]["exit_reason"] is None       # 100.5 +- 0.5 wicks


def test_flat_by_the_close():
    state = new_state()
    for i in range(9):
        tick(state, DAY, plus("15:40", i), 100.0, rng=1.0)
    action = tick(state, DAY, "15:49", 100.5, rng=1.0)     # end 15:50: too late
    assert action["reason"] == "outside the entry window"
    state = new_state()
    for i in range(3):
        tick(state, DAY, plus("15:40", i), 100.0, rng=1.0)
    assert tick(state, DAY, "15:43", 100.5, rng=1.0)["kind"] == "enter"   # 15:44
    for i in range(10):                                   # 15:44 .. 15:53 bars
        assert tick(state, DAY, plus("15:44", i), 100.5, book=LONG)["kind"] == "none"
    action = tick(state, DAY, "15:54", 100.5, book=LONG)  # step at 15:55
    assert action == {"kind": "exit", "reason": "flatten", "symbol": "TQQQ"}


def test_flat_by_an_early_close():
    state = new_state()
    for i in range(3):
        tick(state, EARLY, plus("12:30", i), 100.0, rng=1.0)
    assert tick(state, EARLY, "12:33", 100.5, rng=1.0)["kind"] == "enter"
    for i in range(25):
        action = tick(state, EARLY, plus("12:34", i), 100.5, book=LONG)
        if action["kind"] == "exit":
            break
    assert action["reason"] == "flatten"
    assert plus("12:34", i + 1) == "12:55"


def test_a_position_the_lane_did_not_open_is_sold():
    action = step(new_state(), [], ny(DAY, "10:00"), LONG, NAV, VWAP_ONLY)
    assert action == {"kind": "exit", "reason": "orphan", "symbol": None}


def test_the_wrong_leg_is_sold():
    state, _ = opened_long()
    action = tick(state, DAY, "09:34", 100.6, book=SHORT)
    assert action == {"kind": "exit", "reason": "wrong_leg", "symbol": None}


def test_an_entry_that_never_filled_is_dropped_and_its_bar_not_reused():
    state, _ = opened_long()
    # Next step at the SAME instant (no new bar): flat, nothing pending.
    action = step(state, [], ny(DAY, "09:34"), FLAT, NAV, VWAP_ONLY)
    assert state["trade"] is None and state["stats"]["unfilled"] == 1
    assert action == {"kind": "none", "reason": "signal bar already used"}


def test_a_stale_bar_does_not_enter():
    state = new_state()
    for hhmm in ("09:30", "09:31", "09:32"):
        tick(state, DAY, hhmm, 100.0, rng=1.0)
    b = bar(DAY, "09:33", 100.5, rng=1.0)
    action = step(state, [b], ny(DAY, "09:40"), FLAT, NAV, VWAP_ONLY)
    assert action == {"kind": "none", "reason": "latest bar is stale"}


def test_the_first_bar_can_cross_the_overnight_ema_and_enter_at_0931():
    c = cfg(use_vwap=False, ema_period=3, atr_period=3)
    state = new_state()
    for i in range(5):
        tick(state, DAY, plus("15:50", i), 100.0, rng=1.0, c=c)
    action = tick(state, NEXT, "09:30", 101.0, rng=1.0, c=c)    # step at 09:31
    assert action["kind"] == "enter" and action["reason"] == "ema_up"
    # The previous day's 15:55 close is NOT an entry (window ends 15:45).
    state = new_state()
    for i in range(5):
        tick(state, DAY, plus("15:45", i), 100.0, rng=1.0, c=c)
    assert tick(state, DAY, "15:50", 101.0, rng=1.0, c=c)["kind"] == "none"


def test_no_entry_before_0931_or_after_1545():
    c = cfg(use_vwap=False, ema_period=3, atr_period=3, entry_start_et="09:35")
    state = new_state()
    for i in range(5):
        tick(state, DAY, plus("15:50", i), 100.0, rng=1.0, c=c)
    action = tick(state, NEXT, "09:30", 101.0, rng=1.0, c=c)
    assert action == {"kind": "none", "reason": "outside the entry window"}


def test_a_loss_brake_stops_new_entries_for_the_day_only():
    c = cfg(use_ema=False, atr_period=3, daily_loss_brake_usd=500)
    state = new_state()
    tick(state, DAY, "09:30", 100.0, rng=1.0, c=c, nav=NAV)       # day starts
    tick(state, DAY, "09:31", 100.0, rng=1.0, c=c, nav=NAV - 499)
    assert state["day"]["brake"] is None
    tick(state, DAY, "09:32", 100.0, rng=1.0, c=c, nav=NAV - 500)
    assert state["day"]["brake"] == "loss_brake"
    action = tick(state, DAY, "09:33", 100.5, rng=1.0, c=c, nav=NAV)  # a cross
    assert action == {"kind": "none", "reason": "loss_brake"}
    # A new session starts from its own NAV, unbraked.
    for hhmm in ("09:30", "09:31", "09:32"):
        tick(state, NEXT, hhmm, 100.0, rng=1.0, c=c, nav=NAV - 900)
    assert tick(state, NEXT, "09:33", 100.5, rng=1.0, c=c, nav=NAV - 900)["kind"] == "enter"
    assert state["stats"]["loss_brake"] == 1


def test_a_profit_brake_lets_the_open_trade_finish():
    c = cfg(use_ema=False, atr_period=3, daily_profit_brake_usd=1000)
    state, _ = opened_long(c=c)
    action = tick(state, DAY, "09:34", 100.6, book=LONG, nav=NAV + 1500, c=c)
    assert state["day"]["brake"] == "profit_brake" and action["reason"] == "holding"
    action = tick(state, DAY, "09:35", 101.2, book=LONG, nav=NAV + 1600, c=c)
    assert action["reason"] == "take_profit"
    tick(state, DAY, "09:36", 101.2, book=FLAT, nav=NAV + 1600, c=c)
    assert tick(state, DAY, "09:37", 100.0, book=FLAT, nav=NAV + 1600, c=c)["reason"] \
        == "profit_brake"


def test_brakes_are_off_by_default():
    state = new_state()
    tick(state, DAY, "09:30", 100.0, rng=1.0, nav=NAV)
    tick(state, DAY, "09:31", 100.0, rng=1.0, nav=NAV * 0.5)
    tick(state, DAY, "09:32", 100.0, rng=1.0, nav=NAV * 2.0)
    assert state["day"]["brake"] is None


def test_the_state_is_plain_json():
    state, _ = opened_long()
    assert json.loads(json.dumps(state)) == state
