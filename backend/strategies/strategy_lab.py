# INTELLISTOCK_SCHEMA: {"strategy": "strategy_lab", "weight": 1.0, "execution_position": 10, "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": {"strategy_lab_enabled": false, "mode": "noise_momentum", "rth_open": "09:30", "rth_close": "16:00", "early_close": "13:00", "use_nyse_rules": true, "calendar_symbol": "SPY", "noise_signal_symbol": "QQQ", "noise_lookback_sessions": 14, "noise_band_mult": 1.0, "noise_gap_adjust": true, "noise_vwap_stop": true, "noise_vwap_price": "typical", "noise_first_decision": "10:00", "noise_last_decision": "15:30", "noise_step_minutes": 30, "noise_flatten_time": "15:45", "noise_vol_target": 0.02, "noise_vol_lookback_sessions": 14, "noise_max_leverage": 3.0, "noise_long_symbol": "TQQQ", "noise_long_leverage": 3.0, "noise_short_symbol": "SQQQ", "noise_short_leverage": 3.0, "noise_overlay_weight": 1.0, "noise_core_symbol": "", "noise_core_weight": 0.0, "ibs_signal_symbol": "SPY", "ibs_core_symbol": "SPY", "ibs_core_weight": 1.0, "ibs_swap_symbol": "UPRO", "ibs_swap_fraction": 0.25, "ibs_threshold": 0.2, "ibs_signal_time": "15:45", "ibs_unswap_at": "signal", "ibs_unswap_time": "09:45", "cal_decision_time": "15:45", "cal_base_book": {"SPY": 1.0}, "cal_windows": [{"name": "treasury_month_end", "type": "month_end", "enabled": true, "last_n_sessions": 3, "book": {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}}, {"name": "pre_fomc", "type": "dates", "enabled": false, "dates": "fomc", "lead_sessions": 1, "book": {"SSO": 1.0}}], "trend_decision_time": "15:45", "trend_base_book": {"SPY": 0.9}, "trend_sleeves": [{"symbol": "IBIT", "weight": 0.05, "sma_sessions": 50}, {"symbol": "ETHA", "weight": 0.05, "sma_sessions": 50}], "trend_off_symbol": "", "trend_use_intraday_price": true, "blend_sleeves": [{"mode": "ibs_overlay", "weight": 0.5, "overrides": {}}, {"mode": "noise_momentum", "weight": 0.5, "overrides": {}}], "blend_regime": {"enabled": false, "symbol": "SPY", "sma_sessions": 50, "above": [0.5, 0.5], "below": [0.5, 0.5]}, "core_band_pct": 0.05, "min_order_usd": 50.0, "cost_haircut_pct": 0.006, "broker_max_single_position_pct": 1.0, "honour_single_position_cap": true, "backtest_credit_pending_sell_proceeds": true, "backtest_credit_sell_proceeds_enabled": true, "strategy_lab_paper_live_enabled": false, "live_tick_minutes": 5, "live_tick_offset_minutes": 1, "live_bar_lookback_days": 45, "live_min_equity_usd": 2000.0, "live_max_orders_per_symbol_day": 16, "live_min_buy_fill_fraction": 0.9, "live_max_order_fraction": 1.0, "live_max_symbol_fraction": 1.0, "live_max_leveraged_fraction": 1.0, "live_soft_drawdown": 0.25, "live_hard_drawdown": 0.35, "live_kill_drawdown": 0.45}}
# INTELLISTOCK_DESCRIPTION: Strategy Lab — the hunt-3 rule-based strategies, chosen by config "mode": noise_momentum (QQQ noise-band intraday momentum held as TQQQ/SQQQ, flat by the close), ibs_overlay (SPY core, 25% swapped into UPRO overnight when IBS < 0.2 at 15:45), calendar_overlay (Treasury month-end and pre-FOMC overlay books) and trend_sleeve (sleeves held above their SMA), plus blend, which runs several of them as fixed-weight sleeves of one account (default: 50% ibs_overlay + 50% noise_momentum). Backtests by default; live only on an Alpaca PAPER account with strategy_lab_paper_live_enabled (every other live tick is refused, real money always).
"""Strategy Lab wrapper: broker contract, the live gate, order emission,
cache row.

Everything testable lives in backend/strategy_lab.py (the rules, pure) and
backend/strategy_lab_live.py (what only a live tick needs). This file owns
only what needs the broker: the emulator, the cache, the decision row.
Pattern copied from strategies/strategy_ht.py.

Backtests by default. A tick that is not a backtest (a scheduler mode, the
broker's live marker, or a broker process whose run mode is not "backtest")
is refused and returns {} UNLESS strategy_lab_paper_live_enabled is on and the
instance's brokerage is verified as an Alpaca PAPER account
(strategy_lab_live.verify_paper_account). Real money is always refused. A
paper live tick runs _run_live: the lane's own 15-minute bars, the lane's
tick grid, flat-by-close and restart safety, and buys held until their
funding sells settle. The backtest path is unchanged.

The instance must carry every symbol of the active mode as a stock
(strategy_lab_universe; for a blend, every sleeve's): broker.py has no
universe hook for this lane, and a symbol that is not an instance stock gets
no bars.
"""
import os
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from datetime import datetime, timezone  # noqa: E402

