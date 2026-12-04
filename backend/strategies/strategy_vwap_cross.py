# INTELLISTOCK_SCHEMA: {"strategy": "strategy_vwap_cross", "weight": 1.0, "execution_position": 10, "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": {"strategy_vwap_cross_enabled": false, "signal_symbol": "QQQ", "long_symbol": "TQQQ", "short_symbol": "SQQQ", "leverage": 3.0, "use_vwap": true, "use_ema": true, "ema_period": 50, "atr_period": 14, "tp_atr_mult": 0.5, "sl_atr_mult": 2.0, "exit_on_bar_extremes": true, "risk_per_trade_usd": 1000.0, "max_position_pct": 1.0, "entry_start_et": "09:31", "entry_end_et": "15:45", "flatten_et": "15:55", "daily_profit_brake_usd": null, "daily_loss_brake_usd": null, "core_band_pct": 0.01, "min_order_usd": 25.0, "cost_haircut_pct": 0.006, "broker_max_single_position_pct": 1.0, "honour_single_position_cap": true}}
# INTELLISTOCK_DESCRIPTION: VWAP/EMA cross QQQ scalper (research lane, backtest only, 1-minute steps: granularity "60"). Replays a third-party QQQ options bot recovered from its posted trades: at each 1-minute close, a close crossing above the session VWAP or the 50-bar EMA goes long, crossing below goes short; one position at a time, entries 09:31-15:45 ET, take profit at 0.5 x ATR14 and stop at 2 x ATR14 of QQQ (high/low of each 1-minute bar), flat at 15:55. No options and no shorting here: long is held as TQQQ, short as SQQQ, sized so a stop loses about risk_per_trade_usd. Fills land at the close of the NEXT 1-minute bar. VWAP uses Alpaca bar volume (time-weighted mean of the typical price when a session's bars carry none). Optional daily profit/loss brakes (off by default).
"""Strategy VWAP Cross wrapper: broker contract, order emission, cache row.

Everything testable lives in backend/strategy_vwap_cross.py, which is pure.
This file owns only what needs the broker: the live refusal, the emulator,
the cache and the payload. Pattern copied from strategies/strategy_pairs.py
and strategies/strategy_lab.py.

BACKTEST ONLY. The lane is not registered in broker.py's live tables
(_LANE_ENABLE_FLAGS, the live bar fetch). A tick that is not a backtest (a
scheduler mode, the broker's live marker, a broker process whose run mode is
not "backtest") is refused, and so is a tick with no price history: live
ticks pass data=None.

What the engine hands this lane at granularity "60" (read from broker.py on
main 490795bf; docs/superpowers/specs/2026-11-30-strategy-lab-lane.md,
"Engine facts", has the same facts at 15 minutes):
  * one call per minute from 08:00 to 23:00 ET on weekdays (holidays
    included); data = {symbol: [raw Alpaca 1Min bars (t, o, h, l, c, v, ...)]}
    for the instance's stocks, stamped at the bar OPEN, extended hours
    included, only bars with t + 1 min <= now;
  * an order decided at step T is pending until the next step and fills at
    the close of the bar that completes at T + 1 min, at the run's cost model.
    The bot entered about 1 s after the signal bar's close; this lane fills
    about 60 s after it, and every exit is one bar late in the same way.

The instance must list signal, long and short symbols as stocks: broker.py
has no universe hook for this lane, and a symbol that is not an instance
stock gets no bars.
"""
import os
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from strategy_lab import NY as _NY, as_utc, bar_interval_seconds, bars_for, last_price  # noqa: E402
from strategy_vwap_cross import (  # noqa: E402
    BAR_SECONDS,
    DEFAULTS,
    lane_symbols,
    new_closed_bars,
    new_state,
    step,
    strategy_vwap_cross_universe,
    symbols_refusal,
)
from strategy_x import targets_to_orders  # noqa: E402

# intellistock_logger, not print(): the backtest engine discards container
# stdout, and BacktestResults.logs is the only log an operator reads.
try:
    from intellistock_logger import intellistock_logger as _ilog  # type: ignore

    def _log(msg, color="white"):
        _ilog.log(str(msg), color, service="StrategyVwapCross")
except Exception:  # pragma: no cover - standalone/test import
    def _log(msg, color="white"):
        print(f"[StrategyVwapCross] {msg}")


#: The broker's sell whitelist needs a recognised intent on every sell, or it
#: logs would_block_in_phase2=True. Every exit here closes an ETF leg.
_SELL_INTENT = "etf_sell"

