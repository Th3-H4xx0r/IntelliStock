"""Pure tests for Strategy Lab's blend mode: every sleeve runs its own mode's
slot and decision, the books are weighted and summed per symbol, and only the
legs a sleeve changed are traded (sleeves drift; there is no daily rebalance)."""
import os
import random
import sys
from datetime import date

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

from strategy_lab import (  # noqa: E402
    DEFAULTS,
    MODES,
    SLEEVE_MODES,
    blend_config,
    blend_step,
    blend_weights,
    decide,
    decision_slot,
    strategy_lab_universe,
)
from test_strategy_lab import (  # noqa: E402
    PRIOR,
    TODAY,
    TOMORROW,
    at,
    cfg,
    day_bars,
    ibs_day,
    noise_data,
    sessions_from,
    truncate,
)

ME = {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}


def blend(**overrides):
    return cfg(mode="blend", **overrides)


def sleeves(*specs):
    return [{"mode": m, "weight": w, "overrides": dict(o or {})} for m, w, o in specs]


def steps(d, start="08:00", end="20:00"):
    h0, m0 = (int(x) for x in start.split(":"))
    h1, m1 = (int(x) for x in end.split(":"))
    return [at(d, "%02d:%02d" % divmod(m, 60)) for m in range(h0 * 60 + m0, h1 * 60 + m1, 15)]


def ibs_noise_data(spy_signal=99.2, extra_future=False):
    data = noise_data(extra_future=extra_future)
    days = PRIOR + [TODAY] + ([TOMORROW] if extra_future else [])
    data["SPY"] = [b for d in days for b in ibs_day(d, spy_signal if d == TODAY else 100.8)]
    return data


# ── config ────────────────────────────────────────────────────────────────

def test_the_default_blend_is_the_50_50_ibs_noise_pair_and_the_lane_default_is_not_a_blend():
    assert DEFAULTS["mode"] == "noise_momentum"
    assert DEFAULTS["blend_sleeves"] == [
        {"mode": "ibs_overlay", "weight": 0.5, "overrides": {}},
        {"mode": "noise_momentum", "weight": 0.5, "overrides": {}},
    ]
    assert DEFAULTS["blend_regime"]["enabled"] is False
    assert "blend" in MODES and "blend" not in SLEEVE_MODES
    bc = blend_config(blend())
    assert bc.error == "" and bc.regime is None
    assert [(s.key, s.mode, s.weight) for s in bc.sleeves] == [
        ("0:ibs_overlay", "ibs_overlay", 0.5), ("1:noise_momentum", "noise_momentum", 0.5)]
    # each sleeve runs on the lane config with its own mode: the sub-mode's DEFAULTS
    noise = bc.sleeves[1].cfg
    assert noise["mode"] == "noise_momentum" and noise["noise_max_leverage"] == 3.0
    assert "blend_sleeves" not in noise and "blend_regime" not in noise


def test_overrides_apply_to_their_own_sleeve_only():
    bc = blend_config(blend(blend_sleeves=sleeves(
        ("noise_momentum", 0.4, {"noise_max_leverage": 2.0}), ("noise_momentum", 0.4, None))))
    assert [s.cfg["noise_max_leverage"] for s in bc.sleeves] == [2.0, 3.0]
    assert [s.key for s in bc.sleeves] == ["0:noise_momentum", "1:noise_momentum"]


@pytest.mark.parametrize("bad, words", [
    (sleeves(("ibs_overlay", 0.6, None), ("noise_momentum", 0.6, None)), "> 1"),
    (sleeves(("ibs_overlay", 1.2, None)), "> 1"),
    (sleeves(("ibs_overlay", -0.1, None)), "negative"),
    (sleeves(("ibs_overlay", "half", None)), "not a weight"),
    (sleeves(("blend", 0.5, None)), "nest"),
    (sleeves(("yolo", 0.5, None)), "not one of"),
    ([{"mode": "ibs_overlay", "weight": 0.5, "overrides": {"mode": "noise_momentum"}}], "overrides"),
    ([{"mode": "ibs_overlay", "weight": 0.5, "overrides": ["x"]}], "overrides"),
    ([], "non-empty"),
    ("nope", "non-empty"),
])
def test_a_malformed_blend_is_refused_whole(bad, words):
    bc = blend_config(blend(blend_sleeves=bad))
    assert words in bc.error and bc.sleeves == []
    step = blend_step(blend(blend_sleeves=bad), ibs_noise_data(), at(TODAY, "10:00"), {}, {})
    assert step.refused == bc.error and step.targets is None and step.acted == []