import strategy_lab_live as live  # noqa: E402
from strategy_lab import (  # noqa: E402
    DEFAULTS,
    _b,
    _t,
    as_utc,
    bars_for,
    blend_step,
    decide,
    decision_slot,
    fmt_hhmm,
    hold_overlay_units,
    is_projected_session,
    last_price,
    mode_of,
    ny_clock,
    session_close_minute,
    strategy_lab_universe,
)
from strategy_x import targets_to_orders  # noqa: E402

try:
    from intellistock_logger import intellistock_logger as _lane_logger
except Exception:  # pragma: no cover - the logger needs colorama and termcolor
    _lane_logger = None


def _log(msg, color="white"):
    """One lane line, through the logger broker.py's _log writes to. A live
    broker attaches the instance's live-trading log file to it
    (broker._open_live_trading_log), so these lines reach GET
    /instances/{id}/live-logs; a backtest broker attaches the backtest log.
    print() when the logger cannot be imported or fails."""
    if _lane_logger is not None:
        try:
            _lane_logger.log(msg, color)
            return
        except Exception:  # noqa: BLE001 - a log line must never break the tick
            pass
    print(msg)


_SELL_INTENT = "etf_sell"
"""Every exit here is a rebalance of an ETF book: the broker's sell whitelist
calls that etf_sell (see strategies/strategy_xs.py)."""

_CACHE_KEY = "_strategy_lab_last"

_BLEND_KEY = "_strategy_lab_blend"
"""Per-sleeve state of a blend: each sleeve's last slot key, last book and
the weight that book was traded at, plus the day's sleeve weights."""

_LIVE_KEY = "_strategy_lab_live"
"""Live-only state: buys held until their funding sells settle (pending), and
the last live tick's notes and refusals."""

_PENDING_SELL_CREDIT = 0.95
"""Share of a same-tick sale a buy may spend: the emulator credits 95% of a
sale at once (portfolio_emulator.SETTLED_SELL_PROCEEDS_FRACTION) and the
broker's backtest buy gate lifts its ceiling by the same 95% (buy_ceiling)."""


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _engine_run_mode():
    """The broker process's run mode ("backtest" / "live"), or None outside it.

    broker.py registers itself as sys.modules["broker"] when run as __main__
    and sets its module-level mode from argv; run_run_once_strategies passes
    a lane price history only when that mode is "backtest".
    """
    module = sys.modules.get("broker")
    if module is None:
        return None
    value = getattr(module, "mode", None)
    return str(value).strip().lower() if value is not None else None


def live_refusal(cfg, scheduler_mode) -> str:
    """Why this tick must not trade, or "" for a backtest tick."""
    if scheduler_mode is not None:
        return "scheduler mode %r is a live tick" % (scheduler_mode,)
    if _truthy(cfg.get("_nexus_is_live_mode", False)):
        return "the broker marked this tick live"
    run_mode = _engine_run_mode()
    if run_mode is not None and run_mode != "backtest":
        return "the broker is running in %r mode" % (run_mode,)
    return ""


