"""Historical cash-secured put / covered call scenarios using sparse snapshots.

A short equity option is a 100-share obligation. Do not reuse assignment cash
or trade against shares that do not exist. No borrowing, rolls, leverage, short
stock or opening premium applied to the collateral requirement. This is an
expiry-checkpoint study, not executable broker code or a daily option valuation.
"""

import math

import numpy as np
import pandas as pd


def monthly_sale(chain, signal_price, call, otm, slippage, fee):
    """Choose by distance to the prior stock close, then test the displayed market."""
    side = "Call" if call else "Put"
    candidates = chain.loc[chain.call_put == side].copy()
    if candidates.empty:
        return None, "missing"
    if candidates.strike.duplicated().any() or candidates.expiration.nunique() != 1:
        raise ValueError("supply exactly one snapshot and maturity")
    target = signal_price * (1 + otm if call else 1 - otm)
    candidates["gap"] = (candidates.strike - target).abs().round(8)
    selected = candidates.sort_values(["gap", "strike"]).iloc[0]
    k, bid, ask = (float(selected[x]) for x in ("strike", "bid", "ask"))
    if (not np.isfinite([k, bid, ask]).all() or k <= 0 or bid <= 0 or ask < bid
            or 2 * (ask - bid) > 0.25 * (bid + ask) + 1e-10):
        return None, "quote"
    premium = round(100 * (bid - slippage) - fee, 2)
    if premium <= 0:
        return None, "cost"
    return (k, premium, bid, ask), "eligible"


def replay_collateral(prices, cycles, quotes, settlement, dividends, principal, *,
                      wheel=True, otm=0.05, slippage=0.0, fee=1.0,
                      share_cost=0.0005, concentration=1.0, early_stress=False):
    """Run on one nonsplitting instrument and a complete exchange calendar.

    cycles maps scheduled regular sessions to eligible expiration sessions or
    None. quotes maps dates to single-maturity frames. settlement is the session
    of cash release for an ordinary share sale. dividends maps ex dates to
    (payment session, cash per share). Strike assignment and premium settlement
    each have a separate cash entry. Hold shares until called in wheel mode.
    The alternative sells assigned shares at the next session's open.

    Early stress forces assignment on the first ITM close before expiration and
    forfeits the original premium as an extra adverse debit. This is a stress
    scenario, not a model of exercise probabilities.
    """
    days = prices.index
    if (not days.is_monotonic_increasing or not days.is_unique or len(days) < 2
            or not np.isfinite([principal, fee, slippage, share_cost, otm, concentration]).all()
            or not 0 < concentration <= 1 or principal <= 0 or not 0 <= otm < 1
            or min(fee, slippage, share_cost) < 0 or share_cost >= 1
            or not np.isfinite(prices[["Open", "Close"]]).all().all()
            or prices[["Open", "Close"]].min().min() <= 0):
        raise ValueError("invalid calendar, prices, or funding")
    cash = float(principal)
    shares = 0
    position = None
    due = {}
    log, trades, attempts = [], [], []
    sell_next = False
    for i, day in enumerate(days):
        px = prices.Close.iloc[i]
        if shares and day in dividends:
            pay, income = dividends[day]
            if pay < day or not math.isfinite(income) or income < 0:
                raise ValueError("bad distribution")
            due[pay] = due.get(pay, 0) + round(shares * income, 2)
        if sell_next:
            if shares != 100 or position or settlement[day] <= day:
                raise ArithmeticError("unavailable shares or invalid credit date")
            net = round(shares * prices.Open.iloc[i] * (1 - share_cost), 2)
            due[settlement[day]] = due.get(settlement[day], 0) + net
            trades[-1]["sale"] = net
            trades[-1]["stock_exit"] = day
            sell_next = False
            shares = 0
        if i and day in cycles:
            expiry = cycles[day]
            attempt = {"signal": days[i - 1], "date": day, "expiry": expiry,
                       "cash": cash, "shares": shares}
            attempts.append(attempt)
            if position:
                attempt["reason"] = "overlap"
            elif expiry is None or day not in quotes:
                attempt["reason"] = "missing"
            elif expiry not in days or expiry <= day:
                attempt["reason"] = "incomplete"
            else:
                chain = quotes[day]
                if not (chain.date == day).all() or not (chain.expiration == expiry).all():
                    raise ValueError("mismatched snapshot")
                call = shares == 100
                offer, reason = monthly_sale(chain, prices.Close.iloc[i - 1], call, otm, slippage, fee)
                attempt["reason"] = reason
                if offer is not None:
                    k, premium, bid, ask = offer
                    reserve = fee + (0 if call else k * 100)
                    if reserve > cash or (not call and reserve > principal * concentration):
                        attempt["reason"] = "collateral"
                    else:
                        attempt["reason"] = "sold"
                        release = days[i + 1]
                        due[release] = due.get(release, 0) + premium
                        position = {**attempt, "strike": k, "call": call, "premium": premium,
                                    "reserve": reserve, "bid": bid, "ask": ask}
        cash += due.pop(day, 0)
        if position:
            k, expiry = position["strike"], position["expiry"]
            call = position["call"]
            itm = px > k if call else px < k
            if day == expiry or (early_stress and itm and day < expiry):
                early = day < expiry
                if early:
                    cash -= position["premium"]
                if itm:
                    if call:
                        if shares != 100:
                            raise ArithmeticError("uncovered call")
                        shares = 0
                        when = settlement[day]
                        if when <= day:
                            raise ValueError("sale credit must be delayed")
                        due[when] = due.get(when, 0) + 100 * k - fee
                    else:
                        cash -= 100 * k + fee
                        shares = 100
                        sell_next = not wheel
                trades.append({**position, "assigned": itm, "early": early, "closed": day,
                               "close": px, "intrinsic": 100 * abs(px - k) if itm else 0})
                position = None
        reserved = position["reserve"] if position else 0.0
        if cash < reserved - 1e-6 or shares not in (0, 100):
            raise ArithmeticError("unfunded assignment")
        # No option marks between sparse snapshots. Report checkpoints only.
        receivable = sum(due.values())
        nav = cash + receivable + shares * px if not position else np.nan
        log.append((nav, cash, receivable, shares, reserved, cash - reserved))
    if position or sell_next:
        raise ValueError("supply a completed final cycle and share liquidation session")
    ledger = pd.DataFrame(log, index=days, columns=[
        "nav", "settled", "receivables", "shares", "reserved", "spendable"
    ])
    return ledger, pd.DataFrame(trades), pd.DataFrame(attempts)