@pytest.mark.parametrize("regime, words", [
    ({"enabled": True, "symbol": "SPY", "sma_sessions": 20, "above": [0.7, 0.4], "below": [0.5, 0.5]}, "> 1"),
    ({"enabled": True, "symbol": "SPY", "sma_sessions": 20, "above": [1.0], "below": [0.5, 0.5]}, "2 weights"),
    ({"enabled": True, "symbol": "", "sma_sessions": 20, "above": [0.5, 0.5], "below": [0.5, 0.5]}, "symbol"),
    ({"enabled": True, "symbol": "SPY", "sma_sessions": 0, "above": [0.5, 0.5], "below": [0.5, 0.5]}, "sma_sessions"),
    ("on", "object"),
])
def test_a_malformed_regime_is_refused(regime, words):
    assert words in blend_config(blend(blend_regime=regime)).error


def test_a_disabled_regime_is_ignored_even_when_malformed():
    bc = blend_config(blend(blend_regime={"enabled": False, "above": [9, 9]}))
    assert bc.error == "" and bc.regime is None


def test_the_single_mode_clock_does_not_run_a_blend():
    slot = decision_slot(blend(), ibs_noise_data(), at(TODAY, "10:00"))
    assert slot.key is None and "blend" in slot.reason
    assert decide(blend(), ibs_noise_data(), at(TODAY, "10:00")).targets is None


def test_the_blend_universe_is_the_union_of_its_sleeves():
    assert strategy_lab_universe(blend()) == ["QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"]
    three = blend(blend_sleeves=sleeves(("ibs_overlay", 0.3, None), ("calendar_overlay", 0.3, None),
                                        ("noise_momentum", 0.3, {"noise_long_symbol": "QLD"})))
    assert strategy_lab_universe(three) == ["BIL", "QLD", "QQQ", "SPY", "SQQQ", "SSO", "TMF", "UPRO"]
    regime = {"enabled": True, "symbol": "IWM", "sma_sessions": 20, "above": [0.5, 0.5], "below": [0.5, 0.5]}
    assert "IWM" in strategy_lab_universe(blend(blend_regime=regime))
    assert strategy_lab_universe(blend(blend_sleeves=[])) == []


# ── the blend is the weighted sum of the standalone decisions ─────────────

def _random_data(rng, days):
    out = {"QQQ": [], "SPY": []}
    for sym, start in (("QQQ", 100.0), ("SPY", 500.0)):
        px = start
        for d in days:
            open_px = px * (1 + rng.gauss(0, 0.006))
            closes, prev = [], open_px
            highs, lows = [], []
            for _ in range(26):
                c = prev * (1 + rng.gauss(0, 0.0035))
                closes.append(c)
                highs.append(max(prev, c) * (1 + abs(rng.gauss(0, 0.001))))
                lows.append(min(prev, c) * (1 - abs(rng.gauss(0, 0.001))))
                prev = c
            out[sym].extend(day_bars(d, closes=closes, open_px=open_px, highs=highs, lows=lows))
            px = closes[-1]
    return out


