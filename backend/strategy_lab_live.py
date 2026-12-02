"""Strategy Lab on an Alpaca PAPER account: what only a live tick needs.

The lane's rules (strategy_lab.py) and its wrapper (strategies/strategy_lab.py)
were built for the backtest engine. A live tick differs from a backtest step in
ways the rules cannot see, and each is handled here, live only:

  * Real money. A live tick trades only when strategy_lab_paper_live_enabled is
    on AND the instance's brokerage is positively verified as an Alpaca paper
    account (paper_account_refusal). Anything else refuses.
  * Bars. The live broker hands an equity run-once lane no bars (data=None;
    EB and HT get DAILY bars only). The lane fetches its own 15-minute bars
    each tick through the broker's Alpaca fetcher (fetch_live_bars).
  * Cadence. The live scheduler wakes every 20 minutes (:00/:20/:40 ET), so the
    15:45 decisions never run before the close. With the flag on, the broker
    asks scheduler_config for a 5-minute grid one minute after each bar close;
    the lane refuses new decisions on any other grid (tick_grid_refusal).
  * Funding. Live sells fill asynchronously and the adapter refuses a buy the
    cash on hand cannot cover, so a buy funded by a same-tick sell is held and
    retried on the next ticks (hold_starved_buys / retry_pending).
  * The broker sends one order per side per symbol per NY day (its restart
    guard) and keys a BUY's identity on the date. For this lane's TQQQ/SQQQ
    on paper, a daily order ceiling replaces both (same_day_order_gate, and
    the broker's _strategy_lab_same_day_gate), always leaving room for the
    exit; every other symbol keeps the guard.
  * PDT. FINRA retired the pattern-day-trader rule on 2026-06-04; the floor
    is now the Reg T $2,000 margin minimum (min_equity_refusal), and the
    broker skips the adapter's stale PDT block for this lane on paper.
  * Restarts. The intraday legs are flattened whenever they are held when they
    should not be: at or after the flatten time, before the first decision of
    a session, or when no sleeve's state knows about them (stray_noise_legs).

  * Log. A slot that sends nothing is summarised in one line (slot_summary),
    and a tick's notes are logged once per decision slot, not every tick
    (log_signature).

Pure except verify_paper_account (two point reads) and fetch_live_bars (the
fetch callable it is given).
"""
from __future__ import annotations

import math
import re
from datetime import timedelta
from urllib.parse import urlparse

from strategy_lab import (
    DEFAULTS,
    Q,
    _b,
    _f,
    _i,
    _s,
    _t,
    bars_for,
    blend_config,
    decision_slot,
    fmt_hhmm,
    mode_of,
    rth_sessions,
    session_close_minute,
    strategy_lab_universe,
)

LIVE_FLAG = "strategy_lab_paper_live_enabled"
PAPER_HOST = "paper-api.alpaca.markets"
TICK_MINUTES = (1, 3, 5)
"""Live tick sizes that divide the 15-minute bar and leave at least three
ticks inside each decision slot (and two between 15:46 and the close)."""

BAR_MINUTES = 15
PT_FROM_ET = -180
"""America/Los_Angeles is always three hours behind America/New_York (the two
change DST on the same dates); the broker's scheduler counts PT minutes."""

PENDING_CLOSE_MARGIN_MIN = 2


def paper_live_requested(cfg) -> bool:
    return _b(cfg, LIVE_FLAG)


# ── real money stays impossible ───────────────────────────────────────────

