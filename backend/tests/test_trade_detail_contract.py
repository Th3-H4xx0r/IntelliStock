"""Cross-contract payloads: what the trade-detail endpoint really answers.

Each case runs build_trade_detail over the fixtures in test_trade_detail.py
(synthetic ids, no account number) and wraps it in the endpoint's envelope.
The result must equal two committed copies that the clients test against:

- frontend/tests/fixtures/tradeDetailContract.json, read by
  frontend/tests/tradeDetailContract.test.mjs (the web view model);
- ios/IntelliStockTests/Features/Trade/TradeContractFixtures.swift, read by
  TradeContractTests (the iOS decoder and its text).

So a change to the response shape fails here first. After a deliberate one,
regenerate both copies with TRADE_DETAIL_CONTRACT_UPDATE=1 and run the client
suites against them.
"""
import json
import os
from datetime import datetime, timezone

import test_trade_detail as T

td = T.td
NOW = T.NOW
_order, _activity, _bars, FakeFetch, ARES = T._order, T._activity, T._bars, T.FakeFetch, T.ARES

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JSON_PATH = os.path.join(_ROOT, "frontend", "tests", "fixtures", "tradeDetailContract.json")
SWIFT_PATH = os.path.join(_ROOT, "ios", "IntelliStockTests", "Features", "Trade", "TradeContractFixtures.swift")

_DECISIONS = [
    {"symbol": ARES, "side": "sell", "ts": "2026-12-03T15:20:00Z", "strategy": "Wheel \u00b7 sell to open put",
     "reason": "IV rank high", "score": 81, "source": "swing"},
]


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def _cases():
    """(name, tapped order id, fetch), one per kind of trade the clients must draw."""
    lulu, now_put, mrna, ttd = ("LULU261204P00102000", "NOW261030P00132000",
                                "MRNA261218P00232500", "TTD261218P00014000")
    attempt = _order("o-ares-try", ARES, "buy", 1, None, None, submitted="2026-12-05T15:00:00Z",
                     intent="buy_to_close", limit=0.9, status="canceled", ended="2026-12-05T20:00:00Z")
    return [
        ("closed_option", "o-ares-close", T._ares_fetch(decisions=_DECISIONS)),
        ("expired_option", "o-lulu", FakeFetch(
            [_order("o-lulu", lulu, "sell", 1, 1.12, "2026-11-24T18:44:43.051076Z",
                    intent="sell_to_open", limit=1.08)],
            activities=[_activity("OPEXP", lulu, "2026-12-04")],
            bars={"LULU": _bars(_utc(2026, 11, 18), NOW, 110.0), "SPY": _bars(_utc(2026, 11, 18), NOW, 600.0)})),
        ("assigned_option", "o-now-put", FakeFetch(
            [_order("o-now-put", now_put, "sell", 1, 2.15, "2026-10-24T15:00:00Z", intent="sell_to_open",
                    limit=2.1)],
            activities=[_activity("OPASN", now_put, "2026-10-30")],
            bars={"NOW": _bars(_utc(2026, 10, 15), NOW, 128.0), "SPY": _bars(_utc(2026, 10, 15), NOW, 600.0)})),
        ("open_option", "o-mrna", FakeFetch(
            [_order("o-mrna", mrna, "sell", 1, 5.9, "2026-12-08T20:49:40.461876Z", intent="sell_to_open")],
            option_mark=6.93, bars={"MRNA": _bars(_utc(2026, 12, 1), NOW, 249.0)},
            option_bars=[{"t": "2026-12-08T21:00:00Z", "c": 6.0}, {"t": "2026-12-09T15:00:00Z", "c": 6.5}])),
        ("stock_fifo_sell", "s1", FakeFetch(T._stock_orders(), bars=T._ge_bars())),
        ("stock_fifo_buy_open", "b2", FakeFetch(T._stock_orders(with_last_sell=False), positions={"GE": 5.0},
                                                stock_mark=125.0, bars=T._ge_bars())),
        ("unfilled_in_span", "o-ares-try", T._ares_fetch([attempt])),
        ("unfilled_option_no_span", "o-ttd", FakeFetch(
            [_order("o-ttd", ttd, "sell", 1, None, None, submitted="2026-12-08T20:47:50.146144Z",
                    intent="sell_to_open", limit=0.23, status="expired", ended="2026-12-08T21:00:05.330802Z")],
            bars={"TTD": _bars(_utc(2026, 12, 1), NOW, 15.0)},
            option_bars=[{"t": "2026-12-08T15:00:00Z", "c": 0.25}, {"t": "2026-12-08T20:00:00Z", "c": 0.22}])),
        ("unfilled_stock_no_span", "o-amd", FakeFetch(
            [_order("o-amd", "AMD", "buy", 5, None, None, submitted="2026-12-08T15:00:00Z",
                    limit=150.0, status="canceled", ended="2026-12-08T18:00:00Z")],
            bars={"AMD": _bars(_utc(2026, 12, 1), NOW, 155.0)})),
        ("incomplete_option", "o-ares-close", FakeFetch(
            [_order("o-ares-close", ARES, "buy", 1, 1.7, "2026-12-07T15:40:02Z", intent="buy_to_close",
                    type_="market")],
            capped=True, bars={"ARES": _bars(_utc(2026, 12, 1), NOW, 130.0)})),
        ("no_price_data", "o-mrna", FakeFetch(
            [_order("o-mrna", mrna, "sell", 1, 5.9, "2026-12-08T20:49:40.461876Z", intent="sell_to_open")])),
        ("stock_from_assignment", "o-now-sell", FakeFetch(
            [_order("o-now-put", now_put, "sell", 1, 2.15, "2026-10-24T15:00:00Z", intent="sell_to_open"),
             _order("o-now-sell", "NOW", "sell", 100, 100.6768, "2026-11-16T14:36:07Z",
                    submitted="2026-11-16T09:36:07.257312Z", intent="sell_to_close", type_="market")],
            activities=[_activity("OPASN", now_put, "2026-10-30")],
            bars={"NOW": _bars(_utc(2026, 10, 20), NOW, 110.0)})),
    ]