@pytest.mark.parametrize("specs", [
    (("ibs_overlay", 0.5, None), ("noise_momentum", 0.5, None)),
    (("ibs_overlay", 0.3, None), ("noise_momentum", 0.6, None)),
    (("calendar_overlay", 0.4, None), ("ibs_overlay", 0.3, None), ("noise_momentum", 0.3, None)),
])
def test_the_blend_book_is_the_weighted_sum_of_the_standalone_decisions_on_random_paths(specs):
    days = sessions_from(date(2026, 9, 8), 21)            # Sep 8 - Oct 6: month-end window inside
    c = blend(blend_sleeves=sleeves(*specs))
    seen = {"swap": 0, "noise": 0, "window": 0}
    for trial in range(3):
        data = _random_data(random.Random(1130 + trial), days)
        state, held = {}, {}
        alone = [{"slot": None, "book": None} for _ in specs]
        for d in days[-8:]:                               # from Sep 25: enters the window
            for t in steps(d):
                step = blend_step(c, data, t, state, dict(held))
                for i, (mode, _, over) in enumerate(specs):
                    sub = cfg(mode=mode, **dict(over or {}))
                    slot = decision_slot(sub, data, t)
                    if slot.key is not None and slot.key != alone[i]["slot"]:
                        alone[i]["slot"] = slot.key
                        out = decide(sub, data, t, slot)
                        if out.targets is not None:
                            alone[i]["book"] = out.targets
                if step.targets is None:
                    continue
                want = {}
                for (mode, w, _), a in zip(specs, alone):
                    for sym, x in (a["book"] or {}).items():
                        want[sym] = want.get(sym, 0.0) + w * x
                assert step.book == pytest.approx(want), (trial, t, step.notes)
                # perfect fills and no drift: trading only the changed legs
                # brings the account exactly onto the book
                held.update(step.targets)
                held = {s: x for s, x in held.items() if x > 1e-12}
                assert held == pytest.approx({s: x for s, x in step.book.items() if x > 1e-12}), (trial, t)
                state = step.state
                seen["swap"] += "UPRO" in step.book
                seen["noise"] += bool({"TQQQ", "SQQQ"} & set(step.book))
                seen["window"] += "SSO" in step.book
    assert seen["swap"] and seen["noise"]
    if specs[0][0] == "calendar_overlay":
        assert seen["window"]


# ── sleeves keep their books between their own slots ──────────────────────

def test_a_sleeve_with_no_slot_keeps_its_last_book_and_is_not_rebalanced():
    c = blend()
    data = ibs_noise_data(spy_signal=99.2, extra_future=True)    # IBS 0.1 at 15:45 TODAY: swap
    state, held = {}, {}
    for t in steps(TODAY):
        step = blend_step(c, data, t, state, dict(held))
        if step.targets is not None:
            held.update(step.targets)
            held = {s: x for s, x in held.items() if x > 0}
            state = step.state
    assert state["sleeves"]["0:ibs_overlay"]["targets"] == {"SPY": 0.75, "UPRO": 0.25}
    assert held == pytest.approx({"SPY": 0.375, "UPRO": 0.125})
    # next morning the noise sleeve decides (flat); the IBS sleeve has no slot.
    # SPY has drifted up to 45% of NAV: it is NOT traded back to 37.5%.
    step = blend_step(c, data, at(TOMORROW, "10:00"), state, {"SPY": 0.45, "UPRO": 0.12})
    assert [a.split("|")[0] for a in step.acted] == ["1:noise_momentum"]
    assert step.state["sleeves"]["0:ibs_overlay"]["targets"] == {"SPY": 0.75, "UPRO": 0.25}
    assert step.book == pytest.approx({"SPY": 0.375, "UPRO": 0.125})
    assert step.targets == {}


def test_steps_between_slots_change_nothing():
    c = blend()
    data = ibs_noise_data()
    first = blend_step(c, data, at(TODAY, "10:00"), {}, {})
    assert first.targets is not None
    later = blend_step(c, data, at(TODAY, "10:15"), first.state, first.targets)
    assert later.acted == [] and later.targets is None and later.state == first.state


# ── shared symbols net ────────────────────────────────────────────────────

IBS_CAL = (("ibs_overlay", 0.5, None), ("calendar_overlay", 0.5, None))


def _ibs_cal_state(prior_day, ibs_book, cal_book):
    return {"sleeves": {
        "0:ibs_overlay": {"slot": "ibs_overlay|%s|15:45" % prior_day, "targets": ibs_book, "weight": 0.5},
        "1:calendar_overlay": {"slot": "calendar_overlay|%s|15:45" % prior_day, "targets": cal_book,
                               "weight": 0.5}}}


