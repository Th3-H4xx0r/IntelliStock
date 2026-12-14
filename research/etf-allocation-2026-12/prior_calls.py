"""Research-only call orders fixed from a prior snapshot.

The capital check precedes the entry observation. An ask below the resting
limit at the next observation is a hypothetical fill at the limit. Such a
snapshot cannot establish an intraday fill or execution priority.
"""

from dataclasses import dataclass
import math

from call_scenarios import CallDecision, CallSnapshot, CallResult
from retail_fees import retail_option_fee


@dataclass(frozen=True)
class PriorCall:
    plan: CallDecision
    quote: CallSnapshot
    debit: float
    allowance: float


def _market_ok(quote, *, sell=0):
    size = quote.bid_size if sell else quote.ask_size
    return (size is not None and math.isfinite(size) and size >= max(1, sell)
            and math.isfinite(quote.ask) and 0 < quote.bid <= quote.ask)


def plan_prior_call(plan, prior_chain, cash, cap, *, allowance=2.0):
    """Pick one expiry and strike on the signal date or return no order.

    The caller provides actual listed units as of the signal, a known
    session calendar and settled free capital prior to the next session.
    Never substitute the next cheapest contract after a failed check.
    """
    if (not plan.symbol or not plan.signal < plan.entry < plan.exit < plan.release
            or not 0 < plan.min_days <= plan.days <= plan.max_days
            or not all(math.isfinite(v) and v > 0 for v in (plan.spot, plan.target, cap))
            or not all(math.isfinite(v) and v >= 0 for v in (cash, allowance))):
        raise ValueError("invalid prior order inputs")
    choices = []
    for q in prior_chain:
        if q.symbol != plan.symbol or q.day != plan.signal:
            continue
        d = (q.expiry - plan.entry).days
        if (plan.min_days <= d <= plan.max_days and (q.expiry - plan.exit).days >= 5
                and math.isfinite(q.strike) and q.strike > 0):
            choices.append((abs(d - plan.days), q.expiry,
                            abs(q.strike - plan.spot * plan.target), q.strike, q))
    if not choices:
        return None
    choices.sort(key=lambda c: c[:-1])
    if len(choices) > 1 and choices[0][:-1] == choices[1][:-1]:
        return None
    q = choices[0][-1]
    if (choices[0][2] > plan.spot * .03 + 1e-8 or not _market_ok(q)
            or not _market_ok(q, sell=1) or q.ask - q.bid > .20 * q.ask + 1e-9):
        return None
    premium = round(100 * q.ask, 2)
    fee = sum(retail_option_fee("buy", 1, premium).values()) / 100
    debit = round(premium + fee + allowance, 2)
    if debit > min(cap, cash):
        return None
    return PriorCall(plan, q, debit, allowance)


def replay_prior_call(order, entry_chain, exit_chain, *, split=1, entry_adjusted=False,
                      share_multiple=1.0):
    """Score one frozen order. The optional stock comparison must be net.

    Supply entry_adjusted=True to cancel orders affected by an intervening
    corporate action. Only known forward splits after entry are supported.
    Unresolved exits lose the debit and require successful nonexercise.
    Use settled_trials for release timing. Preselect at most one submitted
    order per account and session regardless of its subsequent outcome.
    """
    if (type(split) is not int or split < 1 or not math.isfinite(share_multiple)
            or share_multiple < 0):
        raise ValueError("invalid multiplier or stock comparison")
    p, q = order.plan, order.quote
    if q.day != p.signal or q.symbol != p.symbol:
        raise ValueError("order and signal disagree")
    entries = [x for x in entry_chain if x.symbol == q.symbol and x.day == p.entry
               and x.expiry == q.expiry and abs(x.strike - q.strike) < 1e-6]
    if (entry_adjusted or len(entries) != 1 or not _market_ok(entries[0])
            or entries[0].ask > q.ask + 1e-10):
        return CallResult(p, q, "no_cross", 0, 0, share_multiple)
    exits = [x for x in exit_chain if x.symbol == q.symbol and x.day == p.exit
             and x.expiry == q.expiry and abs(x.strike * split - q.strike) < 1e-6]
    if len(exits) == 1 and _market_ok(exits[0], sell=split):
        gross = round(exits[0].bid * split * 100, 2)
        fee = sum(retail_option_fee("sell", split, gross).values()) / 100
        credit = round(gross - split * order.allowance - fee, 2)
        if credit > 0:
            return CallResult(p, q, "sold", order.debit, credit, share_multiple)
    return CallResult(p, q, "unpriced_exit", order.debit, 0, share_multiple)
