"""Strategy VWAP Cross: the pure rule, no broker, no I/O, no clock reads.

The claim under test (2026-12-04): a third-party QQQ options scalping bot,
reverse-engineered from its posted trades. Its rules, as far as they could be
recovered:

  1. Signal QQQ, 1-minute bars (Alpaca IEX). At each minute close, a close
     that crosses ABOVE the session VWAP or the 50-period EMA of 1-minute
     closes (previous close <= line, this close > line) goes long (buys a
     call); a close that crosses BELOW either line goes short (buys a put).
     Session VWAP = cumulative typical price (h+l+c)/3 x volume from 09:30 ET,
     reset daily. EMA50 runs continuously over regular-hours 1-minute closes
     across days.
  2. Enters about 1 s after the minute close, one position at a time, entries
     between 09:31 and 15:45 ET.
  3. Size: contracts = 14.5 / ATR, ATR = mean(high - low) of the last 14
     one-minute bars, i.e. a roughly fixed dollar risk (~$1,000) per stop.
  4. Exit, checked continuously: take profit after a 0.5 x ATR(entry) move in
     its favour, stop after 2 x ATR against. Flat by the close.
  5. Per-day profit and loss brakes (it stops for the day), thresholds
     unknown.

The engine has no option pricing and no shorting. A long signal is held as a
leveraged long ETF (long_symbol, default TQQQ) and a short signal as an
inverse ETF (short_symbol, default SQQQ). The signal, the ATR and the exit
levels are always the SIGNAL symbol's (QQQ's), never the ETF's. Size:

    notional = risk_per_trade_usd / (sl_atr_mult x ATR / price x leverage)

so a stop costs about risk_per_trade_usd, capped at max_position_pct of NAV.

Choices the recovered rules leave open, made here:
  * A bar that crosses one line up and the other down is no signal.
  * The VWAP line restarts each session, so the first regular-hours bar of a
    day cannot cross it (there is no previous VWAP); it can cross the EMA.
  * A cross while a position is open, or while an order is in flight, is
    ignored (one position at a time, no reversal), and a signal bar is used
    at most once.
  * Exits are triggered by the bar's high/low (exit_on_bar_extremes), the
    nearest a 1-minute bar gets to "checked continuously". A bar that touches
    both levels is a stop (the pessimistic order).
  * Brakes compare NAV against the NAV at the day's first step, so they count
    costs and any open position. A tripped brake blocks new entries for the
    rest of the day; an open position still runs to its TP, stop or flatten.
  * On a 13:00 early close the last entry and the flatten move three hours
    earlier (12:45 / 12:55).

Engine fidelity gaps (docs/superpowers/research/2026-12-04-vwap-cross/
README.md): ETF proxy instead of options; exits evaluated once per bar, not
per tick; fills at the close of the bar AFTER the decision bar (one minute
after the bot); VWAP from Alpaca bar volume, with a TIME-weighted fallback
(mean typical price) for a session whose bars carry no volume; an ATR range
of abs(close - previous close) for a bar with no usable high/low.
"""
from __future__ import annotations

import math
from datetime import date

from strategy_lab import NY, as_utc, ny_clock, nyse_early_close, parse_hhmm

Q = 10  # rounding places for byte-stable weights and levels

BAR_SECONDS = 60
RTH_OPEN_MIN = 9 * 60 + 30
RTH_CLOSE_MIN = 16 * 60
EARLY_CLOSE_MIN = 13 * 60
#: Bars read on the first call. The engine hands over the whole warm-up
#: history (90 calendar days of 1-minute bars) on every step; about four
#: sessions, extended hours included, is plenty to seed an EMA50 and ATR14.
SEED_BARS = 4000
#: An entry may only come from a bar that closed within this many seconds of
#: the step: a cross is a one-minute event, not a standing state.
FRESH_SECONDS = 2 * BAR_SECONDS

