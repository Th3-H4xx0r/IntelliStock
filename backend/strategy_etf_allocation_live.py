"""ETF allocation on an Alpaca PAPER account: what only a live tick needs.

The rules (strategy_etf_allocation.py) and the daily adapter
(strategies/strategy_etf_allocation.py) were built for the backtest engine.
This module holds the pure pieces of the paper path, live only:

  * Real money. A live tick trades only when
    strategy_etf_allocation_paper_live_enabled is on AND the instance's
    brokerage is positively verified as an Alpaca paper account
    (strategy_lab_live.verify_paper_account, reused unchanged).
  * Scope. Only the profiles in LIVE_PROFILES may trade live.
  * Capital. The account's cash is shared by every instance linked to it and
    the instance's max_usage is not enforced live. The lane therefore sizes
    off its OWN positions only (lane_nav). With no position it seeds once
    with min(live_seed_usd, cash). Because the weights sum to one, buys
    never exceed the lane's own sales: account cash is never added later.
  * Funding. Live sells fill asynchronously. A rebalance sends its sells
    first, stores the dollar plan of its buys, and sends those on a later
    tick once the account's cash covers them (buy_stage).
"""
from __future__ import annotations

import math

LIVE_FLAG = "strategy_etf_allocation_paper_live_enabled"
ENABLE_FLAG = "strategy_etf_allocation_enabled"
LANES = frozenset({"strategy_etf_allocation", "strategyetfallocation"})
LIVE_PROFILES = frozenset({"slow_2x"})
#: Scheduler modes on which the broker has refreshed the account. IDLE has not.
LIVE_MODES = frozenset({"FULL", "MONITOR"})

