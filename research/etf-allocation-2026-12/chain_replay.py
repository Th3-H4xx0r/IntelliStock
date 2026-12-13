"""Daily long-option research. No derivatives orders, exercise, or short legs.

Use actual historical, *unadjusted* prices of ordinary 100-share contracts on
a nonsplitting underlying. The caller must supply every scheduled session and
verify the contract deliverables and quote timestamps. A zero terminal value
models a successful nonexercise instruction when the exit market disappears.
It does not establish that a broker will accept that instruction.
"""

import math

import numpy as np
import pandas as pd


def monthly_contracts(spot, snapshots, right, early=()):
    """Choose one contract after the first regular close, even if illiquid.

    snapshots has columns dt, expiry, strike, cp. Missing sessions cannot be
    replaced with later dates. No volume, future prices or computed IV enter
    the ranking. Pass pre-window history for the trend and calendar boundary.
    """
    dates = spot.index
    if (right not in ("p", "c") or not dates.is_monotonic_increasing
            or not dates.is_unique or not np.isfinite(spot).all() or spot.min() <= 0):
        raise ValueError("require a close per session and right p or c")
    regular = dates[~dates.isin(early)]
    first = regular[~regular.to_period("M").duplicated()]
    d = snapshots.loc[(snapshots.cp == right) & snapshots.dt.isin(first)].copy()
    delta = (d.expiry - d.dt).dt.days
    d = d.loc[delta.between(35, 49) & np.isfinite(d.strike) & (d.strike > 0)].copy()
    target = d.dt.map(spot) * (1.03 if right == "c" else 0.95)
    d["distance"] = (d.strike - target).abs().round(8)
    d["tenor"] = (delta.loc[d.index] - 42).abs()
    d = d.sort_values(["dt", "tenor", "expiry", "distance", "strike"])
    chosen = d.drop_duplicates("dt").set_index("dt")[["expiry", "strike"]].reindex(first)
    chosen["cp"] = right
    chosen["close"] = spot.reindex(first)
    chosen["mean"] = spot.rolling(200).mean().reindex(first)
    return chosen


def quote_value(snapshot, entry):
    """Accept a two-sided entry market or a sized exit bid, never a last trade."""
    if snapshot is None:
        return None
    bid, ask, bid_size, ask_size = snapshot
    if (not math.isfinite(bid) or not math.isfinite(ask)
            or not math.isfinite(bid_size) or bid <= 0 or bid_size < 1 or ask < bid):
        return None
    if entry and (not math.isfinite(ask_size) or ask_size < 1
                  or 2 * (ask - bid) > 0.20 * (ask + bid) + 1e-10):
        return None
    return ask if entry else bid


def replay_premiums(sessions, choices, quotes, reserve, *, early=(), trend=False,
                    ticket=120.0, annual=600.0, fee=1.0, slippage=0.0, delay=1):
    """Trade one equity option at a time with T+1 credits and an annual debit cap.

    sessions[0] is the base close. quotes maps (date, expiry, strike, cp) to
    (bid, ask, bid size, ask size). An invalid mark is zero and an invalid exit
    forces a retry. Skip overlapping entries. Reject new positions if their
    full debit is unaffordable. End-of-study marks are separate from sales.
    """
    if (not sessions.is_monotonic_increasing or not sessions.is_unique or len(sessions) < 2
            or not choices.index.is_unique or not isinstance(delay, int) or delay < 1
            or not np.isfinite([reserve, ticket, annual, fee, slippage]).all()
            or min(reserve, ticket, annual) <= 0 or min(fee, slippage) < 0):
        raise ValueError("invalid schedule, limits, or fees")
    early = set(early)
    signals = choices.to_dict("index")
    trades, attempts, nav = [], [], []
    used = {}
    cash, due = float(reserve), 0.0
    pending = position = None
    for i, today in enumerate(sessions):
        mark = 0.0
        missing = False
        if pending and pending["fill"] == today:
            ask = quote_value(quotes.get((today, *pending["key"])), True)
            spent = used.get(today.year, 0)
            if today in early or ask is None or today >= pending["key"][0]:
                pending["reason"] = "no entry quote"
            else:
                debit = round((ask + slippage) * 100 + fee, 2)
                if debit > ticket:
                    pending["reason"] = "ticket"
                elif spent + debit > annual:
                    pending["reason"] = "annual"
                elif debit > cash:
                    pending["reason"] = "reserve"
                else:
                    cash = round(cash - debit, 2)
                    used[today.year] = spent + debit
                    pending["reason"] = "bought"
                    position = dict(signal=pending["signal"], opened=today,
                                    expiry=pending["key"][0], strike=pending["key"][1],
                                    cp=pending["key"][2], ask=ask, cost=debit,
                                    retries=0, missing=0, key=pending["key"])
            pending = None
        # A previous sale settles only after today's precommitted order.
        cash = round(cash + due, 2)
        due = 0.0
        if position is not None:
            expiry = position["expiry"]
            bid = None if today in early else quote_value(quotes.get((today, *position["key"])), False)
            if bid is None:
                position["missing"] += 1
                missing = True
            else:
                mark = max(0.0, round((bid - slippage) * 100 - fee, 2))
            if (expiry - today).days <= 14:
                # If waiting would put us into expiration, require nonexercise.
                final_exit = (i + 1 < len(sessions) and sessions[i + 1] >= expiry)
                if bid is None and not final_exit and today < expiry:
                    position["retries"] += 1
                else:
                    result = "sold" if bid is not None and today < expiry else "nonexercise"
                    due = mark if result == "sold" else 0.0
                    trades.append({**position, "closed": today, "proceeds": due,
                                   "pnl": due - position["cost"], "status": result})
                    position = None
                    mark = 0.0
        if today in signals and i > 0:
            row = signals[today]
            why = None
            if position or pending:
                why = "overlap"
            elif i + delay >= len(sessions):
                why = "end"
            elif pd.isna(row["expiry"]):
                why = "no contract"
            elif trend and (pd.isna(row["mean"]) or not (
                    row["close"] > row["mean"] if row["cp"] == "c"
                    else row["close"] < row["mean"])):
                why = "trend"
            key = (row["expiry"], row["strike"], row["cp"])
            if not why and (today in early or quote_value(quotes.get((today, *key)), True) is None):
                why = "no signal quote"
            attempt = {"signal": today, "key": key, "reason": why}
            attempts.append(attempt)
            if not why:
                attempt["fill"] = sessions[i + delay]
                pending = attempt
        if cash < 0 or due < 0 or used.get(today.year, 0) > annual:
            raise ArithmeticError("funding violation")
        nav.append((cash + due + mark, cash, due, mark, missing, used.get(today.year, 0)))
    if position is not None:
        trades.append({**position, "closed": pd.NaT, "proceeds": mark,
                       "pnl": mark - position["cost"], "status": "marked"})
    ledger = pd.DataFrame(nav, index=sessions, columns=[
        "value", "cash", "unsettled", "liquidation", "missing", "annual_debits"
    ])
    if abs(ledger.value.iloc[-1] - reserve - sum(t["pnl"] for t in trades)) > 1e-6:
        raise ArithmeticError("inconsistent option P&L")
    return ledger, pd.DataFrame(trades), pd.DataFrame(attempts)