def paper_account_refusal(instance, brokerage, *, instance_id, adapter_paper, broker_paper) -> str:
    """Why this instance must not trade live, or "" when every check proves an
    Alpaca PAPER account. Each check must pass positively; a missing value is a
    refusal, never a default."""
    iid = str(instance_id or "").strip()
    if not iid:
        return "the tick carries no instance_id"
    if not isinstance(instance, dict) or str(instance.get("id") or "") != iid:
        return "the Instances row for %s could not be read" % iid
    bid = instance.get("brokerage_id")
    if not isinstance(bid, str) or not bid.strip():
        return "instance %s has no linked brokerage" % iid
    if not isinstance(brokerage, dict) or brokerage.get("id") != bid:
        return "the linked brokerage %s could not be read" % bid
    if str(brokerage.get("brokerage_type") or "").strip().lower() != "alpaca":
        return "the linked brokerage is not an Alpaca account"
    if brokerage.get("alpaca_paper") is not True:
        return ("the linked brokerage has alpaca_paper=%r, not true: a real-money "
                "or unclassified account" % (brokerage.get("alpaca_paper"),))
    url = str(brokerage.get("alpaca_base_url") or "").strip()
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        scheme = (parsed.scheme or "").lower()
    except ValueError:
        host = scheme = ""
    if scheme != "https" or host != PAPER_HOST:
        return "the linked brokerage's base URL %r is not https://%s" % (url, PAPER_HOST)
    number = str(brokerage.get("alpaca_account_number") or "").strip().upper()
    if number and not number.startswith("PA"):
        return "account number %s is not an Alpaca paper account number (PA...)" % number
    if adapter_paper is not True:
        return "the broker's trading client is not on paper (paper=%r)" % (adapter_paper,)
    if broker_paper is not True:
        return "the broker process resolved its account as paper=%r" % (broker_paper,)
    return ""


def verify_paper_account(cfg, portfolio_emulator, *, lookup, broker_module) -> str:
    """paper_account_refusal on fresh reads: the Instances row and its linked
    BrokerageAccounts row (lookup(table, id)), the live adapter's own paper
    flag, and the broker process's live_broker_paper. Any error refuses.

    The instance is the BROKER PROCESS's own instance_id, never the one the
    tick's config carries: a document can store an instance_id, and the
    dispatcher does not overwrite it. The live adapter, when it says which
    instance it trades for, must agree."""
    iid = str(getattr(broker_module, "instance_id", "") or "").strip() if broker_module is not None else ""
    if not iid:
        return "the broker process has no instance_id"
    adapter_iid = getattr(portfolio_emulator, "_instance_id", None)
    if adapter_iid is not None and str(adapter_iid).strip() != iid:
        return "the live adapter trades for instance %r, not %r" % (adapter_iid, iid)
    try:
        instance = lookup("Instances", iid) if iid else None
        bid = instance.get("brokerage_id") if isinstance(instance, dict) else None
        brokerage = lookup("BrokerageAccounts", bid) if isinstance(bid, str) and bid else None
    except Exception as exc:  # noqa: BLE001 - any failure is a refusal
        return "the brokerage lookup failed (%s)" % type(exc).__name__
    return paper_account_refusal(
        instance, brokerage, instance_id=iid,
        adapter_paper=getattr(portfolio_emulator, "_paper", None),
        broker_paper=getattr(broker_module, "live_broker_paper", None) if broker_module is not None else None,
    )


def min_equity_refusal(cfg, nav) -> str:
    floor = max(0.0, _f(cfg, "live_min_equity_usd"))
    if floor > 0 and float(nav or 0.0) < floor:
        return ("equity $%s is below live_min_equity_usd $%s (the Reg T margin-account "
                "minimum by default)" % (format(float(nav or 0.0), ",.0f"), format(floor, ",.0f")))
    return ""


# ── same-day orders in the intraday legs ──────────────────────────────────

def order_ceiling(cfg) -> int:
    """live_max_orders_per_symbol_day, or 0 (no exemption) when malformed or
    below 2 (an entry needs room for its exit)."""
    raw = (cfg or {}).get("live_max_orders_per_symbol_day", DEFAULTS["live_max_orders_per_symbol_day"])
    if isinstance(raw, bool):
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if value >= 2 and value == raw else 0