def build_payloads():
    out = {}
    for name, oid, fetch in _cases():
        result = td.build_trade_detail(oid, fetch, now=NOW)
        # The route's envelope (api/main.py api_brokerage_trade_detail).
        out[name] = {"brokerage_id": "b-synthetic", "supported": True,
                     "kind": result["kind"], "trade": result["trade"]}
    # Round-trip through JSON as the route does: floats, tuples and key order as sent.
    return json.loads(json.dumps(out, allow_nan=False))


def _json_text(payloads):
    return json.dumps(payloads, indent=1) + "\n"


def _swift_text(payloads):
    lines = [
        "import Foundation",
        "",
        "// GENERATED by backend/tests/test_trade_detail_contract.py; do not edit.",
        "// Regenerate with TRADE_DETAIL_CONTRACT_UPDATE=1. Each string is exactly what",
        "// GET /brokerages/{id}/trades/{order_id} answers for one kind of trade, built",
        "// from synthetic fixtures (no account number, no real order id).",
        "",
        "nonisolated enum TradeContractFixtures {",
        "    static let payloads: [String: String] = [",
    ]
    for name, body in payloads.items():
        lines += [f'        "{name}": #"""', json.dumps(body, separators=(",", ":")), '"""#,']
    lines += ["    ]", "}", ""]
    return "\n".join(lines)


def _check(path, text):
    if os.environ.get("TRADE_DETAIL_CONTRACT_UPDATE") == "1":
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    with open(path, encoding="utf-8") as fh:
        assert fh.read() == text, (
            f"{os.path.relpath(path, _ROOT)} is out of date with build_trade_detail; "
            "rerun with TRADE_DETAIL_CONTRACT_UPDATE=1 and run the web and iOS suites")


def test_client_fixtures_match_the_backend():
    payloads = build_payloads()
    _check(JSON_PATH, _json_text(payloads))
    _check(SWIFT_PATH, _swift_text(payloads))


def test_every_case_keeps_the_contract_shape():
    payloads = build_payloads()
    assert {p["kind"] for p in payloads.values()} == {"trade", "unfilled_order"}
    for name, body in payloads.items():
        t = body["trade"]
        assert set(t) == T.TRADE_KEYS, name
        assert set(t["pnl"]) == T.PNL_KEYS and set(t["math"]) == T.MATH_KEYS, name
        assert set(t["context"]) == T.CONTEXT_KEYS, name
        assert all(set(leg) == T.LEG_KEYS for leg in t["legs"]), name
        assert all(set(a) == T.ATTEMPT_KEYS for a in t["attempts"]), name
        for s in t["series"].values():
            assert s is None or set(s) == T.SERIES_KEYS, name
        for leg in t["legs"]:
            # Signed cash flow: a sell receives, a buy pays.
            assert (leg["amount"] >= 0) if leg["side"] == "sell" else (leg["amount"] <= 0), name
        if body["kind"] == "unfilled_order":
            assert t["status"] == "unfilled" and t["legs"] == [] and t["pnl"]["final"] is False, name
            assert [a["tapped"] for a in t["attempts"]] == [True], name


def test_incomplete_trade_measures_nothing_from_its_first_visible_leg():
    """The first leg in view is a close, not the opening: no hold time, no DTE, no 'at open'."""
    t = build_payloads()["incomplete_option"]["trade"]
    assert t["incomplete"] is True and t["opened_at"] is None
    assert t["closed_at"] == "2026-12-07T15:40:02Z"
    m, c = t["math"], t["context"]
    assert (m["days_held"], m["dte_at_open"], m["cushion_at_open_pct"], m["annualized_pct"]) == (None,) * 4
    assert (c["underlying_at_open"], c["underlying_change_pct"], c["spy_change_pct"]) == (None,) * 3
    assert c["touched_strike"] is True  # touched inside the window: known even without the opening
