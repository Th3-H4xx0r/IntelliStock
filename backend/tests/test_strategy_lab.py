"""Pure tests for Strategy Lab: session clock, NYSE rules, the four rule modes,
and the point-in-time boundary (a decision at bar t sees only bars closed by t)."""
import os
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

from strategy_lab import (  # noqa: E402
    DEFAULTS,
    FOMC_STATEMENT_DATES,
    calendar_book,
    decide,
    decision_slot,
    easter_sunday,
    hold_overlay_units,
    ibs_targets,
    ibs_value,
    month_end_contains,
    noise_bands,
    noise_direction,
    noise_exposure,
    noise_sigma,
    nyse_early_close,
    nyse_holidays,
    ny_clock,
    overlay_targets,
    parse_book,
    parse_hhmm,
    rth_sessions,
    session_vwap,
    sma_signal,
    strategy_lab_universe,
)

NY = ZoneInfo("America/New_York")


# ── synthetic Alpaca-shaped 15-minute bars ────────────────────────────────

def iso(d, minute):
    local = datetime(d.year, d.month, d.day, minute // 60, minute % 60, tzinfo=NY)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(d, hhmm):
    """The engine's clock: a NAIVE datetime meaning UTC."""
    h, m = (int(x) for x in hhmm.split(":"))
    local = datetime(d.year, d.month, d.day, h, m, tzinfo=NY)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def day_bars(d, closes=None, open_px=100.0, close_hhmm="16:00", ext=True, ext_px=None,
             highs=None, lows=None, vol=1000.0):
    """One NY session of 15-minute bars stamped at their OPEN: pre-market prints
    from 04:00, one regular-session bar per 15 minutes from 09:30 with the given
    closes, and after-hours prints until 20:00 (as Alpaca returns them)."""
    close_min = parse_hhmm(close_hhmm)
    n = (close_min - 570) // 15
    closes = [open_px] * n if closes is None else list(closes)
    assert len(closes) == n
    out = []
    if ext:
        for m in range(240, 570, 15):
            p = ext_px or open_px
            out.append({"t": iso(d, m), "o": p, "h": p, "l": p, "c": p, "v": 5.0})
    prev = open_px
    for i, c in enumerate(closes):
        o = open_px if i == 0 else prev
        h = max(o, c) if highs is None else highs[i]
        lo = min(o, c) if lows is None else lows[i]
        out.append({"t": iso(d, 570 + 15 * i), "o": o, "h": h, "l": lo, "c": c, "v": vol})
        prev = c
    if ext:
        for m in range(close_min, 1200, 15):
            p = ext_px or prev
            out.append({"t": iso(d, m), "o": p, "h": p, "l": p, "c": p, "v": 5.0})
    return out


def sessions_from(start, n, skip=()):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5 and d not in skip:
            out.append(d)
        d += timedelta(days=1)
    return out


def truncate(data, as_of_naive_utc):
    """Only the bars that have CLOSED by as_of (15-minute bars)."""
    cutoff = as_of_naive_utc.replace(tzinfo=timezone.utc)
    out = {}
    for sym, bars in data.items():
        keep = []
        for b in bars:
            ts = datetime.fromisoformat(b["t"].replace("Z", "+00:00"))
            if ts + timedelta(minutes=15) <= cutoff:
                keep.append(b)
        out[sym] = keep
    return out


def cfg(**overrides):
    value = dict(DEFAULTS)
    value["strategy_lab_enabled"] = True
    value.update(overrides)
    return value


# ── clock and NYSE rules ──────────────────────────────────────────────────

def test_parse_hhmm():
    assert parse_hhmm("15:45") == 945
    assert parse_hhmm("9:45") == 585
    assert parse_hhmm(600) == 600
    assert parse_hhmm("garbage", "10:00") == 600


def test_ny_clock_follows_daylight_saving():
    # 15:45 New York is 19:45Z under EDT and 20:45Z under EST
    assert ny_clock(datetime(2026, 10, 30, 19, 45)) == (date(2026, 10, 30), 945)
    assert ny_clock(datetime(2026, 11, 2, 20, 45)) == (date(2026, 11, 2), 945)
    assert ny_clock(datetime(2026, 3, 6, 20, 45, tzinfo=timezone.utc)) == (date(2026, 3, 6), 945)
    assert ny_clock(datetime(2026, 3, 9, 19, 45, tzinfo=timezone.utc)) == (date(2026, 3, 9), 945)
    # 00:30Z is still the previous evening in New York
    assert ny_clock(datetime(2026, 6, 2, 0, 30)) == (date(2026, 6, 1), 20 * 60 + 30)


def test_easter():
    assert easter_sunday(2024) == date(2024, 3, 31)
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert easter_sunday(2027) == date(2027, 3, 28)


def test_nyse_holidays_match_the_published_calendar():
    # nyse.com/markets/hours-calendars, read 2026-11-30
    assert sorted(nyse_holidays(2026)) == [date(2026, m, d) for m, d in [
        (1, 1), (1, 19), (2, 16), (4, 3), (5, 25), (6, 19), (7, 3), (9, 7), (11, 26), (12, 25)]]
    assert sorted(nyse_holidays(2027)) == [date(2027, m, d) for m, d in [
        (1, 1), (1, 18), (2, 15), (3, 26), (5, 31), (6, 18), (7, 5), (9, 6), (11, 25), (12, 24)]]
    assert sorted(nyse_holidays(2024)) == [date(2024, m, d) for m, d in [
        (1, 1), (1, 15), (2, 19), (3, 29), (5, 27), (6, 19), (7, 4), (9, 2), (11, 28), (12, 25)]]
    # New Year's Day on a Saturday is not observed on the Friday before
    assert date(2021, 12, 31) not in nyse_holidays(2021)
    assert date(2022, 1, 1) not in nyse_holidays(2022)


def test_nyse_early_closes():
    assert nyse_early_close(date(2026, 11, 27))       # day after Thanksgiving
    assert nyse_early_close(date(2026, 12, 24))       # Christmas Eve, Thursday
    assert not nyse_early_close(date(2026, 7, 2))     # July 3 2026 is the observed holiday
    assert nyse_early_close(date(2025, 7, 3))
    assert nyse_early_close(date(2028, 7, 3))
    assert not nyse_early_close(date(2027, 12, 24))   # observed Christmas, closed all day
    assert not nyse_early_close(date(2026, 11, 25))


# ── bars -> regular-session sessions ──────────────────────────────────────

def test_rth_sessions_drop_extended_hours_and_group_by_new_york_date():
    d = date(2026, 9, 8)
    bars = day_bars(d, closes=[101.0] * 26, ext_px=150.0)
    sessions = rth_sessions(bars, at(d, "20:00"), DEFAULTS)
    assert len(sessions) == 1 and sessions[0].day == d
    assert len(sessions[0].bars) == 26
    assert sessions[0].close == 101.0               # not the 150 after-hours print
    assert sessions[0].bars[0].end_min == 585 and sessions[0].bars[-1].end_min == 960


def test_rth_sessions_only_see_bars_that_have_closed():
    d = date(2026, 9, 8)
    closes = [100.0 + i for i in range(26)]
    bars = day_bars(d, closes=closes)
    s = rth_sessions(bars, at(d, "10:10"), DEFAULTS)[-1]
    assert [b.end_min for b in s.bars] == [585, 600]   # the 10:00-10:15 bar is not done
    s = rth_sessions(bars, at(d, "10:15"), DEFAULTS)[-1]
    assert s.bars[-1].end_min == 615 and s.bars[-1].c == 102.0


def test_rth_sessions_end_at_one_pm_on_an_early_close():
    d = date(2026, 11, 27)
    bars = day_bars(d, closes=[100.0] * 14, close_hhmm="13:00", ext_px=90.0)
    s = rth_sessions(bars, at(d, "19:00"), DEFAULTS)[-1]
    assert s.bars[-1].end_min == 780 and s.close == 100.0


def test_rth_sessions_keep_only_the_most_recent_sessions_when_asked():
    days = sessions_from(date(2026, 9, 8), 5)
    bars = [b for d in days for b in day_bars(d, closes=[100.0 + days.index(d)] * 26)]
    got = rth_sessions(bars, at(days[-1], "20:00"), DEFAULTS, max_sessions=2)
    assert [s.day for s in got] == days[-2:]
    # unsorted input still gives the right answer
    got = rth_sessions(list(reversed(bars)), at(days[-1], "20:00"), DEFAULTS, max_sessions=2)
    assert [s.day for s in got] == days[-2:]


# ── noise_momentum: the pieces ────────────────────────────────────────────

def test_noise_bands_anchor_on_the_gap():
    ub, lb = noise_bands(100.0, 98.0, 0.01, 1.0, True)
    assert ub == pytest.approx(101.0) and lb == pytest.approx(97.02)
    ub, lb = noise_bands(100.0, 98.0, 0.01, 1.0, False)
    assert ub == pytest.approx(101.0) and lb == pytest.approx(99.0)
    ub, lb = noise_bands(100.0, 102.0, 0.01, 1.25, True)
    assert ub == pytest.approx(102.0 * 1.0125) and lb == pytest.approx(100.0 * (1 - 0.0125))


def _sigma_sessions(days):
    out = []
    for d in days:
        closes = [100.5] * 26
        closes[5] = 103.0            # the bar ending 11:00 moves 3%, every other bar 0.5%
        out.extend(day_bars(d, closes=closes))
    return out


def test_noise_sigma_is_the_mean_move_at_the_same_new_york_time_of_day_across_dst():
    days = sessions_from(date(2026, 10, 19), 14)          # straddles 2026-11-01
    assert days[0] < date(2026, 11, 1) < days[-1]
    sessions = rth_sessions(_sigma_sessions(days), at(days[-1], "20:00"), DEFAULTS)
    assert noise_sigma(sessions, 600, 14) == pytest.approx(0.005)
    assert noise_sigma(sessions, 660, 14) == pytest.approx(0.03)
    assert noise_sigma(sessions[-3:], 660, 14) == pytest.approx(0.03)
    assert noise_sigma([], 600, 14) is None


def test_session_vwap_uses_the_typical_price_by_default():
    d = date(2026, 9, 8)
    s = rth_sessions(day_bars(d, closes=[101.0, 103.0] + [103.0] * 24), at(d, "10:00"), DEFAULTS)[-1]
    typical = [(101.0 + 100.0 + 101.0) / 3, (103.0 + 101.0 + 103.0) / 3]
    assert session_vwap(s.bars) == pytest.approx(sum(typical) / 2)
    assert session_vwap(()) is None


def test_noise_direction_with_the_vwap_stop():
    assert noise_direction(102.0, 101.0, 99.0, 100.0) == 1
    assert noise_direction(101.5, 101.0, 99.0, 102.0) == 0          # above the band, below VWAP
    assert noise_direction(101.5, 101.0, 99.0, 102.0, use_vwap=False) == 1
    assert noise_direction(98.0, 101.0, 99.0, 100.0) == -1
    assert noise_direction(98.0, 101.0, 99.0, 100.0, allow_short=False) == 0
    assert noise_direction(100.0, 101.0, 99.0, 100.0) == 0


def test_the_noise_defaults_are_the_red_team_frozen_rule():
    # b2_redteam.md section 8, FROZEN-LS
    assert DEFAULTS["noise_signal_symbol"] == "QQQ"
    assert DEFAULTS["noise_max_leverage"] == 3.0 and DEFAULTS["noise_vol_target"] == 0.02
    assert DEFAULTS["noise_lookback_sessions"] == 14 and DEFAULTS["noise_vol_lookback_sessions"] == 14
    assert (DEFAULTS["noise_first_decision"], DEFAULTS["noise_last_decision"],
            DEFAULTS["noise_step_minutes"]) == ("10:00", "15:30", 30)
    assert DEFAULTS["noise_band_mult"] == 1.0 and DEFAULTS["noise_gap_adjust"] and DEFAULTS["noise_vwap_stop"]
    assert DEFAULTS["noise_vwap_price"] == "typical"


def test_noise_exposure_is_vol_targeted_and_capped():
    calm = [100.0 * (1.0001 ** i) for i in range(20)]
    assert noise_exposure(calm, 14, 0.02, 4.0) == 4.0
    swing = [100.0]
    for i in range(20):
        swing.append(swing[-1] * (1.01 if i % 2 else 0.99))
    lev = noise_exposure(swing, 14, 0.02, 4.0)
    assert 1.85 < lev < 2.0
    assert noise_exposure([100.0] * 10, 14, 0.02, 4.0) is None


def test_overlay_targets_map_exposure_onto_the_leveraged_legs():
    c = cfg()
    assert overlay_targets(1, 2.0, c) == {"TQQQ": pytest.approx(2.0 / 3)}
    assert overlay_targets(1, 4.0, c) == {"TQQQ": 1.0}                 # capped at the overlay weight
    assert overlay_targets(-1, 1.5, c) == {"SQQQ": pytest.approx(0.5)}
    assert overlay_targets(0, 2.0, c) == {}
    assert overlay_targets(-1, 2.0, cfg(noise_short_symbol="")) == {}    # long-only
    assert overlay_targets(-1, 0.6, cfg(noise_short_symbol="PSQ", noise_short_leverage=1.0)) == {
        "PSQ": pytest.approx(0.6)}
    core = cfg(noise_core_symbol="SPY", noise_core_weight=0.5, noise_overlay_weight=0.8)
    assert overlay_targets(1, 3.0, core) == {"SPY": 0.5, "TQQQ": 0.5}  # budget is 1 - core
    assert overlay_targets(0, 3.0, core) == {"SPY": 0.5}
    plain = cfg(noise_long_symbol="QQQ", noise_long_leverage=1.0)
    assert overlay_targets(1, 2.5, plain) == {"QQQ": 1.0}


def test_hold_overlay_units_keeps_the_entry_size_while_the_direction_holds():
    c = cfg()
    # still long: keep the TQQQ actually held, whatever it has drifted to
    assert hold_overlay_units({"TQQQ": 0.64}, {"TQQQ": 0.70}, c) == {"TQQQ": 0.70}
    # a flip, an exit or a fresh entry is traded to target
    assert hold_overlay_units({"SQQQ": 0.64}, {"TQQQ": 0.70}, c) == {"SQQQ": 0.64}
    assert hold_overlay_units({}, {"TQQQ": 0.70}, c) == {}
    assert hold_overlay_units({"TQQQ": 0.64}, {}, c) == {"TQQQ": 0.64}
    # the core is never frozen
    core = cfg(noise_core_symbol="SPY", noise_core_weight=0.5)
    assert hold_overlay_units({"SPY": 0.5, "TQQQ": 0.4}, {"SPY": 0.4, "TQQQ": 0.45}, core) == {
        "SPY": 0.5, "TQQQ": 0.45}


# ── noise_momentum: decisions through the slot clock ──────────────────────

PRIOR = sessions_from(date(2026, 9, 8), 16)
TODAY = sessions_from(PRIOR[-1] + timedelta(days=1), 1)[0]
TOMORROW = sessions_from(TODAY + timedelta(days=1), 1)[0]


def _today_closes():
    closes = [99.0] * 26
    closes[0] = 100.2
    closes[1] = 100.8          # ends 10:00: above UB = 99.5 x 1.005
    closes[2:5] = [100.9] * 3
    closes[5] = 100.3          # ends 11:00: back inside the band -> flat
    closes[6:9] = [100.0] * 3
    closes[9] = 98.8           # ends 12:00: below LB = 99.5 x 0.995 -> short
    return closes


def noise_data(extra_future=False):
    bars = []
    for k, d in enumerate(PRIOR):
        s = 1.0 if k % 2 == 0 else -1.0                  # last prior session closes down at 99.5
        bars.extend(day_bars(d, closes=[100.0 * (1 + s * 0.005)] * 26))
    bars.extend(day_bars(TODAY, closes=_today_closes()))
    if extra_future:
        bars.extend(day_bars(TOMORROW, closes=[120.0] * 26, open_px=120.0))
    return {"QQQ": bars}


def test_noise_enters_long_above_the_band_and_vwap():
    out = decide(cfg(), noise_data(), at(TODAY, "10:00"))
    assert out.slot == "noise_momentum|%s|10:00" % TODAY.isoformat()
    assert set(out.targets) == {"TQQQ"}
    assert 0.6 < out.targets["TQQQ"] < 0.7                # ~1.93x QQQ held as TQQQ
    assert "LONG" in out.notes[0]


def test_noise_goes_flat_inside_the_band_short_below_it_and_flattens_at_15_45():
    assert decide(cfg(), noise_data(), at(TODAY, "11:00")).targets == {}
    short = decide(cfg(), noise_data(), at(TODAY, "12:00")).targets
    assert set(short) == {"SQQQ"} and 0.6 < short["SQQQ"] < 0.7
    flat = decide(cfg(), noise_data(), at(TODAY, "15:45"))
    assert flat.targets == {} and "flatten" in flat.notes[0]


def test_noise_only_decides_on_its_half_hour_grid_during_the_session():
    data = noise_data()
    for hhmm in ("09:30", "09:45", "10:15", "16:00", "19:00"):
        assert decision_slot(cfg(), data, at(TODAY, hhmm)).key is None, hhmm
    # a slot stays due for one bar, so an off-grid step still lands on it once
    assert decision_slot(cfg(), data, at(TODAY, "10:07")).minute == 600
    assert decision_slot(cfg(), data, at(TODAY, "15:50")).minute == 945
    assert decision_slot(cfg(), data, at(TODAY, "10:30")).minute == 630
    assert decision_slot(cfg(), data, at(TODAY, "15:30")).minute == 930
    assert decision_slot(cfg(), data, at(TODAY, "15:45")).minute == 945


def test_noise_flattens_at_12_45_on_an_early_close():
    d = date(2026, 11, 27)
    data = {"QQQ": day_bars(d, closes=[100.0] * 14, close_hhmm="13:00")}
    assert decision_slot(cfg(), data, at(d, "12:30")).minute == 750
    slot = decision_slot(cfg(), data, at(d, "12:45"))
    assert slot.minute == 765
    assert decide(cfg(), data, at(d, "12:45")).targets == {}
    for hhmm in ("13:00", "13:30", "15:45"):
        assert decision_slot(cfg(), data, at(d, hhmm)).key is None


def test_noise_without_enough_history_stays_flat_and_does_not_guess():
    data = {"QQQ": [b for d in PRIOR[-5:] for b in day_bars(d)] + day_bars(TODAY, closes=_today_closes())}
    out = decide(cfg(), data, at(TODAY, "10:00"))
    assert out.targets == {} and "not armed" in out.notes[0]


def test_noise_holiday_or_missing_session_is_refused():
    data = noise_data()
    holiday = date(2026, 11, 26)
    out = decide(cfg(), data, at(holiday, "10:00"))
    assert out.targets is None and "no regular-session bars" in out.refused


def test_noise_daily_bars_are_refused():
    daily = {"QQQ": [{"t": "2026-09-%02dT05:00:00Z" % d, "c": 100.0} for d in range(1, 29)]}
    slot = decision_slot(cfg(), daily, at(date(2026, 9, 29), "10:00"))
    assert slot.key is None and "intraday" in slot.reason


# ── ibs_overlay ───────────────────────────────────────────────────────────

D1, D2, D3 = sessions_from(date(2026, 9, 8), 3)


def ibs_day(d, signal_close, high=101.0, low=99.0):
    closes = [100.0] * 26
    closes[10] = high
    closes[18] = low
    closes[24] = signal_close      # the bar ending 15:45
    closes[25] = 100.5             # after the signal: must not matter
    return day_bars(d, closes=closes)


def test_ibs_value():
    d = D1
    s = rth_sessions(ibs_day(d, 99.2), at(d, "15:45"), DEFAULTS)[-1]
    assert ibs_value(s.upto(945)) == pytest.approx(0.1)
    flat = rth_sessions(day_bars(d), at(d, "15:45"), DEFAULTS)[-1]
    assert ibs_value(flat.upto(945)) == 0.5


def test_ibs_targets():
    assert ibs_targets(True, cfg()) == {"SPY": 0.75, "UPRO": 0.25}
    assert ibs_targets(False, cfg()) == {"SPY": 1.0}
    assert ibs_targets(True, cfg(ibs_swap_fraction=0.5)) == {"SPY": 0.5, "UPRO": 0.5}


def test_ibs_swaps_at_the_signal_bar_holds_overnight_and_unswaps_at_the_next_signal():
    c = cfg(mode="ibs_overlay")
    data = {"SPY": ibs_day(D1, 99.2) + ibs_day(D2, 100.8)}
    assert decide(c, data, at(D1, "15:45")).targets == {"SPY": 0.75, "UPRO": 0.25}
    assert decision_slot(c, data, at(D2, "10:00")).key is None        # held through the morning
    assert decide(c, data, at(D2, "15:45")).targets == {"SPY": 1.0}  # IBS 0.9 -> swap back


def test_ibs_a_repeat_signal_keeps_the_swap():
    c = cfg(mode="ibs_overlay")
    data = {"SPY": ibs_day(D1, 99.2) + ibs_day(D2, 99.3)}
    assert decide(c, data, at(D2, "15:45")).targets == {"SPY": 0.75, "UPRO": 0.25}


def test_ibs_first_bar_unswap():
    c = cfg(mode="ibs_overlay", ibs_unswap_at="first_bar")
    data = {"SPY": ibs_day(D1, 99.2) + ibs_day(D2, 99.3)}
    assert decision_slot(c, data, at(D2, "09:45")).minute == 585
    assert decide(c, data, at(D2, "09:45")).targets == {"SPY": 1.0}
    assert decide(c, data, at(D2, "15:45")).targets == {"SPY": 0.75, "UPRO": 0.25}


def test_ibs_signal_moves_to_12_45_on_an_early_close():
    c = cfg(mode="ibs_overlay")
    d = date(2026, 11, 27)
    data = {"SPY": day_bars(d, closes=[100.0] * 14, close_hhmm="13:00")}
    assert decision_slot(c, data, at(d, "12:45")).minute == 765
    assert decision_slot(c, data, at(d, "15:45")).key is None


# ── calendar_overlay ──────────────────────────────────────────────────────

ME = {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}


def test_month_end_window_counts_sessions_from_the_nyse_calendar():
    assert month_end_contains(date(2026, 10, 28), 3, True)
    assert not month_end_contains(date(2026, 10, 27), 3, True)
    # Thanksgiving: Nov 26 is closed, so the last three are Nov 25, 27, 30
    assert month_end_contains(date(2026, 11, 25), 3, True)
    assert not month_end_contains(date(2026, 11, 25), 3, False)    # weekday-only projection is wrong here
    # Good Friday 2024 was the last weekday of March
    assert month_end_contains(date(2024, 3, 26), 3, True)
    assert not month_end_contains(date(2024, 3, 25), 3, True)


def test_month_end_overlay_is_entered_at_the_close_before_the_window_and_left_on_the_last_day():
    c = cfg(mode="calendar_overlay")
    book = lambda d: calendar_book(d, 945, c, 945)[0]  # noqa: E731
    assert book(date(2026, 10, 26)) == {"SPY": 1.0}    # next session Oct 27 is 4th-to-last
    assert book(date(2026, 10, 27)) == ME              # next session Oct 28 opens the window
    assert book(date(2026, 10, 29)) == ME
    assert book(date(2026, 10, 30)) == {"SPY": 1.0}    # last day: back to base at its close
    assert book(date(2026, 5, 26)) == ME               # after Memorial Day: May 27, 28, 29
    assert book(date(2026, 5, 22)) == {"SPY": 1.0}
    assert book(date(2026, 11, 24)) == ME


FOMC_ONLY = [{"name": "pre_fomc", "type": "dates", "dates": "fomc", "lead_sessions": 1,
              "book": {"SSO": 1.0}}]


def test_pre_fomc_window_holds_from_the_close_before_to_the_announcement_close():
    c = cfg(mode="calendar_overlay", cal_windows=FOMC_ONLY)
    book = lambda d, m=945: calendar_book(d, m, c, 945)[0]  # noqa: E731
    assert book(date(2026, 12, 7)) == {"SPY": 1.0}
    assert book(date(2026, 12, 8)) == {"SSO": 1.0}
    assert book(date(2026, 12, 9)) == {"SPY": 1.0}
    two = cfg(mode="calendar_overlay", cal_windows=[dict(FOMC_ONLY[0], lead_sessions=2)])
    assert calendar_book(date(2026, 12, 7), 945, two, 945)[0] == {"SSO": 1.0}


def test_pre_fomc_exit_time_leaves_before_the_statement():
    w = [dict(FOMC_ONLY[0], exit_time="13:45")]
    c = cfg(mode="calendar_overlay", cal_windows=w)
    data = {"SPY": day_bars(date(2026, 12, 9))}
    assert decision_slot(c, data, at(date(2026, 12, 9), "13:45")).minute == 825
    assert decide(c, data, at(date(2026, 12, 9), "13:45")).targets == {"SPY": 1.0}
    assert decision_slot(c, {"SPY": day_bars(date(2026, 12, 8))}, at(date(2026, 12, 8), "13:45")).key is None
    assert calendar_book(date(2026, 12, 9), 800, c, 945)[0] == {"SSO": 1.0}


def test_calendar_decide_end_to_end():
    c = cfg(mode="calendar_overlay")
    d = date(2026, 10, 27)
    out = decide(c, {"SPY": day_bars(d)}, at(d, "15:45"))
    assert out.targets == ME
    assert decision_slot(c, {"SPY": day_bars(d)}, at(d, "15:30")).key is None


def test_the_default_fomc_list_is_the_scheduled_statement_days():
    days = [date.fromisoformat(s) for s in FOMC_STATEMENT_DATES]
    assert days == sorted(set(days))
    assert len(days) == 55
    assert sum(1 for d in days if d.year == 2020) == 7      # March 2020 was cancelled
    assert all(sum(1 for d in days if d.year == y) == 8 for y in range(2021, 2027))
    assert all(d.weekday() < 5 and d not in nyse_holidays(d.year) for d in days)
    # federalreserve.gov/monetarypolicy/fomccalendars.htm, read 2026-11-30
    assert [d for d in days if d.year == 2026] == [date(2026, m, dd) for m, dd in [
        (1, 28), (3, 18), (4, 29), (6, 17), (7, 29), (9, 16), (10, 28), (12, 9)]]
    assert date(2020, 3, 15) not in days and date(2020, 3, 3) not in days


def test_parse_book_scales_down_and_drops_junk():
    assert parse_book({"spy": 0.6, "TMF": 0.6}) == {"SPY": 0.5, "TMF": 0.5}
    assert parse_book({"SPY": "x", "BIL": -1, "QQQ": 0.3}) == {"QQQ": 0.3}
    assert parse_book("nope") == {}


# ── trend_sleeve ──────────────────────────────────────────────────────────

def trend_data(n, ibit_path, etha_path=None):
    days = sessions_from(date(2026, 6, 1), n, skip={date(2026, 6, 19), date(2026, 7, 3)})
    out = {"SPY": [], "IBIT": [], "ETHA": []}
    for i, d in enumerate(days):
        out["SPY"].extend(day_bars(d, ext=False, open_px=500.0))
        px = ibit_path(i)
        out["IBIT"].extend(day_bars(d, closes=[px] * 26, open_px=px, ext=False))
        if etha_path:
            px = etha_path(i)
            out["ETHA"].extend(day_bars(d, closes=[px] * 26, open_px=px, ext=False))
    return out, days


def test_sma_signal():
    assert sma_signal([1.0, 2.0, 3.0], 3) == (True, 2.0)
    assert sma_signal([3.0, 2.0, 1.0], 3) == (False, 2.0)
    assert sma_signal([1.0, 2.0], 3) is None


def test_trend_sleeve_holds_a_sleeve_only_above_its_sma():
    c = cfg(mode="trend_sleeve")
    data, days = trend_data(60, lambda i: 40.0 + i * 0.1, lambda i: 30.0 - i * 0.1)
    out = decide(c, data, at(days[-1], "15:45"))
    assert out.targets == {"SPY": 0.9, "IBIT": 0.05}           # ETHA below its SMA: cash
    off = cfg(mode="trend_sleeve", trend_off_symbol="BIL")
    assert decide(off, data, at(days[-1], "15:45")).targets == {"SPY": 0.9, "IBIT": 0.05, "BIL": 0.05}


def test_trend_sleeve_without_enough_history_fails_closed():
    c = cfg(mode="trend_sleeve")
    data, days = trend_data(30, lambda i: 40.0 + i, lambda i: 30.0 + i)
    out = decide(c, data, at(days[-1], "15:45"))
    assert out.targets == {"SPY": 0.9}
    assert any("insufficient" in n for n in out.notes)


# ── universe ──────────────────────────────────────────────────────────────

def test_universe_per_mode():
    assert strategy_lab_universe(cfg()) == ["QQQ", "SQQQ", "TQQQ"]
    assert strategy_lab_universe(cfg(mode="ibs_overlay")) == ["SPY", "UPRO"]
    assert strategy_lab_universe(cfg(mode="calendar_overlay")) == ["BIL", "SPY", "SSO", "TMF"]
    assert strategy_lab_universe(cfg(mode="trend_sleeve")) == ["ETHA", "IBIT", "SPY"]
    assert strategy_lab_universe(cfg(noise_core_symbol="SPY", noise_core_weight=0.5)) == [
        "QQQ", "SPY", "SQQQ", "TQQQ"]


def test_unknown_mode_never_trades():
    slot = decision_slot(cfg(mode="yolo"), noise_data(), at(TODAY, "10:00"))
    assert slot.key is None and "mode" in slot.reason


# ── no look-ahead: a decision at bar t uses only bars closed by t ─────────

def _steps(d):
    return [at(d, "%02d:%02d" % divmod(m, 60)) for m in range(8 * 60, 20 * 60, 15)]


def _same(a, b):
    return (a.slot, a.targets, a.refused, a.notes) == (b.slot, b.targets, b.refused, b.notes)


@pytest.mark.parametrize("mode", ["noise_momentum", "ibs_overlay", "calendar_overlay", "trend_sleeve"])
def test_future_bars_never_change_a_decision(mode):
    c = cfg(mode=mode)
    if mode == "noise_momentum":
        data, day = noise_data(extra_future=True), TODAY
    elif mode == "ibs_overlay":
        data, day = {"SPY": ibs_day(D1, 99.2) + ibs_day(D2, 100.8) + ibs_day(D3, 99.0)}, D2
    elif mode == "calendar_overlay":
        days = sessions_from(date(2026, 10, 26), 5)
        data, day = {"SPY": [b for d in days for b in day_bars(d)]}, days[1]
    else:
        data, days = trend_data(62, lambda i: 40.0 + (i % 7), lambda i: 30.0 - (i % 5))
        day = days[-3]
    decided = 0
    for t in _steps(day):
        full = decide(c, data, t)
        past = decide(c, truncate(data, t), t)
        assert _same(full, past), (mode, t, full, past)
        decided += full.targets is not None
    assert decided >= 1


# ── cross-check against an independent array version of the red-team loop ─

def _reference_noise(days_closes, highs, lows, vols, opens, slot_index, L=14, vt=0.02, cap=3.0):
    """b2_redteam nb.run() on 15-minute bars, written separately: arrays
    [session][bar], decision on the bar ending at slot_index, PC = previous
    session's last bar close, VWAP from typical price x volume."""
    import statistics
    t = len(days_closes) - 1
    o = opens[t][0]
    moves = [abs(days_closes[i][slot_index] / opens[i][0] - 1) for i in range(t - L, t)]
    sigma = sum(moves) / len(moves)
    pc = days_closes[t - 1][-1]
    ub, lb = max(o, pc) * (1 + sigma), min(o, pc) * (1 - sigma)
    pv = sum((highs[t][j] + lows[t][j] + days_closes[t][j]) / 3 * vols[t][j] for j in range(slot_index + 1))
    vv = sum(vols[t][j] for j in range(slot_index + 1))
    vwap = pv / vv
    p = days_closes[t][slot_index]
    closes = [days_closes[i][-1] for i in range(t - L - 1, t)]
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    lev = min(cap, vt / statistics.stdev(rets))
    if p > max(ub, vwap):
        return 1, lev
    if p < min(lb, vwap):
        return -1, lev
    return 0, lev


def test_noise_matches_an_independent_reference_on_random_paths():
    import random
    rng = random.Random(20261130)
    days = sessions_from(date(2026, 9, 8), 18)
    for trial in range(6):
        data, C, H, Lo, V, O = [], [], [], [], [], []
        px = 100.0
        for d in days:
            px *= 1 + rng.gauss(0, 0.01)                     # overnight gap
            open_px = px
            closes, highs, lows, vols, opens = [], [], [], [], []
            prev = open_px
            for _ in range(26):
                px *= 1 + rng.gauss(0, 0.003)
                hi = max(prev, px) * (1 + abs(rng.gauss(0, 0.001)))
                lo = min(prev, px) * (1 - abs(rng.gauss(0, 0.001)))
                closes.append(px); highs.append(hi); lows.append(lo)
                vols.append(rng.uniform(500, 1500)); opens.append(prev)
                prev = px
            bars = day_bars(d, closes=closes, open_px=open_px, highs=highs, lows=lows)
            for b, v in zip([b for b in bars if b["v"] != 5.0], vols):
                b["v"] = v
            data.extend(bars)
            C.append(closes); H.append(highs); Lo.append(lows); V.append(vols); O.append(opens)
        for slot_index, hhmm in [(1, "10:00"), (5, "11:00"), (11, "12:30"), (23, "15:30")]:
            want_dir, want_lev = _reference_noise(C, H, Lo, V, O, slot_index)
            got = decide(cfg(), {"QQQ": data}, at(days[-1], hhmm))
            want = overlay_targets(want_dir, want_lev, cfg())
            assert got.targets == pytest.approx(want), (trial, hhmm, got.notes)