def same_day_order_gate(cfg, symbol, side, *, counts):
    """None unless symbol is one of the lane's intraday legs. Otherwise
    (allowed, entry_sequence, why) for one more order of side today.

    The broker's restart guard sends one order per side per symbol per day;
    for these legs this replaces it. A SELL is always allowed: refusing an
    exit would hold TQQQ/SQQQ overnight, and a sell can never exceed what is
    held. A BUY is allowed while counts.orders_today_count(symbol) (today's
    orders Alpaca ACCEPTED: the adapter counts each accepted submit and
    resets to Alpaca truth on refresh) plus two (the buy and its exit) fits
    in live_max_orders_per_symbol_day. Its entry_sequence is the sells
    accepted today: a re-entry after an exit gets a fresh order identity, a
    replay of the same entry does not."""
    sym = str(symbol or "").strip().upper()
    if sym not in noise_legs(cfg):
        return None
    side = str(side or "").strip().lower()
    if side != "buy":
        return True, 0, "sell %s: exits are never capped" % sym
    ceiling = order_ceiling(cfg)
    try:
        used = int(counts.orders_today_count(sym))
        sells = int(counts.orders_today_count(sym, "sell"))
    except Exception:  # noqa: BLE001 - an unreadable count is the old guard's to judge
        return None
    if ceiling <= 0 or used + 2 > ceiling:
        return False, 0, ("buy %s refused: %d of %d orders accepted today; the last is kept "
                          "for the exit" % (sym, used, ceiling))
    return True, max(0, sells), "buy %s: order %d of %d today (entry %d)" % (sym, used + 1, ceiling, sells)


def paper_live_config(specs):
    """The merged config of the document's ENABLED strategy_lab lane that asks
    for paper live, or None."""
    for spec in specs or []:
        if not isinstance(spec, dict):
            continue
        if str(spec.get("strategy") or "").strip().lower() not in {"strategy_lab", "strategylab"}:
            continue
        merged = dict(DEFAULTS)
        merged.update(spec.get("conditions") or {})
        merged.update(spec.get("config") or {})
        if _truthy(merged.get("strategy_lab_enabled", False)) and _truthy(merged.get(LIVE_FLAG, False)):
            return merged
    return None


# ── the live tick grid ────────────────────────────────────────────────────

def _grid(cfg):
    tick = _i(cfg, "live_tick_minutes")
    offset = _i(cfg, "live_tick_offset_minutes")
    if tick not in TICK_MINUTES or not 0 <= offset < tick:
        return None
    return tick, offset


def scheduler_config(cfg):
    """The broker scheduler config (backend/scheduler.py keys) for the lane's
    live grid, or None when the grid keys are invalid (the broker then keeps
    its default grid and tick_grid_refusal refuses every decision)."""
    grid = _grid(cfg)
    if grid is None:
        return None
    tick, offset = grid
    rth_open = _t(cfg, "rth_open")
    first_et = rth_open - ((rth_open - offset) % tick)
    if first_et == rth_open:
        first_et -= tick
    open_pt = first_et + PT_FROM_ET
    close_pt = 1020          # the default 17:00 PT, unchanged
    if not 0 <= open_pt < close_pt:
        return None
    return {
        "session_tz": "America/Los_Angeles",
        "open_pt_min": open_pt,
        "close_pt_min": close_pt,
        "full_anchor_pt_min": max(390, open_pt),
        "monitor_interval_min": tick,
        "weekdays_only": True,
        "alignment_tolerance_sec": 60,
    }


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def scheduler_config_for_specs(specs):
    """scheduler_config for the document's ENABLED strategy_lab lane that asks
    for paper live, or None (every other document keeps the default grid)."""
    cfg = paper_live_config(specs)
    return scheduler_config(cfg) if cfg is not None else None