DEFAULTS = {
    ENABLE_FLAG: False,
    LIVE_FLAG: False,
    "profile": "guarded_2x",
    "broker_max_single_position_pct": 1.0,
    "honour_single_position_cap": True,
    # The most the lane may deploy when it holds nothing. Never topped up.
    "live_seed_usd": 6000.0,
    # New York minutes of day between which a rebalance may trade. The
    # scheduler ticks at :00/:20/:40, so the first tick is 10:00.
    "live_act_from": "10:00",
    "live_act_until": "15:40",
    "live_bar_lookback_days": 420,
    # Buys wait for their funding sale until cash covers this share of them.
    "live_min_buy_fill_fraction": 0.98,
    "min_order_usd": 10.0,
    "cost_haircut_pct": 0.006,
    # The broker's live risk envelope for this document (live_risk_state).
    # A 35% leg needs the full order and symbol fractions. The drawdown rungs
    # are Strategy HT's: the rule's own simulated loss reaches about 33%.
    "live_max_order_fraction": 1.0,
    "live_max_symbol_fraction": 1.0,
    "live_max_leveraged_fraction": 1.0,
    "live_soft_drawdown": 0.35,
    "live_hard_drawdown": 0.50,
    "live_kill_drawdown": 0.60,
}


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _number(cfg, key) -> float:
    try:
        value = float(cfg.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        return float(DEFAULTS[key])
    return value if math.isfinite(value) else float(DEFAULTS[key])


def _minute(cfg, key):
    """"HH:MM" as minutes after midnight, or None when malformed."""
    try:
        hours, minutes = str(cfg.get(key, DEFAULTS[key])).split(":")
        hours, minutes = int(hours), int(minutes)
    except (TypeError, ValueError):
        return None
    return hours * 60 + minutes if 0 <= hours < 24 and 0 <= minutes < 60 else None


def paper_live_requested(cfg) -> bool:
    """Both flags must be boolean-true-like. Absence is never permission."""
    return (isinstance(cfg, dict) and _truthy(cfg.get(ENABLE_FLAG, False))
            and _truthy(cfg.get(LIVE_FLAG, False)))


def paper_live_config(specs):
    """The merged config of the document's ENABLED ETF allocation lane that
    asks for paper live with a profile allowed live, or None."""
    for spec in specs or []:
        if not isinstance(spec, dict):
            continue
        if str(spec.get("strategy") or "").strip().lower() not in LANES:
            continue
        merged = dict(DEFAULTS)
        merged.update(spec.get("conditions") or {})
        merged.update(spec.get("config") or {})
        if paper_live_requested(merged) and not profile_refusal(merged):
            return merged
    return None


def profile_refusal(cfg) -> str:
    profile = str((cfg or {}).get("profile", DEFAULTS["profile"]))
    if profile not in LIVE_PROFILES:
        return "profile %r may not trade live (allowed: %s)" % (
            profile, ", ".join(sorted(LIVE_PROFILES)))
    return ""


def window_refusal(cfg, minute) -> str:
    """"" inside the lane's trading window of the New York day."""
    start, end = _minute(cfg, "live_act_from"), _minute(cfg, "live_act_until")
    if start is None or end is None or not 570 <= start <= end < 960:
        return "live_act_from/live_act_until are not a window inside 09:30-16:00"
    if minute is None or not start <= minute <= end:
        return "outside the trading window"
    return ""


def last_chance(cfg, minute, tick_minutes=20) -> bool:
    """True on the window's final scheduler tick."""
    end = _minute(cfg, "live_act_until")
    return end is not None and minute is not None and minute + tick_minutes > end


def lane_nav(positions, prices, cash, cfg, universe):
    """(nav, held value by symbol, seeded) or (None, {}, False) when a held
    lane symbol has no price.

    Holding anything, the lane is worth exactly what it holds. Holding
    nothing, it may deploy min(live_seed_usd, cash) once."""
    held = {}
    for symbol in universe:
        quantity = float((positions or {}).get(symbol) or 0.0)
        if not math.isfinite(quantity) or quantity < 0:
            return None, {}, False
        if quantity == 0:
            continue
        price = float((prices or {}).get(symbol) or 0.0)
        if not math.isfinite(price) or price <= 0:
            return None, {}, False
        held[symbol] = quantity * price
    total = math.fsum(held.values())
    if total >= max(1.0, _number(cfg, "min_order_usd")):
        return total, held, True
    seed = max(0.0, _number(cfg, "live_seed_usd"))
    available = float(cash or 0.0)
    if not math.isfinite(available):
        return None, {}, False
    return max(0.0, min(seed, available)), held, False


def rebalance_plan(targets, nav, held, cfg):
    """(sell fraction by symbol, buy dollars by symbol) moving the held book
    to targets * nav. A zero target is a full exit whatever its size."""
    floor = max(0.0, _number(cfg, "min_order_usd"))
    haircut = max(0.0, min(0.5, _number(cfg, "cost_haircut_pct")))
    sells, buys = {}, {}
    if not nav or nav <= 0:
        return sells, buys
    for symbol in sorted(set(targets) | set(held)):
        current = float(held.get(symbol, 0.0))
        wanted = float(targets.get(symbol, 0.0)) * nav
        if current > 0 and wanted <= 0:
            sells[symbol] = 1.0
        elif current - wanted >= floor and current > 0:
            sells[symbol] = max(0.0, min(1.0, (current - wanted) / current))
        elif wanted - current >= floor:
            buys[symbol] = round((wanted - current) * (1.0 - haircut), 2)
    return sells, buys


def buy_stage(buys, cash, cfg, final):
    """(buy dollars to send now, wait reason). Buys go together once cash
    covers live_min_buy_fill_fraction of them, scaled down to the cash. On
    the final tick whatever the cash covers is sent."""
    floor = max(0.0, _number(cfg, "min_order_usd"))
    wanted = {s: float(v) for s, v in (buys or {}).items() if float(v or 0.0) >= floor}
    total = math.fsum(wanted.values())
    if total <= 0:
        return {}, ""
    available = max(0.0, float(cash or 0.0))
    share = max(0.0, min(1.0, _number(cfg, "live_min_buy_fill_fraction")))
    if available < share * total and not final:
        return {}, "cash %.2f does not yet cover %.2f of buys" % (available, total)
    scale = min(1.0, available / total)
    send = {s: round(v * scale, 2) for s, v in wanted.items()}
    send = {s: v for s, v in send.items() if v >= floor}
    if not send:
        return {}, "cash %.2f covers no buy above the order minimum" % available
    return send, ""
