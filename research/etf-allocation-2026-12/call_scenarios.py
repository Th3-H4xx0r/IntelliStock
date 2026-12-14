"""Offline comparison of fully paid calls and fractional shares on the same signals.

The caller supplies a prior signal, an exchange calendar, contract terms as
listed, and total-return ratios for shares. A missing sale is a full loss and
blocks the lane through expiry. It assumes a nonexercise instruction succeeds.
There is no broker interface and no model-based replacement for missing bids.
"""

from dataclasses import dataclass
from datetime import date, timedelta
import math


@dataclass(frozen=True)
class CallSnapshot:
    symbol: str
    day: date
    expiry: date
    strike: float
    bid: float
    ask: float
    bid_size: int | None = None
    ask_size: int | None = None


@dataclass(frozen=True)
class CallDecision:
    symbol: str
    signal: date
    entry: date
    exit: date
    release: date
    spot: float  # prior price converted to the entry session's share units
    target: float  # strike divided by prior spot
    days: int
    min_days: int
    max_days: int


@dataclass(frozen=True)
class CallResult:
    plan: CallDecision
    contract: CallSnapshot | None
    status: str
    debit: float
    credit: float
    share_multiple: float


def _valid_price(value):
    return value is not None and math.isfinite(value) and value > 0


def _quote_group(plan, quotes, day):
    return [q for q in quotes if q.symbol == plan.symbol and q.day == day
            and _valid_price(q.strike)]


def select_call(plan, chain):
    """Pick expiry first, strike second, with no second choice after checking price."""
    if not (plan.symbol and plan.signal < plan.entry < plan.exit < plan.release
            and _valid_price(plan.spot) and _valid_price(plan.target)
            and 0 < plan.min_days <= plan.days <= plan.max_days):
        raise ValueError("invalid signal, calendar or moneyness")
    pool = []
    for q in _quote_group(plan, chain, plan.entry):
        d = (q.expiry - plan.entry).days
        if plan.min_days <= d <= plan.max_days and (q.expiry - plan.exit).days >= 5:
            pool.append((abs(d - plan.days), q.expiry,
                         abs(q.strike - plan.spot * plan.target), q.strike, q))
    if not pool:
        return None
    pool.sort(key=lambda row: row[:-1])
    if len(pool) > 1 and pool[0][:-1] == pool[1][:-1]:
        return None
    return pool[0][-1] if pool[0][2] <= plan.spot * .03 + 1e-10 else None


def replay_call(plan, entry_chain, exit_chain, total_return_ratio, *,
                split=1, require_size=True, friction=1):
    """Buy at ask and sell at bid, charging $1 plus a cent per share per contract.

    Only verified whole forward splits are supported. Unresolved deliverables
    must have an empty exit chain. Unknown displayed quantities are permitted
    only in a scenario explicitly run with require_size=False.
    """
    if not (_valid_price(split) and int(split) == split
            and math.isfinite(total_return_ratio) and total_return_ratio >= 0
            and friction in (1, 2)):
        raise ValueError("invalid split, share return or costs")
    fee = friction * 2
    share_fee = friction * .0005
    multiple = total_return_ratio * (1 - share_fee) / (1 + share_fee)
    q = select_call(plan, entry_chain)
    if q is None:
        return CallResult(plan, None, "no_contract", 0, 0, multiple)
    if not (_valid_price(q.ask) and _valid_price(q.bid) and q.bid <= q.ask):
        return CallResult(plan, q, "quote", 0, 0, multiple)
    if (q.ask - q.bid) > q.ask * .20 + 1e-10:
        return CallResult(plan, q, "spread", 0, 0, multiple)
    if (require_size or q.ask_size is not None) and not (
            _valid_price(q.ask_size) and q.ask_size >= 1):
        return CallResult(plan, q, "size", 0, 0, multiple)

    debit = round(q.ask * 100 + fee, 2)
    sales = [x for x in _quote_group(plan, exit_chain, plan.exit)
             if x.expiry == q.expiry and abs(x.strike * split - q.strike) < 1e-6]
    if len(sales) == 1:
        x = sales[0]
        sized = ((not require_size and x.bid_size is None)
                 or (_valid_price(x.bid_size) and x.bid_size >= split))
        if (sized and _valid_price(x.bid) and _valid_price(x.ask)
                and x.bid <= x.ask and x.bid * 100 > fee):
            credit = round(split * (x.bid * 100 - fee), 2)
            return CallResult(plan, q, "sold", debit, credit, multiple)
    return CallResult(plan, q, "unpriced_exit", debit, 0, multiple)


def settled_trials(results, initial, limit):
    """Replay one position at a time in the caller's precommitted priority order.

    The comparison account invests the smaller of the call outlay and its own
    available cash. No proceeds are spent before release. Balances on trade rows
    are terminal values of that trade, never marks at entry. Busy rows have none.
    """
    if not (_valid_price(initial) and _valid_price(limit) and initial >= limit):
        raise ValueError("use a positive, prefunded maximum debit")
    balance = share_balance = initial
    prior = available = None
    log = []
    for event in results:
        p = event.plan
        if prior is not None and p.entry < prior:
            raise ValueError("results must be ordered by entry")
        prior = p.entry
        status = event.status
        invested = mirror = 0
        if available is not None and p.entry < available:
            status = "busy"
        elif status in ("sold", "unpriced_exit"):
            if (event.contract is None or not _valid_price(event.debit)
                    or not math.isfinite(event.credit) or event.credit < 0
                    or not math.isfinite(event.share_multiple) or event.share_multiple < 0
                    or (status == "unpriced_exit" and event.credit != 0)):
                raise ValueError("inconsistent terminal cash flows")
            if event.debit > limit:
                status = "limit"
            elif event.debit > balance:
                status = "cash"
            else:
                invested = event.debit
                balance = round(balance - invested + event.credit, 2)
                mirror = min(invested, share_balance)
                share_balance = share_balance - mirror + mirror * event.share_multiple
                available = p.release
                if status == "unpriced_exit":
                    available = max(available, event.contract.expiry + timedelta(days=1))
        log.append(dict(outcome=status, invested=invested, share_stake=mirror,
                        balance=None if status == "busy" else balance,
                        share_balance=None if status == "busy" else share_balance))
    return log