def tick_grid_refusal(cfg, minute) -> str:
    grid = _grid(cfg)
    if grid is None:
        return ("live_tick_minutes %r / live_tick_offset_minutes %r is not a valid grid "
                "(minutes 1, 3 or 5; offset below it)"
                % ((cfg or {}).get("live_tick_minutes"), (cfg or {}).get("live_tick_offset_minutes")))
    tick, offset = grid
    if int(minute) % tick != offset:
        return ("this tick (%s ET) is off the lane's %d-minute grid (+%d): the broker is not "
                "running the lane's live schedule" % (fmt_hhmm(minute), tick, offset))
    return ""


# ── bars ──────────────────────────────────────────────────────────────────

def signal_symbols(cfg) -> list:
    """The symbols whose bars the decisions read (not just price)."""
    out = set()
    specs = [s.cfg for s in blend_config(cfg).sleeves] if mode_of(cfg) == "blend" else [cfg]
    for c in specs:
        m = mode_of(c)
        if m == "noise_momentum":
            out.add(_s(c, "noise_signal_symbol"))
        elif m == "ibs_overlay":
            out.add(_s(c, "ibs_signal_symbol"))
        elif m in ("calendar_overlay", "trend_sleeve"):
            out.add(_s(c, "calendar_symbol"))
            if m == "trend_sleeve":
                for raw in (c.get("trend_sleeves") or []):
                    if isinstance(raw, dict):
                        out.add(str(raw.get("signal_symbol") or raw.get("symbol") or "").strip().upper())
    regime = blend_config(cfg).regime if mode_of(cfg) == "blend" else None
    if regime is not None:
        out.add(regime.symbol)
    return sorted(s for s in out if s)


def fetch_live_bars(cfg, now_utc, fetch, symbols=None):
    """({symbol: [raw Alpaca 15-minute bars]}, "") or (None, why).

    fetch(symbols, start, end) is the broker's fetch_alpaca_historical_bars
    bound to the tick's data credentials, timeframe 15Min, no bar cache (a
    cached chunk would freeze today's bars). Only bars that have CLOSED are
    ever read by the rules (strategy_lab.rth_sessions), so the bar still
    forming is harmless."""
    symbols = sorted(set(symbols or strategy_lab_universe(cfg)))
    if not symbols:
        return None, "the lane has no symbols"
    days = max(5, _i(cfg, "live_bar_lookback_days"))
    try:
        raw = fetch(symbols, now_utc - timedelta(days=days), now_utc)
    except Exception as exc:  # noqa: BLE001
        return None, "the 15-minute bar fetch failed (%s: %s)" % (type(exc).__name__, exc)
    if not isinstance(raw, dict):
        return None, "the 15-minute bar fetch returned nothing"
    data = {s: [b for b in (raw.get(s) or []) if isinstance(b, dict)] for s in symbols}
    missing = [s for s in signal_symbols(cfg) if not data.get(s)]
    if missing:
        return None, "no 15-minute bars for %s" % ", ".join(missing)
    return data, ""


# ── the intraday legs ─────────────────────────────────────────────────────

def noise_configs(cfg) -> list:
    """(sleeve key or None, config) of every noise_momentum sleeve."""
    if mode_of(cfg) == "blend":
        return [(s.key, s.cfg) for s in blend_config(cfg).sleeves if s.mode == "noise_momentum"]
    return [(None, cfg)] if mode_of(cfg) == "noise_momentum" else []


def _legs_of(c) -> set:
    core = _s(c, "noise_core_symbol")
    return {_s(c, "noise_long_symbol"), _s(c, "noise_short_symbol")} - {"", core}


def noise_legs(cfg) -> set:
    out = set()
    for _, c in noise_configs(cfg):
        out |= _legs_of(c)
    return out


def flatten_minute(cfg, day):
    """The earliest noise flatten minute of the session, clamped to the last
    bar before an early close; None without a noise sleeve."""
    mins = [min(_t(c, "noise_flatten_time"), session_close_minute(day, c) - BAR_MINUTES)
            for _, c in noise_configs(cfg)]
    return min(mins) if mins else None