_STATE_KEY = "_strategy_vwap_cross_state"
_LAST_KEY = "_strategy_vwap_cross_last"
_LOGGED_KEY = "_strategy_vwap_cross_logged"
_INTERVAL_KEY = "_strategy_vwap_cross_bar_seconds"
#: Bars at least this far apart are not 1-minute bars: the run's granularity
#: fetched 5-minute or coarser bars, and the rule is not defined on them.
_COARSE_SECONDS = 5 * 60


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _engine_run_mode():
    """The broker process's run mode ("backtest" / "live"), or None outside
    it (see strategies/strategy_lab.py)."""
    module = sys.modules.get("broker")
    if module is None:
        return None
    value = getattr(module, "mode", None)
    return str(value).strip().lower() if value is not None else None


def live_refusal(cfg, scheduler_mode) -> str:
    """Why this tick must not trade, or "" for a backtest tick."""
    if scheduler_mode is not None and str(scheduler_mode).strip().lower() != "backtest":
        return "scheduler mode %r is a live tick" % (scheduler_mode,)
    if _truthy(cfg.get("_nexus_is_live_mode", False)):
        return "the broker marked this tick live"
    run_mode = _engine_run_mode()
    if run_mode is not None and run_mode != "backtest":
        return "the broker is running in %r mode" % (run_mode,)
    return ""


def _log_once(cache, reason, scope, msg, color="white"):
    """Log a standing condition at most once per 'scope'."""
    seen = cache.get(_LOGGED_KEY)
    if not isinstance(seen, dict):
        seen = {}
        cache[_LOGGED_KEY] = seen
    if seen.get(reason) == scope:
        return
    seen[reason] = scope
    _log(msg, color)


def _pending_symbols(emulator) -> set:
    """Symbols with an order still waiting to fill (next-event execution)."""
    fn = getattr(emulator, "pending_execution_symbols", None)
    if not callable(fn):
        return set()
    try:
        return {str(s).strip().upper() for s in (fn() or ())}
    except Exception:  # noqa: BLE001 - an unreadable queue is not a fill
        return set()


def _payload(decisions, sizes, universe) -> dict:
    out = dict(decisions)
    sizes = dict(sizes)
    # The broker's buy gate reserves 10% of the starting value as a cash
    # floor; on a one-leg book that is a tenth of every trade left idle.
    sizes["_cash_reserve_floor_pct"] = 0.0
    out["_nexus_position_sizes"] = sizes
    out["_nexus_discovered"] = list(universe)
    out["_nexus_executable_buys"] = [s for s, d in decisions.items() if d == 1]
    out["_nexus_sell_enforcement"] = [s for s, d in decisions.items() if d == -1]
    out["_nexus_action_intents"] = {s: _SELL_INTENT
                                    for s, d in decisions.items() if d == -1}
    return out


