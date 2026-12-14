"""Research only. One long, standard 100-share option, no exercise or short leg.

The caller supplies the complete prior chain for one underlying, the next
eligible exchange session and the lesser of settled cash, ticket limit and
remaining annual budget. Quote eligibility alone cannot establish a fill.
"""
from dataclasses import dataclass
from datetime import date
from math import isfinite
from numbers import Real

from retail_fees import retail_option_fee


@dataclass(frozen=True)
class SizedDebitQuote:
    symbol: str
    day: date
    expiry: date
    side: str
    strike: float
    bid: float
    ask: float
    bid_size: float
    offer_size: float
    standard: bool = True


@dataclass(frozen=True)
class DebitDecision:
    quote: SizedDebitQuote
    due: date
    debit: float
    budget: float
    allowance: float


def debit_order_cost(quote, allowance=1.):
    """Debit at the stated ask, including extra USD costs and retail fees."""
    if (not isinstance(allowance, Real) or isinstance(allowance, bool)
            or not isfinite(allowance) or allowance < 0 or round(allowance, 2) != allowance):
        raise ValueError("allowance must be a nonnegative USD amount in cents")
    for value in (quote.ask, quote.bid, quote.strike, quote.bid_size, quote.offer_size):
        if (isinstance(value, bool) or not isinstance(value, Real)
                or not isfinite(value) or value <= 0):
            return None
    if (quote.standard is not True or quote.side not in ("c", "p")
            or quote.day >= quote.expiry or min(quote.bid_size, quote.offer_size) < 1
            or quote.bid > quote.ask or round(quote.ask, 2) != quote.ask
            or round(quote.bid, 2) != quote.bid
            or quote.ask - quote.bid > .1 * (quote.ask + quote.bid) + 1e-9):
        return None
    premium = round(quote.ask * 100, 2)
    fees = sum(retail_option_fee("buy", 1, premium).values()) / 100
    return round(premium + allowance + fees, 2)


def choose_debit_limit(symbol, signal, due, spot, side, chain, budget, allowance=1.):
    """Bind the expiry first, then the closest affordable OTM strike.

    The target is 42 calendar days within a 35 to 49 day window. Require
    the other side of the chain for maturity selection even when only one
    right is allowed. Fail closed on repeated series or mixed sessions.
    """
    if (not symbol or side not in ("c", "p") or due <= signal
            or (due - signal).days >= 35
            or any(isinstance(v, bool) or not isinstance(v, Real)
                   or not isfinite(v) for v in (budget, spot))
            or spot <= 0 or budget < 0):
        raise ValueError("invalid decision inputs")
    rows = list(chain)
    if any(q.symbol != symbol or q.day != signal for q in rows):
        raise ValueError("one prior session and one underlying required")
    expiries = {q.expiry for q in rows if 35 <= (q.expiry - signal).days <= 49}
    if not expiries:
        return None
    expiry = min(expiries, key=lambda e: (abs((e - signal).days - 42), e))
    seen, eligible = set(), []
    for q in rows:
        if q.expiry != expiry or q.side != side:
            continue
        if q.strike in seen:
            return None
        seen.add(q.strike)
        cost = debit_order_cost(q, allowance)
        if cost is None or cost > budget:
            continue
        distance = (q.strike - spot) * (1 if side == "c" else -1)
        if 0 < distance <= .1 * spot and q.bid <= min(spot, q.strike):
            eligible.append((distance, DebitDecision(q, due, cost, budget, allowance)))
    return min(eligible, key=lambda pair: pair[0])[1] if eligible else None


def observed_debit_cross(plan, later):
    """Test one later ask against the frozen limit. Charge plan.debit if crossed."""
    q = plan.quote
    return bool(
        q.day < plan.due == later.day < q.expiry
        and (later.symbol, later.side, later.expiry, later.strike)
        == (q.symbol, q.side, q.expiry, q.strike)
        and isfinite(plan.budget) and 0 < plan.debit <= plan.budget
        and debit_order_cost(q, plan.allowance) == plan.debit
        and debit_order_cost(later, plan.allowance) is not None
        and later.ask <= q.ask
    )
