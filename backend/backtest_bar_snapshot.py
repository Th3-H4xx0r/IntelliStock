"""Per-bar in-memory snapshot/restore primitive for backtest LLM-critical pauses.

Reuses strategy_cache_persistence._serialize_cache_for_blob for the
strategy_cache portion (handles unpicklable lambdas via __skipped_fields__).
portfolio_emulator and current_time are simple python values; deepcopy.

Module-level single-slot storage. Only the latest snapshot is kept.
"""
from __future__ import annotations

import copy
import datetime as _dt
import threading
import time
from typing import Any


_state_lock = threading.RLock()
_last_good_bar: dict[str, Any] | None = None

_FLAG = "backtest_bar_snapshot_enabled"

# Run-once lanes that can never need the rewind. restore() has one reader,
# backtest_critical_abort.handle(), which runs on a role-dependent
# LLMCriticalFailure. Only llm_utils' two *_with_critical_guard wrappers and
# strategies/graph_nexus_analysis.py raise one, and the wrappers' only callers
# are graph_nexus_analysis, nexus_analyst_panel, ai_trading_decision and
# engines/{nexus_graph,ai_backtest}_engine. None of those is reachable from
# these modules: their whole static import closure, function-level imports
# included, is strategy_x, strategy_x_bear, strategy_eb, strategy_lab/ht/xs/
# hx/pairs/vwap_cross, outlier_sleeve, outlier_features, intellistock_logger
# and db.*. strategy_vwap_cross runs at 1-minute steps, where the per-bar
# emulator deep copy would cost the most.
# (The broker's credit preflight raises insufficient_credits, which takes the
# clean-stop path and never reads the snapshot.)
NO_REWIND_LANES = frozenset({
    "strategy_lab", "strategy_ht", "strategy_eb", "strategy_x",
    "strategy_xs", "strategy_hx", "strategy_pairs", "strategy_vwap_cross",
    "outlier_sleeve",
})


def snapshot_enabled(strategies) -> bool:
    """Should a backtest of this strategy document capture the per-bar
    rewind snapshot? The capture deep-copies the emulator, whose history
    grows every bar, so it costs O(bars run) per bar.

    1. A ``backtest_bar_snapshot_enabled`` key on the first graph_nexus
       spec decides, read exactly as before (bool()).
    2. Otherwise the key on any other spec decides; if specs disagree, True.
    3. Otherwise False only when the document has a spec and EVERY spec names
       a lane in NO_REWIND_LANES. Weight-0 specs count: a weight-0
       graph_nexus spec still runs the LLM historic-lookback prepass.
    Anything unexpected returns True, the old default.
    """
    try:
        specs = list(strategies or [])
        for spec in specs:
            if "graph_nexus" in str((spec or {}).get("strategy", "")).lower():
                cfg = dict((spec or {}).get("config") or {})
                if _FLAG in cfg:
                    return bool(cfg[_FLAG])
                break
        explicit = {
            bool(spec["config"][_FLAG]) for spec in specs
            if isinstance(spec, dict) and isinstance(spec.get("config"), dict)
            and _FLAG in spec["config"]
        }
        if explicit:
            return True in explicit
        if not specs:
            return True
        return not all(
            isinstance(spec, dict)
            and str(spec.get("strategy") or "").strip() in NO_REWIND_LANES
            for spec in specs
        )
    except Exception:
        return True


def capture(
    *,
    strategy_caches: dict,
    portfolio_emulator: Any,
    current_time: _dt.datetime,
) -> None:
    """Capture a snapshot at the start of the next bar's strategy execution.
    Overwrites any prior snapshot (single-slot)."""
    global _last_good_bar
    from strategy_cache_persistence import _serialize_cache_for_blob

    blob = _serialize_cache_for_blob(strategy_caches or {})
    portfolio_copy = copy.deepcopy(portfolio_emulator)
    time_copy = current_time  # datetime is immutable; no copy needed
    with _state_lock:
        _last_good_bar = {
            "cache_blob": blob,
            "portfolio": portfolio_copy,
            "current_time": time_copy,
            "captured_at": time.time(),
        }


def restore() -> tuple[dict, Any, _dt.datetime] | None:
    """Return the (strategy_caches, portfolio_emulator, current_time) tuple from
    the last capture, or None if no snapshot exists. Deserializes the cache blob."""
    from strategy_cache_persistence import _deserialize_cache_from_blob
    with _state_lock:
        snap = _last_good_bar
    if snap is None:
        return None
    caches = _deserialize_cache_from_blob(snap["cache_blob"] or "")
    portfolio = copy.deepcopy(snap["portfolio"])  # deep-copy on read too — caller may mutate
    return caches, portfolio, snap["current_time"]


def discard() -> None:
    """Clear the snapshot slot. Called at backtest completion for memory hygiene."""
    global _last_good_bar
    with _state_lock:
        _last_good_bar = None


def has_snapshot() -> bool:
    with _state_lock:
        return _last_good_bar is not None
