# INTELLISTOCK_SCHEMA: {"strategy": "strategy_etf_allocation", "weight": 1.0, "execution_position": 10, "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": {"strategy_etf_allocation_enabled": false, "profile": "guarded_2x", "broker_max_single_position_pct": 1.0, "honour_single_position_cap": true, "backtest_bar_snapshot_enabled": false}}
# INTELLISTOCK_DESCRIPTION: ETF allocation experiment. Backtest only at 86400 seconds with SPY, QQQ, IEF, BIL, GLD and the selected equity pair. Guarded profiles cut equity on a broken 200-session trend and high volatility. Stack holds a smaller stock allocation via 3x funds. See research/etf-allocation-2026-12/PROTOCOL.md for fixed controls and risks.
"""Daily IntelliStock adapter for the weekly ETF experiment. Never trades live."""
from __future__ import annotations

import math
import sys
from datetime import date

from strategy_etf_allocation import (
    SIGNALS, allocation_weights, etf_universe, history_length, needs_rebalance,
)
from strategy_lab import as_utc, bars_for, ny_clock
from strategy_x import targets_to_orders

_CACHE = "_etf_allocation_week"
_ORDER = {"min_order_usd": 10.0, "core_band_pct": 0.0, "cost_haircut_pct": 0.006}


def _confirmed_backtest(config, mode, time_increment) -> bool:
    # broker.py registers __main__ as broker. The scheduler passes mode=None
    # in backtests. Its absence alone is never permission to emit an order.
    return (
        getattr(sys.modules.get("broker"), "mode", None) == "backtest"
        and mode in (None, "backtest")
        and isinstance(config, dict)
        and config.get("strategy_etf_allocation_enabled") is True
        and not config.get("_nexus_is_live_mode")
        and str(time_increment).lower() in {"86400", "86400.0", "1d"}
    )


def _daily_marks(bars, today, required):
    """Daily timestamps label sessions, even if two vendors differ by 4h.

    Never infer cadence from the gap between stamps or map midnight UTC
    into the previous New York session. A still-forming bar is invisible.
    """
    by_day = {}
    for bar in bars[-required - 10:]:
        if not isinstance(bar, dict):
            continue
        stamp = as_utc(bar.get("t") or bar.get("timestamp") or bar.get("date"))
        if stamp is None or stamp.date() >= today:
            continue
        try:
            price = float(bar.get("c", bar.get("close")))
        except (TypeError, ValueError):
            continue
        if math.isfinite(price) and price > 0:
            by_day[stamp.date().isoformat()] = price
    return sorted(by_day.items())


def _completed_series(data, universe, current_time, required):
    """Align the three signal series and every traded fund's latest mark."""
    today, _ = ny_clock(current_time)
    if today is None:
        return None
    marks, closes = {}, {}
    days = None
    for symbol in universe:
        bars = bars_for(data, symbol)
        if len(bars) < 2:
            return None
        # The broker supplies chronological daily history. Retain a small
        # cushion for the current bar, which is deliberately unavailable.
        obs = _daily_marks(bars, today, required)
        if not obs:
            return None
        if symbol in SIGNALS:
            dates = [day for day, _ in obs[-required:]]
            if len(dates) < required or (days is not None and dates != days):
                return None
            days = dates
            closes[symbol] = [price for _, price in obs[-required:]]
        marks[symbol] = obs[-1]
    if any(day != days[-1] for day, _ in marks.values()):
        return None
    # Require both last completed sessions. A common data outage can leave
    # every asset perfectly aligned on a stale day or fake a Monday holiday.
    try:
        import exchange_calendars as xc

        calendar = xc.get_calendar("XNYS", start="2000-01-01", end="2035-12-31")
        if not calendar.is_session(today):
            return None
        session = calendar.previous_session(today).date()
        prior = calendar.previous_session(session).date()
    except (ImportError, ValueError, TypeError):
        return None
    if days[-2:] != [prior.isoformat(), session.isoformat()]:
        return None
    first = session.isocalendar()[:2] != prior.isocalendar()[:2]
    return session, first, closes, {s: p for s, (_, p) in marks.items()}


def _allocation_orders(target, universe, emulator, marks, state, first) -> dict:
    """Spend only settled funds. Complete a rotation once sales have filled."""
    positions = emulator.get_positions()
    if any(qty and (s not in universe or not math.isfinite(qty) or qty < 0)
           for s, qty in positions.items()):
        return {}
    nav = float(emulator.get_portfolio_value(marks))
    available = float(emulator.get_buying_power(prices=marks))
    if not math.isfinite(nav) or nav <= 0 or not math.isfinite(available):
        return {}
    current = {s: positions.get(s, 0.0) * marks[s] / nav for s in universe}
    if first and not needs_rebalance(current, target):
        return {}
    decisions, sizes = targets_to_orders(
        target, nav=nav, positions=positions, prices=marks, cash=available,
        config=_ORDER, owned=set(universe),
    )
    # On a later tick, fill the funding gap only. Do not repeatedly reset
    # exposure to market movements in the same week.
    if not first:
        decisions = {s: d for s, d in decisions.items() if d == 1}
        sizes = {s: sizes[s] for s in decisions}
    buys = [s for s, d in decisions.items() if d == 1]
    sells = [s for s, d in decisions.items() if d == -1]
    if sells:
        state["funding_ticks"] = 2
    if not decisions:
        return {}
    sizes["_cash_reserve_floor_pct"] = 0.0
    return {**decisions, "_nexus_position_sizes": sizes,
            "_nexus_discovered": list(universe), "_nexus_executable_buys": buys,
            "_nexus_sell_enforcement": sells,
            "_nexus_action_intents": {s: "etf_sell" for s in sells}}


class StrategyEtfAllocation:
    """Run as the sole strategy in a dedicated stopped research instance."""

    def run_once(self, symbols, prices, current_time, config, conditions,
                 data=None, portfolio_emulator=None, strategy_cache=None,
                 time_increment=None, mode=None, **kwargs) -> dict:
        if not _confirmed_backtest(config, mode, time_increment):
            return {}
        if (not isinstance(data, dict) or portfolio_emulator is None
                or not isinstance(strategy_cache, dict)):
            return {}
        profile = config.get("profile", "guarded_2x")
        try:
            universe = etf_universe(profile)
        except ValueError:
            return {}
        if not set(universe).issubset(symbols or ()) or portfolio_emulator.pending_execution_symbols():
            return {}
        series = _completed_series(data, universe, current_time, history_length(profile))
        if series is None:
            return {}
        session, first, closes, marks = series
        prior = strategy_cache.get(_CACHE, {})
        day = session.isoformat()
        if prior.get("last_day", "") >= day:
            return {}
        if first:
            state = {"profile": profile, "signal": day, "funding_ticks": 0,
                     "targets": allocation_weights(profile, closes)}
            strategy_cache[_CACHE] = state
        elif (prior.get("profile") == profile and prior.get("funding_ticks", 0) > 0
              and date.fromisoformat(prior["signal"]).isocalendar()[:2] == session.isocalendar()[:2]):
            state = prior
            state["funding_ticks"] -= 1
        else:
            return {}
        state["last_day"] = day
        return _allocation_orders(state["targets"], universe, portfolio_emulator, marks, state, first)
