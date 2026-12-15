# INTELLISTOCK_SCHEMA: {"strategy": "strategy_etf_allocation", "weight": 1.0, "execution_position": 10, "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": {"strategy_etf_allocation_enabled": false, "profile": "guarded_2x", "broker_max_single_position_pct": 1.0, "honour_single_position_cap": true, "backtest_bar_snapshot_enabled": false}}
# INTELLISTOCK_DESCRIPTION: ETF allocation experiment. Backtest only at 86400 seconds with SPY, QQQ, IEF, BIL, GLD and the selected equity pair, except that slow_2x may also trade a verified Alpaca PAPER account when strategy_etf_allocation_paper_live_enabled is set (real money is always refused). Guarded profiles cut equity on a broken 200-session trend and high volatility. Stack holds a smaller stock allocation via 3x funds. See research/etf-allocation-2026-12/PROTOCOL.md for fixed controls and risks.
"""Daily IntelliStock adapter for the weekly ETF experiment.

Backtests by default. A live tick returns {} unless the document sets
strategy_etf_allocation_paper_live_enabled, the profile is allowed live
(strategy_etf_allocation_live.LIVE_PROFILES) and the instance's brokerage is
verified as an Alpaca PAPER account on fresh reads every tick. Real money is
always refused.
"""
from __future__ import annotations

import math
import sys
from datetime import date, datetime, timedelta, timezone

from strategy_etf_allocation import (
    SIGNALS, allocation_weights, etf_universe, history_length, needs_rebalance,
)
import strategy_etf_allocation_live as live
from strategy_lab import as_utc, bars_for, ny_clock
from strategy_x import targets_to_orders

try:
    from intellistock_logger import intellistock_logger as _lane_logger
except Exception:  # pragma: no cover - the logger needs colorama and termcolor
    _lane_logger = None

_CACHE = "_etf_allocation_week"
_LIVE = "_etf_allocation_live"
"""Live only: {"day", "signal", "targets", "marks", "buys", "done", "note"}."""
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


def _log(msg, color="white"):
    """One lane line through the logger a live broker attaches its log to."""
    if _lane_logger is not None:
        try:
            _lane_logger.log(msg, color)
            return
        except Exception:  # noqa: BLE001 - a log line must never break the tick
            pass
    print(msg)


def _store_lookup(table, row_id):
    """One point read through the store, for the live paper gate only."""
    from db import store
    return store.get(table, row_id)


def _paper_live_refusal(cfg, adapter) -> str:
    """"" when this live tick may trade. Every check must pass positively."""
    broker = sys.modules.get("broker")
    if getattr(broker, "mode", None) != "live":
        return "the broker process is not running live"
    if not live.paper_live_requested(cfg):
        return "the paper flag is off"
    why = live.profile_refusal(cfg)
    if why:
        return why
    if adapter is None:
        return "the tick has no live account adapter"
    from strategy_lab_live import verify_paper_account
    return verify_paper_account(cfg, adapter, lookup=_store_lookup, broker_module=broker)


def _daily_bars(cfg, universe, now):
    """{symbol: [completed and forming daily bars]} through the broker's own
    Alpaca fetcher and the tick's data credentials, or None. db_conn=None:
    the bar cache would freeze the latest chunk."""
    fetch = getattr(sys.modules.get("broker"), "fetch_alpaca_historical_bars", None)
    if not callable(fetch):
        return None
    days = int(max(400, min(800, live._number(cfg, "live_bar_lookback_days"))))
    end = now.replace(tzinfo=None)
    feed = str(cfg.get("alpaca_data_feed") or "").strip().lower() or None
    try:
        bars = fetch(list(universe), end - timedelta(days=days), end,
                     cfg.get("alpaca_key") or None, cfg.get("alpaca_secret") or None,
                     timeframe="1Day", db_conn=None, feed=feed)
    except Exception as exc:  # noqa: BLE001 - a failed fetch is a skipped tick
        _log(f"StrategyEtfAllocation: daily bars failed ({type(exc).__name__})", "yellow")
        return None
    return bars if isinstance(bars, dict) else None