def _store_lookup(table, row_id):
    """One point read through the store, for the live paper gate only."""
    from db import store
    return store.get(table, row_id)


def _naive_utc(value):
    ts = as_utc(value)
    return ts.replace(tzinfo=None) if ts is not None else value


def _bar_fetcher(cfg):
    """fetch(symbols, start, end) -> {symbol: [15-minute bars]} through the
    broker's own Alpaca fetcher and the tick's data credentials, or None.
    db_conn=None: the bar cache would freeze today's chunk."""
    fn = getattr(sys.modules.get("broker"), "fetch_alpaca_historical_bars", None)
    if not callable(fn):
        return None
    key = cfg.get("alpaca_key") or None
    secret = cfg.get("alpaca_secret") or None
    feed = str(cfg.get("alpaca_data_feed") or "").strip().lower() or None

    def fetch(symbols, start, end):
        return fn(list(symbols), _naive_utc(start), _naive_utc(end), key, secret,
                  timeframe="15Min", db_conn=None, feed=feed)
    return fetch


_OPEN_LEG_ALERTS = set()
"""(NY date, legs) already notified by _open_leg_alarm in this process."""


def _notify(instance_id, message):
    """One operator notification (Discord via live_alerts). Never raises.

    live_alerts is taken from sys.modules, not imported: this lane is on the
    backtest no-rewind allow-list, whose import closure must not reach an LLM
    module, and live_alerts' does. A live broker has it loaded (the Alpaca
    adapter imports it at construction); without it the red log stands alone."""
    alerts = sys.modules.get("live_alerts")
    send = getattr(alerts, "alert_strategy_error", None)
    if not callable(send):
        _log("StrategyLab: live_alerts is not loaded; the open-leg alarm is in the log only.",
             "yellow")
        return
    try:
        send(instance_id=str(instance_id or ""), tag="strategy-lab-open-leg", message=message)
    except Exception:  # noqa: BLE001 - an alert must never break the tick
        pass


def _open_leg_alarm(cfg, adapter, strategy_cache, current_time, why):
    """A refused live tick (the paper flag is off, or the paper check failed)
    while TQQQ/SQQQ is open and this lane has traded live on this instance
    (its live state is in the cache). The lane does NOT trade: on a refused
    tick it cannot prove the account is paper, so it may not even sell. It
    logs red on every tick and notifies once per NY session; the operator
    closes the leg (or fixes the check / turns the flag back on, which
    flattens it at the next tick). A lane that never ran live raises nothing,
    so a document that only carries the lane (EB's TQQQ on alpaca-main) is
    never paged about."""
    cache = strategy_cache if isinstance(strategy_cache, dict) else {}
    if adapter is None or not isinstance(cache.get(_LIVE_KEY), dict):
        return
    try:
        positions = adapter.get_positions() or {}
    except Exception:  # noqa: BLE001
        return
    legs = live.noise_legs(cfg)
    held = []
    for sym, qty in positions.items():
        try:
            if str(sym).strip().upper() in legs and float(qty or 0.0) > 0:
                held.append(str(sym).strip().upper())
        except (TypeError, ValueError):
            continue
    if not held:
        return
    held = sorted(held)
    message = ("StrategyLab: %s is open while live trading is refused (%s). It will NOT be sold "
               "by the lane: close it by hand, or restore the paper check / the flag (the next "
               "allowed tick flattens it if it is past 15:45 or not in the lane's book)."
               % (", ".join(held), why))
    _log(message, "red")
    day, _ = ny_clock(current_time)
    key = (day.isoformat() if day else "", tuple(held))
    if key in _OPEN_LEG_ALERTS:
        return
    _OPEN_LEG_ALERTS.add(key)
    iid = getattr(sys.modules.get("broker"), "instance_id", None) or (cfg or {}).get("instance_id")
    _notify(iid, message)


class _CashOnlyView:
    """The live adapter as the sizing code sees it: cash, positions, value and
    nothing else. A paper margin account's buying power would size buys that
    the broker's cash ceiling and the adapter's cash check then refuse."""

    def __init__(self, inner):
        self._inner = inner

    def get_cash(self):
        return self._inner.get_cash()

    def get_positions(self):
        return self._inner.get_positions()

    def get_portfolio_value(self, prices=None):
        return self._inner.get_portfolio_value(prices)


