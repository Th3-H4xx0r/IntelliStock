"""Offline ETF study. Cash orders use prior-close targets and dated cash releases.

Pass split-adjusted (not distribution-adjusted) prices and per-share dividends on
the same share basis. The caller supplies each exchange session and settlement
index. This module has no broker, account, credentials, or network dependency.
"""

import math

import numpy as np
import pandas as pd


def allocation_panel(close):
    """Compute research allocations on the full calendar, before clipping a run."""
    if not close.index.is_unique or not close.index.is_monotonic_increasing:
        raise ValueError("sort and deduplicate closing prices")
    signals = {}
    for name in ("SPY", "QQQ"):
        p = close[name]
        slow = p.rolling(200).mean()
        lag = p.shift(252)
        valid = p.notna() & slow.notna() & lag.notna()
        live = (~((p < slow) & (p < lag))).astype(float).where(valid)
        signals[name, "slow"] = live
        signals[name, "smooth"] = live.rolling(20).mean()
        signals[name, "multi"] = (
            sum((p > p.shift(k)).astype(float) for k in (63, 126, 252)) / 3
        ).where(valid)
        state = pd.Series(np.nan, index=p.index)
        state.loc[(p < 0.99 * slow) & (p < 0.99 * lag)] = 0.0
        state.loc[(p > 1.01 * slow) | (p > 1.01 * lag)] = 1.0
        signals[name, "band"] = state.where(valid).ffill().fillna(1.0).where(valid)
        signals[name, "fixed"] = pd.Series(1.0, index=p.index)
        signals[name, "guarded"] = (1 - 0.5 * (p < slow)).where(valid)

    daily = close.pct_change(fill_method=None)
    high = daily.SPY.rolling(21).std() * np.sqrt(252) > 0.30
    bonds = close.IEF > close.IEF.rolling(200).mean()
    noise = (0.35 * daily.SSO + 0.35 * daily.QLD).rolling(63).std() * np.sqrt(252)
    scale = (0.18 / noise).clip(upper=1)
    out = {}
    for lev, broad, tech in ((1, "SPY", "QQQ"), (2, "SSO", "QLD"), (3, "UPRO", "TQQQ")):
        modes = ["slow", "smooth", "fixed", "multi", "guarded"]
        if lev == 2:
            modes.append("band")
        for mode in modes:
            w = pd.DataFrame(index=close.index)
            w[broad] = 0.35 * signals["SPY", mode]
            w[tech] = 0.35 * signals["QQQ", mode]
            w["GLD"] = 0.30
            if mode == "guarded":
                w[broad] *= 1 - 0.5 * high
                w[tech] *= 1 - 0.5 * high
                w["IEF"] = (1 - w.sum(axis=1)) * bonds
            if mode != "fixed":
                w["BIL"] = (1 - w.sum(axis=1)).clip(lower=0)
            out[f"{mode}_{lev}x"] = w

    out["vol_2x"] = pd.DataFrame({
        "SSO": 0.35 * scale, "QLD": 0.35 * scale, "GLD": 0.30, "BIL": 0.70 * (1 - scale)
    })
    for mode in ("fixed", "smooth"):
        broad = 0.35 * signals["SPY", mode]
        tech = 0.45 * signals["QQQ", mode]
        out[f"barbell_{mode}"] = pd.DataFrame({
            "SPY": broad, "QLD": tech, "BIL": 1 - broad - tech
        })
    for mode in ("fixed", "slow"):
        broad = 0.30 * signals["SPY", mode]
        tech = 0.30 * signals["QQQ", mode]
        out[f"reserve_{mode}"] = pd.DataFrame({
            "SSO": broad, "QLD": tech, "GLD": 0.20, "BIL": 0.8 - broad - tech
        })
    out["cash_20"] = out["slow_2x"] * 0.8
    w = pd.DataFrame(0.25, index=close.index, columns=["UPRO", "TQQQ", "GLD", "IEF"])
    out["fixed_stack"] = w.copy()
    w["UPRO"] = w["TQQQ"] = 0.25 * (1 - 0.5 * high)
    w["IEF"] = 0.25 * bonds
    w["BIL"] = 1 - w.sum(axis=1)
    out["stack"] = w
    for name in ("SPY", "QQQ", "SSO"):
        out[name] = pd.DataFrame({name: 1.0}, index=close.index)
    out["half_each"] = pd.DataFrame(0.5, index=close.index, columns=["SPY", "QQQ"])
    return out


