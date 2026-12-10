"""Trade detail: the round trip one Alpaca order belongs to.

GET /brokerages/{id}/trades/{order_id} (api/main.py) answers with what
build_trade_detail returns: the trade's legs, its P&L and maths, the
underlying's and the contract's price series with markers and levels, and
the bot's reasoning. The pairing and maths below are pure: every read goes
through an injected fetch object. AlpacaReads is the real one, and it only
ever sends GETs.

Options pair open-to-flat per contract, expiry, assignment and exercise
activities included. Stocks match shares first in, first out, because a held
position is trimmed and topped up and rarely goes flat. When the opening of a
trade lies beyond the lookback (365 days / 500 orders) the trade is marked
incomplete and carries no P&L rather than a guessed one.
"""
from __future__ import annotations

import re
from collections import deque
from urllib.parse import quote
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
EPS = 1e-6
LOOKBACK_DAYS = 365
LOOKBACK_ORDERS = 500
TRADING_API = "https://paper-api.alpaca.markets"
DATA_API = "https://data.alpaca.markets"

_OCC_RE = re.compile(r"^([A-Z]{1,6})(\d{6})([CP])(\d{8})$")
_ACTIVITY_KIND = {"OPEXP": "expiry", "OPASN": "assignment", "OPEXC": "exercise"}
_CLOSE_REASON = {"close": "closed", "reduce": "closed", "expiry": "expired",
                 "assignment": "assigned", "exercise": "exercised"}
_INTENT_LABEL = {"sell_to_open": "Sell to open", "buy_to_close": "Buy to close",
                 "buy_to_open": "Buy to open", "sell_to_close": "Sell to close"}
_ENDED = ("canceled", "expired", "rejected", "replaced", "done_for_day", "stopped", "suspended")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class OrderNotFound(LookupError):
    """The tapped order is not on this account."""


def _utcnow():
    return datetime.now(timezone.utc)


# ── parsing ─────────────────────────────────────────────────────────────────