def stray_noise_legs(cfg, held_quantities, day, minute, known=None):
    """([intraday legs to sell now], why). held_quantities: {symbol: shares},
    by quantity so an unpriced leg, or one held at NAV <= 0, still counts.
    known: the legs some noise sleeve's state says it holds, or None when the
    mode keeps no such state."""
    legs = noise_legs(cfg)
    qty = {}
    for s, q in (held_quantities or {}).items():
        try:
            qty[str(s).strip().upper()] = float(q or 0.0)
        except (TypeError, ValueError):
            continue
    held = sorted(s for s in legs if qty.get(s, 0.0) > 0)
    if not held:
        return [], ""
    flat = flatten_minute(cfg, day)
    if flat is not None and minute >= flat:
        return held, "flat by the close: %s held at %s" % (", ".join(held), fmt_hhmm(minute))
    first = min(_t(c, "noise_first_decision") for _, c in noise_configs(cfg))
    if minute < first:
        return held, ("%s held before the session's first decision (%s): left over from a "
                      "previous session" % (", ".join(held), fmt_hhmm(first)))
    if known is not None:
        unknown = [s for s in held if s not in known]
        if unknown:
            return unknown, ("%s held but in no noise sleeve's book (state lost after a "
                             "restart?)" % ", ".join(unknown))
    return [], ""


def blend_known_noise_legs(cfg, blend_state):
    """The noise legs a blend's sleeve state says are held, or None for a
    single mode (which keeps no book)."""
    if mode_of(cfg) != "blend":
        return None
    recs = (blend_state or {}).get("sleeves") if isinstance(blend_state, dict) else None
    recs = recs if isinstance(recs, dict) else {}
    out = set()
    for key, c in noise_configs(cfg):
        rec = recs.get(key) if isinstance(recs.get(key), dict) else {}
        book = rec.get("targets") if isinstance(rec.get("targets"), dict) else {}
        out |= {s for s, w in book.items() if s in _legs_of(c) and float(w or 0.0) > 0}
    return out


def forget_noise_legs(cfg, blend_state, legs):
    """After a forced flatten, the noise sleeves' books no longer hold legs."""
    if mode_of(cfg) != "blend" or not isinstance(blend_state, dict):
        return blend_state
    recs = blend_state.get("sleeves")
    if not isinstance(recs, dict):
        return blend_state
    for key, _ in noise_configs(cfg):
        rec = recs.get(key)
        if isinstance(rec, dict) and isinstance(rec.get("targets"), dict):
            rec["targets"] = {s: w for s, w in rec["targets"].items() if s not in set(legs)}
    return blend_state


def booked_symbols(blend_state) -> set:
    """Every symbol in some sleeve's current book."""
    recs = (blend_state or {}).get("sleeves") if isinstance(blend_state, dict) else None
    out = set()
    for rec in (recs.values() if isinstance(recs, dict) else []):
        if isinstance(rec, dict) and isinstance(rec.get("targets"), dict):
            out |= {str(s) for s in rec["targets"]}
    return out


def cold_state_filter(cfg, seen):
    """A held-weights filter for the live blend. A lane symbol no sleeve has
    ever booked (seen: every symbol a sleeve's book has held, kept in the
    live state) is hidden from blend_step, so a cold cache after a restart
    does not sell the IBS core as "held but wanted by no sleeve". A symbol a
    sleeve once booked stays visible, so a leg a sleeve dropped is still sold
    by that rule. The intraday legs are never hidden (stray_noise_legs
    flattens those)."""
    keep = set(seen or ()) | noise_legs(cfg)
    universe = set(strategy_lab_universe(cfg))

    def apply(held_weights):
        return {s: w for s, w in (held_weights or {}).items() if s not in universe or s in keep}
    return apply


# ── decisions wait for their bar ──────────────────────────────────────────

def _primary(c):
    m = mode_of(c)
    if m == "noise_momentum":
        return _s(c, "noise_signal_symbol")
    if m == "ibs_overlay":
        return _s(c, "ibs_signal_symbol")
    return _s(c, "calendar_symbol")