DEFAULTS = {
    "strategy_vwap_cross_enabled": False,
    "signal_symbol": "QQQ",
    "long_symbol": "TQQQ",
    "short_symbol": "SQQQ",
    # Daily leverage of the ETF legs (TQQQ / SQQQ are 3x). Used for sizing.
    "leverage": 3.0,
    "use_vwap": True,
    "use_ema": True,
    "ema_period": 50,
    "atr_period": 14,
    "tp_atr_mult": 0.5,
    "sl_atr_mult": 2.0,
    # True: a TP or stop is hit when the bar's high/low reaches it. False: only
    # when the bar's close does.
    "exit_on_bar_extremes": True,
    "risk_per_trade_usd": 1000.0,
    # Hard cap on the leg as a share of NAV. The engine has no margin, so
    # anything above 1.0 is treated as 1.0.
    "max_position_pct": 1.0,
    "entry_start_et": "09:31",
    "entry_end_et": "15:45",
    "flatten_et": "15:55",
    # Dollars of day P&L (NAV now minus NAV at the day's first step) that stop
    # new entries for the day. null = off. The bot's thresholds are unknown.
    "daily_profit_brake_usd": None,
    "daily_loss_brake_usd": None,
    # -- order plumbing (read by strategy_x.targets_to_orders) --
    "core_band_pct": 0.01,
    "min_order_usd": 25.0,
    "cost_haircut_pct": 0.006,
    # One leg can be the whole book; the broker's 15% single-position failsafe
    # would trim that buy. Honoured only with BOTH keys in the document.
    "broker_max_single_position_pct": 1.0,
    "honour_single_position_cap": True,
}


# -- config -------------------------------------------------------------------

def _f(cfg, key) -> float:
    """Float from config; anything unparseable or non-finite -> DEFAULTS[key]."""
    fallback = DEFAULTS[key]
    try:
        value = float((cfg or {}).get(key, fallback))
    except (TypeError, ValueError):
        return float(fallback)
    return value if math.isfinite(value) else float(fallback)


def _pos(cfg, key) -> float:
    """A strictly positive float, else DEFAULTS[key]."""
    value = _f(cfg, key)
    return value if value > 0 else float(DEFAULTS[key])


def _i(cfg, key, minimum=1) -> int:
    """An int >= minimum, else DEFAULTS[key]."""
    try:
        value = int(float((cfg or {}).get(key, DEFAULTS[key])))
    except (TypeError, ValueError):
        return int(DEFAULTS[key])
    return value if value >= minimum else int(DEFAULTS[key])


def _b(cfg, key) -> bool:
    value = (cfg or {}).get(key, DEFAULTS[key])
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _hhmm(cfg, key) -> int:
    return parse_hhmm((cfg or {}).get(key, DEFAULTS[key]), DEFAULTS[key])


def brake_usd(cfg, key):
    """A brake threshold in dollars, or None (off). null, a missing key, a
    non-number, zero or a negative value all mean off."""
    value = (cfg or {}).get(key, DEFAULTS[key])
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return amount if math.isfinite(amount) and amount > 0 else None


def lane_symbols(cfg) -> tuple:
    """(signal, long, short), upper-cased; an empty value takes its default."""
    out = []
    for key in ("signal_symbol", "long_symbol", "short_symbol"):
        symbol = str((cfg or {}).get(key) or "").strip().upper()
        out.append(symbol or DEFAULTS[key])
    return tuple(out)


def symbols_refusal(cfg) -> str:
    """Why the configured symbols cannot be traded, or ""."""
    _, long_symbol, short_symbol = lane_symbols(cfg)
    if long_symbol == short_symbol:
        return "long_symbol and short_symbol are the same (%s)" % long_symbol
    return ""


def strategy_vwap_cross_universe(cfg) -> list:
    """Every symbol the lane needs bars for, sorted. The instance must list
    them all as stocks: broker.py has no universe hook for this lane."""
    return sorted(set(lane_symbols(cfg)))


# -- session clock ------------------------------------------------------------

def session_close_min(day) -> int:
    """NY minute of the regular-hours close of session 'day' (a date)."""
    return EARLY_CLOSE_MIN if nyse_early_close(day) else RTH_CLOSE_MIN


