from dataclasses import replace
from datetime import date

import pytest

from debit_limits import (SizedDebitQuote, choose_debit_limit, debit_order_cost,
                          observed_debit_cross)


D = date(2024, 1, 2)
NEXT = date(2024, 1, 3)
EXP = date(2024, 2, 16)
Q = SizedDebitQuote("X", D, EXP, "c", 104, .50, .55, 5, 3)


def test_selects_affordable_prior_day():
    chain = [replace(Q, strike=102, bid=.75, ask=.8), Q, replace(Q, strike=105)]
    decision = choose_debit_limit("X", D, NEXT, 100, "c", chain, 60)
    assert decision.quote == Q
    assert decision.debit == 56.06 and decision.budget == 60
    assert choose_debit_limit("X", D, NEXT, 100, "c", chain, 56.05) is None
    assert choose_debit_limit("X", D, NEXT, 100, "c", [Q, Q], 60) is None
    assert choose_debit_limit("X", D, NEXT, 100, "p",
                              [replace(Q, side="p", strike=98)], 60).debit == 56.06
    assert choose_debit_limit("X", D, NEXT, 100, "c", [replace(Q, strike=111)], 60) is None


def test_missing_and_crossed_quotes():
    for q in (replace(Q, bid=.6), replace(Q, bid=.1), replace(Q, ask=0),
              replace(Q, offer_size=0), replace(Q, bid_size=0),
              replace(Q, ask=float("nan")), replace(Q, bid_size=float("inf")),
              replace(Q, ask=.551), replace(Q, standard=False)):
        assert debit_order_cost(q) is None
        assert choose_debit_limit("X", D, NEXT, 100, "c", [q], 100) is None


def test_never_reroute_contract():
    # The first maturity remains binding even when it is unaffordable.
    near = replace(Q, expiry=date(2024, 2, 13), bid=.8, ask=.85)
    assert choose_debit_limit("X", D, NEXT, 100, "c", [Q, near], 60) is None
    with pytest.raises(ValueError):
        choose_debit_limit("X", D, NEXT, 100, "c", [replace(Q, day=NEXT)], 60)
    plan = choose_debit_limit("X", D, NEXT, 100, "c", [Q], 60)
    for change in (dict(symbol="Y"), dict(side="p"), dict(strike=105),
                   dict(expiry=date(2024, 2, 23)), dict(day=date(2024, 1, 4))):
        assert not observed_debit_cross(plan, replace(replace(Q, day=NEXT), **change))


def test_delay_and_sized_ask():
    plan = choose_debit_limit("X", D, NEXT, 100, "c", [Q], 60, allowance=2)
    assert not observed_debit_cross(plan, Q)
    assert not observed_debit_cross(plan, replace(Q, day=NEXT, ask=.56))
    assert not observed_debit_cross(plan, replace(Q, day=NEXT, offer_size=0))
    assert observed_debit_cross(plan, replace(Q, day=NEXT, bid=.46, ask=.49))
    assert plan.debit == 57.06
    assert not observed_debit_cross(replace(plan, debit=1), replace(Q, day=NEXT))


def test_budget_and_invalid_values():
    for bad in (float("inf"), float("nan"), -1, True):
        with pytest.raises(ValueError):
            choose_debit_limit("X", D, NEXT, 100, "c", [Q], bad)
        with pytest.raises(ValueError):
            debit_order_cost(Q, allowance=bad)
    for day in (D, EXP):
        with pytest.raises(ValueError):
            choose_debit_limit("X", D, day, 100, "c", [Q], 60)
    assert choose_debit_limit("X", D, NEXT, 100, "c", [], 60) is None
