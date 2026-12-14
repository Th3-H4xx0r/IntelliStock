from dataclasses import replace
from datetime import date

import pytest

from call_scenarios import CallDecision, CallSnapshot, settled_trials
from prior_calls import plan_prior_call, replay_prior_call

P = CallDecision("X", date(2025, 2, 3), date(2025, 2, 4), date(2025, 3, 18),
                 date(2025, 3, 20), 100, 1.1, 90, 60, 120)
Q = CallSnapshot("X", P.signal, date(2025, 5, 2), 110, 1.9, 2, 3, 5)
ENTRY = replace(Q, day=P.entry, bid=1.5, ask=1.6)
EXIT = replace(Q, day=P.exit, bid=3, ask=3.1)


def test_prior_limit_is_fixed():
    order = plan_prior_call(P, [Q], 500, 500)
    assert order.debit == 202.06
    trade = replay_prior_call(order, [ENTRY], [EXIT])
    assert trade.debit == 202.06 and trade.credit == 297.92
    assert settled_trials([trade], 500, 500)[0]["balance"] == 595.86


def test_no_later_fallback():
    other = replace(Q, strike=111, bid=.80, ask=.89)
    assert plan_prior_call(P, [Q, other], 100, 100) is None
    assert plan_prior_call(P, [Q, Q], 500, 500) is None
    order = plan_prior_call(P, [Q], 500, 500)
    assert replay_prior_call(order, [replace(other, day=P.entry)], [EXIT]).debit == 0


def test_no_future_quote_selects_entry():
    assert plan_prior_call(P, [ENTRY, EXIT], 500, 500) is None
    order = plan_prior_call(P, [Q, ENTRY, EXIT], 500, 500)
    assert order == plan_prior_call(P, [Q], 500, 500)
    assert replay_prior_call(order, [ENTRY], []).debit == order.debit
    assert replay_prior_call(order, [ENTRY], [EXIT]).debit == order.debit


def test_missing_prior_size():
    for prior in [replace(Q, ask_size=0), replace(Q, bid_size=None), replace(Q, bid=.5)]:
        assert plan_prior_call(P, [prior], 500, 500) is None


def test_split_after_purchase():
    order = plan_prior_call(P, [Q], 500, 500)
    split_exit = replace(EXIT, strike=55)
    assert replay_prior_call(order, [ENTRY], [split_exit], split=2).credit == 595.88
    bad = replay_prior_call(order, [ENTRY], [replace(split_exit, bid_size=1)], split=2)
    assert bad.status == "unpriced_exit" and bad.credit == 0
    assert replay_prior_call(order, [ENTRY], [EXIT], entry_adjusted=True).debit == 0


def test_sale_date_adversary():
    order = plan_prior_call(P, [Q], 500, 500)
    for wrong in [replace(EXIT, day=P.signal), replace(EXIT, symbol="Y"), replace(EXIT, bid=0)]:
        assert replay_prior_call(order, [ENTRY], [wrong]).status == "unpriced_exit"


def test_price_before_execution():
    order = plan_prior_call(P, [Q], 500, 500)
    assert replay_prior_call(order, [replace(ENTRY, ask=2.01)], [EXIT]).debit == 0
    with pytest.raises(ValueError):
        plan_prior_call(replace(P, signal=P.entry), [ENTRY], 500, 500)


def test_account_limit():
    assert plan_prior_call(P, [Q], 202.05, 500) is None
    assert plan_prior_call(P, [Q], 500, 202.05) is None
    assert plan_prior_call(P, [Q], 202.06, 202.06) is not None