def session_times(day, cfg) -> tuple:
    """(first entry, last entry, flatten) as NY minutes for session 'day'.

    On a 13:00 early close the last entry and the flatten move earlier by the
    three hours the session lost (15:45 -> 12:45, 15:55 -> 12:55)."""
    shift = RTH_CLOSE_MIN - session_close_min(day)
    return (_hhmm(cfg, "entry_start_et"),
            _hhmm(cfg, "entry_end_et") - shift,
            _hhmm(cfg, "flatten_et") - shift)


# -- bars ---------------------------------------------------------------------

def _num(raw, *keys):
    for key in keys:
        try:
            value = float(raw.get(key))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            return value
    return None


def _stamp(raw):
    if not isinstance(raw, dict):
        return None
    return as_utc(raw.get("t") or raw.get("timestamp"))


def rth_bar(raw, ts=None):
    """One raw Alpaca 1-minute bar as a regular-hours bar, or None.

    Alpaca stamps a bar at its OPEN. Pre-market, after-hours, weekend bars and
    bars after a 13:00 early close are dropped, as is a bar with no positive
    close. A bar with no usable high/low keeps h = l = None (close-only)."""
    ts = ts if ts is not None else _stamp(raw)
    if ts is None:
        return None
    local = ts.astimezone(NY)
    day = local.date()
    start = local.hour * 60 + local.minute
    minutes = BAR_SECONDS // 60
    if day.weekday() >= 5 or start < RTH_OPEN_MIN \
            or start + minutes > session_close_min(day):
        return None
    close = _num(raw, "c", "close")
    if close is None or close <= 0:
        return None
    high, low = _num(raw, "h", "high"), _num(raw, "l", "low")
    if high is None or low is None or low <= 0 or high < low:
        high = low = None
    else:
        high, low = max(high, close), min(low, close)
    volume = _num(raw, "v", "volume")
    epoch = int(ts.timestamp())
    return {"ts": epoch, "end": epoch + BAR_SECONDS, "day": day.isoformat(),
            "end_min": start + minutes, "h": high, "l": low, "c": close,
            "v": volume if volume and volume > 0 else 0.0}


def new_closed_bars(raw_bars, last_seen, now, seed=SEED_BARS) -> tuple:
    """(regular-hours bars that closed since the last call, oldest first,
    the newest stamp examined).

    THE point-in-time boundary of this lane. A bar stamped t covers
    [t, t + 1 min): it is visible at 'now' only when t + 1 min <= now, so
    every trade in it printed strictly before the decision instant. A bar
    still forming is skipped and read on a later call. 'last_seen' (epoch
    seconds) is the newest bar examined on an earlier call, regular-hours or
    not; the walk goes backwards from the end of the list and stops there, so
    a call costs the new bars only. The first call reads at most 'seed'."""
    cutoff = as_utc(now)
    if cutoff is None or not raw_bars:
        return [], last_seen
    now_s = cutoff.timestamp()
    picked, newest = [], last_seen
    for raw in reversed(raw_bars):
        ts = _stamp(raw)
        if ts is None:
            continue
        epoch = int(ts.timestamp())
        if last_seen is not None and epoch <= last_seen:
            break
        if epoch + BAR_SECONDS > now_s:
            continue
        if newest is None or epoch > newest:
            newest = epoch
        picked.append((raw, ts))
        if last_seen is None and len(picked) >= seed:
            break
    bars = [b for b in (rth_bar(raw, ts) for raw, ts in reversed(picked))
            if b is not None]
    bars.sort(key=lambda b: b["ts"])
    return bars, newest


# -- indicators ---------------------------------------------------------------

def new_indicators() -> dict:
    """Indicator state; plain JSON so the engine can persist it."""
    return {
        "last_seen": None,        # newest bar stamp examined (any session)
        "session": None,          # NY date of the VWAP's session
        "pv": 0.0, "vol": 0.0,    # volume-weighted VWAP accumulators
        "tp_sum": 0.0, "n": 0,    # time-weighted fallback accumulators
        "vwap": None, "vwap_source": None,
        "ema": None, "ema_n": 0,
        "ranges": [], "atr": None,
        "close": None, "bar_ts": None, "bar_end": None, "bar_day": None,
        "bar_end_min": None,
        "prev_close": None, "prev_vwap": None, "prev_ema": None,
    }