def _num(value):
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _ts(value):
    """A UTC datetime from Alpaca's ISO strings (up to 9 fractional digits)."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value).strip().replace("Z", "+00:00")
    m = re.match(r"^(.*T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", s)
    if m and m.group(2):
        s = m.group(1) + m.group(2)[:7] + m.group(3)
    try:
        out = datetime.fromisoformat(s)
    except ValueError:
        return None
    return (out if out.tzinfo else out.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _r(value, places=2):
    return None if value is None else round(value + 0.0, places) + 0.0


def _pct(part, whole):
    return _r(part / whole * 100) if part is not None and whole else None


def _dollars(value):
    return "$" + format(value, ",.2f")


def _strike_text(strike):
    return "$" + (format(strike, ",.0f") if float(strike).is_integer() else format(strike, ",.2f"))


def parse_occ(symbol):
    """OCC contract symbol -> {underlying, type, strike, expiration}, or None for a ticker."""
    m = _OCC_RE.match(str(symbol or "").upper())
    if not m:
        return None
    root, ymd, cp, strike = m.groups()
    expiration = date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:]))
    return {"underlying": root, "type": "put" if cp == "P" else "call",
            "strike": int(strike) / 1000.0, "expiration": expiration.isoformat()}


def _filled(order):
    return (_num(order.get("filled_qty")) or 0.0) > EPS and _num(order.get("filled_avg_price")) is not None


def _ended_at(order):
    for field in ("canceled_at", "expired_at", "failed_at", "replaced_at"):
        if order.get(field):
            return _ts(order[field])
    if str(order.get("status") or "").lower() in _ENDED:
        return _ts(order.get("updated_at"))
    return None


# ── events ──────────────────────────────────────────────────────────────────

def _order_event(order):
    return {
        "order_id": str(order.get("id")), "source": "order",
        "side": str(order.get("side") or "").lower(),
        "qty": _num(order.get("filled_qty")) or 0.0,
        "price": _num(order.get("filled_avg_price")),
        "at": _ts(order.get("filled_at")) or _ts(order.get("updated_at")) or _ts(order.get("submitted_at")),
        "intent": str(order.get("position_intent") or "").lower(),
        "order": order,
    }


def _activity_at(activity):
    """Alpaca books expiries and assignments after the close; place them at 4 pm New York."""
    try:
        day = date.fromisoformat(str(activity.get("date") or "")[:10])
    except ValueError:
        return _ts(activity.get("created_at")) or _ts(activity.get("transaction_time"))
    return datetime.combine(day, dtime(16, 0), NY).astimezone(timezone.utc)


def _sort_events(events):
    events.sort(key=lambda e: (e["at"] or _EPOCH, e["source"] != "order"))
    return events


def _option_events(orders, activities, contract):
    events = [_order_event(o) for o in orders if _filled(o)]
    for a in activities:
        kind = str(a.get("activity_type") or "").upper()
        if kind in _ACTIVITY_KIND and str(a.get("symbol") or "").upper() == contract:
            events.append({"order_id": None, "source": kind, "side": None, "price": 0.0,
                           "qty": abs(_num(a.get("qty")) or 0.0), "at": _activity_at(a),
                           "intent": "", "order": None})
    return _sort_events(events)


def _stock_events(orders, activities, ticker):
    """Filled orders plus shares that moved through an assignment or exercise,
    booked at the strike as Alpaca books them."""
    events = [_order_event(o) for o in orders
              if _filled(o) and str(o.get("asset_class") or "us_equity") != "us_option"]
    for a in activities:
        kind = str(a.get("activity_type") or "").upper()
        occ = parse_occ(a.get("symbol"))
        if kind not in ("OPASN", "OPEXC") or not occ or occ["underlying"] != ticker:
            continue
        shares_in = (kind == "OPASN") == (occ["type"] == "put")
        events.append({"order_id": None, "source": kind, "side": "buy" if shares_in else "sell",
                       "qty": abs(_num(a.get("qty")) or 0.0) * 100, "price": occ["strike"],
                       "at": _activity_at(a), "intent": "", "order": None,
                       "contract": str(a.get("symbol")).upper(), "option_type": occ["type"]})
    return _sort_events(events)


def _signed(event):
    return event["qty"] if event["side"] == "buy" else -event["qty"]


# ── options: open-to-flat spans ─────────────────────────────────────────────

def _option_start(events, held_now, short_hint):
    """The position before the first fetched event, when the fetch was capped.

    An expiry pins the position just before it (all of it expires); otherwise
    the current position minus everything since is what was held before.
    """
    total = 0.0
    for e in events:
        if e["source"] == "OPEXP":
            return (-e["qty"] if short_hint else e["qty"]) - total
        if e["source"] == "order":
            total += _signed(e)
        else:
            total += e["qty"] if e["source"] == "OPASN" else -e["qty"]
    return held_now - total


def _option_spans(events, start):
    spans, pos, cur = [], start, None
    if abs(start) > EPS:
        cur = {"legs": [], "start": start, "peak": abs(start), "closed": False}
        spans.append(cur)
    for e in events:
        src = e["source"]
        if src == "order":
            delta = _signed(e)
        elif src == "OPEXP":
            delta = -pos
        elif src == "OPASN":
            delta = min(e["qty"], max(-pos, 0.0))
        else:
            delta = -min(e["qty"], max(pos, 0.0))
        if abs(delta) <= EPS:
            continue
        parts = [delta]
        if abs(pos) > EPS and (pos > 0) != (pos + delta > 0) and abs(pos + delta) > EPS:
            parts = [-pos, pos + delta]  # crosses zero: close, then open the rest
        for d in parts:
            if abs(pos) <= EPS:
                cur = {"legs": [], "start": 0.0, "peak": 0.0, "closed": False}
                spans.append(cur)
            before, pos = abs(pos), pos + d
            if abs(pos) <= EPS:
                pos = 0.0
            after = abs(pos)
            kind = _ACTIVITY_KIND.get(src) or (
                "open" if before <= EPS else "add" if after > before else "close" if after <= EPS else "reduce")
            role = "open" if kind in ("open", "add") else "close"
            cur["legs"].append({"event": e, "qty": abs(d), "kind": kind, "role": role})
            cur["peak"] = max(cur["peak"], after)
            if pos == 0.0:
                cur["closed"] = True
                cur = None
    return spans


def _span_bounds(span):
    ats = [leg["event"]["at"] for leg in span["legs"] if leg["event"]["at"]]
    lo = min(ats) if ats else None
    hi = max(ats) if span["closed"] and ats else None
    return lo, hi


def _span_holds(span, when):
    lo, hi = _span_bounds(span)
    return lo is not None and lo <= when and (hi is None or when <= hi)


# ── stocks: first in, first out ─────────────────────────────────────────────

def _fifo(events, start, until=None):
    """Lots and their matches. Lot -1 is what was held before the window."""
    lots, opened, matches, consumed = deque(), {}, {}, {}
    if abs(start) > EPS:
        lots.append([-1, abs(start), 1 if start > 0 else -1])
        opened[-1], consumed[-1] = abs(start), []
    for i, e in enumerate(events):
        if until is not None and e["at"] and e["at"] > until:
            break
        sign = 1 if e["side"] == "buy" else -1
        left, matches[i] = e["qty"], []
        while left > EPS and lots and lots[0][2] != sign:
            lot = lots[0]
            take = min(left, lot[1])
            matches[i].append((lot[0], take))
            consumed[lot[0]].append((i, take))
            lot[1] -= take
            left -= take
            if lot[1] <= EPS:
                lots.popleft()
        if left > EPS:
            lots.append([i, left, sign])
            opened[i], consumed[i] = left, []
    return opened, matches, consumed, lots


# ── legs and attempts ───────────────────────────────────────────────────────

def _leg_label(e, kind, is_option):
    if kind == "expiry":
        return "Expired"
    if e["source"] == "OPASN":
        return "Assigned" if is_option or e["side"] == "buy" else "Called away"
    if e["source"] == "OPEXC":
        return "Exercised"
    if is_option:
        if e["intent"] in _INTENT_LABEL:
            return _INTENT_LABEL[e["intent"]]
        return ("Sell" if e["side"] == "sell" else "Buy") + (" to open" if kind in ("open", "add") else " to close")
    return "Buy" if e["side"] == "buy" else "Sell"


def _leg(item, direction, is_option, tapped_id):
    e, qty, kind = item["event"], item["qty"], item["kind"]
    mult = 100 if is_option else 1
    side = e["side"] or ("buy" if direction == "short" else "sell")
    price = float(e["price"] or 0.0)
    order = e["order"] or {}
    submitted = _ts(order.get("submitted_at"))
    filled_at = _ts(order.get("filled_at"))
    return {
        "order_id": e["order_id"], "kind": kind, "side": side,
        "label": _leg_label(e, kind, is_option), "qty": qty, "price": price,
        "amount": _r(qty * price * mult * (1 if side == "sell" else -1)),
        "at": _iso(e["at"]), "type": (order.get("type") or order.get("order_type") or None),
        "limit_price": _num(order.get("limit_price")),
        "time_in_force": (str(order.get("time_in_force") or "").lower() or None),
        "submitted_at": _iso(submitted),
        "seconds_to_fill": _r((filled_at - submitted).total_seconds(), 1) if submitted and filled_at else None,
        "tapped": bool(e["order_id"]) and e["order_id"] == tapped_id,
    }


def _attempt(order, tapped_id):
    return {
        "order_id": str(order.get("id")), "side": str(order.get("side") or "").lower(),
        "type": order.get("type") or order.get("order_type") or None,
        "status": str(order.get("status") or "").lower(), "qty": _num(order.get("qty")),
        "limit_price": _num(order.get("limit_price")), "stop_price": _num(order.get("stop_price")),
        "time_in_force": (str(order.get("time_in_force") or "").lower() or None),
        "submitted_at": _iso(_ts(order.get("submitted_at"))), "ended_at": _iso(_ended_at(order)),
        "tapped": str(order.get("id")) == tapped_id,
    }


def _attempts_in(orders, lo, hi, tapped_id):
    """Orders on the symbol that never filled and were sent while the trade was open."""
    out = []
    for o in orders:
        oid = str(o.get("id"))
        if (_num(o.get("filled_qty")) or 0.0) > EPS:
            continue
        if str(o.get("status") or "").lower() == "replaced" and oid != tapped_id:
            continue
        t = _ts(o.get("submitted_at"))
        inside = t is not None and lo is not None and lo <= t and (hi is None or t <= hi)
        if inside or oid == tapped_id:
            out.append(_attempt(o, tapped_id))
    return sorted(out, key=lambda a: a["submitted_at"] or "")


# ── prices ──────────────────────────────────────────────────────────────────

def _step_over_weekend(when, sign):
    """Moved past a Saturday or Sunday landing, in the direction of travel."""
    while when.weekday() >= 5:
        when += timedelta(days=sign)
    return when


def _trading_span(lo, hi):
    """Length of [lo, hi] less the weekend days inside it."""
    weekend = sum(1 for n in range(1, (hi.date() - lo.date()).days)
                  if (lo.date() + timedelta(days=n)).weekday() >= 5)
    return (hi - lo) - timedelta(days=weekend)


def price_window(start, end, now):
    """(start, end, timeframe) for the chart.

    The holding period padded by a quarter on each side, and by more when that
    leaves less than two trading days in view; weekends are stepped over and
    the window never runs past now. Bar size follows the trading length:
    up to 2 days 5-minute, up to 10 days 30-minute, up to 60 days hourly,
    longer daily.
    """
    end_eff = min(end or now, now)
    hold = max(end_eff - start, timedelta(0))
    pad = max(hold / 4, (timedelta(days=2) - hold) / 2)
    lo = _step_over_weekend(start - pad, -1)
    hi = min(_step_over_weekend(end_eff + pad, 1), now)
    span = _trading_span(lo, hi)
    timeframe = ("5Min" if span <= timedelta(days=2) else "30Min" if span <= timedelta(days=10)
                 else "1Hour" if span <= timedelta(days=60) else "1Day")
    return lo, hi, timeframe


def _clean_bars(rows):
    out = []
    for b in rows or []:
        t, c = _ts(b.get("t")), _num(b.get("c"))
        if t is not None and c is not None:
            out.append({"t": t, "c": c, "h": _num(b.get("h")) or c, "l": _num(b.get("l")) or c})
    return sorted(out, key=lambda b: b["t"])


def _price_at(bars, when):
    """Close of the bar holding the moment (the last bar at or before it), else the first bar."""
    if not bars or when is None:
        return None
    best = None
    for b in bars:
        if b["t"] <= when:
            best = b
        else:
            break
    return (best or bars[0])["c"]


def _series(symbol, timeframe, bars, markers, levels, bands):
    return {"symbol": symbol, "timeframe": timeframe,
            "points": [{"ts": _iso(b["t"]), "value": b["c"]} for b in bars],
            "markers": markers, "levels": levels, "bands": bands}


def _try(notes, message, fn, *args, default=None):
    try:
        return fn(*args)
    except Exception:
        if message and message not in notes:
            notes.append(message)
        return default


# ── reasoning ───────────────────────────────────────────────────────────────

def _reasoning(decisions, symbol, targets):
    """Bot decisions on this symbol matched to legs (side, [submitted, filled]) by nearest time."""
    pool = []
    for d in decisions or []:
        at = _ts(d.get("ts") or d.get("created_at"))
        if at and str(d.get("symbol") or "").upper() == symbol:
            pool.append((at, d))
    used, out = set(), []
    for side, times in targets:
        times = [t for t in times if t]
        if not times:
            continue
        best = None
        for i, (at, d) in enumerate(pool):
            if i in used or str(d.get("side") or "").lower() != side:
                continue
            gap = min(abs((at - t).total_seconds()) for t in times)
            if gap <= 86400 and (best is None or gap < best[0]):
                best = (gap, i)
        if best:
            used.add(best[1])
            at, d = pool[best[1]]
            out.append({"at": _iso(at), "side": side, "strategy": d.get("strategy") or None,
                        "reason": str(d.get("reason") or d.get("reasoning") or ""),
                        "score": _num(d.get("score")), "source": d.get("source") or None})
    return sorted(out, key=lambda r: r["at"] or "")


# ── assembling the response ─────────────────────────────────────────────────

_NULL_PNL = {"realized": None, "unrealized": None, "total": None, "pct": None,
             "pct_basis": None, "final": False}
_MATH_KEYS = ("premium_collected", "breakeven", "collateral", "return_on_collateral_pct",
              "annualized_pct", "days_held", "dte_at_open", "pct_of_max_profit",
              "cushion_at_open_pct", "cushion_at_close_pct", "avg_entry_price", "avg_exit_price",
              "cost_basis", "proceeds", "mark_price")
_CONTEXT_KEYS = ("underlying_at_open", "underlying_at_close", "underlying_change_pct",
                 "spy_change_pct", "underlying_high", "underlying_low", "touched_strike")
_NO_OPTION_CHART = "The contract printed fewer than two trades in this window, so there is no option chart."
_NO_MARK = "The current price could not be read, so the open P&L is missing."


def _base(symbol, occ, tapped_id):
    underlying = occ["underlying"] if occ else symbol
    title = f"{underlying} {_strike_text(occ['strike'])} {occ['type'].capitalize()}" if occ else symbol
    return {
        "symbol": symbol, "underlying": underlying,
        "asset_class": "us_option" if occ else "us_equity",
        "option": ({"type": occ["type"], "strike": occ["strike"], "expiration": occ["expiration"]}
                   if occ else None),
        "title": title, "multiplier": 100 if occ else 1, "tapped_order_id": tapped_id,
    }


def _ledger(items, direction, mult):
    """Average-cost P&L over legs in time order. Flat at the end, it equals the sum of cash flows."""
    sign = 1 if direction == "long" else -1
    held = avg = realized = 0.0
    open_qty = open_cash = close_qty = close_cash = 0.0
    for it in items:
        qty, price = it["qty"], float(it["event"]["price"] or 0.0)
        if it["role"] == "open":
            avg = (avg * held + price * qty) / (held + qty)
            held += qty
            open_qty += qty
            open_cash += price * qty
        else:
            realized += sign * qty * (price - avg) * mult
            held -= qty
            close_qty += qty
            close_cash += price * qty
    return {"realized": realized, "held": max(held, 0.0), "avg": avg,
            "avg_entry": open_cash / open_qty if open_qty > EPS else None,
            "avg_exit": close_cash / close_qty if close_qty > EPS else None,
            "open_cash": open_cash * mult, "close_cash": close_cash * mult}


def _marker_label(leg, direction, occ):
    kind, price, qty = leg["kind"], leg["price"], leg["qty"]
    if kind == "expiry":
        return "Expired"
    if occ:
        if kind in ("assignment", "exercise"):
            return leg["label"]
        if kind in ("open", "add"):
            return f"{'Sold' if leg['side'] == 'sell' else 'Bought'} {occ['type']} {_dollars(price)}"
        return f"Bought back {_dollars(price)}" if direction == "short" else f"Sold {_dollars(price)}"
    if kind in ("assignment", "exercise"):
        return f"{leg['label']} {qty:g} sh @ {_dollars(price)}"
    return f"{'Bought' if leg['side'] == 'buy' else 'Sold'} {qty:g} @ {_dollars(price)}"


def _finish(*, symbol, occ, tapped_id, direction, items, peak, status, incomplete, attempts,
            fetch, now, notes):
    """The trade dict for a filled trade: legs, P&L, maths, context, series, reasoning."""
    is_option = occ is not None
    mult = 100 if is_option else 1
    items = sorted(items, key=lambda it: it["event"]["at"] or _EPOCH)
    legs = [_leg(it, direction, is_option, tapped_id) for it in items]
    times = [it["event"]["at"] for it in items if it["event"]["at"]]
    opened_at = min(times) if times else None
    closed_at = max(times) if status == "closed" and times else None
    book = _ledger(items, direction, mult)
    sign = 1 if direction == "long" else -1

    mark = None
    if status == "open":
        reader = fetch.option_mark if is_option else fetch.stock_mark
        mark = _try(notes, _NO_MARK, reader, symbol)
        if mark is None and _NO_MARK not in notes:
            notes.append(_NO_MARK)

    if incomplete:
        pnl = dict(_NULL_PNL)
        notes.append("The opening order is beyond the lookback (365 days / 500 orders), "
                     "so no P&L is shown for this trade.")
    else:
        realized = _r(book["realized"])
        unrealized = (_r(sign * book["held"] * (mark - book["avg"]) * mult)
                      if status == "open" and mark is not None else None)
        if status == "closed":
            total = realized
        else:
            total = _r(realized + unrealized) if unrealized is not None else None
        pnl = {"realized": realized, "unrealized": unrealized, "total": total,
               "pct": _pct(total, book["open_cash"]),
               "pct_basis": "premium" if is_option and direction == "short" else "cost",
               "final": status == "closed"}

    # Prices: the underlying (or the stock itself), SPY, and the contract.
    underlying = occ["underlying"] if is_option else symbol
    lo, hi, timeframe = price_window(opened_at or now, closed_at, now)
    ubars = _clean_bars(_try(notes, "The price history could not be loaded.",
                             fetch.stock_bars, underlying, timeframe, lo, hi, default=[]))
    spy = _clean_bars(_try(notes, None, fetch.stock_bars, "SPY", timeframe, lo, hi, default=[]))
    end = closed_at or now
    s_open, s_close = _price_at(ubars, opened_at), _price_at(ubars, end)
    held_bars = [b for b in ubars if opened_at and opened_at <= b["t"] <= end]
    if not held_bars:
        held_bars = [b for b in ubars if b["t"] <= (opened_at or now)][-1:]
    high = max((b["h"] for b in held_bars), default=None)
    low = min((b["l"] for b in held_bars), default=None)
    strike = occ["strike"] if is_option else None
    touched = None
    if is_option and held_bars:
        touched = low <= strike if occ["type"] == "put" else high >= strike
    spy_open, spy_close = _price_at(spy, opened_at), _price_at(spy, end)
    context = {
        "underlying_at_open": s_open, "underlying_at_close": s_close,
        "underlying_change_pct": _pct(s_close - s_open, s_open) if s_open and s_close else None,
        "spy_change_pct": _pct(spy_close - spy_open, spy_open) if spy_open and spy_close else None,
        "underlying_high": high, "underlying_low": low, "touched_strike": touched,
    }
    if incomplete:
        # The first leg in view is not the trade's opening, so nothing is
        # measured from it, and "never reached the strike" is unknowable.
        context.update(underlying_at_open=None, underlying_change_pct=None, spy_change_pct=None)
        if touched is False:
            context["touched_strike"] = None

    # Maths.
    days = (end - opened_at).total_seconds() / 86400 if opened_at else None
    math = dict.fromkeys(_MATH_KEYS)
    math["days_held"] = None if incomplete else _r(days)
    math["avg_exit_price"] = _r(book["avg_exit"], 4)
    math["mark_price"] = mark
    total = pnl["total"]
    if not incomplete:
        math["avg_entry_price"] = _r(book["avg_entry"], 4)
        if direction == "long":
            math["cost_basis"], math["proceeds"] = _r(book["open_cash"]), _r(book["close_cash"])
        else:
            math["cost_basis"], math["proceeds"] = _r(book["close_cash"]), _r(book["open_cash"])
    if is_option:
        opened_day = opened_at.astimezone(NY).date() if opened_at else None
        math["dte_at_open"] = ((date.fromisoformat(occ["expiration"]) - opened_day).days
                               if opened_day and not incomplete else None)
        if occ["type"] == "put":
            cushion = lambda s: _pct(s - strike, s)  # noqa: E731
        else:
            cushion = lambda s: _pct(strike - s, s)  # noqa: E731
        math["cushion_at_open_pct"] = cushion(s_open) if s_open and not incomplete else None
        math["cushion_at_close_pct"] = cushion(s_close) if s_close else None
        if not incomplete and book["avg_entry"] is not None:
            be = strike - book["avg_entry"] if occ["type"] == "put" else strike + book["avg_entry"]
            math["breakeven"] = _r(be, 4)
            if direction == "short":
                math["premium_collected"] = _r(book["open_cash"])
                math["pct_of_max_profit"] = _pct(total, book["open_cash"])
                if occ["type"] == "put":
                    math["collateral"] = _r(strike * mult * peak)
                    math["return_on_collateral_pct"] = _pct(total, math["collateral"])
    base_pct = math["return_on_collateral_pct"]
    if base_pct is None:
        base_pct = pnl["pct"]
    if base_pct is not None and days is not None:
        math["annualized_pct"] = _r(base_pct * 365 / max(days, 1.0))

    # Series.
    markers_u, markers_c = [], []
    for leg, it in zip(legs, items):
        value = _price_at(ubars, it["event"]["at"]) if is_option else leg["price"]
        label = _marker_label(leg, direction, occ)
        if value is not None:
            markers_u.append({"ts": leg["at"], "value": value, "kind": leg["kind"],
                              "side": leg["side"], "label": label})
        markers_c.append({"ts": leg["at"], "value": leg["price"], "kind": leg["kind"],
                          "side": leg["side"], "label": label})
    entry = math["avg_entry_price"]
    entry_level = [{"value": entry, "label": f"Avg entry {_dollars(entry)}", "kind": "entry"}] if entry else []
    bands = []
    if is_option:
        levels = [{"value": strike, "label": f"Strike {_strike_text(strike)}", "kind": "strike"}]
        if math["breakeven"] is not None:
            levels.append({"value": math["breakeven"], "label": f"Breakeven {_dollars(math['breakeven'])}",
                           "kind": "breakeven"})
        if direction == "short":
            bands = [{"low": None, "high": strike, "kind": "risk"} if occ["type"] == "put"
                     else {"low": strike, "high": None, "kind": "risk"}]
    else:
        levels = entry_level
    series_u = _series(underlying, timeframe, ubars, markers_u, levels, bands) if ubars else None
    series_c = None
    if is_option:
        cbars = _clean_bars(_try(notes, None, fetch.option_bars, symbol, timeframe, lo, hi, default=[]))
        if len(cbars) >= 2:
            series_c = _series(symbol, timeframe, cbars, markers_c, entry_level, [])
        else:
            notes.append(_NO_OPTION_CHART)

    targets = [(leg["side"], [_ts(leg["submitted_at"]), it["event"]["at"]])
               for leg, it in zip(legs, items) if leg["order_id"]]
    targets += [(a["side"], [_ts(a["submitted_at"])]) for a in attempts if a["tapped"]]
    reasoning = _reasoning(_try(notes, None, fetch.decisions, symbol, default=[]), symbol, targets)

    last = items[-1]["kind"] if items else None
    assigned = None
    if is_option and status == "closed" and last == "assignment":
        assigned = {"shares": _r(items[-1]["qty"] * mult, 4), "price": strike}
        notes.append(f"Assigned {assigned['shares']:g} shares at {_strike_text(strike)}.")
    trade = _base(symbol, occ, tapped_id)
    trade.update({
        "direction": direction, "status": status,
        "close_reason": _CLOSE_REASON.get(last) if status == "closed" else None,
        "incomplete": bool(incomplete), "qty": _r(peak, 6),
        "opened_at": None if incomplete else _iso(opened_at), "closed_at": _iso(closed_at),
        "legs": legs, "attempts": attempts, "pnl": pnl, "math": math, "context": context,
        "reasoning": reasoning, "assigned": assigned,
        "series": {"underlying": series_u, "contract": series_c}, "notes": notes,
    })
    return {"kind": "trade", "trade": trade}


def _unfilled(tapped, tapped_id, symbol, occ, fetch, now, notes):
    """An order that never filled and sat inside no open trade: its mechanics and the price over its life."""
    side = str(tapped.get("side") or "").lower()
    intent = str(tapped.get("position_intent") or "").lower()
    short = intent in ("sell_to_open", "buy_to_close") or (not intent and side == "sell")
    submitted = _ts(tapped.get("submitted_at")) or now
    lo, hi, timeframe = price_window(submitted, _ended_at(tapped), now)
    underlying = occ["underlying"] if occ else symbol
    limit = _num(tapped.get("limit_price"))
    limit_level = [{"value": limit, "label": f"Limit {_dollars(limit)}", "kind": "limit"}] if limit is not None else []
    ubars = _clean_bars(_try(notes, "The price history could not be loaded.",
                             fetch.stock_bars, underlying, timeframe, lo, hi, default=[]))
    series_c = None
    if occ:
        # An option's limit is a premium: it goes on the contract chart, and the
        # underlying chart gets the strike instead.
        ulevels = [{"value": occ["strike"], "label": f"Strike {_strike_text(occ['strike'])}", "kind": "strike"}]
        cbars = _clean_bars(_try(notes, None, fetch.option_bars, symbol, timeframe, lo, hi, default=[]))
        if len(cbars) >= 2:
            series_c = _series(symbol, timeframe, cbars, [], limit_level, [])
        else:
            notes.append(_NO_OPTION_CHART)
    else:
        ulevels = limit_level
    attempts = [_attempt(tapped, tapped_id)]
    reasoning = _reasoning(_try(notes, None, fetch.decisions, symbol, default=[]), symbol,
                           [(side, [submitted])])
    trade = _base(symbol, occ, tapped_id)
    trade.update({
        "direction": "short" if short else "long", "status": "unfilled", "close_reason": None,
        "incomplete": False, "qty": _num(tapped.get("qty")) or 0.0, "opened_at": None, "closed_at": None,
        "legs": [], "attempts": attempts, "pnl": dict(_NULL_PNL), "math": dict.fromkeys(_MATH_KEYS),
        "context": dict.fromkeys(_CONTEXT_KEYS), "reasoning": reasoning, "assigned": None,
        "series": {"underlying": _series(underlying, timeframe, ubars, [], ulevels, []) if ubars else None,
                   "contract": series_c},
        "notes": notes,
    })
    return {"kind": "unfilled_order", "trade": trade}


# ── entry point ─────────────────────────────────────────────────────────────

def build_trade_detail(order_id, fetch, now=None):
    """{"kind": "trade" | "unfilled_order", "trade": {...}} for one tapped order.

    fetch provides: order(id) -> dict | None; orders(symbol) -> (rows, capped),
    newest first, within the lookback, capped meaning older orders exist;
    activities(types, after) -> rows; position(symbol) -> signed qty;
    stock_bars / option_bars(symbol, timeframe, start, end) -> Alpaca bars;
    option_mark / stock_mark(symbol) -> price or None; decisions(symbol) -> rows.
    """
    now = now or _utcnow()
    tapped = fetch.order(order_id)
    if not tapped:
        raise OrderNotFound(order_id)
    notes = []
    if not tapped.get("symbol") and isinstance(tapped.get("legs"), list) and tapped["legs"]:
        notes.append("This is a multi-leg order; only its first leg is shown.")
        tapped = tapped["legs"][0]
    tapped_id = str(tapped.get("id"))
    symbol = str(tapped.get("symbol") or "").upper()
    occ = parse_occ(symbol)
    orders, capped = fetch.orders(symbol)
    orders = [o for o in orders if o.get("id")]
    if not any(str(o.get("id")) == tapped_id for o in orders):
        orders.append(tapped)
    if occ:
        return _option_trade(tapped, tapped_id, symbol, occ, orders, capped, fetch, now, notes)
    return _stock_trade(tapped, tapped_id, symbol, orders, capped, fetch, now, notes)


def _option_trade(tapped, tapped_id, symbol, occ, orders, capped, fetch, now, notes):
    times = [t for t in (_ts(o.get("submitted_at")) for o in orders) if t]
    after = (min(times) if times else now) - timedelta(days=1)
    events = _option_events(orders, fetch.activities(("OPEXP", "OPASN", "OPEXC"), after), symbol)
    intents = [e["intent"] for e in events if e["intent"]]
    short_hint = not intents or intents[0] in ("sell_to_open", "buy_to_close")
    start = _option_start(events, fetch.position(symbol), short_hint) if capped else 0.0
    spans = _option_spans(events, start)
    if _filled(tapped):
        span = next((s for s in spans if any(leg["event"]["order_id"] == tapped_id for leg in s["legs"])), None)
    else:
        when = _ts(tapped.get("submitted_at")) or now
        span = next((s for s in spans if _span_holds(s, when)), None)
    if span is None:
        return _unfilled(tapped, tapped_id, symbol, occ, fetch, now, notes)
    first = span["legs"][0]["event"]
    incomplete = abs(span["start"]) > EPS or first["intent"].endswith("_to_close") or first["source"] != "order"
    if first["intent"]:
        short = first["intent"] in ("sell_to_open", "buy_to_close")
    elif abs(span["start"]) > EPS:
        short = span["start"] < 0
    else:
        short = _signed(first) < 0 if first["source"] == "order" else first["source"] != "OPEXC"
    lo, hi = _span_bounds(span)
    return _finish(symbol=symbol, occ=occ, tapped_id=tapped_id, direction="short" if short else "long",
                   items=span["legs"], peak=span["peak"], status="closed" if span["closed"] else "open",
                   incomplete=incomplete, attempts=_attempts_in(orders, lo, hi, tapped_id),
                   fetch=fetch, now=now, notes=notes)


def _stock_trade(tapped, tapped_id, symbol, orders, capped, fetch, now, notes):
    activities = fetch.activities(("OPASN", "OPEXC"), now - timedelta(days=LOOKBACK_DAYS))
    events = _stock_events(orders, activities, symbol)
    start = fetch.position(symbol) - sum(_signed(e) for e in events)
    if abs(start) <= EPS:
        start = 0.0
    elif not capped:
        notes.append("Alpaca's order history does not add up to the current position "
                     f"({start:+g} shares unaccounted for).")
    opened, matches, consumed, _ = _fifo(events, start)
    index = {e["order_id"]: i for i, e in enumerate(events) if e["order_id"]}
    ti = index.get(tapped_id) if _filled(tapped) else None
    if ti is not None and matches.get(ti):
        return _closing_view(ti, events, matches, opened, symbol, tapped_id, orders, fetch, now, notes)
    if ti is not None:
        lot = ti
    else:
        when = _ts(tapped.get("submitted_at")) or now
        alive = _fifo(events, start, until=when)[3]
        if not alive:
            return _unfilled(tapped, tapped_id, symbol, None, fetch, now, notes)
        lot = alive[0][0]
    return _opening_view(lot, events, opened, consumed, start, symbol, tapped_id, orders, fetch, now, notes)


def _stock_item(e, qty, kind, role):
    if e["source"] != "order":
        kind = _ACTIVITY_KIND[e["source"]]
    return {"event": e, "qty": qty, "kind": kind, "role": role}


def _closing_view(ti, events, matches, opened, symbol, tapped_id, orders, fetch, now, notes):
    """A sell (or a buy covering a short): the lots it consumed and the profit on those shares only."""
    e = events[ti]
    items, incomplete = [], False
    for li, take in matches[ti]:
        if li == -1:
            incomplete = True
            continue
        items.append(_stock_item(events[li], take, "add" if items else "open", "open"))
    matched = sum(take for _, take in matches[ti])
    items.append(_stock_item(e, matched, "close", "close"))
    if ti in opened:
        notes.append(f"This order also opened a new position of {opened[ti]:g} shares, not shown here.")
    _assignment_notes(items, fetch, notes)
    lo = min(it["event"]["at"] for it in items if it["event"]["at"])
    return _finish(symbol=symbol, occ=None, tapped_id=tapped_id,
                   direction="long" if e["side"] == "sell" else "short", items=items, peak=matched,
                   status="closed", incomplete=incomplete,
                   attempts=_attempts_in(orders, lo, e["at"], tapped_id), fetch=fetch, now=now, notes=notes)


def _opening_view(li, events, opened, consumed, start, symbol, tapped_id, orders, fetch, now, notes):
    """A buy (or a short sale): what happened to those shares since, and what is still held."""
    size = opened[li]
    items = [] if li == -1 else [_stock_item(events[li], size, "open", "open")]
    used = 0.0
    for ci, take in consumed[li]:
        used += take
        items.append(_stock_item(events[ci], take, "close" if used >= size - EPS else "reduce", "close"))
    status = "closed" if used >= size - EPS else "open"
    long_lot = start > 0 if li == -1 else events[li]["side"] == "buy"
    _assignment_notes(items, fetch, notes)
    times = [it["event"]["at"] for it in items if it["event"]["at"]]
    lo = min(times) if times else None
    hi = max(times) if status == "closed" and times else None
    return _finish(symbol=symbol, occ=None, tapped_id=tapped_id, direction="long" if long_lot else "short",
                   items=items, peak=size, status=status, incomplete=li == -1,
                   attempts=_attempts_in(orders, lo, hi, tapped_id), fetch=fetch, now=now, notes=notes)


def _assignment_notes(items, fetch, notes):
    """Shares that moved through an option say so; that option's premium is not folded into their cost."""
    for it in items:
        e = it["event"]
        if e["source"] not in ("OPASN", "OPEXC"):
            continue
        try:
            rows, _ = fetch.orders(e["contract"])
            premium = sum((1 if str(o.get("side")).lower() == "sell" else -1)
                          * (_num(o.get("filled_qty")) or 0.0) * (_num(o.get("filled_avg_price")) or 0.0) * 100
                          for o in rows if _filled(o))
        except Exception:
            premium = None
        how = "assigned" if e["source"] == "OPASN" else "exercised"
        money = ""
        if premium is not None:
            money = f" that {'collected' if premium >= 0 else 'cost'} {_dollars(abs(premium))}"
        where = "came from" if e["side"] == "buy" else "left through"
        notes.append(f"These shares {where} an {how} {e['option_type']}{money}; "
                     "that premium is not counted in this P&L.")