def settled_path(target, execution, close, releases, dividends, principal, *,
                 bps=5, passive=False, cap_targets=False, band=0.03,
                 minimum=10, audit=None):
    """Self-financing fractional-share path with a base close at index zero.

    releases[i] is the local offset of the settlement date of a sale on i.
    A distribution is (ex offset, payable offset, column offset, per share).
    Only cash credited by the previous close can fund the next session.
    New entries in passive mode are the initial purchase and reinvestments.
    cap_targets restricts the value used for sizing. Appreciating positions
    may grow past it between weekly checks. No cash is removed from NAV.
    """
    idx = target.index
    n, m = target.shape
    if (not idx.is_unique or not idx.is_monotonic_increasing or n < 2
            or not target.columns.is_unique or m == 0
            or not all(t.index.equals(idx) and t.columns.equals(target.columns)
                       for t in (execution, close))):
        raise ValueError("align price and target panels, including the base close")
    p, o, w = (t.to_numpy(dtype=float) for t in (close, execution, target))
    if (not np.isfinite([principal, bps, minimum, band]).all()
            or principal <= 0 or not 0 <= bps < 10_000 or minimum <= 0
            or not 0 <= band < 1 or not np.isfinite(w).all() or w.min() < 0
            or w.sum(axis=1).max() > 1 + 1e-10
            or not np.isfinite(p).all() or not np.isfinite(o).all()
            or min(p.min(), o.min()) <= 0):
        raise ValueError("invalid price, target, principal or cost")
    release = np.asarray(releases)
    if (release.shape != (n,) or not np.issubdtype(release.dtype, np.integer)
            or np.any(release <= np.arange(n))):
        raise ValueError("sale credit must follow execution")
    events = [[] for _ in idx]
    for ex, pay, j, amount in dividends:
        if (not 0 < ex < n or pay < ex or not 0 <= j < m
                or not math.isfinite(amount) or amount < 0):
            raise ValueError("invalid dividend")
        events[ex].append((pay, j, amount))

    iso = idx.isocalendar()
    weekly = (iso.week != iso.week.shift()).fillna(False).to_numpy(bool)
    c = bps / 10_000
    cash = float(principal)
    due = 0.0
    sales = np.zeros(n)
    credit = np.zeros((n, m))
    shares, buy, sell, need, current = np.zeros((5, m))
    ledger = np.zeros((n, 8))
    ledger[0, :2] = cash
    if passive:
        buy = np.floor(principal / (1 + c) * w[0] * 100 + 1e-8) / 100
        buy[buy < minimum] = 0

    for i in range(1, n):
        for pay, j, amount in events[i]:
            value = math.floor(shares[j] * amount * 100 + 0.5) / 100
            if pay < n:
                credit[pay, j] += value
            due += value
        traded = count = 0
        if sell.any() or buy.any():
            if (buy.sum() * (1 + c) > cash + 1e-6 or np.any(shares + 1e-10 < sell)
                    or np.any((buy > 0) & (sell > 0))):
                raise ArithmeticError("invalid order budget")
            for side, orders in (("sell", sell), ("buy", buy)):
                for j in np.flatnonzero(orders):
                    q = orders[j]
                    if side == "buy":
                        q = math.floor(q / o[i, j] * 1e9) / 1e9
                    gross = q * o[i, j]
                    if side == "sell":
                        shares[j] -= q
                        net = gross * (1 - c)
                        due += net
                        if release[i] < n:
                            sales[release[i]] += net
                    else:
                        shares[j] += q
                        cash -= gross * (1 + c)
                    if audit is not None:
                        audit.append((idx[i-1], idx[i], target.columns[j],
                                      side, q, gross, gross * c, cash))
                    traded += gross
                    count += 1
            sell.fill(0)
            buy.fill(0)
        if cash < -1e-6 or np.min(shares) < -1e-9:
            raise ArithmeticError("borrowing or short position")
        received = credit[i].sum()
        cash += sales[i] + received
        due -= sales[i] + received
        hold = shares * p[i]
        invested = hold.sum()
        nav = invested + cash + due
        if due < -1e-6 or nav <= 0:
            raise ArithmeticError("unbalanced ledger")
        ledger[i] = nav, cash, due, invested, received, traded, traded * c, count
        if i == n - 1:
            break

        target_value = min(nav, principal) if cap_targets else nav
        if passive:
            need += credit[i] / (1 + c)
            if need.max() >= minimum:
                buy = np.floor(need * 100 + 1e-8) / 100
                buy[buy < minimum] = 0
                if cap_targets and buy.sum() * (1 + c) + invested > principal:
                    buy.fill(0)
                need -= buy
            continue
        fresh = False
        if weekly[i]:
            gap = w[i] * target_value - hold
            if np.max(np.abs(gap)) >= band * target_value - 1e-9:
                current = w[i].copy()
                fresh = True
                sell = np.minimum(shares, np.floor(np.maximum(-gap, 0) / p[i] * 1e9 + 1e-8) / 1e9)
                sell[-gap < minimum] = 0
                need = np.maximum(gap, 0)
            elif not np.allclose(w[i], current, rtol=0, atol=1e-12):
                need.fill(0)
        if not need.any():
            continue
        if not fresh:
            need = np.minimum(need, np.maximum(0, current * target_value - hold))
        need[need < minimum] = 0
        limit = cash
        if cap_targets:
            limit = min(limit, max(0, principal - invested))
        available = math.floor(max(0, limit) / (1 + c) * 100 + 1e-8) / 100
        if available >= minimum:
            eligible = need.copy()
            while eligible.any():
                proposed = eligible * min(1.0, available / eligible.sum())
                if np.all((proposed == 0) | (proposed >= minimum - 1e-8)):
                    buy = np.floor(proposed * 100 + 1e-8) / 100
                    break
                eligible[np.argmin(np.where(eligible > 0, eligible, np.inf))] = 0
            need = np.maximum(0, need - buy)
            need[need < minimum] = 0
        if due < 1e-7 and not sell.any():
            need.fill(0)
    return pd.DataFrame(ledger, index=idx, columns=[
        "nav", "cash", "unsettled", "holdings", "dividends", "turnover", "costs", "orders"
    ])


def cash_period(ledger):
    """Total-return NAV includes any unspent cash and dated receivables."""
    nav = ledger.nav
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    return {
        "end": nav.iloc[-1], "cagr": (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1,
        "dd": (nav / nav.cummax() - 1).min(), "orders": int(ledger.orders.sum()),
        "costs": ledger.costs.sum(), "min_cash": ledger.cash.min(),
        "turnover": ledger.turnover.sum() / nav.mean() / years,
        "max_unsettled": ledger.unsettled.max(), "avg_cash": (ledger.cash / nav).mean(),
    }