def _account(portfolio_emulator, prices, data, current_time, symbols):
    """(prices with the lane's symbols filled from bars, NAV, positions, cash
    to size buys from)."""
    eff = {str(s).strip().upper(): v for s, v in (prices or {}).items()}
    for symbol in symbols:
        if float(eff.get(symbol) or 0.0) > 0:
            continue
        px = last_price(bars_for(data, symbol), current_time)
        if px:
            eff[symbol] = px
    nav = float(portfolio_emulator.get_portfolio_value(eff) or 0.0)
    positions = portfolio_emulator.get_positions() or {}
    cash = float(portfolio_emulator.get_cash() or 0.0)
    # Size buys off buying power when the emulator offers it: with the
    # lane's backtest_credit_pending_sell_proceeds that counts this bar's
    # own funding sell (0.95 haircut), so a swap does not spend a bar in
    # cash (strategy_ht / strategy_eb do the same).
    try:
        bp = portfolio_emulator.get_buying_power(prices=eff)
        if bp is not None:
            cash = max(cash, float(bp))
    except (AttributeError, TypeError):
        pass
    return eff, nav, positions, cash


def _held_weights(positions, eff, nav) -> dict:
    if nav <= 0:
        return {}
    return {str(s).strip().upper(): float(q or 0.0) * float(eff.get(str(s).strip().upper()) or 0.0) / nav
            for s, q in positions.items()}


def _orders(targets, *, nav, positions, eff, cash, cfg, order_cfg, owned):
    decisions, sizes = targets_to_orders(
        targets, nav=nav, positions=positions, prices=eff, cash=cash,
        config=order_cfg, owned=owned)
    # Same-tick funding. targets_to_orders sizes buys from the cash passed
    # in, but this payload's own sells are submitted only after run_once
    # returns, so neither cash nor buying power holds them yet: a 25%
    # SPY->UPRO swap would sell $24k and buy $766 (strategy_pairs saw the
    # same on BT 543938). With both credit flags on, the engine lets the
    # buy spend 95% of the sale, so size it that way. Sells do not depend
    # on cash, so the second pass sells exactly what the first did.
    if (_truthy(cfg.get("backtest_credit_pending_sell_proceeds", False))
            and _truthy(cfg.get("backtest_credit_sell_proceeds_enabled", False))):
        qty = {str(s).strip().upper(): float(q or 0.0) for s, q in positions.items()}
        proceeds = sum(float((sizes.get(s) or {}).get("sell_fraction") or 0.0)
                       * qty.get(s, 0.0) * float(eff.get(s) or 0.0)
                       for s, d in decisions.items() if d == -1)
        if proceeds > 0:
            decisions, sizes = targets_to_orders(
                targets, nav=nav, positions=positions, prices=eff,
                cash=cash + _PENDING_SELL_CREDIT * proceeds,
                config=order_cfg, owned=owned)
    return decisions, sizes


def _payload(decisions, sizes, universe) -> dict:
    if not decisions:
        return {}
    out = dict(decisions)
    sizes = dict(sizes)
    # The broker's buy gate reserves _cash_reserve_floor_pct (default 0.10)
    # of the starting value; on a one-to-three leg ETF book that is 10% of
    # NAV idle forever. Zeroed as HT/EB/HX/X do.
    sizes["_cash_reserve_floor_pct"] = 0.0
    out["_nexus_position_sizes"] = sizes
    out["_nexus_discovered"] = list(universe)
    out["_nexus_executable_buys"] = [s for s, d in decisions.items() if d == 1]
    out["_nexus_sell_enforcement"] = [s for s, d in decisions.items() if d == -1]
    out["_nexus_action_intents"] = {s: _SELL_INTENT for s, d in decisions.items() if d == -1}
    return out


