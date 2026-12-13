"""Offline checks on a finished daily ETF allocation backtest.

Use a full /summary, /graph-data and independent split-adjusted Close files.
No account, network, broker or strategy execution. The report keeps the
broker's final morning mark separate from the last daily bar.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

from study import etf_universe


def _session_date(raw):
    # Daily bar timestamps label sessions. Never convert UTC midnight into
    # the previous New York session. Intraday executions are checked in UTC.
    if not isinstance(raw, str):
        raise ValueError("Expected a date label")
    return pd.Timestamp(raw[:10]).normalize()


def _finite_number(raw, *, positive=False):
    if isinstance(raw, bool) or not isinstance(raw, (float, int)) or not math.isfinite(raw):
        raise ValueError("Missing or non-finite number")
    if (positive and raw <= 0) or raw < 0:
        raise ValueError("Invalid price, quantity or dollar amount")
    return float(raw)


def _parse_input(summary):
    if summary.get("status") != "finished" or str(summary.get("granularity")) != "86400":
        raise ValueError("Only finished daily runs can be checked")
    lanes = summary["strategy_schema"]["strategies"]
    if len(lanes) != 1 or lanes[0]["strategy"] != "strategy_etf_allocation":
        raise ValueError("Expected exactly one ETF allocation strategy")
    config = lanes[0]["config"]
    if config.get("strategy_etf_allocation_enabled") is not True:
        raise ValueError("Inactive rule")
    profile = config["profile"]
    funds = list(etf_universe(profile))
    if not set(funds).issubset(summary["tickers"]):
        raise ValueError("Required tickers missing")
    return profile, funds


def read_reference(summary, directory: Path) -> pd.DataFrame:
    """Use only the known fund symbols from the rule as filenames."""
    _, funds = _parse_input(summary)
    columns = {}
    for fund in funds:
        bars = pd.read_csv(directory / f"{fund}.csv", index_col=0, parse_dates=True)
        if bars.index.has_duplicates or not bars.index.is_monotonic_increasing:
            raise ValueError(f"Duplicate or unordered reference for {fund}")
        columns[fund] = bars["Close"]
    return pd.DataFrame(columns)


def check_daily_replay(summary: dict, graph: dict, reference: pd.DataFrame) -> dict:
    """Raise on a failed audit. A pass still requires inspecting the data source."""
    profile, funds = _parse_input(summary)
    if "id" in graph and str(graph["id"]) != str(summary["id"]):
        raise ValueError("Graph and summary identifiers differ")
    start = _session_date(summary["start_date"])
    end = _session_date(summary["end_date"])
    calendar = xc.get_calendar("XNYS", start=start - pd.Timedelta(days=45),
                               end=end + pd.Timedelta(days=45))
    days = calendar.sessions_in_range(start, end).tz_localize(None)
    if len(days) < 2:
        raise ValueError("Insufficient sessions")
    if not reference.index.is_unique or not reference.columns.is_unique:
        raise ValueError("Duplicate price reference")
    ref = reference.reindex(index=days, columns=funds).astype(float)
    if not np.isfinite(ref.to_numpy()).all() or (ref <= 0).any().any():
        raise ValueError("Missing or invalid reference price")
    first = _finite_number(summary["initial_cash"], positive=True)
    trades = graph["backtest_trades"]
    if not trades or len(trades) != summary["total_trades"]:
        raise ValueError("Missing or inconsistent fills")

    # Non-session graph rows can be carried holiday marks. They may never
    # satisfy the completeness test for a regular trading day.
    observed = {}
    extra = 0
    day_set = set(days)
    for row in graph["backtest_prices"]:
        symbol = row["symbol"]
        if symbol not in funds:
            continue
        day = _session_date(row["timestamp"])
        if day not in day_set:
            extra += 1
            continue
        if (day, symbol) in observed:
            raise ValueError("Duplicate session price")
        observed[day, symbol] = _finite_number(row["close"], positive=True)
    missing = len(days) * len(funds) - len(observed)
    if missing:
        raise ValueError(f"{missing} missing fund-session marks")
    gap = max(abs(price / ref.at[day, symbol] - 1)
              for (day, symbol), price in observed.items())
    if gap > 0.05:
        raise ValueError("A price departs from the independent close by more than 5%")

    # The weekly signal uses the prior completed session when it starts
    # a week. The first trade settles at the next session close after the
    # decision, including early closes and the first session after a holiday.
    expected = None
    for decision in days:
        prev = calendar.previous_session(decision)
        if prev.isocalendar()[:2] != calendar.previous_session(prev).isocalendar()[:2]:
            expected = calendar.next_session(decision).date()
            break

    units = dict.fromkeys(funds, 0.0)
    cash = first
    accrued = gross = friction = 0.0
    fill_times = []
    holdings = []
    for trade in trades:
        dt = pd.Timestamp(trade["timestamp"])
        if dt.tzinfo is None:
            raise ValueError("Ambiguous fill time")
        dt = dt.tz_convert("UTC")
        day = dt.tz_localize(None).normalize()
        if day not in day_set or dt != calendar.session_close(day):
            raise ValueError("Non-session or off-close daily fill")
        if fill_times and dt < fill_times[-1]:
            raise ValueError("Disordered fills")
        if not fill_times and dt.date() != expected:
            raise ValueError("Unexpected first fill, check warm-up and clock")
        fill_times.append(dt)
        symbol, action = trade["ticker"], trade["action"]
        if symbol not in funds or action not in ("buy", "sell"):
            raise ValueError("Unknown ticker or transaction")
        sign = 1 if action == "buy" else -1
        qty = _finite_number(trade["shares"], positive=True)
        price = _finite_number(trade["price"], positive=True)
        total = _finite_number(trade["total"], positive=True)
        fee = _finite_number(trade["fees"])
        spread = _finite_number(trade["spread_cost"])
        slip = _finite_number(trade["slippage_cost"])
        mid_value = observed[day, symbol] * qty
        if (abs(total - qty * price - sign * fee) > 1e-5 or
                abs(total - mid_value - sign * (fee + spread + slip)) > 1e-5):
            raise ValueError("Fill, costs and recorded midpoint disagree")
        units[symbol] += sign * qty
        if units[symbol] < -1e-7:
            raise ValueError("Negative holding")
        gross += mid_value
        friction += fee + spread + slip
        cash -= sign * total
        # The simulator may credit a synthetic yield between fills.
        after = _finite_number(trade["cash_after"])
        if after - cash < -1e-5:
            raise ValueError("Unexplained cash debit")
        accrued += after - cash
        cash = after
        holdings.append(units.copy())

    history = graph["portfolio_value_history"]
    stamps = pd.to_datetime([r["timestamp"] for r in history], utc=True, format="ISO8601")
    if (not stamps.is_unique or not stamps.is_monotonic_increasing or
            not day_set.issubset(stamps.tz_localize(None).normalize())):
        raise ValueError("Incomplete or disordered portfolio history")
    if stamps[-1].date() != days[-1].date() or stamps[-1] <= fill_times[-1]:
        raise ValueError("Missing final post-trade mark")
    navs = []
    cursor = 0
    for dt, mark in zip(stamps, history):
        while cursor < len(fill_times) and fill_times[cursor] <= dt:
            cursor += 1
        expected_qty = holdings[cursor - 1] if cursor else {}
        actual = mark["positions_snapshot"]
        if set(actual) - set(funds):
            raise ValueError("Unexpected holding in snapshot")
        total = _finite_number(mark["cash"])
        for fund in funds:
            qty = _finite_number(actual.get(fund, 0.0))
            if abs(expected_qty.get(fund, 0.0) - qty) > 1e-7:
                raise ValueError("Share ledger does not match snapshot")
            if qty:
                total += qty * _finite_number(mark["prices"].get(fund), positive=True)
        value = _finite_number(mark["value"], positive=True)
        if abs(value - total) > 1e-5:
            raise ValueError("Account value does not reconcile")
        navs.append(value)
    last = history[-1]
    drift = last["cash"] - cash
    accrued += drift
    if drift < -1e-5 or (not any(s in ("SPY", "QQQ") for s in
                                {t["ticker"] for t in trades}) and abs(accrued) > 1e-5):
        raise ValueError("Cash ledger does not reconcile")
    path = np.asarray([first] + navs)
    dd = float((path / np.maximum.accumulate(path) - 1).min())
    result = navs[-1] / first - 1
    if (abs(navs[-1] - _finite_number(summary["portfolio_end_value"])) > 1e-5
            or not math.isclose(result * 100, float(summary["pnl_percent"]), abs_tol=0.00006)
            or not math.isclose(-dd, _finite_number(summary["risk_metrics"]["max_drawdown_pct"]),
                                abs_tol=2e-6)):
        raise ValueError("Summary and full history disagree")
    prior = days[-2]
    if any(abs(last["prices"].get(fund, 0) - observed[prior, fund]) > 1e-6
           for fund, qty in units.items() if qty > 1e-7):
        raise ValueError("Last mark does not match the previous close")
    at_close = last["cash"] + sum(q * observed[days[-1], f] for f, q in units.items())
    return {
        "profile": profile, "sessions": len(days), "fills": len(fill_times),
        "first_fill": str(fill_times[0].date()), "last_mark_session": str(prior.date()),
        "last_session": str(days[-1].date()), "off_session_rows": extra,
        "cost_bps": 10000 * friction / gross, "implicit_income": accrued,
        "largest_close_gap": float(gap), "native_total": result, "native_drawdown": dd,
        "same_shares_at_final_close": at_close / first - 1,
    }


def _audit_main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--prices", type=Path, required=True)
    args = parser.parse_args()
    try:
        summary = json.loads(args.summary.read_text())
        graph = json.loads(args.graph.read_text())
        reference = read_reference(summary, args.prices)
        report = check_daily_replay(summary, graph, reference)
    except (KeyError, TypeError, ValueError, OSError, IndexError) as exc:
        parser.error(f"Rejected replay. {exc}")
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    _audit_main()
