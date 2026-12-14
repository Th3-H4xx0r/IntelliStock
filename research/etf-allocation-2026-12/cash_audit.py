"""Independent, offline, cash-only replay with an explicit pending-order ledger.

Dollar buys and sale quantities are set before the next session. The price
is used only to convert the fixed notional into filled fractional shares.
Inputs use split-only-adjusted prices. units[t,j] converts actual shares
to adjusted shares on date t, for example 2 before a future two-for-one
split and 1 afterwards. It is for accounting only, never a signal.

This assumes eligible fractional trading at a reference print plus a
specified cost. It does not assume that a fractional opening-auction order
type is offered. Delay is a stress scenario, not an optimization parameter.
"""

import math

import numpy as np
import pandas as pd

from retail_fees import retail_equity_fee


def _buy_budgets(need, free, rate, minimum):
    """Spread settled cash pro rata, reserving a cent per buy for CAT.

    Reject a simulated path if actual per-fill fees exceed the reserve.
    No use of the next price to optimize an order or select a security.
    """
    eligible = np.where(need >= minimum, need, 0.0)
    while np.any(eligible):
        room = max(0.0, free - .01 * np.count_nonzero(eligible)) / (1 + rate)
        wanted = eligible * min(1.0, room / eligible.sum())
        dollars = np.floor(wanted * 100 + 1e-8) / 100
        if np.all((eligible == 0) | (dollars >= minimum)):
            return dollars
        eligible[np.where(eligible > 0, eligible, np.inf).argmin()] = 0
    return np.zeros_like(need)


def _order_quantities(position, deficit, close, units, minimum):
    """Sell in prior-close actual share units rounded down to nine decimals."""
    qty = np.minimum(position, np.maximum(0, -deficit) / close)
    floored = np.floor(qty / units * 1e9 + 1e-8) / 1e9 * units
    return np.where(-deficit >= minimum, np.minimum(position, floored), 0)