class StrategyLab:
    """The class name is NOT free: broker.py resolves a run-once strategy by
    CamelCasing its id (strategy_lab -> StrategyLab) and runs the whole
    backtest inert when it misses (see strategies/strategy_xs.py)."""

    def run_once(self, symbols, prices, current_time, config, conditions,
                 data=None, portfolio_emulator=None, strategy_cache=None,
                 time_increment=None, mode=None, **kwargs):
        cfg = {**DEFAULTS, **(config or {})}
        if not _truthy(cfg.get("strategy_lab_enabled", False)):
            return {}
        refusal = live_refusal(cfg, mode)
        if refusal:
            why = self._paper_live_refusal(cfg, portfolio_emulator)
            if why:
                _log(f"StrategyLab: REFUSING to run — {refusal}, and {why}.", "red")
                _open_leg_alarm(cfg, portfolio_emulator, strategy_cache, current_time, why)
                return {}
            return self._run_live(cfg, prices, current_time, portfolio_emulator, strategy_cache, mode)
        if portfolio_emulator is None:
            return {}

        cache = strategy_cache if isinstance(strategy_cache, dict) else {}
        return self._decide(cfg, data, prices, current_time, portfolio_emulator, cache)

    def _decide(self, cfg, data, prices, current_time, portfolio_emulator, cache, held_filter=None):
        """One step of the active mode: the backtest path, and the decision
        half of a live tick. held_filter is live only (strategy_lab_live.
        cold_state_filter); a backtest passes None."""
        if mode_of(cfg) == "blend":
            return self._run_blend(cfg, data, prices, current_time, portfolio_emulator, cache,
                                   held_filter)
        slot = decision_slot(cfg, data, current_time)
        if slot.key is None:
            return {}
        last = cache.get(_CACHE_KEY) if isinstance(cache.get(_CACHE_KEY), dict) else {}
        if last.get("slot") == slot.key:
            return {}

        lab_mode = mode_of(cfg)
        decision = decide(cfg, data, current_time, slot)
        row = {
            "slot": slot.key, "mode": lab_mode,
            "targets": dict(decision.targets or {}), "notes": list(decision.notes),
            "refused": decision.refused,
        }
        if decision.targets is None:
            cache[_CACHE_KEY] = row
            _log(f"StrategyLab[{lab_mode}] {slot.key}: no trade — {decision.refused}", "yellow")
            return {}

        universe = strategy_lab_universe(cfg)
        targets = decision.targets
        eff, nav, positions, cash = _account(portfolio_emulator, prices, data, current_time,
                                             set(universe) | set(targets))
        if lab_mode == "noise_momentum" and nav > 0:
            targets = hold_overlay_units(targets, _held_weights(positions, eff, nav), cfg)
        # targets_to_orders skips a top-up smaller than the drift band when the
        # position exists; once cash beyond what the targets mean to leave idle
        # exceeds the band, trade the whole book to target with no band, once
        # (strategy_ht's fix for stranded cash). The intended cash matters
        # here: the intraday overlay and the trend sleeves leave cash on
        # purpose, and topping it up would churn the book every slot.
        order_cfg = cfg
        band = float(cfg.get("core_band_pct", 0.05) or 0.0)
        intended_cash = max(0.0, 1.0 - sum(float(w) for w in targets.values()))
        if nav > 0 and cash / nav - intended_cash > band:
            order_cfg = {**cfg, "core_band_pct": 0.0}
        owned = set(universe) | set(targets)
        decisions, sizes = _orders(targets, nav=nav, positions=positions, eff=eff, cash=cash,
                                   cfg=cfg, order_cfg=order_cfg, owned=owned)
        cache[_CACHE_KEY] = row

        _log(f"StrategyLab[{lab_mode}] {slot.key} | " + " | ".join(decision.notes)
             + " | targets=" + (", ".join(f"{s} {w:.1%}" for s, w in sorted(targets.items())) or "cash")
             + f" | orders={len(decisions)} | nav={nav:,.0f}", "cyan")

        return _payload(decisions, sizes, universe)

    def _run_blend(self, cfg, data, prices, current_time, portfolio_emulator, cache,
                   held_filter=None):
        """Mode "blend": every sleeve on its own clock (strategy_lab.blend_step),
        one account book, one order payload. Only the legs a sleeve changed are
        traded. The drift band was already applied per sleeve leg in
        blend_step, so the account orders go out with core_band_pct 0: the
        band must not see an order shrunk by the sleeve weight.
        min_order_usd still applies to the net order."""
        state = cache.get(_BLEND_KEY) if isinstance(cache.get(_BLEND_KEY), dict) else {}
        universe = strategy_lab_universe(cfg)
        account = []

        def held():
            account.append(_account(portfolio_emulator, prices, data, current_time, universe))
            eff, nav, positions, _ = account[-1]
            weights = _held_weights(positions, eff, nav)
            return held_filter(weights) if held_filter is not None else weights

        step = blend_step(cfg, data, current_time, state, held)
        if step.refused:
            last = cache.get(_CACHE_KEY) if isinstance(cache.get(_CACHE_KEY), dict) else {}
            if last.get("refused") != step.refused:
                cache[_CACHE_KEY] = {"slot": None, "mode": "blend", "targets": {}, "notes": [],
                                     "refused": step.refused}
                _log(f"StrategyLab[blend]: REFUSING the blend config — {step.refused}. No orders.", "red")
            return {}
        if not step.acted:
            return {}
        slots = ", ".join(step.acted)
        row = {"slot": "blend|" + slots, "mode": "blend", "targets": dict(step.book),
               "notes": list(step.notes), "refused": ""}
        if step.targets is None:
            row["refused"] = "no sleeve decided"
            cache[_BLEND_KEY] = step.state
            cache[_CACHE_KEY] = row
            _log(f"StrategyLab[blend] {slots}: no trade — " + " | ".join(step.notes), "yellow")
            return {}

        eff, nav, positions, cash = account[-1] if account else _account(
            portfolio_emulator, prices, data, current_time, universe)
        targets = step.targets
        decisions, sizes = _orders(targets, nav=nav, positions=positions, eff=eff, cash=cash,
                                   cfg=cfg, order_cfg={**cfg, "core_band_pct": 0.0},
                                   owned=set(targets))
        cache[_BLEND_KEY] = step.state
        cache[_CACHE_KEY] = row

        _log(f"StrategyLab[blend] {slots} | " + " | ".join(step.notes)
             + " | weights=" + "/".join(f"{w:.2f}" for w in step.weights)
             + " | book=" + (", ".join(f"{s} {w:.1%}" for s, w in sorted(step.book.items())) or "cash")
             + " | trade=" + (", ".join(f"{s} {w:.1%}" for s, w in sorted(targets.items())) or "none")
             + f" | orders={len(decisions)} | nav={nav:,.0f}", "cyan")
        return _payload(decisions, sizes, universe)

    # ── live, Alpaca paper only ───────────────────────────────────────────

    @staticmethod
    def _paper_live_refusal(cfg, portfolio_emulator) -> str:
        """"" when this live tick may trade: the flag is on and the brokerage
        is verified as Alpaca paper. Otherwise why not."""
        if not live.paper_live_requested(cfg):
            return ("strategy_lab_paper_live_enabled is off (live trading needs it and a "
                    "verified Alpaca paper account)")
        if portfolio_emulator is None:
            return "the tick has no live account adapter"
        return live.verify_paper_account(cfg, portfolio_emulator, lookup=_store_lookup,
                                         broker_module=sys.modules.get("broker"))

    @staticmethod
    def _done_fn(cfg, cache):
        if mode_of(cfg) == "blend":
            blend = cache.get(_BLEND_KEY) if isinstance(cache.get(_BLEND_KEY), dict) else {}
            recs = blend.get("sleeves") if isinstance(blend.get("sleeves"), dict) else {}
            return lambda key: (recs.get(key) or {}).get("slot") if isinstance(recs.get(key), dict) else None
        last = cache.get(_CACHE_KEY) if isinstance(cache.get(_CACHE_KEY), dict) else {}
        return lambda key: last.get("slot")

    def _run_live(self, cfg, prices, current_time, adapter, strategy_cache, mode):
        """One live tick on a verified Alpaca paper account.

        Regular session only. Every tick: fetch the lane's 15-minute bars,
        then sell any intraday leg held when it should not be (flat by the
        close, left over from yesterday, unknown after a restart). A tick on
        the lane's grid, not IDLE, with bars and with equity above the PDT
        floor also runs the mode's decision (waiting up to the slot's last
        tick for the slot's bar) and re-sends buys held for funding. A buy
        whose funding sell is in the same tick is held. The intraday legs may
        trade again the same day up to live_max_orders_per_symbol_day orders
        (the broker enforces the same ceiling); every other symbol keeps the
        broker's one order per side per day. The tick's notes, and a summary
        of a slot that sent nothing, reach the instance's live log once per
        decision slot (strategy_lab_live.log_signature)."""
        cache = strategy_cache if isinstance(strategy_cache, dict) else {}
        now = as_utc(current_time) or datetime.now(timezone.utc)
        day, minute = ny_clock(now)
        if day is None or not is_projected_session(day, _b(cfg, "use_nyse_rules")):
            return {}
        if not _t(cfg, "rth_open") <= minute < session_close_minute(day, cfg):
            return {}

        state = dict(cache.get(_LIVE_KEY)) if isinstance(cache.get(_LIVE_KEY), dict) else {}
        pending = {str(s): dict(e) for s, e in (state.get("pending") or {}).items() if isinstance(e, dict)}
        notes = []
        universe = strategy_lab_universe(cfg)
        view = _CashOnlyView(adapter)
        ordered = getattr(adapter, "ordered_today", None)
        ordered = ordered if callable(ordered) else None
        counted = getattr(adapter, "orders_today_count", None)
        counted = counted if callable(counted) else None

        def buy_count(sym):
            """Buys of sym the broker shows today (1/0 from the restart guard
            when the adapter cannot count)."""
            try:
                if counted is not None:
                    return int(counted(sym, "buy"))
                return 1 if ordered is not None and ordered(sym, "buy") else 0
            except Exception:  # noqa: BLE001
                return 0

        retry_blocks = []
        if mode == "IDLE":
            retry_blocks.append("an IDLE tick (the broker skipped its account refresh)")
        grid = live.tick_grid_refusal(cfg, minute)
        if grid:
            retry_blocks.append(grid)
        data, no_data = None, ""
        if not retry_blocks:
            fetch = _bar_fetcher(cfg)
            if fetch is None:
                no_data = "the broker's bar fetcher is unavailable"
            else:
                data, no_data = live.fetch_live_bars(cfg, now, fetch)
        eff, nav, positions, cash = _account(view, prices, data, now, universe)
        held_w = _held_weights(positions, eff, nav)
        blend_state = cache.get(_BLEND_KEY) if isinstance(cache.get(_BLEND_KEY), dict) else {}
        stray, stray_why = live.stray_noise_legs(
            cfg, positions, day, minute, live.blend_known_noise_legs(cfg, blend_state))
        floor = live.min_equity_refusal(cfg, nav)
        if floor:
            retry_blocks.append(floor)
        blocks = retry_blocks + ([no_data] if no_data else [])
        # Every lane symbol a sleeve has ever booked: only those may be sold
        # as "held but wanted by no sleeve" (see cold_state_filter).
        seen = set(state.get("seen") or []) | live.booked_symbols(blend_state)

        decisions, sizes = {}, {}
        slot_row, slot_syms = None, set()
        if not blocks:
            waiting = live.unready_slots(cfg, data, now, minute, self._done_fn(cfg, cache))
            if waiting:
                notes.append("waiting for the bar of " + ", ".join(waiting))
            else:
                held_filter = (live.cold_state_filter(cfg, seen) if mode_of(cfg) == "blend" else None)
                before = cache.get(_CACHE_KEY)
                payload = self._decide(cfg, data, prices, now, view, cache, held_filter) or {}
                decisions = {s: d for s, d in payload.items() if not str(s).startswith("_")}
                sizes = {s: dict(v) for s, v in (payload.get("_nexus_position_sizes") or {}).items()
                         if isinstance(v, dict)}
                seen |= live.booked_symbols(cache.get(_BLEND_KEY))
                after = cache.get(_CACHE_KEY)
                if after is not before and isinstance(after, dict) and after.get("slot"):
                    # A slot acted this tick (the decision row is new).
                    slot_row, slot_syms = after, set(decisions)

        def drop_reentries():
            """Buys the broker would not send. The intraday legs (TQQQ/SQQQ)
            may trade again the same day up to live_max_orders_per_symbol_day
            orders, one always kept for the exit (the broker enforces the same
            ceiling, _strategy_lab_same_day_gate). Every other symbol keeps
            the broker's one order per side per day. An adapter that cannot
            count keeps the old rule for the legs too: no re-entry once sold."""
            if ordered is None and counted is None:
                return
            legs = live.noise_legs(cfg)
            ceiling = live.order_ceiling(cfg)
            for sym in [s for s, d in decisions.items() if d == 1]:
                why = ""
                try:
                    if sym in legs and counted is not None:
                        used = int(counted(sym))
                        if used + 2 > ceiling:
                            why = ("%d of %d orders sent today; the last is kept for the exit"
                                   % (used, ceiling))
                    elif ordered is not None and ordered(sym, "buy"):
                        why = "already bought today (one order per side per symbol per day)"
                    elif sym in legs and ordered is not None and ordered(sym, "sell"):
                        why = "sold earlier today and this adapter cannot count orders"
                except Exception:  # noqa: BLE001 - an unreadable guard is the broker's to apply
                    why = ""
                if why:
                    del decisions[sym]
                    sizes.pop(sym, None)
                    pending.pop(sym, None)
                    notes.append("not buying %s: %s" % (sym, why))

        if stray:
            for sym in stray:
                decisions[sym] = -1
                sizes[sym] = {"sell_fraction": 1.0}
            notes.append(stray_why)
            if isinstance(cache.get(_BLEND_KEY), dict):
                live.forget_noise_legs(cfg, cache[_BLEND_KEY], stray)

        pending = {s: e for s, e in pending.items() if s not in decisions}
        drop_reentries()
        decisions, sizes, held = live.hold_starved_buys(
            decisions, sizes, positions=positions, prices=eff, nav=nav, cash=cash, cfg=cfg, day=day)
        for sym in held:
            held[sym]["buys_before"] = buy_count(sym)
        if held:
            notes.append("holding " + ", ".join(sorted(held)) + " until this tick's sells settle")
        if not retry_blocks and pending:
            spent = sum(float((sizes.get(s) or {}).get("buy_cash") or 0.0)
                        for s, d in decisions.items() if d == 1)
            rd, rs, pending, rnotes = live.retry_pending(
                pending, day=day, minute=minute, positions=positions, prices=eff, nav=nav,
                cash=max(0.0, cash - spent), cfg=cfg,
                selling=any(d == -1 for d in decisions.values()),
                buy_count=buy_count)
            decisions.update(rd)
            sizes.update(rs)
            notes.extend(rnotes)
            drop_reentries()
        pending.update(held)
        if slot_row is not None and not slot_syms & set(decisions):
            # A slot that sends nothing says so once, or the log is silent.
            notes.insert(0, live.slot_summary(slot_row, had_orders=bool(slot_syms)))

        if blocks != state.get("blocks"):
            for why in blocks:
                _log(f"StrategyLab[live] {fmt_hhmm(minute)}: no decision this tick — {why}.", "yellow")
        last_row = cache.get(_CACHE_KEY) if isinstance(cache.get(_CACHE_KEY), dict) else {}
        said = live.log_signature(day.isoformat(), last_row.get("slot"), notes, decisions)
        cache[_LIVE_KEY] = {"day": day.isoformat(), "at": fmt_hhmm(minute), "pending": pending,
                            "blocks": blocks, "notes": notes, "seen": sorted(seen), "said": said}
        # The tick's notes and orders, once: a tick that repeats the last
        # logged line (the same leg still to flatten, the same held buy still
        # waiting) within the same decision slot stays quiet.
        if said and said != state.get("said"):
            _log(f"StrategyLab[live] {fmt_hhmm(minute)} | " + (" | ".join(notes) or "decision")
                 + " | orders=" + (", ".join(f"{s} {'BUY' if d == 1 else 'SELL'}"
                                             for s, d in sorted(decisions.items())) or "none")
                 + f" | nav={nav:,.0f} cash={cash:,.0f}", "cyan")
        return _payload(decisions, sizes, universe)