class StrategyVwapCross:
    """The class name is NOT free: broker.py resolves a run-once strategy by
    CamelCasing its id (strategy_vwap_cross -> StrategyVwapCross) and runs
    the whole backtest inert when it misses."""

    def run_once(self, symbols, prices, current_time, config, conditions,
                 data=None, portfolio_emulator=None, strategy_cache=None,
                 time_increment=None, mode=None, **kwargs):
        cfg = {**DEFAULTS, **(config or {})}
        if not _truthy(cfg.get("strategy_vwap_cross_enabled", False)):
            return {}
        cache = strategy_cache if isinstance(strategy_cache, dict) else {}
        refusal = live_refusal(cfg, mode)
        if refusal:
            _log_once(cache, "live", refusal,
                      f"StrategyVwapCross: REFUSING to trade — {refusal}. "
                      "This lane is backtest-only.", "red")
            return {}
        if portfolio_emulator is None:
            return {}
        if not isinstance(data, dict):
            _log_once(cache, "nodata", "x",
                      "StrategyVwapCross: REFUSING to trade — no price "
                      "history (a live tick passes none). Backtest-only.", "red")
            return {}
        why = symbols_refusal(cfg)
        if why:
            _log_once(cache, "symbols", why,
                      f"StrategyVwapCross: REFUSING to trade — {why}.", "red")
            return {}
        now = as_utc(current_time)
        if now is None:
            return {}
        signal, long_symbol, short_symbol = lane_symbols(cfg)
        universe = strategy_vwap_cross_universe(cfg)

        raw = bars_for(data, signal)
        if not raw:
            _log_once(cache, "nobars", str(now.date()),
                      f"StrategyVwapCross: no bars for {signal} — add "
                      f"{', '.join(universe)} to the instance's stocks.", "red")
            return {}
        if cache.get(_INTERVAL_KEY) != BAR_SECONDS:
            interval = bar_interval_seconds(raw, now)
            if interval is None:
                return {}
            if interval >= _COARSE_SECONDS:
                _log_once(cache, "interval", str(now.date()),
                          f"StrategyVwapCross: REFUSING to trade — {signal} "
                          f"bars are {int(interval)}s apart; the rule needs "
                          "1-minute bars (backtest granularity \"60\").", "red")
                return {}
            if int(round(interval)) != BAR_SECONDS:
                return {}        # sparse pre-market prints; look again next step
            cache[_INTERVAL_KEY] = BAR_SECONDS

        state = cache.get(_STATE_KEY)
        if not isinstance(state, dict) or "ind" not in state:
            state = new_state()
        bars, last_seen = new_closed_bars(raw, state["ind"].get("last_seen"), now)
        state["ind"]["last_seen"] = last_seen

        # A leg the broker did not quote falls back to its last CLOSED bar.
        eff = {str(s).strip().upper(): v for s, v in (prices or {}).items()}
        for symbol in universe:
            try:
                if float(eff.get(symbol) or 0.0) > 0:
                    continue
            except (TypeError, ValueError):
                pass
            px = last_price(bars_for(data, symbol), now)
            if px:
                eff[symbol] = px
        nav = float(portfolio_emulator.get_portfolio_value(eff) or 0.0)
        positions = {str(s).strip().upper(): float(q or 0.0)
                     for s, q in (portfolio_emulator.get_positions() or {}).items()}
        pending = _pending_symbols(portfolio_emulator) & {long_symbol, short_symbol}
        book = {"long": positions.get(long_symbol, 0.0),
                "short": positions.get(short_symbol, 0.0),
                "pending": bool(pending)}

        action = step(state, bars, now, book, nav, cfg)
        cache[_STATE_KEY] = state
        cache[_LAST_KEY] = {"at": now.isoformat(), "action": dict(action),
                            "stats": dict(state.get("stats") or {})}
        if action["kind"] == "none" or nav <= 0:
            return {}

        if action["kind"] == "enter":
            symbol = action["symbol"]
            if float(eff.get(symbol) or 0.0) <= 0:
                _log_once(cache, "unpriced", f"{now.date()}:{symbol}",
                          f"StrategyVwapCross: no price for {symbol} — entry "
                          "skipped.", "red")
                state["trade"] = None
                return {}
            targets = {symbol: action["weight"]}
        else:
            targets = {}            # every exit sells whatever the lane holds

        # Size from BUYING POWER, not cash. The emulator withholds 5% of every
        # sale for 24 hours (T+1), so after a day of round trips get_cash()
        # can be twice what a buy may spend; an entry sized from it is
        # refused, or in the engine sits pending, cash-starved, for hours.
        # The lane only enters from a flat book with nothing in flight, so
        # buying power here is exactly the settled cash.
        cash = float(portfolio_emulator.get_cash() or 0.0)
        try:
            bp = portfolio_emulator.get_buying_power(prices=eff)
            if bp is not None:
                cash = float(bp)
        except (AttributeError, TypeError):
            pass
        decisions, sizes = targets_to_orders(
            targets, nav=nav, positions=positions, prices=eff, cash=cash,
            config=cfg, owned={long_symbol, short_symbol})

        trade = state.get("trade") or {}
        stamp = now.astimezone(_NY).strftime("%Y-%m-%d %H:%M ET")
        if action["kind"] == "enter":
            _log(f"StrategyVwapCross {stamp} | ENTER "
                 f"{'long' if action['side'] > 0 else 'short'} {action['symbol']} "
                 f"{action['weight']:.1%} of NAV | {action['reason']} | "
                 f"{signal} {trade.get('ref', 0.0):.2f} ATR {trade.get('atr', 0.0):.3f} "
                 f"TP {trade.get('tp', 0.0):.2f} SL {trade.get('sl', 0.0):.2f} | "
                 f"orders={len(decisions)} | nav={nav:,.0f}", "cyan")
        else:
            _log(f"StrategyVwapCross {stamp} | EXIT "
                 f"{', '.join(sorted(decisions)) or 'nothing to sell'} "
                 f"({action['reason']}) | nav={nav:,.0f}", "cyan")
        if not decisions:
            return {}
        return _payload(decisions, sizes, universe)
