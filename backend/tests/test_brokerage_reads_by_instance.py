"""The brokerage read routes take a brokerage UUID or an instance id, and never
answer an unknown id or a failed broker read with an empty account.

An agent asked for the positions of "f14-paper" (an instance id) and got a 200
with no positions, as any made-up id did, so it told the operator the account
was empty.
"""
from types import SimpleNamespace

import pytest

BROKERAGE = "3f1c2b9e-7a1d-4c55-9a0e-2d4c1b7e8f00"
ALPACA_ROW = {"id": BROKERAGE, "brokerage_type": "alpaca", "alpaca_paper": True,
              "alpaca_base_url": "https://paper-api.alpaca.markets"}
KALSHI_ROW = {"id": "k-uuid", "brokerage_type": "kalshi"}
ROWS = {
    ("BrokerageAccounts", BROKERAGE): ALPACA_ROW,
    ("BrokerageAccounts", "k-uuid"): KALSHI_ROW,
    ("Instances", "f14-paper"): {"id": "f14-paper", "brokerage_id": BROKERAGE},
    ("Instances", "kalshi-paper"): {"id": "kalshi-paper", "brokerage_id": "k-uuid"},
    ("Instances", "lab-unlinked"): {"id": "lab-unlinked"},
}
LIVE_POSITION = {"symbol": "tqqq", "qty": 10, "avg_entry_price": 50.0, "last_price": 55.0, "market_value": 550.0,
                 "unrealized_pnl": 50.0, "unrealized_pnl_pct": 10.0}
FILL = {"ts": "2026-12-01T15:00:00Z", "symbol": "TQQQ", "side": "BUY", "qty": 10, "price": 50.0, "order_id": "o1"}


@pytest.fixture
def api(monkeypatch):
    """(TestClient, api.main, live states by instance id), with the store and the broker stubbed."""
    from fastapi.testclient import TestClient
    from api import main

    live_states: dict = {}

    def get_live_state(conn, iid):
        state = live_states.get(iid)
        if isinstance(state, Exception):
            raise state
        return state

    monkeypatch.setattr(main.db_store, "get", lambda table, key: ROWS.get((table, key)))
    monkeypatch.setattr(main, "action_instances", lambda conn: {"instances": [
        {"id": iid, "brokerage_id": row.get("brokerage_id")}
        for (table, iid), row in ROWS.items() if table == "Instances"]})
    monkeypatch.setattr(main, "action_get_instance", lambda conn, iid: ROWS.get(("Instances", iid)))
    monkeypatch.setattr(main, "action_get_live_state", get_live_state)
    main._ORDER_BOOK_CACHE.clear()
    main.app.dependency_overrides[main.get_current_user] = lambda: {"id": "test-user", "username": "test"}
    main.app.dependency_overrides[main.conn_dependency] = lambda: None
    yield TestClient(main.app), main, live_states
    main.app.dependency_overrides.clear()
    main._ORDER_BOOK_CACHE.clear()


def _direct(monkeypatch, main, result):
    """Stub the direct Alpaca read: result is (cash, positions) or an exception to raise."""
    calls = []

    def fetch(brokerage_id):
        calls.append(brokerage_id)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(main, "_fetch_direct_alpaca_positions", fetch)
    return calls


# --- positions ----------------------------------------------------------------

def test_positions_by_instance_id_resolve_to_its_brokerage(api):
    client, main, live_states = api
    live_states["f14-paper"] = {"cash": "120.5", "positions": [LIVE_POSITION], "broker_fetch_error": None}
    r = client.get("/brokerages/f14-paper/positions")
    assert r.status_code == 200
    body = r.json()
    assert (body["brokerage_id"], body["instance_id"], body["cash"]) == (BROKERAGE, "f14-paper", 120.5)
    assert [(p["symbol"], p["qty"], p["marketValue"]) for p in body["positions"]] == [("TQQQ", 10.0, 550.0)]


def test_positions_by_brokerage_uuid_are_unchanged(api, monkeypatch):
    client, main, live_states = api
    calls = _direct(monkeypatch, main, (300.0, [{"symbol": "GLD", "qty": 2.0, "marketValue": 400.0}]))
    r = client.get(f"/brokerages/{BROKERAGE}/positions")
    assert r.status_code == 200
    assert r.json() == {"brokerage_id": BROKERAGE, "instance_id": None, "cash": 300.0,
                        "positions": [{"symbol": "GLD", "qty": 2.0, "marketValue": 400.0}]}
    assert calls == [BROKERAGE]  # no instance reported holdings, so the account is read from Alpaca


