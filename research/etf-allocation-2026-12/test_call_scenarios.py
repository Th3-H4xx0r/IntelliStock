"""Adversarial examples for a cash-funded, one-contract event study."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from call_scenarios import CallDecision, CallSnapshot, replay_call, select_call, settled_trials


def _ticket(offset=0):
    d = date(2021, 1, 5) + timedelta(days=offset)
    return CallDecision("EX", d - timedelta(days=1), d, d + timedelta(days=14),
                        d + timedelta(days=17), 100, 1.05, 30, 27, 33)


def _sample_chain(ticket):
    q = CallSnapshot(ticket.symbol, ticket.entry, ticket.entry + timedelta(days=30),
                     105, 1, 1.10, 3, 2)
    return [q], [replace(q, day=ticket.exit, bid=2, ask=2.1)]


def test_preselect_never_chases_cheap_strikes():
    p = _ticket()
    en, ex = _sample_chain(p)
    wide = replace(en[0], bid=.25)
    cheap = replace(en[0], strike=106, bid=.1, ask=.11)
    assert select_call(p, [cheap, wide]) == wide
    assert replay_call(p, [cheap, wide], ex, 1).status == "spread"
    assert select_call(p, [replace(cheap, strike=109)]) is None
    assert select_call(p, [replace(cheap, strike=106), replace(cheap, strike=104)]).strike == 104


def test_one_lot_spread_fees_and_exit():
    p = _ticket()
    a, b = _sample_chain(p)
    r = replay_call(p, a, b, 1.20)
    assert r.status == "sold"
    assert (r.debit, r.credit) == (112, 198)
    assert r.share_multiple == pytest.approx(1.20 * .9995 / 1.0005)
    r = replay_call(p, a, b, 1, friction=2)
    assert (r.debit, r.credit) == (114, 196)


def test_absent_bad_or_ambiguous_quote_fails_closed():
    p = _ticket()
    a, b = _sample_chain(p)
    assert replay_call(p, [], b, 1).debit == 0
    for bad in [a + a, [replace(a[0], ask=float("nan"))], [replace(a[0], ask_size=0)],
                [replace(a[0], bid=1.11)], [replace(a[0], bid=0)]]:
        assert replay_call(p, bad, b, 1).debit == 0
    for bad in [[], b + b, [replace(b[0], bid=float("inf"))],
                [replace(b[0], bid_size=0)], [replace(b[0], strike=106)]]:
        r = replay_call(p, a, bad, 1)
        assert (r.status, r.debit, r.credit) == ("unpriced_exit", 112, 0)
    unknown = [replace(a[0], ask_size=None)]
    assert replay_call(p, unknown, b, 1).debit == 0
    assert replay_call(p, unknown, b, 1, require_size=False).debit == 112


def test_calendar_and_terms_are_enforced():
    p = _ticket()
    a, b = _sample_chain(p)
    assert select_call(p, [replace(a[0], expiry=p.exit)]) is None
    for wrong in [replace(p, signal=p.entry), replace(p, release=p.exit),
                  replace(p, spot=0), replace(p, target=float("nan")),
                  replace(p, min_days=34)]:
        with pytest.raises(ValueError):
            select_call(wrong, a)
    for v in [-1, float("nan"), 1.2]:
        with pytest.raises(ValueError):
            replay_call(p, a, b, 1, split=v)


def test_split_quantities_and_minimum_friction():
    p = _ticket()
    a, b = _sample_chain(p)
    x = replace(b[0], strike=26.25, bid=.50, ask=.55, bid_size=4)
    r = replay_call(p, a, [x], 1.2, split=4)
    assert r.credit == 192
    assert replay_call(p, a, [replace(x, bid_size=3)], 1.2, split=4).credit == 0
    assert replay_call(p, a, [replace(b[0], bid=.01)], 1).credit == 0


def test_cash_reserve_never_reloads():
    seq = []
    for n in (0, 35, 70):
        p = _ticket(n)
        a, b = _sample_chain(p)
        seq.append(replay_call(p, a, [], 1.1))
    records = settled_trials(seq, 220, 120)
    assert [x["outcome"] for x in records] == ["unpriced_exit", "cash", "cash"]
    assert records[-1]["balance"] == 108
    assert settled_trials(seq, 220, 110)[0]["outcome"] == "limit"
    with pytest.raises(ValueError):
        settled_trials(seq, 100, 120)


def test_overlapping_signals_wait_for_settlement():
    seq = []
    for n in (0, 14, 17, 36):
        p = _ticket(n)
        seq.append(replay_call(p, *_sample_chain(p), 1))
    assert [r["outcome"] for r in settled_trials(seq, 600, 120)] == [
        "sold", "busy", "sold", "sold"]
    seq[0] = replace(seq[0], status="unpriced_exit", credit=0)
    assert settled_trials(seq, 600, 120)[2]["outcome"] == "busy"
    with pytest.raises(ValueError):
        settled_trials(seq[::-1], 600, 120)


def test_separate_legs_use_identical_opportunities():
    p = _ticket()
    a, b = _sample_chain(p)
    first = replay_call(p, a, b, .1)
    z = _ticket(35)
    second = replay_call(z, *_sample_chain(z), 2)
    rows = settled_trials([first, second], 120, 120)
    assert rows[1]["balance"] == 292
    assert 0 < rows[1]["share_stake"] < 112
    assert rows[1]["share_balance"] == pytest.approx(
        rows[1]["share_stake"] * second.share_multiple)


def test_earlier_data_cannot_consume_later_marks():
    p = _ticket()
    a, b = _sample_chain(p)
    assert select_call(p, b) is None
    assert replay_call(p, a, a, 1).credit == 0
    assert replay_call(p, a, [replace(b[0], symbol="OTHER")], 1).credit == 0
    assert select_call(p, a + b) == a[0]
    with pytest.raises(ValueError):
        replay_call(p, a, b, float("nan"))