# ── the real fetch: Alpaca, GET only ────────────────────────────────────────

class AlpacaReads:
    """The fetch object for build_trade_detail over one Alpaca account. Every call is a GET."""

    def __init__(self, *, key, secret, base_url=TRADING_API, data_feed="iex", decisions=None,
                 timeout=15, now=None):
        self._headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
        self._base = str(base_url or TRADING_API).rstrip("/")
        self._feed = data_feed if data_feed in ("iex", "sip") else "iex"
        self._decisions = decisions
        self._timeout = timeout
        self._now = now or _utcnow()

    def _json(self, url, params=None, missing_ok=False):
        import requests

        res = requests.get(url, headers=self._headers, timeout=self._timeout, params=params)
        if missing_ok and res.status_code in (404, 422):
            return None
        res.raise_for_status()
        return res.json()

    def order(self, order_id):
        return self._json(f"{self._base}/v2/orders/{order_id}", missing_ok=True)

    def orders(self, symbol):
        rows = self._json(f"{self._base}/v2/orders", params={
            "status": "all", "symbols": symbol, "limit": LOOKBACK_ORDERS,
            "direction": "desc", "nested": "false"}) or []
        cutoff = self._now - timedelta(days=LOOKBACK_DAYS)
        kept = [o for o in rows if (_ts(o.get("submitted_at")) or self._now) >= cutoff]
        return kept, len(rows) >= LOOKBACK_ORDERS or len(kept) < len(rows)

    def activities(self, types, after):
        out, token = [], None
        for _ in range(20):
            params = {"activity_types": ",".join(types), "after": _iso(after),
                      "direction": "desc", "page_size": 100}
            if token:
                params["page_token"] = token
            page = self._json(f"{self._base}/v2/account/activities", params=params) or []
            out.extend(page)
            if len(page) < 100:
                break
            token = page[-1].get("id")
        return out

    def position(self, symbol):
        row = self._json(f"{self._base}/v2/positions/{quote(symbol, safe='')}", missing_ok=True)
        if not row:
            return 0.0
        qty = _num(row.get("qty")) or 0.0
        return -abs(qty) if str(row.get("side") or "").lower() == "short" else qty

    def _bars(self, url, symbol, timeframe, start, end, extra):
        out, token = [], None
        for _ in range(10):
            params = {"symbols": symbol, "timeframe": timeframe, "start": _iso(start),
                      "end": _iso(end), "limit": 10000, "sort": "asc", **extra}
            if token:
                params["page_token"] = token
            body = self._json(url, params=params) or {}
            out.extend((body.get("bars") or {}).get(symbol) or [])
            token = body.get("next_page_token")
            if not token:
                break
        return out

    def stock_bars(self, symbol, timeframe, start, end):
        if self._feed == "sip":
            end = min(end, _delayed_now())
        try:
            return self._bars(f"{DATA_API}/v2/stocks/bars", symbol, timeframe, start, end,
                              {"feed": self._feed, "adjustment": "raw"})
        except Exception:
            return _yfinance_bars(symbol, timeframe, start, end)

    def option_bars(self, symbol, timeframe, start, end):
        # Without the OPRA agreement Alpaca refuses (403) any window that
        # reaches into the last 15 minutes, so the window stops short of it.
        end = min(end, _delayed_now())
        if end <= start:
            return []
        return self._bars(f"{DATA_API}/v1beta1/options/bars", symbol, timeframe, start, end, {})

    def option_mark(self, symbol):
        body = self._json(f"{DATA_API}/v1beta1/options/snapshots",
                          params={"symbols": symbol, "feed": "indicative"}) or {}
        snap = (body.get("snapshots") or {}).get(symbol) or {}
        quote = snap.get("latestQuote") or {}
        bid, ask = _num(quote.get("bp")), _num(quote.get("ap"))
        if bid and ask and ask >= bid:
            return round((bid + ask) / 2, 4)
        return _num((snap.get("latestTrade") or {}).get("p"))

    def stock_mark(self, symbol):
        body = self._json(f"{DATA_API}/v2/stocks/{quote(symbol, safe='')}/trades/latest",
                          params={"feed": self._feed}) or {}
        return _num((body.get("trade") or {}).get("p"))

    def decisions(self, symbol):
        return list(self._decisions(symbol)) if self._decisions else []


def _delayed_now():
    """The newest moment a free data plan may ask historical bars for."""
    return _utcnow() - timedelta(minutes=16)


def _yfinance_bars(symbol, timeframe, start, end):
    import yfinance as yf

    interval = {"5Min": "5m", "30Min": "30m", "1Hour": "60m", "1Day": "1d"}[timeframe]
    frame = yf.Ticker(symbol).history(start=start, end=end, interval=interval, auto_adjust=False)
    out = []
    if frame is None or frame.empty:
        return out
    for stamp, row in frame.iterrows():
        when = stamp.to_pydatetime() if hasattr(stamp, "to_pydatetime") else stamp
        out.append({"t": _iso(_ts(when)), "o": float(row["Open"]), "h": float(row["High"]),
                    "l": float(row["Low"]), "c": float(row["Close"])})
    return out