@pytest.mark.parametrize("path", ["positions", "orders", "order-book"])
def test_an_unknown_id_is_a_404_not_an_empty_account(api, path):
    client, _main, _live = api
    r = client.get(f"/brokerages/made-up/{path}")
    assert r.status_code == 404
    assert r.json()["detail"] == "no brokerage or instance with id 'made-up'"


def test_an_instance_without_a_brokerage_is_a_404(api):
    client, _main, _live = api
    r = client.get("/brokerages/lab-unlinked/positions")
    assert r.status_code == 404
    assert r.json()["detail"] == "instance 'lab-unlinked' has no linked brokerage"


def test_a_failed_alpaca_read_with_nothing_else_is_a_502(api, monkeypatch):
    client, main, live_states = api
    live_states["f14-paper"] = {"cash": 99.0, "positions": [], "broker_fetch_error": "positions_unavailable: 500"}
    _direct(monkeypatch, main, RuntimeError("HTTP 500"))
    r = client.get("/brokerages/f14-paper/positions")
    assert r.status_code == 502
    assert r.json()["detail"] == "Couldn't load positions from Alpaca"


def test_a_clean_live_state_with_no_holdings_stands_when_alpaca_fails(api, monkeypatch):
    client, main, live_states = api
    live_states["f14-paper"] = {"cash": 1000.0, "positions": [], "broker_fetch_error": None}
    _direct(monkeypatch, main, RuntimeError("HTTP 500"))
    r = client.get("/brokerages/f14-paper/positions")
    assert r.status_code == 200
    assert (r.json()["cash"], r.json()["positions"]) == (1000.0, [])


def test_a_non_alpaca_account_no_instance_reports_is_a_409(api, monkeypatch):
    client, main, _live = api
    calls = _direct(monkeypatch, main, (None, []))
    r = client.get("/brokerages/kalshi-paper/positions")
    assert r.status_code == 409
    assert "k-uuid" in r.json()["detail"] and "kalshi" in r.json()["detail"]
    assert calls == []


# --- orders -------------------------------------------------------------------

def test_orders_by_instance_id_resolve_to_its_brokerage(api):
    client, _main, live_states = api
    live_states["f14-paper"] = {"recent_trades": [FILL, {**FILL, "symbol": "GLD", "order_id": "o2"}]}
    r = client.get("/brokerages/f14-paper/orders", params={"symbol": "tqqq"})
    assert r.status_code == 200
    assert r.json() == {"brokerage_id": BROKERAGE, "instance_id": "f14-paper", "symbol": "TQQQ", "orders": [
        {"ts": FILL["ts"], "symbol": "TQQQ", "side": "buy", "qty": 10, "price": 50.0, "order_id": "o1"}]}


def test_orders_by_brokerage_uuid_with_no_fills_is_a_real_empty_list(api):
    client, _main, live_states = api
    live_states["f14-paper"] = {"recent_trades": [], "broker_fetch_error": None}
    r = client.get(f"/brokerages/{BROKERAGE}/orders")
    assert r.status_code == 200
    assert r.json() == {"brokerage_id": BROKERAGE, "instance_id": None, "symbol": None, "orders": []}


def test_orders_when_no_live_state_can_be_read_is_a_502(api):
    client, _main, live_states = api
    live_states["f14-paper"] = RuntimeError("store down")
    r = client.get("/brokerages/f14-paper/orders")
    assert r.status_code == 502


def test_orders_of_an_account_no_instance_reports_on_is_a_409(api, monkeypatch):
    client, main, _live = api
    lonely = {"id": "lonely", "brokerage_type": "alpaca"}
    monkeypatch.setattr(main.db_store, "get", lambda table, key: lonely if (table, key) == (
        "BrokerageAccounts", "lonely") else ROWS.get((table, key)))
    r = client.get("/brokerages/lonely/orders")
    assert r.status_code == 409
    assert "brokerage_order_book" in r.json()["detail"]


# --- order book ---------------------------------------------------------------

def test_order_book_takes_an_instance_id(api, monkeypatch):
    client, main, _live = api
    import stock_credential_boundary
    monkeypatch.setattr(stock_credential_boundary, "resolve_alpaca_brokerage_credentials",
                        lambda row, expected_brokerage_id=None: SimpleNamespace(key="k", secret="s"))
    seen = []
    monkeypatch.setattr(main, "_fetch_alpaca_order_book", lambda row, lim: seen.append(row["id"]) or ([], []))
    for _ in range(2):  # the second answer comes from the cache and still names the instance
        r = client.get("/brokerages/f14-paper/order-book")
        assert r.status_code == 200
        assert r.json() == {"brokerage_id": BROKERAGE, "instance_id": "f14-paper", "supported": True, "open": [],
                            "recent": []}
    assert seen == [BROKERAGE]