def test_two_sleeves_trading_one_symbol_net_into_one_target():
    # Oct 30 2026: the calendar sleeve leaves the month-end window (back to
    # SPY) while the IBS sleeve swaps a quarter of its SPY into UPRO.
    d = date(2026, 10, 30)
    c = blend(blend_sleeves=sleeves(*IBS_CAL))
    state = _ibs_cal_state("2026-10-29", {"SPY": 1.0}, ME)
    held = {"SPY": 0.5, "SSO": 0.25, "TMF": 0.165, "BIL": 0.085}
    step = blend_step(c, {"SPY": ibs_day(d, 99.2)}, at(d, "15:45"), state, held)
    assert step.targets == pytest.approx({"SPY": 0.375 + 0.5, "UPRO": 0.125, "SSO": 0.0, "TMF": 0.0, "BIL": 0.0})
    # one SPY target: a net buy of 0.375, not a sale of 0.125 and a buy of 0.5


def test_an_unchanged_sleeve_keeps_its_drifted_share_of_a_shared_symbol():
    # Oct 27 2026: the calendar sleeve enters the month-end window; the IBS
    # sleeve does not swap. The SPY both hold has drifted to 98% of NAV.
    d = date(2026, 10, 27)
    c = blend(blend_sleeves=sleeves(*IBS_CAL))
    state = _ibs_cal_state("2026-10-26", {"SPY": 1.0}, {"SPY": 1.0})
    step = blend_step(c, {"SPY": ibs_day(d, 100.8)}, at(d, "15:45"), state, {"SPY": 0.98})
    assert step.state["sleeves"]["0:ibs_overlay"]["targets"] == {"SPY": 1.0}
    assert step.targets == pytest.approx({"SPY": 0.49, "SSO": 0.25, "TMF": 0.165, "BIL": 0.085})


# ── noise entry units are kept per sleeve ─────────────────────────────────

def _two_noise_data():
    bars = []
    for k, d in enumerate(PRIOR):
        s = 1.0 if k % 2 == 0 else -1.0
        bars.extend(day_bars(d, closes=[100.0 * (1 + s * 0.005)] * 26))
    closes = [101.8] * 26
    closes[:4] = [100.2, 100.8, 101.0, 101.8]     # 10:00 above UB 100.5; 10:30 above UB(k=3) 101.5
    bars.extend(day_bars(TODAY, closes=closes))
    return {"QQQ": bars}


TWO_NOISE = (("noise_momentum", 0.5, None), ("noise_momentum", 0.5, {"noise_band_mult": 3.0}))


def test_a_held_noise_leg_keeps_its_units_while_another_sleeve_enters_the_same_symbol():
    c = blend(blend_sleeves=sleeves(*TWO_NOISE))
    data = _two_noise_data()
    s1 = blend_step(c, data, at(TODAY, "10:00"), {}, {})
    entry = s1.targets["TQQQ"]
    assert 0.3 < entry < 0.35                                   # 50% x ~0.645
    assert s1.state["sleeves"]["1:noise_momentum"]["targets"] == {}   # wide band: still flat
    # A's TQQQ has drifted to 36% of NAV; at 10:30 A is still long and B enters.
    s2 = blend_step(c, data, at(TODAY, "10:30"), s1.state, {"TQQQ": 0.36})
    assert s2.state["sleeves"]["0:noise_momentum"]["targets"] == s1.state["sleeves"]["0:noise_momentum"]["targets"]
    assert s2.targets == pytest.approx({"TQQQ": 0.36 + entry})
    # an account-level hold would have frozen TQQQ at 0.36 and blocked B's entry


def test_the_noise_hold_keeps_the_sleeves_entry_book_while_the_direction_holds():
    c = blend(blend_sleeves=sleeves(("ibs_overlay", 0.5, None), ("noise_momentum", 0.5, None)))
    data = ibs_noise_data()
    state = {"sleeves": {"1:noise_momentum": {"slot": "noise_momentum|%s|10:00" % TODAY.isoformat(),
                                              "targets": {"TQQQ": 0.6}, "weight": 0.5}}}
    step = blend_step(c, data, at(TODAY, "10:30"), state, {"TQQQ": 0.31})
    assert step.state["sleeves"]["1:noise_momentum"]["targets"] == {"TQQQ": 0.6}   # not re-targeted to ~0.645
    assert step.targets == {}
    # a flip is traded: at 12:00 the signal is short
    state = {"sleeves": {"1:noise_momentum": {"slot": "noise_momentum|%s|11:30" % TODAY.isoformat(),
                                              "targets": {"TQQQ": 0.6}, "weight": 0.5}}}
    step = blend_step(c, data, at(TODAY, "12:00"), state, {"TQQQ": 0.31})
    assert step.targets["TQQQ"] == 0.0 and 0.3 < step.targets["SQQQ"] < 0.35