def ema_ready(ind, cfg) -> bool:
    return int(ind.get("ema_n") or 0) >= _i(cfg, "ema_period", minimum=2)


def update_indicators(ind, bar, cfg) -> dict:
    """Fold one regular-hours bar into the indicators. Mutates and returns
    'ind'. The prev_* fields keep each line's value at the PREVIOUS bar, so a
    cross compares like with like.

    VWAP: cumulative typical price (h+l+c)/3 x volume since the session's
    first regular-hours bar. While the session's bars have carried no volume
    it is the TIME-weighted mean of the typical price instead (vwap_source
    "time"). A close-only bar's typical price is its close.
    EMA: alpha = 2 / (period + 1), seeded with the first close, continuous
    across sessions; it is a line only once 'ema_period' closes are folded.
    ATR: mean of the last 'atr_period' ranges, high - low, or for a bar with
    no usable high/low abs(close - previous close) (close-only fallback)."""
    period = _i(cfg, "ema_period", minimum=2)
    atr_n = _i(cfg, "atr_period", minimum=1)
    close, high, low = bar["c"], bar["h"], bar["l"]

    prev_close = ind["close"]
    prev_vwap = ind["vwap"]
    prev_ema = ind["ema"] if ema_ready(ind, cfg) else None

    if ind["session"] != bar["day"]:
        ind.update(session=bar["day"], pv=0.0, vol=0.0, tp_sum=0.0, n=0)
        prev_vwap = None
    typical = (high + low + close) / 3.0 if high is not None else close
    ind["pv"] += typical * bar["v"]
    ind["vol"] += bar["v"]
    ind["tp_sum"] += typical
    ind["n"] += 1
    if ind["vol"] > 0:
        ind["vwap"], ind["vwap_source"] = ind["pv"] / ind["vol"], "volume"
    else:
        ind["vwap"], ind["vwap_source"] = ind["tp_sum"] / ind["n"], "time"

    if ind["ema"] is None:
        ind["ema"] = close
    else:
        ind["ema"] += 2.0 / (period + 1.0) * (close - ind["ema"])
    ind["ema_n"] = int(ind["ema_n"] or 0) + 1

    if high is not None:
        rng = high - low
    elif prev_close is not None:
        rng = abs(close - prev_close)
    else:
        rng = None
    if rng is not None:
        ind["ranges"] = (list(ind["ranges"]) + [rng])[-atr_n:]
    ind["atr"] = (sum(ind["ranges"]) / atr_n
                  if len(ind["ranges"]) >= atr_n else None)

    ind.update(prev_close=prev_close, prev_vwap=prev_vwap, prev_ema=prev_ema,
               close=close, bar_ts=bar["ts"], bar_end=bar["end"],
               bar_day=bar["day"], bar_end_min=bar["end_min"])
    return ind


# -- signal -------------------------------------------------------------------

def cross_direction(prev_close, close, prev_line, line) -> int:
    """+1 when the close crosses above the line (prev <= line, now > line),
    -1 when it crosses below (prev >= line, now < line), else 0."""
    if None in (prev_close, close, prev_line, line):
        return 0
    if prev_close <= prev_line and close > line:
        return 1
    if prev_close >= prev_line and close < line:
        return -1
    return 0


def line_crosses(ind, cfg) -> dict:
    """{line: direction} for each enabled line on the latest bar."""
    out = {}
    if _b(cfg, "use_vwap"):
        out["vwap"] = cross_direction(ind["prev_close"], ind["close"],
                                      ind["prev_vwap"], ind["vwap"])
    if _b(cfg, "use_ema"):
        ema = ind["ema"] if ema_ready(ind, cfg) else None
        out["ema"] = cross_direction(ind["prev_close"], ind["close"],
                                     ind["prev_ema"], ema)
    return out