def unready_slots(cfg, data, now_utc, minute, done):
    """Slot keys due now whose signal bar (the one ending at the slot minute)
    Alpaca has not published yet, while a later tick inside the slot can still
    act on it. done(sleeve_key_or_None) -> the last slot key acted on."""
    grid = _grid(cfg)
    tick = grid[0] if grid else 5
    specs = ([(s.key, s.cfg) for s in blend_config(cfg).sleeves] if mode_of(cfg) == "blend"
             else [(None, cfg)])
    out = []
    for key, c in specs:
        slot = decision_slot(c, data, now_utc)
        if slot.key is None or slot.key == done(key):
            continue
        if minute + tick >= slot.minute + slot.interval_min:
            continue          # the last tick inside the slot: decide on what is there
        sessions = rth_sessions(bars_for(data, _primary(c)), now_utc, c, max_sessions=1,
                                interval_s=slot.interval_min * 60)
        if not sessions or sessions[-1].day != slot.day or sessions[-1].bar_ending(slot.minute) is None:
            out.append(slot.key)
    return out


# ── funding: hold a starved buy, retry it ─────────────────────────────────

def _px(prices, sym):
    try:
        value = float((prices or {}).get(sym) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def pending_deadline(cfg, sym, day) -> int:
    """The last minute a held buy of sym may still be sent today."""
    close = session_close_minute(day, cfg) - PENDING_CLOSE_MARGIN_MIN
    if sym in noise_legs(cfg):
        flat = flatten_minute(cfg, day)
        if flat is not None:
            return min(close, flat)
    return close


def hold_starved_buys(decisions, sizes, *, positions, prices, nav, cash, cfg, day):
    """While a sell is going out this tick, a buy the cash on hand cannot cover
    is held: (decisions, sizes, {sym: pending entry}). A buy the cash covers by
    at least live_min_buy_fill_fraction is sent at what the cash covers. With
    no sell in the tick nothing is held (the broker clips to cash)."""
    decisions, sizes = dict(decisions or {}), dict(sizes or {})
    held_out = {}
    if nav <= 0 or not any(d == -1 for d in decisions.values()):
        return decisions, sizes, held_out
    haircut = max(0.0, min(0.5, _f(cfg, "cost_haircut_pct")))
    min_fill = max(0.0, min(1.0, _f(cfg, "live_min_buy_fill_fraction")))
    min_usd = max(0.0, _f(cfg, "min_order_usd"))
    budget = max(0.0, float(cash or 0.0)) * (1.0 - haircut)
    qty = {str(s).strip().upper(): float(q or 0.0) for s, q in (positions or {}).items()}
    buys = sorted((s for s, d in decisions.items() if d == 1),
                  key=lambda s: (-float((sizes.get(s) or {}).get("buy_cash") or 0.0), s))
    for sym in buys:
        want = float((sizes.get(sym) or {}).get("buy_cash") or 0.0)
        if want <= budget + 1e-6:
            budget -= want
            continue
        if budget >= max(min_usd, min_fill * want):
            sizes[sym] = {**(sizes.get(sym) or {}), "buy_cash": round(budget, 2)}
            budget = 0.0
            continue
        held_value = qty.get(sym, 0.0) * _px(prices, sym)
        held_out[sym] = {"weight": round((held_value + want) / nav, Q), "day": day.isoformat(),
                         "until": pending_deadline(cfg, sym, day)}
        del decisions[sym]
        sizes.pop(sym, None)
    return decisions, sizes, held_out


def retry_pending(pending, *, day, minute, positions, prices, nav, cash, cfg,
                  selling, buy_count=None):
    """Re-send held buys: (decisions, sizes, pending left, notes). An entry is
    dropped once the account holds its weight, once the broker shows a buy of
    the symbol sent after the entry was held (buy_count(sym) above the entry's
    buys_before), or at its deadline. While a sell is going out (selling) or
    the cash cannot cover live_min_buy_fill_fraction of it, it waits."""
    decisions, sizes, left, notes = {}, {}, {}, []
    if nav <= 0:
        return decisions, sizes, dict(pending or {}), notes
    haircut = max(0.0, min(0.5, _f(cfg, "cost_haircut_pct")))
    min_fill = max(0.0, min(1.0, _f(cfg, "live_min_buy_fill_fraction")))
    min_usd = max(0.0, _f(cfg, "min_order_usd"))
    budget = max(0.0, float(cash or 0.0)) * (1.0 - haircut)
    qty = {str(s).strip().upper(): float(q or 0.0) for s, q in (positions or {}).items()}
    for sym in sorted(pending or {}, key=lambda s: (-float((pending[s] or {}).get("weight") or 0.0), s)):
        entry = pending[sym] if isinstance(pending[sym], dict) else {}
        if entry.get("day") != day.isoformat() or minute > int(entry.get("until") or 0):
            notes.append("held buy %s expired unsent" % sym)
            continue
        if buy_count is not None and buy_count(sym) > int(entry.get("buys_before") or 0):
            notes.append("held buy %s: sent" % sym)
            continue
        px = _px(prices, sym)
        want = float(entry.get("weight") or 0.0) * nav - qty.get(sym, 0.0) * px
        if px <= 0 or want < max(min_usd, 0.01):
            continue          # filled (or unpriceable: nothing to size)
        if selling:
            left[sym] = entry
            continue
        send = min(want, budget)
        if send < max(min_usd, min_fill * want):
            left[sym] = entry
            notes.append("held buy %s waits: $%s of $%s covered" % (sym, format(send, ",.0f"), format(want, ",.0f")))
            continue
        decisions[sym] = 1
        sizes[sym] = {"buy_cash": round(send, 2)}
        budget -= send
        left[sym] = entry      # kept until the broker shows the order (ordered_today)
        notes.append("retrying held buy %s $%s" % (sym, format(send, ",.0f")))
    return decisions, sizes, left, notes


# ── the live log ──────────────────────────────────────────────────────────

def slot_summary(row, had_orders=False) -> str:
    """The line a decision slot that sends nothing leaves in the live log, so a
    quiet slot is explained: "12:30 slot: no trade (FLAT QQQ px ... band
    [...]; nothing to change)". row: the lane's decision row for the slot
    (slot key, notes, refused). had_orders: the slot asked for orders that the
    live guards then dropped or held (their own notes say why)."""
    row = row if isinstance(row, dict) else {}
    key = str(row.get("slot") or "")
    times = sorted(set(re.findall(r"\b\d{2}:\d{2}\b", key)))
    label = ("%s slot" % ", ".join(times)) if times else ("slot %s" % (key or "?"))
    refused = str(row.get("refused") or "")
    notes = row.get("notes") if isinstance(row.get("notes"), list) else []
    why = " | ".join(str(x) for x in [refused, *notes] if x)
    if not refused:
        tail = "its orders were not sent" if had_orders else "nothing to change"
        why = "%s; %s" % (why, tail) if why else tail
    return "%s: no trade (%s)" % (label, why)


_NUMBERS = re.compile(r"\d+(?:[.,:]\d+)*")


def log_signature(day, slot, notes, decisions) -> str:
    """What a live tick's log line says, without the numbers that move every
    tick (the clock, prices, dollars), or "" when the tick has nothing to say.
    The line is logged only when this differs from the last logged one, so a
    state that lasts several ticks (a leg still to flatten, a held buy still
    waiting for its cash) is logged once per decision slot, not every five
    minutes. slot: the last slot key the lane acted on; a new slot logs a
    lasting state once more."""
    if not notes and not decisions:
        return ""
    said = [_NUMBERS.sub("#", str(n)) for n in (notes or [])]
    orders = ["%s %s" % (s, "BUY" if d == 1 else "SELL") for s, d in sorted((decisions or {}).items())]
    return " | ".join([str(day or ""), str(slot or "")] + said + orders)
