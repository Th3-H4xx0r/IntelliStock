"""Trade detail: tap an order, get the whole round trip it belongs to.

Pairing and maths run on fixtures shaped like the swing-paper account's real
Alpaca payloads (/v2/orders rows and /v2/account/activities rows captured
read-only on 2026-12-09), with account numbers and order ids replaced. The
endpoint tests stub requests.get the way test_brokerage_order_book.py does.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import trade_detail as td

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
ARES = "ARES261211P00130000"


def _order(oid, symbol, side, qty, price, filled_at, *, submitted=None, intent=None,
           type_="limit", limit=None, status="filled", filled_qty=None,
           asset_class=None, ended=None):
    """One /v2/orders row, with the keys Alpaca sends (values scrubbed)."""
    is_option = len(symbol) > 6
    submitted = submitted or filled_at
    if filled_qty is None:
        filled_qty = qty if status == "filled" else 0
    return {
        "id": oid, "client_order_id": "scrubbed", "asset_id": "scrubbed",
        "symbol": symbol, "asset_class": asset_class or ("us_option" if is_option else "us_equity"),
        "side": side, "type": type_, "order_type": type_, "order_class": "simple",
        "position_intent": intent, "status": status, "qty": str(qty),
        "filled_qty": str(filled_qty),
        "filled_avg_price": None if not filled_qty else str(price),
        "limit_price": None if limit is None else str(limit), "stop_price": None,
        "time_in_force": "day", "notional": None, "legs": None, "source": "access_key",
        "created_at": submitted, "updated_at": filled_at or ended or submitted,
        "submitted_at": submitted, "filled_at": filled_at if status == "filled" else None,
        "canceled_at": ended if status == "canceled" else None,
        "expired_at": ended if status == "expired" else None,
        "failed_at": None, "replaced_at": None, "replaced_by": None, "replaces": None,
        "extended_hours": False, "hwm": None, "trail_percent": None, "trail_price": None,
        "subtag": None,
    }


def _activity(kind, symbol, day, qty="1"):
    """One /v2/account/activities row (OPEXP / OPASN / OPEXC)."""
    return {
        "id": f"{day.replace('-', '')}000000000::scrubbed", "activity_type": kind,
        "date": day, "created_at": f"{day}T23:01:55.718467Z", "net_amount": "0",
        "description": {"OPEXP": "Options Expiry", "OPASN": "Options Assignment",
                        "OPEXC": "Options Exercise"}[kind],
        "symbol": symbol, "cusip": symbol, "qty": qty, "status": "executed",
        "group_id": "scrubbed", "currency": "USD",
    }


def _bars(start, end, price, step=timedelta(hours=1), drift=0.0):
    out, t, p = [], start, price
    while t <= end:
        if t.weekday() < 5 and 14 <= t.hour <= 20:
            out.append({"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": p, "h": p + 1, "l": p - 1, "c": p,
                        "v": 100, "n": 10, "vw": p})
            p += drift
        t += step
    return out


class FakeFetch:
    def __init__(self, orders, *, activities=(), capped=False, positions=None,
                 bars=None, option_bars=None, option_mark=None, stock_mark=None,
                 decisions=()):
        self._orders = list(orders)
        self._activities = list(activities)
        self._capped = capped
        self._positions = positions or {}
        self._bars = bars or {}
        self._option_bars = option_bars
        self._option_mark = option_mark
        self._stock_mark = stock_mark
        self._decisions = list(decisions)
        self.calls = []

    def order(self, order_id):
        return next((o for o in self._orders if o["id"] == order_id), None)

    def orders(self, symbol):
        self.calls.append(("orders", symbol))
        rows = [o for o in self._orders if o["symbol"] == symbol]
        return sorted(rows, key=lambda o: o["submitted_at"], reverse=True), self._capped

    def activities(self, types, after):
        self.calls.append(("activities", tuple(types)))
        return [a for a in self._activities if a["activity_type"] in types]

    def position(self, symbol):
        return self._positions.get(symbol, 0.0)

    def stock_bars(self, symbol, timeframe, start, end):
        rows = self._bars.get(symbol)
        if rows is None:
            raise RuntimeError("no bars")
        return [b for b in rows if start <= td._ts(b["t"]) <= end]

    def option_bars(self, symbol, timeframe, start, end):
        if self._option_bars is None:
            return []
        return [b for b in self._option_bars if start <= td._ts(b["t"]) <= end]

    def option_mark(self, symbol):
        return self._option_mark

    def stock_mark(self, symbol):
        return self._stock_mark

    def decisions(self, symbol):
        return self._decisions


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _ares_fetch(extra_orders=(), **kw):
    """The real ARES wheel put: sold 1 at $0.50 on Dec 3, bought back at $1.70 on Dec 7."""
    orders = [
        _order("o-ares-open", ARES, "sell", 1, 0.5, "2026-12-03T15:27:51.562279Z",
               submitted="2026-12-03T15:27:51.456015Z", intent="sell_to_open", limit=0.49),
        _order("o-ares-close", ARES, "buy", 1, 1.7, "2026-12-07T15:40:02.543276Z",
               submitted="2026-12-07T15:40:02.438961Z", intent="buy_to_close", type_="market"),
        *extra_orders,
    ]
    start = datetime(2026, 11, 25, tzinfo=timezone.utc)
    bars = {"ARES": _bars(start, NOW, 135.0, drift=-0.05), "SPY": _bars(start, NOW, 600.0)}
    opt = [{"t": "2026-12-03T16:00:00Z", "o": 0.5, "h": 0.6, "l": 0.5, "c": 0.55},
           {"t": "2026-12-05T15:00:00Z", "o": 1.0, "h": 1.1, "l": 1.0, "c": 1.05},
           {"t": "2026-12-07T15:00:00Z", "o": 1.6, "h": 1.7, "l": 1.6, "c": 1.7}]
    kw.setdefault("bars", bars)
    kw.setdefault("option_bars", opt)
    return FakeFetch(orders, **kw)


# ── options ─────────────────────────────────────────────────────────────────

def test_put_sold_then_bought_back():
    out = td.build_trade_detail("o-ares-close", _ares_fetch(), now=NOW)
    assert out["kind"] == "trade"
    t = out["trade"]
    assert t["title"] == "ARES $130 Put"
    assert t["option"] == {"type": "put", "strike": 130.0, "expiration": "2026-12-11"}
    assert (t["direction"], t["status"], t["close_reason"]) == ("short", "closed", "closed")
    assert t["incomplete"] is False and t["multiplier"] == 100 and t["qty"] == 1
    assert [(l["kind"], l["label"], l["amount"]) for l in t["legs"]] == [
        ("open", "Sell to open", 50.0), ("close", "Buy to close", -170.0)]
    assert [l["tapped"] for l in t["legs"]] == [False, True]
    assert t["legs"][0]["seconds_to_fill"] == 0.1
    assert t["legs"][0]["at"] == "2026-12-03T15:27:51Z"
    assert t["opened_at"] == "2026-12-03T15:27:51Z" and t["closed_at"] == "2026-12-07T15:40:02Z"
    assert t["pnl"] == {"realized": -120.0, "unrealized": None, "total": -120.0, "pct": -240.0,
                        "pct_basis": "premium", "final": True}
    m = t["math"]
    assert m["premium_collected"] == 50.0 and m["breakeven"] == 129.5
    assert m["collateral"] == 13000.0 and m["dte_at_open"] == 8
    assert m["pct_of_max_profit"] == -240.0 and m["avg_entry_price"] == 0.5
    assert m["avg_exit_price"] == 1.7 and m["return_on_collateral_pct"] == round(-120 / 13000 * 100, 2)
    assert t["assigned"] is None
    u = t["series"]["underlying"]
    assert u["symbol"] == "ARES" and u["timeframe"] == "30Min"
    assert [lv["kind"] for lv in u["levels"]] == ["strike", "breakeven"]
    assert u["bands"] == [{"low": None, "high": 130.0, "kind": "risk"}]
    assert [mk["label"] for mk in u["markers"]] == ["Sold put $0.50", "Bought back $1.70"]
    c = t["series"]["contract"]
    assert [mk["value"] for mk in c["markers"]] == [0.5, 1.7]
    assert c["levels"] == [{"value": 0.5, "label": "Avg entry $0.50", "kind": "entry"}]
    # Tapping the opening order returns the same trade.
    again = td.build_trade_detail("o-ares-open", _ares_fetch(), now=NOW)["trade"]
    assert again["pnl"] == t["pnl"] and [l["tapped"] for l in again["legs"]] == [True, False]


def test_put_expired_worthless():
    lulu = "LULU261204P00102000"
    fetch = FakeFetch(
        [_order("o-lulu", lulu, "sell", 1, 1.12, "2026-11-24T18:44:43.051076Z",
                intent="sell_to_open", limit=1.08)],
        activities=[_activity("OPEXP", lulu, "2026-12-04"),
                    _activity("OPEXP", "TTD261204P00013000", "2026-12-04")],
        bars={"LULU": _bars(datetime(2026, 11, 18, tzinfo=timezone.utc), NOW, 110.0),
              "SPY": _bars(datetime(2026, 11, 18, tzinfo=timezone.utc), NOW, 600.0)})
    t = td.build_trade_detail("o-lulu", fetch, now=NOW)["trade"]
    assert [(l["kind"], l["label"], l["price"], l["amount"], l["order_id"]) for l in t["legs"]] == [
        ("open", "Sell to open", 1.12, 112.0, "o-lulu"), ("expiry", "Expired", 0.0, 0.0, None)]
    assert t["close_reason"] == "expired" and t["status"] == "closed"
    assert t["closed_at"] == "2026-12-04T21:00:00Z"  # 4 pm New York on the expiry date
    assert t["pnl"]["realized"] == 112.0 and t["pnl"]["pct"] == 100.0 and t["pnl"]["final"] is True
    assert t["math"]["pct_of_max_profit"] == 100.0
    assert t["context"]["touched_strike"] is False
    assert t["series"]["contract"] is None
    assert any("option chart" in n for n in t["notes"])


def test_put_assigned():
    now_put = "NOW261030P00132000"
    fetch = FakeFetch(
        [_order("o-now-put", now_put, "sell", 1, 2.15, "2026-10-24T15:00:00Z", intent="sell_to_open",
                limit=2.1)],
        activities=[_activity("OPASN", now_put, "2026-10-30")],
        bars={"NOW": _bars(datetime(2026, 10, 15, tzinfo=timezone.utc), NOW, 128.0),
              "SPY": _bars(datetime(2026, 10, 15, tzinfo=timezone.utc), NOW, 600.0)})
    t = td.build_trade_detail("o-now-put", fetch, now=NOW)["trade"]
    assert [l["kind"] for l in t["legs"]] == ["open", "assignment"]
    assert t["legs"][1]["label"] == "Assigned" and t["legs"][1]["amount"] == 0.0
    assert t["close_reason"] == "assigned"
    assert t["assigned"] == {"shares": 100, "price": 132.0}
    assert t["pnl"]["realized"] == 215.0
    assert t["context"]["touched_strike"] is True


def test_partial_fills_are_legs_with_filled_quantity():
    k = "MOS261211P00020500"
    fetch = FakeFetch([
        _order("o-mos-open", k, "sell", 3, 1.0, "2026-12-01T15:00:00Z", intent="sell_to_open",
               limit=1.0, status="canceled", filled_qty=2, ended="2026-12-01T21:00:00Z"),
        _order("o-mos-c1", k, "buy", 1, 0.4, "2026-12-04T15:00:00Z", intent="buy_to_close"),
        _order("o-mos-c2", k, "buy", 1, 0.3, "2026-12-07T15:00:00Z", intent="buy_to_close"),
    ], bars={"MOS": _bars(datetime(2026, 11, 25, tzinfo=timezone.utc), NOW, 21.0)})
    t = td.build_trade_detail("o-mos-c1", fetch, now=NOW)["trade"]
    assert [(l["kind"], l["qty"]) for l in t["legs"]] == [("open", 2), ("reduce", 1), ("close", 1)]
    assert t["qty"] == 2
    assert t["pnl"]["realized"] == 130.0  # 2 x 100 - 40 - 30
    assert t["math"]["collateral"] == 4100.0


def test_scale_in_averages_the_entry():
    k = "SWK261218P00105000"
    fetch = FakeFetch([
        _order("o-swk-1", k, "sell", 1, 1.0, "2026-12-01T15:00:00Z", intent="sell_to_open"),
        _order("o-swk-2", k, "sell", 1, 2.0, "2026-12-02T15:00:00Z", intent="sell_to_open"),
        _order("o-swk-3", k, "buy", 2, 0.5, "2026-12-08T15:00:00Z", intent="buy_to_close"),
    ], bars={"SWK": _bars(datetime(2026, 11, 25, tzinfo=timezone.utc), NOW, 110.0)})
    t = td.build_trade_detail("o-swk-2", fetch, now=NOW)["trade"]
    assert [l["kind"] for l in t["legs"]] == ["open", "add", "close"]
    assert t["math"]["avg_entry_price"] == 1.5 and t["math"]["premium_collected"] == 300.0
    assert t["pnl"]["realized"] == 200.0 and t["qty"] == 2
    assert t["math"]["collateral"] == 21000.0


def test_still_open_put_marks_unrealized():
    k = "MRNA261218P00232500"
    fetch = FakeFetch(
        [_order("o-mrna", k, "sell", 1, 5.9, "2026-12-08T20:49:40.461876Z", intent="sell_to_open")],
        option_mark=6.93,
        bars={"MRNA": _bars(datetime(2026, 12, 1, tzinfo=timezone.utc), NOW, 249.0)})
    t = td.build_trade_detail("o-mrna", fetch, now=NOW)["trade"]
    assert (t["status"], t["close_reason"], t["closed_at"]) == ("open", None, None)
    assert t["pnl"] == {"realized": 0.0, "unrealized": -103.0, "total": -103.0,
                        "pct": round(-103 / 590 * 100, 2), "pct_basis": "premium", "final": False}
    assert t["math"]["mark_price"] == 6.93


def test_unfilled_order_inside_an_open_span_opens_that_trade():
    attempt = _order("o-ares-try", ARES, "buy", 1, None, None, submitted="2026-12-05T15:00:00Z",
                     intent="buy_to_close", limit=0.9, status="canceled",
                     ended="2026-12-05T20:00:00Z")
    out = td.build_trade_detail("o-ares-try", _ares_fetch([attempt]), now=NOW)
    assert out["kind"] == "trade"
    t = out["trade"]
    assert t["tapped_order_id"] == "o-ares-try"
    assert [l["tapped"] for l in t["legs"]] == [False, False]
    assert t["attempts"] == [{
        "order_id": "o-ares-try", "side": "buy", "type": "limit", "status": "canceled", "qty": 1.0,
        "limit_price": 0.9, "stop_price": None, "time_in_force": "day",
        "submitted_at": "2026-12-05T15:00:00Z", "ended_at": "2026-12-05T20:00:00Z", "tapped": True}]
    assert t["pnl"]["realized"] == -120.0


def test_unfilled_order_with_no_open_span_is_its_own_screen():
    k = "TTD261218P00014000"
    fetch = FakeFetch(
        [_order("o-ttd", k, "sell", 1, None, None, submitted="2026-12-08T20:47:50.146144Z",
                intent="sell_to_open", limit=0.23, status="expired", ended="2026-12-08T21:00:05.330802Z")],
        bars={"TTD": _bars(datetime(2026, 12, 1, tzinfo=timezone.utc), NOW, 15.0)},
        option_bars=[{"t": "2026-12-08T15:00:00Z", "c": 0.25}, {"t": "2026-12-08T20:00:00Z", "c": 0.22}])
    out = td.build_trade_detail("o-ttd", fetch, now=NOW)
    assert out["kind"] == "unfilled_order"
    t = out["trade"]
    assert (t["status"], t["legs"], t["direction"]) == ("unfilled", [], "short")
    assert t["pnl"] == {"realized": None, "unrealized": None, "total": None, "pct": None,
                        "pct_basis": None, "final": False}
    assert [(a["order_id"], a["tapped"], a["status"]) for a in t["attempts"]] == [("o-ttd", True, "expired")]
    assert {"value": 0.23, "label": "Limit $0.23", "kind": "limit"} in t["series"]["contract"]["levels"]
    assert any(lv["kind"] == "strike" for lv in t["series"]["underlying"]["levels"])


def test_unfilled_stock_order_has_a_limit_level_on_the_underlying():
    fetch = FakeFetch(
        [_order("o-amd", "AMD", "buy", 5, None, None, submitted="2026-12-08T15:00:00Z",
                limit=150.0, status="canceled", ended="2026-12-08T18:00:00Z")],
        bars={"AMD": _bars(datetime(2026, 12, 1, tzinfo=timezone.utc), NOW, 155.0)})
    out = td.build_trade_detail("o-amd", fetch, now=NOW)
    assert out["kind"] == "unfilled_order" and out["trade"]["direction"] == "long"
    assert out["trade"]["series"]["underlying"]["levels"] == [
        {"value": 150.0, "label": "Limit $150.00", "kind": "limit"}]


def test_lookback_cap_without_a_flat_point_is_incomplete():
    # Only the buy-back is inside the window: the sell that opened it is older.
    fetch = FakeFetch([
        _order("o-ares-close", ARES, "buy", 1, 1.7, "2026-12-07T15:40:02Z", intent="buy_to_close",
               type_="market"),
    ], capped=True, bars={"ARES": _bars(datetime(2026, 12, 1, tzinfo=timezone.utc), NOW, 130.0)})
    t = td.build_trade_detail("o-ares-close", fetch, now=NOW)["trade"]
    assert t["incomplete"] is True and t["direction"] == "short"
    assert [l["order_id"] for l in t["legs"]] == ["o-ares-close"]
    assert t["pnl"] == {"realized": None, "unrealized": None, "total": None, "pct": None,
                        "pct_basis": None, "final": False}
    assert t["math"]["premium_collected"] is None
    assert any("opening" in n for n in t["notes"])


# ── stocks ──────────────────────────────────────────────────────────────────

def _stock_orders(with_last_sell=True):
    rows = [
        _order("b1", "GE", "buy", 10, 100.0, "2026-11-02T15:00:00Z", type_="market"),
        _order("b2", "GE", "buy", 10, 110.0, "2026-11-09T15:00:00Z", type_="market"),
        _order("s1", "GE", "sell", 15, 120.0, "2026-11-16T15:00:00Z", type_="market"),
    ]
    if with_last_sell:
        rows.append(_order("s2", "GE", "sell", 5, 130.0, "2026-11-23T15:00:00Z", type_="market"))
    return rows


def _ge_bars():
    start = datetime(2026, 10, 20, tzinfo=timezone.utc)
    return {"GE": _bars(start, NOW, 115.0), "SPY": _bars(start, NOW, 600.0)}


def test_stock_tapping_a_sell_returns_the_buys_it_consumed():
    fetch = FakeFetch(_stock_orders(), bars=_ge_bars())
    t = td.build_trade_detail("s1", fetch, now=NOW)["trade"]
    assert t["title"] == "GE" and t["option"] is None and t["multiplier"] == 1
    assert [(l["order_id"], l["kind"], l["qty"]) for l in t["legs"]] == [
        ("b1", "open", 10), ("b2", "add", 5), ("s1", "close", 15)]
    assert t["qty"] == 15 and t["direction"] == "long" and t["status"] == "closed"
    assert t["pnl"]["realized"] == 250.0
    assert t["pnl"]["pct"] == round(250 / 1550 * 100, 2) and t["pnl"]["pct_basis"] == "cost"
    assert t["math"]["cost_basis"] == 1550.0 and t["math"]["proceeds"] == 1800.0
    assert t["math"]["breakeven"] is None and t["math"]["collateral"] is None
    assert t["series"]["contract"] is None
    assert [mk["value"] for mk in t["series"]["underlying"]["markers"]] == [100.0, 110.0, 120.0]
    # The later sell only consumed the rest of the second buy.
    t2 = td.build_trade_detail("s2", fetch, now=NOW)["trade"]
    assert [(l["order_id"], l["qty"]) for l in t2["legs"]] == [("b2", 5), ("s2", 5)]
    assert t2["pnl"]["realized"] == 100.0


def test_stock_tapping_a_buy_follows_those_shares():
    fetch = FakeFetch(_stock_orders(), bars=_ge_bars())
    t = td.build_trade_detail("b2", fetch, now=NOW)["trade"]
    assert [(l["order_id"], l["kind"], l["qty"]) for l in t["legs"]] == [
        ("b2", "open", 10), ("s1", "reduce", 5), ("s2", "close", 5)]
    assert t["pnl"]["realized"] == 150.0 and t["status"] == "closed"


def test_stock_tapping_a_buy_still_held_is_unrealized():
    fetch = FakeFetch(_stock_orders(with_last_sell=False), positions={"GE": 5.0},
                      stock_mark=125.0, bars=_ge_bars())
    t = td.build_trade_detail("b2", fetch, now=NOW)["trade"]
    assert [(l["order_id"], l["kind"], l["qty"]) for l in t["legs"]] == [
        ("b2", "open", 10), ("s1", "reduce", 5)]
    assert t["status"] == "open"
    assert t["pnl"]["realized"] == 50.0 and t["pnl"]["unrealized"] == 75.0
    assert t["pnl"]["total"] == 125.0 and t["math"]["mark_price"] == 125.0


def test_stock_lot_older_than_the_window_is_incomplete():
    # 10 shares are held from before the window; the sell consumes them first.
    rows = [_order("s9", "GE", "sell", 10, 120.0, "2026-11-16T15:00:00Z", type_="market")]
    fetch = FakeFetch(rows, capped=True, positions={"GE": 0.0}, bars=_ge_bars())
    t = td.build_trade_detail("s9", fetch, now=NOW)["trade"]
    assert t["incomplete"] is True and t["pnl"]["realized"] is None
    assert [l["order_id"] for l in t["legs"]] == ["s9"]


def test_shares_from_assignment_then_sold():
    put = "NOW261030P00132000"
    fetch = FakeFetch(
        [_order("o-now-put", put, "sell", 1, 2.15, "2026-10-24T15:00:00Z", intent="sell_to_open"),
         _order("o-now-sell", "NOW", "sell", 100, 100.6768, "2026-11-16T14:36:07Z",
                submitted="2026-11-16T09:36:07.257312Z", intent="sell_to_close", type_="market")],
        activities=[_activity("OPASN", put, "2026-10-30"),
                    _activity("OPEXP", "TTD261204P00013000", "2026-12-04")],
        bars={"NOW": _bars(datetime(2026, 10, 20, tzinfo=timezone.utc), NOW, 110.0)})
    t = td.build_trade_detail("o-now-sell", fetch, now=NOW)["trade"]
    assert [(l["order_id"], l["kind"], l["side"], l["qty"], l["price"]) for l in t["legs"]] == [
        (None, "assignment", "buy", 100, 132.0), ("o-now-sell", "close", "sell", 100, 100.6768)]
    assert t["legs"][0]["amount"] == -13200.0
    assert t["pnl"]["realized"] == -3132.32
    assert any("assigned put" in n and "$215.00" in n for n in t["notes"])
    assert ("activities", ("OPASN", "OPEXC")) in fetch.calls


def test_reasoning_is_matched_to_legs_by_time():
    decisions = [
        {"symbol": ARES, "side": "sell", "ts": "2026-12-03T15:20:00Z", "strategy": "Wheel · sell to open put",
         "reason": "IV rank high", "score": 81, "source": "swing"},
        {"symbol": ARES, "side": "sell", "ts": "2026-11-01T15:20:00Z", "strategy": "Wheel", "reason": "old",
         "score": 70, "source": "swing"},
        {"symbol": "ARES", "side": "buy", "ts": "2026-12-07T15:40:00Z", "strategy": "X", "reason": "stock",
         "score": None, "source": None},
    ]
    t = td.build_trade_detail("o-ares-close", _ares_fetch(decisions=decisions), now=NOW)["trade"]
    assert t["reasoning"] == [{"at": "2026-12-03T15:20:00Z", "side": "sell",
                               "strategy": "Wheel · sell to open put", "reason": "IV rank high",
                               "score": 81.0, "source": "swing"}]


def test_unknown_order_raises():
    with pytest.raises(td.OrderNotFound):
        td.build_trade_detail("nope", _ares_fetch(), now=NOW)


def test_price_window_bar_sizes():
    t0 = datetime(2026, 12, 2, 15, tzinfo=timezone.utc)  # a Wednesday
    assert td.price_window(t0, t0 + timedelta(hours=1), NOW)[2] == "5Min"
    assert td.price_window(t0, t0 + timedelta(days=4), NOW)[2] == "30Min"
    assert td.price_window(t0 - timedelta(days=30), t0, NOW)[2] == "1Hour"
    assert td.price_window(t0 - timedelta(days=200), t0, NOW)[2] == "1Day"
    lo, hi, _ = td.price_window(t0, None, NOW)
    assert lo < t0 and hi == NOW


def test_option_bars_stop_short_of_the_last_15_minutes(monkeypatch):
    """Alpaca answers 403 'OPRA agreement is not signed' to a window ending now."""
    import requests

    seen = []
    monkeypatch.setattr(requests, "get", lambda url, headers=None, timeout=None, params=None: (
        seen.append(dict(params)) or _Resp({"bars": {ARES: [{"t": "2026-12-08T15:00:00Z", "c": 1.0}]},
                                             "next_page_token": None})))
    reads = td.AlpacaReads(key="k", secret="s")
    now = datetime.now(timezone.utc)
    assert reads.option_bars(ARES, "5Min", now - timedelta(days=1), now) == [
        {"t": "2026-12-08T15:00:00Z", "c": 1.0}]
    assert td._ts(seen[0]["end"]) <= now - timedelta(minutes=15)
    assert reads.option_bars(ARES, "5Min", now - timedelta(minutes=5), now) == []
    assert len(seen) == 1


# ── endpoint ────────────────────────────────────────────────────────────────

ALPACA_ROW = {"id": "b1", "brokerage_type": "alpaca", "alpaca_paper": True,
              "alpaca_base_url": "https://paper-api.alpaca.markets"}


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from api import main as api_main
    import stock_credential_boundary

    api_main._TRADE_DETAIL_CACHE.clear()
    monkeypatch.setattr(td, "_utcnow", lambda: NOW)
    monkeypatch.setattr(
        stock_credential_boundary, "resolve_alpaca_brokerage_credentials",
        lambda row, expected_brokerage_id=None: SimpleNamespace(key="k", secret="s", data_feed="iex"),
    )
    monkeypatch.setattr(api_main.db_store, "get",
                        lambda table, key: dict(ALPACA_ROW) if key == "b1" else None)
    monkeypatch.setattr(api_main, "_trade_detail_decisions", lambda brokerage_id, instance_id: (
        lambda symbol: [{"symbol": ARES, "side": "sell", "ts": "2026-12-03T15:25:00Z",
                         "strategy": "Wheel", "reason": "IV rank high", "score": 81, "source": "swing"}]))
    api_main.app.dependency_overrides[api_main.get_current_user] = lambda: {
        "id": "test-user", "username": "test"}
    yield TestClient(api_main.app), api_main
    api_main.app.dependency_overrides.clear()
    api_main._TRADE_DETAIL_CACHE.clear()


def _stub_alpaca(monkeypatch, *, status=200):
    import requests

    fetch = _ares_fetch([_order("o-ares-try", ARES, "buy", 1, None, None,
                                submitted="2026-12-05T15:00:00Z", intent="buy_to_close",
                                limit=0.9, status="canceled", ended="2026-12-05T20:00:00Z")])
    calls = []

    def fake_get(url, headers=None, timeout=None, params=None):
        params = dict(params or {})
        calls.append((url, params))
        assert headers == {"APCA-API-KEY-ID": "k", "APCA-API-SECRET-KEY": "s"}
        if status != 200:
            return _Resp({"message": "boom"}, status)
        path = url.split(".markets", 1)[1]
        if path.startswith("/v2/orders/"):
            row = fetch.order(path.rsplit("/", 1)[1])
            return _Resp(row, 200) if row else _Resp({"message": "order not found"}, 404)
        if path == "/v2/orders":
            return _Resp(fetch.orders(params["symbols"])[0])
        if path == "/v2/account/activities":
            return _Resp([])
        if path.startswith("/v2/positions/"):
            return _Resp({"message": "position does not exist"}, 404)
        if path in ("/v2/stocks/bars", "/v1beta1/options/bars"):
            sym = params["symbols"]
            rows = fetch._option_bars if "options" in path else fetch._bars.get(sym, [])
            return _Resp({"bars": {sym: rows}, "next_page_token": None})
        raise AssertionError(f"unexpected GET {url}")

    monkeypatch.setattr(requests, "get", fake_get)
    return calls


LEG_KEYS = {"order_id", "kind", "side", "label", "qty", "price", "amount", "at", "type", "limit_price",
            "time_in_force", "submitted_at", "seconds_to_fill", "tapped"}
ATTEMPT_KEYS = {"order_id", "side", "type", "status", "qty", "limit_price", "stop_price",
                "time_in_force", "submitted_at", "ended_at", "tapped"}
TRADE_KEYS = {"symbol", "underlying", "asset_class", "option", "title", "direction", "status",
              "close_reason", "incomplete", "qty", "multiplier", "tapped_order_id", "opened_at",
              "closed_at", "legs", "attempts", "pnl", "math", "context", "reasoning", "assigned",
              "series", "notes"}
PNL_KEYS = {"realized", "unrealized", "total", "pct", "pct_basis", "final"}
MATH_KEYS = {"premium_collected", "breakeven", "collateral", "return_on_collateral_pct",
             "annualized_pct", "days_held", "dte_at_open", "pct_of_max_profit",
             "cushion_at_open_pct", "cushion_at_close_pct", "avg_entry_price", "avg_exit_price",
             "cost_basis", "proceeds", "mark_price"}
CONTEXT_KEYS = {"underlying_at_open", "underlying_at_close", "underlying_change_pct",
                "spy_change_pct", "underlying_high", "underlying_low", "touched_strike"}
SERIES_KEYS = {"symbol", "timeframe", "points", "markers", "levels", "bands"}


def test_endpoint_json_has_exactly_the_contract_keys(client, monkeypatch):
    c, _ = client
    calls = _stub_alpaca(monkeypatch)
    r = c.get(f"/brokerages/b1/trades/o-ares-close")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"brokerage_id", "supported", "kind", "trade"}
    assert body["brokerage_id"] == "b1" and body["supported"] is True and body["kind"] == "trade"
    t = body["trade"]
    assert set(t) == TRADE_KEYS
    assert set(t["option"]) == {"type", "strike", "expiration"}
    assert set(t["pnl"]) == PNL_KEYS and set(t["math"]) == MATH_KEYS
    assert set(t["context"]) == CONTEXT_KEYS
    assert t["legs"] and all(set(l) == LEG_KEYS for l in t["legs"])
    assert t["attempts"] and all(set(a) == ATTEMPT_KEYS for a in t["attempts"])
    assert t["reasoning"] and all(set(x) == {"at", "side", "strategy", "reason", "score", "source"}
                                  for x in t["reasoning"])
    assert set(t["series"]) == {"underlying", "contract"}
    for s in (t["series"]["underlying"], t["series"]["contract"]):
        assert set(s) == SERIES_KEYS
        assert s["points"] and all(set(p) == {"ts", "value"} for p in s["points"])
        assert all(set(m) == {"ts", "value", "kind", "side", "label"} for m in s["markers"])
        assert all(set(lv) == {"value", "label", "kind"} for lv in s["levels"])
        assert all(set(b) == {"low", "high", "kind"} for b in s["bands"])
    assert all(isinstance(n, str) for n in t["notes"])
    assert t["pnl"]["realized"] == -120.0
    # Read-only: every Alpaca call went through GET (requests.get) and nothing else.
    assert calls and all(u.startswith("https://") for u, _ in calls)
    # Cached: a second tap makes no Alpaca call.
    n = len(calls)
    assert c.get("/brokerages/b1/trades/o-ares-close").status_code == 200
    assert len(calls) == n


def test_endpoint_unknown_order_404(client, monkeypatch):
    c, _ = client
    _stub_alpaca(monkeypatch)
    assert c.get("/brokerages/b1/trades/does-not-exist").status_code == 404
    assert c.get("/brokerages/nope/trades/o-ares-close").status_code == 404


def test_endpoint_non_alpaca_is_unsupported(client, monkeypatch):
    c, api_main = client
    monkeypatch.setattr(api_main.db_store, "get",
                        lambda table, key: {"id": "k1", "brokerage_type": "kalshi"})
    r = c.get("/brokerages/k1/trades/o-1")
    assert r.status_code == 200
    assert r.json() == {"brokerage_id": "k1", "supported": False, "kind": None, "trade": None}


def test_endpoint_alpaca_failure_is_502_without_caching(client, monkeypatch):
    c, api_main = client
    _stub_alpaca(monkeypatch, status=500)
    r = c.get("/brokerages/b1/trades/o-ares-close")
    assert r.status_code == 502
    assert r.json()["detail"] == "Couldn't load the trade from Alpaca"
    assert api_main._TRADE_DETAIL_CACHE == {}