def entry_signal(ind, cfg) -> int:
    """+1 long / -1 short / 0. Either line crossing is enough; two lines
    crossing in opposite directions on one bar is no signal."""
    votes = {d for d in line_crosses(ind, cfg).values() if d}
    return votes.pop() if len(votes) == 1 else 0


# -- sizing -------------------------------------------------------------------

def position_notional(price, atr, cfg) -> float:
    """Dollars of the ETF leg so that a stop (sl_atr_mult x ATR on the signal
    symbol, times the leg's leverage) loses risk_per_trade_usd."""
    try:
        price, atr = float(price), float(atr)
    except (TypeError, ValueError):
        return 0.0
    if not (math.isfinite(price) and math.isfinite(atr)) or price <= 0 or atr <= 0:
        return 0.0
    stop_move = _pos(cfg, "sl_atr_mult") * atr / price * _pos(cfg, "leverage")
    return _pos(cfg, "risk_per_trade_usd") / stop_move


def position_weight(nav, price, atr, cfg) -> float:
    """The leg as a share of NAV: the risk-based notional, capped at
    max_position_pct (itself capped at 1.0: the engine has no margin)."""
    try:
        nav = float(nav)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(nav) or nav <= 0:
        return 0.0
    cap = max(0.0, min(1.0, _f(cfg, "max_position_pct")))
    return round(min(cap, position_notional(price, atr, cfg) / nav), Q)


# -- trades and exits ---------------------------------------------------------

def open_trade(side, ind, weight, symbol, cfg) -> dict:
    """A trade record for an entry on the latest bar. The levels hang off the
    signal bar's close (the bot entered ~1 s after it) and ATR(entry)."""
    ref, atr = ind["close"], ind["atr"]
    return {
        "side": side, "symbol": symbol, "day": ind["bar_day"],
        "signal_ts": ind["bar_ts"], "ref": ref, "atr": atr,
        "tp": round(ref + side * _pos(cfg, "tp_atr_mult") * atr, Q),
        "sl": round(ref - side * _pos(cfg, "sl_atr_mult") * atr, Q),
        "weight": weight, "phase": "entering",
        "exit_reason": None, "exit_ts": None,
    }


def exit_trigger(trade, bar, cfg):
    """"stop", "take_profit" or None for one bar after the signal bar. With
    exit_on_bar_extremes the bar's high/low decides (a close-only bar falls
    back to its close); a bar that reaches both levels is a stop."""
    extremes = _b(cfg, "exit_on_bar_extremes") and bar["h"] is not None
    high = bar["h"] if extremes else bar["c"]
    low = bar["l"] if extremes else bar["c"]
    if trade["side"] > 0:
        if low <= trade["sl"]:
            return "stop"
        if high >= trade["tp"]:
            return "take_profit"
    else:
        if high >= trade["sl"]:
            return "stop"
        if low <= trade["tp"]:
            return "take_profit"
    return None


def brake_reason(day_pnl, cfg):
    """"profit_brake" / "loss_brake" / None for the day's P&L in dollars."""
    profit = brake_usd(cfg, "daily_profit_brake_usd")
    loss = brake_usd(cfg, "daily_loss_brake_usd")
    if profit is not None and day_pnl >= profit:
        return "profit_brake"
    if loss is not None and day_pnl <= -loss:
        return "loss_brake"
    return None


# -- the state machine --------------------------------------------------------

def new_state() -> dict:
    return {"ind": new_indicators(), "trade": None, "day": None,
            "last_signal_ts": None, "stats": {}}


def _count(state, key, n=1):
    stats = state.setdefault("stats", {})
    stats[key] = int(stats.get(key, 0)) + n


def _none(why) -> dict:
    return {"kind": "none", "reason": why}