def _live_payload(sells, buys, universe) -> dict:
    decisions = {**{s: -1 for s in sells}, **{s: 1 for s in buys}}
    sizes = {**{s: {"sell_fraction": f} for s, f in sells.items()},
             **{s: {"buy_cash": v} for s, v in buys.items()}}
    sizes["_cash_reserve_floor_pct"] = 0.0
    return {**decisions, "_nexus_position_sizes": sizes,
            "_nexus_discovered": list(universe), "_nexus_executable_buys": sorted(buys),
            "_nexus_sell_enforcement": sorted(sells),
            "_nexus_action_intents": {s: "etf_sell" for s in sells}}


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
            # Everything that is not a confirmed backtest is refused unless
            # the document asks for paper live on a scheduler tick. The
            # paper proof itself is checked inside, on fresh reads.
            if (isinstance(config, dict) and live.paper_live_requested(config)
                    and str(mode or "").upper() in live.LIVE_MODES
                    and not config.get("_nexus_is_live_mode")
                    and isinstance(strategy_cache, dict)):
                try:
                    return self._run_live(config, symbols, prices, current_time,
                                          portfolio_emulator, strategy_cache)
                except Exception as exc:  # noqa: BLE001 - never take the tick down
                    _log(f"StrategyEtfAllocation live tick failed: "
                         f"{type(exc).__name__}: {str(exc)[:300]}", "red")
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

    # ── live, Alpaca paper only ───────────────────────────────────────────

    def _run_live(self, cfg, symbols, prices, current_time, adapter, cache) -> dict:
        """One live tick. Trades only on the session after the first session
        of an ISO week, inside the lane's window, on a verified paper account.

        The first eligible tick computes the frozen weekly target from
        completed daily closes, sends the sells and stores the buys in
        dollars. Later ticks send those buys once the account's cash covers
        them. The broker sends one order per side per symbol per day, and
        the lane also skips any side it has already ordered today, so a
        restart cannot repeat an order."""
        cfg = {**live.DEFAULTS, **cfg}
        now = as_utc(current_time) or datetime.now(timezone.utc)
        today, minute = ny_clock(now)
        if today is None or live.window_refusal(cfg, minute):
            return {}
        day = today.isoformat()
        state = cache.get(_LIVE) if isinstance(cache.get(_LIVE), dict) else {}
        if state.get("day") == day and state.get("done"):
            return {}
        logged = (state.get("day"), state.get("note"))

        def finish(note, color="cyan", done=True):
            if logged != (day, note):
                _log(f"StrategyEtfAllocation[paper] {day}: {note}", color)
            cache[_LIVE] = {**state, "day": day, "done": done, "note": note}
            return {}

        why = _paper_live_refusal(cfg, adapter)
        if why:
            state = {}
            return finish("REFUSING live tick: " + why, "red", done=False)
        profile = cfg["profile"]
        universe = etf_universe(profile)
        if not set(universe).issubset(str(s).strip().upper() for s in (symbols or ())):
            return finish("the instance stocks do not cover " + ", ".join(universe),
                          "red", done=False)

        if state.get("day") != day or not isinstance(state.get("targets"), dict):
            bars = _daily_bars(cfg, universe, now)
            series = (_completed_series(bars, universe, now, history_length(profile))
                      if bars else None)
            if series is None:
                state = {}
                return finish("no complete, aligned daily history yet", "yellow", done=False)
            session, first, closes, marks = series
            if not first:
                state = {}
                return finish(f"no rebalance today (last session {session})")
            state = {"day": day, "signal": session.isoformat(), "marks": marks,
                     "targets": allocation_weights(profile, closes), "buys": None}

        marks = state.get("marks") or {}
        eff = {}
        for symbol in universe:
            price = float((prices or {}).get(symbol) or 0.0)
            eff[symbol] = price if math.isfinite(price) and price > 0 else marks.get(symbol, 0.0)
        positions = {str(s).strip().upper(): float(q or 0.0)
                     for s, q in (adapter.get_positions() or {}).items()}
        cash = float(adapter.get_cash() or 0.0)
        nav, held, seeded = live.lane_nav(positions, eff, cash, cfg, universe)
        if nav is None:
            return finish("a held fund has no price or an invalid quantity", "red", done=False)
        ordered = getattr(adapter, "ordered_today", None)

        def sent(symbol, side):
            try:
                return bool(callable(ordered) and ordered(symbol, side))
            except Exception:  # noqa: BLE001 - an unreadable guard is the broker's to apply
                return False

        targets = state["targets"]
        if state.get("buys") is None:
            if nav < live._number(cfg, "min_order_usd"):
                return finish(f"nothing to deploy (lane value {nav:.2f}, cash {cash:.2f})",
                              "yellow")
            current = {s: v / nav for s, v in held.items()}
            if seeded and not needs_rebalance(current, targets):
                return finish("the book is within the 3-point band of its target")
            sells, buys = live.rebalance_plan(targets, nav, held, cfg)
            sells = {s: f for s, f in sells.items() if not sent(s, "sell")}
            state = {**state, "buys": buys, "nav": round(nav, 2), "seeded": seeded}
            _log(f"StrategyEtfAllocation[paper] {day}: signal {state['signal']} | "
                 f"lane value {nav:.2f} ({'held' if seeded else 'seed'}) | targets "
                 + ", ".join(f"{s} {w:.0%}" for s, w in sorted(targets.items()))
                 + f" | sells {sorted(sells)} | buys {buys}", "cyan")
            if sells:
                cache[_LIVE] = {**state, "done": False, "note": "sells sent"}
                return _live_payload(sells, {}, universe)

        pending = {s: v for s, v in (state.get("buys") or {}).items() if not sent(s, "buy")}
        if not pending:
            return finish("the weekly rebalance is complete")
        send, wait = live.buy_stage(pending, cash, cfg, live.last_chance(cfg, minute))
        if not send:
            return finish("buys waiting: " + wait, "yellow",
                          done=live.last_chance(cfg, minute))
        cache[_LIVE] = {**state, "day": day, "done": True, "note": "buys sent"}
        _log(f"StrategyEtfAllocation[paper] {day}: buys sent {send}", "cyan")
        return _live_payload({}, send, universe)