def prefunded_replay(weights, opening, closing, units, release, distributions, initial,
                     *, bps=5, delay=1, passive=False, cap=False, band=.03, minimum=10):
    """Return daily ledger and submitted orders, including pending orders.

    Index zero is the initial close. A distribution uses (ex, pay, column,
    amount per adjusted share), with session offsets from the initial close.
    Sale proceeds and dividends are available after settlement close. No
    further orders while a prior instruction remains pending. Initial passive
    buys use the base close. Other first decisions await a new ISO week.
    The final observation is marked NAV, without a synthetic forced exit.
    """
    idx, names = weights.index, weights.columns
    n, m = weights.shape
    if (n < 2 or not m or not isinstance(idx, pd.DatetimeIndex)
            or not idx.is_monotonic_increasing or not idx.is_unique or not names.is_unique
            or any(not x.index.equals(idx) or not x.columns.equals(names)
                   for x in (opening, closing, units))):
        raise ValueError("expected aligned, sorted and unique panels")
    w, op, cl, factors = (x.to_numpy(dtype=float) for x in (weights, opening, closing, units))
    if (not np.isfinite(w).all() or w.min() < 0 or w.sum(1).max() > 1 + 1e-10
            or any(not np.isfinite(x).all() or x.min() <= 0 for x in (op, cl, factors))
            or not np.isfinite([initial, bps, band, minimum]).all() or initial <= 0
            or minimum <= 0 or not 0 <= bps < 10000 or not 0 <= band < 1
            or type(delay) is not int or delay < 1):
        raise ValueError("invalid prices, capital, weights or costs")
    release = np.asarray(release)
    if (release.shape != (n,) or not np.issubdtype(release.dtype, np.integer)
            or (release <= np.arange(n)).any()):
        raise ValueError("each sale must settle on a later session")
    events = [[] for _ in range(n)]
    for ex, pay, j, amount in distributions:
        if (not 0 < ex < n or pay < ex or not 0 <= j < m
                or not math.isfinite(amount) or amount < 0):
            raise ValueError("invalid distribution")
        events[ex].append((pay, j, amount))

    rate = bps / 10_000
    free, pending = float(initial), 0.0
    sale_cash = np.zeros(n)
    dividend_cash = np.zeros((n, m))
    position, need, current = np.zeros((3, m))
    ledger = np.zeros((n, 9))
    orders, waiting = [], []
    week = idx.isocalendar().week.to_numpy()
    for t in range(n):
        for pay, j, amount in events[t]:
            income = math.floor(amount * position[j] * 100 + .5) / 100
            pending += income
            if pay < n:
                dividend_cash[pay, j] += income
        gross = fees = friction = count = 0
        if waiting and waiting[0]["index"] + delay == t:
            for order in waiting:
                j = order["column"]
                side = order["side"]
                if side == "sell":
                    qty = order["size"]
                else:
                    actual = order["size"] / (op[t, j] * factors[t, j])
                    qty = math.floor(actual * 1e9) / 1e9 * factors[t, j]
                value = qty * op[t, j]
                units_at_fill = qty / factors[t, j]
                fee = retail_equity_fee(side, units_at_fill, value)
                charge = sum(fee.values()) / 100
                cost = rate * value
                if side == "sell":
                    if qty > position[j] + 1e-10 or value < charge + cost:
                        raise ArithmeticError("unfunded sale")
                    position[j] -= qty
                    pending += value - charge - cost
                    if release[t] < n:
                        sale_cash[release[t]] += value - charge - cost
                else:
                    if charge > .01 or value > order["size"] + 1e-8:
                        raise ArithmeticError("buy exceeds precommitted reserve")
                    position[j] += qty
                    free -= value + charge + cost
                gross += value
                fees += charge
                friction += cost
                count += 1
                order.update(filled=idx[t], quantity=units_at_fill, usd=value,
                             friction=cost, fees=charge, **fee)
            waiting = []

        paid = dividend_cash[t].sum()
        free += paid + sale_cash[t]
        pending -= paid + sale_cash[t]
        holding = position * cl[t]
        invested = holding.sum()
        nav = invested + pending + free
        if free < -1e-6 or pending < -1e-6 or position.min() < -1e-8 or nav <= 0:
            raise ArithmeticError("cash or position invariant failed")
        ledger[t] = nav, free, pending, invested, paid, gross, friction, fees, count
        if passive:
            need += dividend_cash[t] / (1 + rate)
        if waiting:
            continue
        sell = np.zeros(m)
        target = min(initial, nav) if cap else nav
        if passive:
            if t == 0:
                need = w[0] * initial / (1 + rate)
            if need.max() < minimum:
                continue
        else:
            if t == 0:
                continue
            if week[t] != week[t - 1]:
                gap = w[t] * target - holding
                if abs(gap).max() >= target * band - 1e-9:
                    current = w[t].copy()
                    need = gap.clip(min=0)
                    sell = _order_quantities(position, gap, cl[t], factors[t], minimum)
                elif not np.allclose(w[t], current, rtol=0, atol=1e-12):
                    need.fill(0)
            need = np.minimum(need, (current * target - holding).clip(min=0))
            need[need < minimum] = 0
            if not need.any() and not sell.any():
                continue

        free_limit = min(free, max(0, initial - invested)) if cap else free
        buy = _buy_budgets(need, free_limit, rate, minimum)
        if (buy.sum() * (1 + rate) + .01 * np.count_nonzero(buy) > free + 1e-7
                or ((sell > 0) & (buy > 0)).any()):
            raise ArithmeticError("order already invalid before execution")
        need = np.maximum(0, need - buy)
        if not passive and pending < 1e-7 and not sell.any():
            need.fill(0)
        for side, sizes in (("sell", sell), ("buy", buy)):
            for j in np.flatnonzero(sizes):
                record = dict(decision=idx[t], index=t, symbol=names[j], column=j, side=side,
                              size=sizes[j], free=free, filled=pd.NaT)
                orders.append(record)
                waiting.append(record)
    return pd.DataFrame(ledger, index=idx, columns=[
        "nav", "cash", "unsettled", "holdings", "dividends", "turnover",
        "friction", "regulatory", "fills"
    ]), orders