def step(state, bars, now, book, nav, cfg) -> dict:
    """Advance the lane one engine step. Mutates 'state'.

    'bars': the signal symbol's regular-hours bars that closed since the last
    step (new_closed_bars). 'book': {"long": qty, "short": qty, "pending":
    bool} for the lane's two legs, pending meaning an order on either is
    still waiting to fill. 'nav': account value now.

    Returns {"kind": "none" | "enter" | "exit", "reason": str, ...}; an enter
    also carries side (+1/-1), symbol and weight (share of NAV), an exit the
    symbol of the trade it closes (None for an orphan: sell both legs).
    """
    day, minute = ny_clock(now)
    if day is None:
        return _none("no clock")
    today = day.isoformat()
    row = state.get("day")
    if not isinstance(row, dict) or row.get("date") != today:
        row = {"date": today, "start_nav": float(nav or 0.0), "brake": None}
        state["day"] = row
    ind = state["ind"]
    trade = state.get("trade")

    for bar in bars or ():
        update_indicators(ind, bar, cfg)
        if trade and not trade["exit_reason"] and bar["ts"] > trade["signal_ts"]:
            why = exit_trigger(trade, bar, cfg)
            if why:
                trade["exit_reason"], trade["exit_ts"] = why, bar["ts"]

    if row["brake"] is None and nav and row["start_nav"] > 0:
        why = brake_reason(float(nav) - row["start_nav"], cfg)
        if why:
            row["brake"] = why
            row["brake_pnl"] = round(float(nav) - row["start_nav"], 2)
            _count(state, why)

    _, _, flatten_min = session_times(day, cfg)
    if trade and not trade["exit_reason"] and (
            trade["day"] != today or minute >= flatten_min):
        trade["exit_reason"] = "flatten"

    held_long = float(book.get("long") or 0.0) > 0
    held_short = float(book.get("short") or 0.0) > 0
    if book.get("pending"):
        return _none("an order is still waiting to fill")

    if trade:
        if trade["exit_reason"]:
            if held_long or held_short:
                return {"kind": "exit", "reason": trade["exit_reason"],
                        "symbol": trade["symbol"]}
            _count(state, "exit_" + trade["exit_reason"])
            state["trade"] = None
        elif held_long or held_short:
            if held_short if trade["side"] > 0 else held_long:
                trade["exit_reason"] = "wrong_leg"
                return {"kind": "exit", "reason": "wrong_leg", "symbol": None}
            trade["phase"] = "open"
            return _none("holding")
        else:
            _count(state, "unfilled" if trade["phase"] == "entering" else "vanished")
            state["trade"] = None
    elif held_long or held_short:
        _count(state, "exit_orphan")
        return {"kind": "exit", "reason": "orphan", "symbol": None}

    return _maybe_enter(state, ind, row, now, cfg, nav)


def _maybe_enter(state, ind, row, now, cfg, nav) -> dict:
    """The entry half of step(): the book is flat and nothing is in flight."""
    if row["brake"]:
        return _none(row["brake"])
    if ind["bar_ts"] is None or ind["bar_day"] != row["date"]:
        return _none("no regular-hours bar today")
    now_s = as_utc(now).timestamp()
    if ind["bar_end"] > now_s or now_s - ind["bar_end"] > FRESH_SECONDS:
        return _none("latest bar is stale")
    if state.get("last_signal_ts") == ind["bar_ts"]:
        return _none("signal bar already used")
    start, end, flatten_min = session_times(date.fromisoformat(row["date"]), cfg)
    if not start <= ind["bar_end_min"] <= end or ind["bar_end_min"] >= flatten_min:
        return _none("outside the entry window")
    side = entry_signal(ind, cfg)
    if not side:
        return _none("no cross")
    if ind["atr"] is None:
        return _none("ATR warming up")
    weight = position_weight(nav, ind["close"], ind["atr"], cfg)
    if weight <= 0:
        return _none("size 0")
    _, long_symbol, short_symbol = lane_symbols(cfg)
    symbol = long_symbol if side > 0 else short_symbol
    state["trade"] = open_trade(side, ind, weight, symbol, cfg)
    state["last_signal_ts"] = ind["bar_ts"]
    _count(state, "entries_long" if side > 0 else "entries_short")
    lines = "+".join(k for k, d in line_crosses(ind, cfg).items() if d == side)
    return {"kind": "enter", "side": side, "symbol": symbol, "weight": weight,
            "reason": "%s_%s" % (lines, "up" if side > 0 else "down")}