def test_a_book_leg_the_account_does_not_hold_is_bought_again():
    # the entry never filled: the next slot of the sleeve retries it, as the
    # standalone mode would
    c = blend(blend_sleeves=sleeves(("noise_momentum", 0.5, None)))
    data = ibs_noise_data()
    s1 = blend_step(c, data, at(TODAY, "10:00"), {}, {})
    s2 = blend_step(c, data, at(TODAY, "10:30"), s1.state, {})
    assert s2.targets == pytest.approx(s1.targets)


# ── per-sleeve slot dedupe ────────────────────────────────────────────────

def test_each_sleeve_dedupes_its_own_slot():
    c = blend(blend_sleeves=sleeves(*TWO_NOISE))
    data = _two_noise_data()
    key = "noise_momentum|%s|10:30" % TODAY.isoformat()
    s1 = blend_step(c, data, at(TODAY, "10:30"), {}, {})
    assert s1.acted == ["0:" + key, "1:" + key]                 # same slot key, both act
    s2 = blend_step(c, data, at(TODAY, "10:37"), s1.state, s1.targets)
    assert s2.acted == []
    # one sleeve having acted does not consume the other's slot
    state = {"sleeves": {"0:noise_momentum": dict(s1.state["sleeves"]["0:noise_momentum"])}}
    s3 = blend_step(c, data, at(TODAY, "10:30"), state, {"TQQQ": 0.33})
    assert s3.acted == ["1:" + key]


def test_two_sleeves_due_on_the_same_step_both_act():
    c = blend()
    step = blend_step(c, ibs_noise_data(spy_signal=99.2), at(TODAY, "15:45"), {}, {})
    assert [a.split("|")[0] for a in step.acted] == ["0:ibs_overlay", "1:noise_momentum"]
    assert step.book == pytest.approx({"SPY": 0.375, "UPRO": 0.125})


# ── regime weights ────────────────────────────────────────────────────────

REGIME = {"enabled": True, "symbol": "SPY", "sma_sessions": 20, "above": [0.7, 0.3], "below": [0.2, 0.6]}
IBS_BASE = (("ibs_overlay", 0.5, None), ("calendar_overlay", 0.5, {"cal_windows": []}))


def _regime_data(n=40):
    days = sessions_from(date(2026, 6, 1), n + 2, skip={date(2026, 6, 19), date(2026, 7, 3)})
    bars = []
    for i, d in enumerate(days[:-2]):
        px = 400.0 + i                                   # rising: every close above its SMA
        bars.extend(day_bars(d, closes=[px] * 26, open_px=px, ext=False))
    crash, after = days[-2], days[-1]
    bars.extend(day_bars(crash, closes=[300.0] * 26, open_px=300.0, ext=False))
    bars.extend(day_bars(after, closes=[300.0] * 26, open_px=300.0, ext=False))
    return {"SPY": bars}, crash, after


def test_regime_weights_read_only_the_prior_close_and_switch_the_next_session():
    data, crash, after = _regime_data()
    c = blend(blend_sleeves=sleeves(*IBS_BASE), blend_regime=REGIME)
    bc = blend_config(c)
    for hhmm in ("08:00", "10:00", "15:45", "19:45"):
        t = at(crash, hhmm)
        w, note = blend_weights(c, data, t, bc.sleeves, bc.regime)
        assert w == [0.7, 0.3], (hhmm, note)       # SPY trades at 300 all day, far below its SMA
        assert blend_weights(c, truncate(data, t), t, bc.sleeves, bc.regime) == (w, note)
    w, note = blend_weights(c, data, at(after, "10:00"), bc.sleeves, bc.regime)
    assert w == [0.2, 0.6] and "below" in note


def test_a_regime_switch_reweights_the_sleeves_at_their_next_decision():
    data, crash, after = _regime_data()
    c = blend(blend_sleeves=sleeves(*IBS_BASE), blend_regime=REGIME)
    s1 = blend_step(c, data, at(crash, "15:45"), {}, {})
    assert s1.weights == [0.7, 0.3] and s1.targets == pytest.approx({"SPY": 1.0})
    s2 = blend_step(c, data, at(after, "15:45"), s1.state, {"SPY": 1.0})
    assert s2.weights == [0.2, 0.6] and s2.targets == pytest.approx({"SPY": 0.8})


