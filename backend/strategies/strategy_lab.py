# INTELLISTOCK_SCHEMA: {"strategy": "strategy_lab", "weight": 1.0, "execution_position": 10, "decision_phase": "pre", "execution_scope": "run_once", "conditions": {}, "config": {"strategy_lab_enabled": false, "mode": "noise_momentum", "rth_open": "09:30", "rth_close": "16:00", "early_close": "13:00", "use_nyse_rules": true, "calendar_symbol": "SPY", "noise_signal_symbol": "QQQ", "noise_lookback_sessions": 14, "noise_band_mult": 1.0, "noise_gap_adjust": true, "noise_vwap_stop": true, "noise_vwap_price": "typical", "noise_first_decision": "10:00", "noise_last_decision": "15:30", "noise_step_minutes": 30, "noise_flatten_time": "15:45", "noise_vol_target": 0.02, "noise_vol_lookback_sessions": 14, "noise_max_leverage": 3.0, "noise_long_symbol": "TQQQ", "noise_long_leverage": 3.0, "noise_short_symbol": "SQQQ", "noise_short_leverage": 3.0, "noise_overlay_weight": 1.0, "noise_core_symbol": "", "noise_core_weight": 0.0, "ibs_signal_symbol": "SPY", "ibs_core_symbol": "SPY", "ibs_core_weight": 1.0, "ibs_swap_symbol": "UPRO", "ibs_swap_fraction": 0.25, "ibs_threshold": 0.2, "ibs_signal_time": "15:45", "ibs_unswap_at": "signal", "ibs_unswap_time": "09:45", "cal_decision_time": "15:45", "cal_base_book": {"SPY": 1.0}, "cal_windows": [{"name": "treasury_month_end", "type": "month_end", "enabled": true, "last_n_sessions": 3, "book": {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17}}, {"name": "pre_fomc", "type": "dates", "enabled": false, "dates": "fomc", "lead_sessions": 1, "book": {"SSO": 1.0}}], "trend_decision_time": "15:45", "trend_base_book": {"SPY": 0.9}, "trend_sleeves": [{"symbol": "IBIT", "weight": 0.05, "sma_sessions": 50}, {"symbol": "ETHA", "weight": 0.05, "sma_sessions": 50}], "trend_off_symbol": "", "trend_use_intraday_price": true, "blend_sleeves": [{"mode": "ibs_overlay", "weight": 0.5, "overrides": {}}, {"mode": "noise_momentum", "weight": 0.5, "overrides": {}}], "blend_regime": {"enabled": false, "symbol": "SPY", "sma_sessions": 50, "above": [0.5, 0.5], "below": [0.5, 0.5]}, "core_band_pct": 0.05, "min_order_usd": 50.0, "cost_haircut_pct": 0.006, "broker_max_single_position_pct": 1.0, "honour_single_position_cap": true, "backtest_credit_pending_sell_proceeds": true, "backtest_credit_sell_proceeds_enabled": true}}
# INTELLISTOCK_DESCRIPTION: Strategy Lab (BACKTEST ONLY) — the hunt-3 rule-based strategies, chosen by config "mode": noise_momentum (QQQ noise-band intraday momentum held as TQQQ/SQQQ, flat by the close), ibs_overlay (SPY core, 25% swapped into UPRO overnight when IBS < 0.2 at 15:45), calendar_overlay (Treasury month-end and pre-FOMC overlay books) and trend_sleeve (sleeves held above their SMA), plus blend, which runs several of them as fixed-weight sleeves of one account (default: 50% ibs_overlay + 50% noise_momentum). Refuses to run live.
"""Strategy Lab wrapper: broker contract, the backtest-only guard, order
emission, cache row.

Everything testable lives in backend/strategy_lab.py, which is pure. This
file owns only what needs the broker: the emulator, the cache, the decision
row. Pattern copied from strategies/strategy_ht.py.

BACKTEST ONLY. The lane trades intraday leveraged and inverse ETFs and has no
live risk envelope; it refuses any tick that is not a backtest (a scheduler
mode, the broker's live marker, or a broker process whose run mode is not
"backtest") and returns {}.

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

from strategy_lab import (  # noqa: E402
    DEFAULTS,
    bars_for,
    blend_step,
    decide,
    decision_slot,
    hold_overlay_units,
    last_price,
    mode_of,
    strategy_lab_universe,
)
from strategy_x import targets_to_orders  # noqa: E402

try:
    from utils import log_message as _log
except Exception:  # pragma: no cover - broker-only import
    def _log(msg, color="white"):
        print(msg)

_SELL_INTENT = "etf_sell"
"""Every exit here is a rebalance of an ETF book: the broker's sell whitelist
calls that etf_sell (see strategies/strategy_xs.py)."""

_CACHE_KEY = "_strategy_lab_last"

_BLEND_KEY = "_strategy_lab_blend"
"""Per-sleeve state of a blend: each sleeve's last slot key, last book and
the weight that book was traded at, plus the day's sleeve weights."""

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
            _log(f"StrategyLab: REFUSING to run — a backtest-only lane, and {refusal}.", "red")
            return {}
        if portfolio_emulator is None:
            return {}

        cache = strategy_cache if isinstance(strategy_cache, dict) else {}
        if mode_of(cfg) == "blend":
            return self._run_blend(cfg, data, prices, current_time, portfolio_emulator, cache)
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

    def _run_blend(self, cfg, data, prices, current_time, portfolio_emulator, cache):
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
            return _held_weights(positions, eff, nav)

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