def test_the_regime_falls_back_to_static_weights_when_history_is_short():
    data, crash, _ = _regime_data()
    c = blend(blend_sleeves=sleeves(*IBS_BASE), blend_regime=dict(REGIME, sma_sessions=200))
    bc = blend_config(c)
    w, note = blend_weights(c, data, at(crash, "15:45"), bc.sleeves, bc.regime)
    assert w == [0.5, 0.5] and "static" in note and "SMA200" in note
    step = blend_step(c, data, at(crash, "15:45"), {}, {})
    assert step.weights == [0.5, 0.5] and any("static" in n for n in step.notes)


def test_a_disabled_regime_keeps_the_static_weights():
    data, crash, _ = _regime_data()
    c = blend(blend_sleeves=sleeves(*IBS_BASE), blend_regime=dict(REGIME, enabled=False))
    bc = blend_config(c)
    assert blend_weights(c, data, at(crash, "15:45"), bc.sleeves, bc.regime)[0] == [0.5, 0.5]


# ── no look-ahead ─────────────────────────────────────────────────────────

def test_future_bars_never_change_a_blend_step():
    c = blend()
    data = ibs_noise_data(spy_signal=99.2, extra_future=True)
    state_full, state_past, decided = {}, {}, 0
    for t in steps(TODAY):
        full = blend_step(c, data, t, state_full, {})
        past = blend_step(c, truncate(data, t), t, state_past, {})
        assert (full.acted, full.targets, full.book, full.notes) == (past.acted, past.targets, past.book, past.notes), t
        state_full, state_past = full.state, past.state
        decided += full.targets is not None
    assert decided >= 4



# ── the drift band applies per sleeve leg, in the sleeve's own units ──────

SMALL_WINDOW = [{"name": "tilt", "type": "month_end", "last_n_sessions": 3,
                 "book": {"SPY": 0.96, "BIL": 0.04}}]


def test_the_drift_band_absorbs_a_small_resize_of_a_sleeve_leg_but_never_an_entry():
    # Oct 27 2026, the calendar sleeve tilts SPY 100% -> 96% + 4% BIL. The
    # SPY re-size (4% of the sleeve) is inside the 5% band: no SPY trade, and
    # the sleeve keeps 100% as its SPY weight. The BIL entry is 2% of NAV,
    # below the band at account scale, and is traded anyway.
    d = date(2026, 10, 27)
    c = blend(blend_sleeves=sleeves(("ibs_overlay", 0.5, None),
                                    ("calendar_overlay", 0.5, {"cal_windows": SMALL_WINDOW})))
    state = _ibs_cal_state("2026-10-26", {"SPY": 1.0}, {"SPY": 1.0})
    step = blend_step(c, {"SPY": ibs_day(d, 100.8)}, at(d, "15:45"), state, {"SPY": 1.0})
    assert step.state["sleeves"]["1:calendar_overlay"]["targets"] == {"SPY": 1.0, "BIL": 0.04}
    assert step.targets == pytest.approx({"BIL": 0.02})


def test_the_band_is_measured_from_the_last_traded_weight_so_drift_cannot_creep_past_it():
    d = date(2026, 10, 27)
    c = blend(blend_sleeves=sleeves(("ibs_overlay", 0.5, None),
                                    ("calendar_overlay", 0.5, {"cal_windows": SMALL_WINDOW})))
    state = _ibs_cal_state("2026-10-26", {"SPY": 1.0}, {"SPY": 0.9})
    step = blend_step(c, {"SPY": ibs_day(d, 100.8)}, at(d, "15:45"), state, {"SPY": 0.95})
    assert step.state["sleeves"]["1:calendar_overlay"]["targets"] == {"SPY": 0.96, "BIL": 0.04}
    # SPY: the calendar sleeve re-sizes 0.45 -> 0.48 of NAV; the IBS sleeve keeps
    # its share of the 0.95 held: 0.95 x 0.5 / (0.5 + 0.45)
    assert step.targets == pytest.approx({"SPY": 0.48 + 0.5, "BIL": 0.02})
