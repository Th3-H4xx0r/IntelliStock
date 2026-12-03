"""get_account_summary (/widget/accounts) reads each brokerage once, all at once,
within a deadline, and answers what the sequential version answered.

It took 21.7-46.6 s in production (8 of 8 MCP calls, median 25.9 s): 24
linked instances on 6 brokerages, and for EVERY instance the full instance (with
its backtests), its brokerage's portfolio history and a full broker live state,
one after the other -- 17 instances share one account, so that account was read
17 times. The positions and orders routes walked the same instance list.

The parity tests run the old sequential handler, kept verbatim below, and the
new one against one fake world and compare the answers.
"""
from __future__ import annotations

import threading
import time
from collections import Counter

import pytest

import account_snapshots
from account_snapshots import Late, Snapshot, SnapshotCache


def _hist(value, points=2):
    ts = [1781136000000 + i * 900_000 for i in range(points)]
    vals = [value - (points - 1 - i) for i in range(points)]
    return {"timestamps": ts, "values": vals, "current_value": value,
            "change_abs": float(points - 1), "change_pct": 0.5}


def _pos(symbol, mv, pct):
    return {"symbol": symbol, "qty": 1.0, "market_value": mv, "unrealized_pnl_pct": pct}


class World:
    """Instances, brokerages, broker accounts and LiveState rows, behind the
    seams both handlers call. history/broker values may be an exception to
    raise; delay is seconds a brokerage's broker takes to answer."""

    def __init__(self, links, history, broker, rows=None, delay=None, barrier=None):
        self.links = dict(links)            # instance id -> brokerage id (or None)
        self.history = dict(history)        # brokerage -> history dict / None / exception
        self.broker = dict(broker)          # brokerage -> positions list / exception
        self.rows = dict(rows or {})        # instance id -> LiveState row
        self.delay = dict(delay or {})
        self.barrier = barrier
        self.calls = Counter()
        self._lock = threading.Lock()

    def _count(self, key):
        with self._lock:
            self.calls[key] += 1

    def action_instances(self, conn):
        return {"instances": [{"id": iid, "name": iid.upper(), "brokerage_id": bid, "kind": None}
                              for iid, bid in self.links.items()]}

    def action_get_instance(self, conn, iid):
        self._count("get_instance")
        bid = self.links[iid]
        return {"id": iid, "name": iid.upper(), "brokerage_id": bid,
                "brokerage": {"id": bid, "brokerage_type": "alpaca"} if bid else None, "backtests": []}

    def action_get_portfolio_history(self, conn, bid, rng):
        assert rng == "1D"
        self._count(("history", bid))
        if self.barrier is not None:
            self.barrier.wait()
        time.sleep(self.delay.get(bid, 0.0))
        value = self.history[bid]
        if isinstance(value, Exception):
            raise value
        return dict(value) if isinstance(value, dict) else value

    def action_get_live_state(self, conn, iid):
        """What the real one returns: the broker's positions, else the bot's
        LiveState row marked broker_fetch_error, else LiveInstanceNotFoundError."""
        from interactive_utils import LiveInstanceNotFoundError
        self._count(("live", iid))
        bid = self.links[iid]
        time.sleep(self.delay.get(bid, 0.0))
        value = self.broker.get(bid, RuntimeError("no broker"))
        if not isinstance(value, Exception):
            return {"positions": [dict(p) for p in value], "cash": 1.0, "broker_fetch_error": None}
        row = self.rows.get(iid)
        if row is not None:
            return {**row, "broker_fetch_error": "broker_api_error: %s" % value}
        raise LiveInstanceNotFoundError("no live state for %s" % iid)

    def live_state_row(self, r, conn, iid):
        self._count(("row", iid))
        return self.rows.get(iid)


@pytest.fixture
def world(monkeypatch):
    """Install a World (call it with the world's arguments) and a fresh read cache."""
    from api import main
    import live_state

    def install(*args, **kwargs):
        w = World(*args, **kwargs)
        for name in ("action_instances", "action_get_instance", "action_get_portfolio_history",
                     "action_get_live_state"):
            monkeypatch.setattr(main, name, getattr(w, name))
        monkeypatch.setattr(live_state, "get_live_state", w.live_state_row)
        return w

    monkeypatch.setattr(main, "_widget_reads_cache", None)
    yield install
    monkeypatch.setattr(main, "_widget_reads_cache", None)


def _old_widget_accounts(conn):
    """The handler before this change, verbatim but for the main. prefixes."""
    from api import main
    import time as _time
    out = []
    unavailable = []
    try:
        res = main.action_instances(conn)
        inst_list = res.get("instances", []) if isinstance(res, dict) else (res or [])
    except Exception:
        inst_list = []
    for inst in (inst_list or []):
        iid = str((inst or {}).get("id") or "")
        if not iid:
            continue
        full = inst
        try:
            full = main.action_get_instance(conn, iid) or inst
        except Exception:
            pass
        bid = main._widget_brokerage_id(full)
        hist = None
        reason = "no portfolio history"
        if bid:
            try:
                hist = main.action_get_portfolio_history(conn, bid, "1D")
            except Exception as exc:
                hist = None
                reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        if not isinstance(hist, dict):
            if bid:
                unavailable.append({"instance_id": iid, "brokerage_id": str(bid), "reason": reason[:200]})
            continue
        positions = []
        try:
            positions = main._widget_positions_from_live_state(main.action_get_live_state(conn, iid))
        except Exception:
            positions = []
        try:
            acct = main._widget_account(inst, hist, positions)
            acct["brokerage_id"] = str(bid)
            if acct["accountValue"] > 0 or acct["intradayPoints"]:
                out.append(acct)
        except Exception as exc:
            unavailable.append({"instance_id": iid, "brokerage_id": str(bid), "reason": type(exc).__name__})
            continue
    return {"accounts": out, "unavailable": unavailable, "synced_at": int(_time.time())}


def _new_widget_accounts(fresh=False):
    from api import main
    return main.api_widget_accounts(fresh=fresh, conn=None, current_user={"id": "u1"})


def _comparable(payload):
    """The answer without its clocks (synced_at, and the new as_of)."""
    return {"accounts": [{k: v for k, v in a.items() if k != "as_of"} for a in payload["accounts"]],
            "unavailable": payload["unavailable"]}


PARITY_LINKS = {
    "a": "B1", "b": "B1", "j": "B1",       # three instances share one account
    "c": "B2",                             # its broker fails
    "d": "B3",                             # a Kalshi account
    "e": None,                             # no brokerage: not an account
    "f": "B4", "g": "B4",                  # history reads, positions do not
    "h": "B5",                             # history answers nothing usable
    "i": "B6",                             # an empty account: no value, no curve
}
PARITY_HISTORY = {
    "B1": _hist(6000.0), "B2": RuntimeError("Alpaca 503"),
    "B3": ValueError("Unsupported brokerage type: kalshi"), "B4": _hist(9000.0, points=3),
    "B5": None, "B6": {"timestamps": [], "values": [], "current_value": 0.0, "change_abs": 0.0,
                       "change_pct": 0.0},
}
PARITY_BROKER = {
    "B1": [_pos("TQQQ", 3000.0, 4.5), _pos("GLD", 1500.0, -1.25)],
    "B2": [], "B3": RuntimeError("unsupported_broker_type: kalshi"),
    "B4": RuntimeError("positions_unavailable: 500"), "B5": [], "B6": [],
}
PARITY_ROWS = {"f": {"positions": [_pos("XLE", 800.0, 2.0)]}}  # g has no LiveState row


def test_parity_with_the_sequential_handler(world):
    w = world(PARITY_LINKS, PARITY_HISTORY, PARITY_BROKER, PARITY_ROWS)
    old = _old_widget_accounts(None)
    old_calls = Counter(w.calls)
    w.calls.clear()
    new = _new_widget_accounts()
    assert _comparable(new) == _comparable(old)
    # Spelled out, so the parity is not two copies of one mistake.
    assert [(a["id"], a["brokerage_id"], [p["symbol"] for p in a["positions"]]) for a in new["accounts"]] == [
        ("a", "B1", ["TQQQ", "GLD"]), ("b", "B1", ["TQQQ", "GLD"]), ("j", "B1", ["TQQQ", "GLD"]),
        ("f", "B4", ["XLE"]), ("g", "B4", [])]
    assert new["unavailable"] == [
        {"instance_id": "c", "brokerage_id": "B2", "reason": "RuntimeError"},
        {"instance_id": "d", "brokerage_id": "B3", "reason": "Unsupported brokerage type: kalshi"},
        {"instance_id": "h", "brokerage_id": "B5", "reason": "no portfolio history"},
    ]
    assert all(isinstance(a["as_of"], int) and a["as_of"] <= new["synced_at"] for a in new["accounts"])
    # The old handler read the shared account once per instance, and every full instance.
    assert old_calls[("history", "B1")] == 3 and old_calls["get_instance"] == len(PARITY_LINKS)
    assert w.calls["get_instance"] == 0
    for bid in ("B1", "B2", "B3", "B4", "B5", "B6"):
        assert w.calls[("history", bid)] == 1, bid
    assert sum(n for key, n in w.calls.items() if key[0] == "live") == 6  # one per brokerage


def test_a_list_row_without_brokerage_id_still_resolves_through_the_full_instance(world, monkeypatch):
    from api import main
    w = world({"a": "B1"}, {"B1": _hist(100.0)}, {"B1": []})
    monkeypatch.setattr(main, "action_instances", lambda conn: {"instances": [{"id": "a", "name": "A"}]})
    res = _new_widget_accounts()
    assert [(a["id"], a["brokerage_id"]) for a in res["accounts"]] == [("a", "B1")]
    assert w.calls["get_instance"] == 1


def test_a_broker_slower_than_the_deadline_is_unavailable_and_lands_in_the_cache(world, monkeypatch):
    monkeypatch.setattr(account_snapshots, "DEADLINE_S", 0.25)
    links = {"fast": "B1", "slow": "B2", "slow2": "B2"}
    w = world(links, {"B1": _hist(100.0), "B2": _hist(200.0)}, {"B1": [], "B2": []}, delay={"B2": 0.8})
    started = time.perf_counter()
    first = _new_widget_accounts()
    elapsed = time.perf_counter() - started
    assert elapsed < 0.7, elapsed  # the deadline, not the slow broker
    assert [a["id"] for a in first["accounts"]] == ["fast"]
    reason = "the broker did not answer within 0.25 s; try again shortly"
    assert first["unavailable"] == [{"instance_id": "slow", "brokerage_id": "B2", "reason": reason},
                                    {"instance_id": "slow2", "brokerage_id": "B2", "reason": reason}]
    # The late read kept running and is served once it lands; nothing reads it twice.
    time.sleep(1.0)
    second = _new_widget_accounts()
    assert [a["id"] for a in second["accounts"]] == ["fast", "slow", "slow2"]
    assert second["unavailable"] == []
    assert w.calls[("history", "B2")] == 1


def test_distinct_brokerages_are_read_once_each_and_at_the_same_time(world):
    # Each history read waits until all four are in flight: a sequential
    # handler would break the barrier (2 s) and report all four unavailable.
    links = {f"{b}-{n}": b for b in ("B1", "B2", "B3", "B4") for n in range(3)}
    barrier = threading.Barrier(4, timeout=2.0)
    w = world(links, {b: _hist(1000.0) for b in ("B1", "B2", "B3", "B4")},
              {b: [_pos("SPY", 10.0, 1.0)] for b in ("B1", "B2", "B3", "B4")},
              delay={b: 0.3 for b in ("B1", "B2", "B3", "B4")}, barrier=barrier)
    started = time.perf_counter()
    res = _new_widget_accounts()
    elapsed = time.perf_counter() - started
    assert res["unavailable"] == []
    assert len(res["accounts"]) == 12
    assert elapsed < 1.0, elapsed  # 4 x 0.3 s history + 4 x 0.3 s holdings, overlapped
    for b in ("B1", "B2", "B3", "B4"):
        assert w.calls[("history", b)] == 1
        assert w.calls[("live", f"{b}-0")] == 1
        assert w.calls[("live", f"{b}-1")] == 0 and w.calls[("live", f"{b}-2")] == 0


def test_reads_are_reused_for_fresh_s_and_fresh_true_reads_again(world):
    w = world({"a": "B1", "b": "B1"}, {"B1": _hist(100.0)}, {"B1": []})
    first = _new_widget_accounts()
    second = _new_widget_accounts()
    assert _comparable(first) == _comparable(second)
    assert w.calls[("history", "B1")] == 1
    _new_widget_accounts(fresh=True)
    assert w.calls[("history", "B1")] == 2


def test_a_failed_read_is_never_served_as_data(world):
    w = world({"a": "B1"}, {"B1": RuntimeError("Alpaca 503")}, {"B1": []})
    assert _new_widget_accounts()["unavailable"][0]["reason"] == "RuntimeError"
    w.history["B1"] = _hist(100.0)
    assert [a["id"] for a in _new_widget_accounts()["accounts"]] == ["a"]
    assert w.calls[("history", "B1")] == 2


def test_an_instance_of_another_kind_reads_its_own_holdings(world, monkeypatch):
    """Equity instances on one brokerage share one holdings read; a crypto
    instance may trade on credentials of its own, so it is read for itself,
    whatever its place in the list."""
    from api import main
    w = world({"x": "B1", "a": "B1", "b": "B1"}, {"B1": _hist(500.0)}, {"B1": [_pos("SPY", 400.0, 1.0)]})
    crypto_book = {"positions": [_pos("BTC/USD", 90.0, 3.0)], "cash": 1.0, "broker_fetch_error": None}
    equity_read = w.action_get_live_state
    kinds = {"x": "crypto"}

    def get_live_state(conn, iid):
        if iid == "x":
            w._count(("live", iid))
            return dict(crypto_book)
        return equity_read(conn, iid)

    def instances(conn):
        rows = World.action_instances(w, conn)["instances"]
        return {"instances": [{**row, "kind": kinds.get(row["id"])} for row in rows]}

    monkeypatch.setattr(main, "action_get_live_state", get_live_state)
    monkeypatch.setattr(main, "action_instances", instances)
    old = _old_widget_accounts(None)
    w.calls.clear()
    new = _new_widget_accounts()
    assert _comparable(new) == _comparable(old)
    assert [(a["id"], [p["symbol"] for p in a["positions"]]) for a in new["accounts"]] == [
        ("x", ["BTC/USD"]), ("a", ["SPY"]), ("b", ["SPY"])]
    assert (w.calls[("live", "x")], w.calls[("live", "a")], w.calls[("live", "b")]) == (1, 1, 0)


# --- the cache itself ----------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def pool():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as executor:
        yield executor


def test_a_hit_past_refresh_after_is_served_and_refreshed_once_in_the_background(pool):
    clock, calls = _Clock(), []
    cache = SnapshotCache(lambda key: calls.append(key) or len(calls), pool=pool, fresh_s=15, refresh_after_s=5,
                          clock=clock)
    assert cache.get_many(["k"])["k"].value == 1
    clock.now += 2
    assert cache.get_many(["k"])["k"].value == 1 and calls == ["k"]      # fresh: no read
    clock.now += 4
    assert cache.get_many(["k"])["k"].value == 1                          # stale: served...
    for _ in range(50):
        if cache.get_many(["k"])["k"].value == 2:
            break
        time.sleep(0.01)
    assert calls == ["k", "k"]                                            # ...and read once more
    clock.now += 20
    assert cache.get_many(["k"])["k"].value == 3                          # expired: read now


def test_concurrent_callers_share_one_read(pool):
    calls, gate = [], threading.Event()

    def fetch(key):
        calls.append(key)
        gate.wait(2)
        return "v"

    cache = SnapshotCache(fetch, pool=pool)
    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.get_many(["k"], deadline_s=3)["k"]))
               for _ in range(6)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    gate.set()
    for t in threads:
        t.join()
    assert calls == ["k"]
    assert [r.value for r in results] == ["v"] * 6


def test_late_and_failed_reads_are_not_stored(pool):
    gate = threading.Event()
    outcomes = iter([RuntimeError("boom"), "late", "ok"])

    def fetch(key):
        value = next(outcomes)
        if isinstance(value, Exception):
            raise value
        if value == "late":
            gate.wait(2)
        return value

    cache = SnapshotCache(fetch, pool=pool)
    assert isinstance(cache.get_many(["k"])["k"], RuntimeError)
    assert isinstance(cache.get_many(["k"], deadline_s=0.05)["k"], Late)
    gate.set()
    time.sleep(0.1)
    hit = cache.get_many(["k"])["k"]
    assert isinstance(hit, Snapshot) and hit.value == "late"   # the late read landed


# --- positions and orders: one live state per account, no full instances -----

BROKERAGE = "B1"


@pytest.fixture
def brokerage_api(monkeypatch):
    from api import main
    calls = Counter()
    live = {}
    rows = {}

    def get_live_state(conn, iid):
        calls["live"] += 1
        value = live.get(iid)
        if isinstance(value, Exception):
            raise value
        return value

    def get_instance(conn, iid):
        calls["get_instance"] += 1
        raise AssertionError("the instance list already names the brokerage")

    def direct(brokerage_id):
        calls["direct"] += 1
        return 7.0, []

    import live_state
    monkeypatch.setattr(main, "_resolve_brokerage_ref",
                        lambda ref: (BROKERAGE, None, {"id": BROKERAGE, "brokerage_type": "alpaca"}))
    monkeypatch.setattr(main, "action_instances", lambda conn: {"instances": [
        {"id": f"i{n}", "brokerage_id": BROKERAGE} for n in range(17)] + [{"id": "other", "brokerage_id": "B2"}]})
    monkeypatch.setattr(main, "action_get_instance", get_instance)
    monkeypatch.setattr(main, "action_get_live_state", get_live_state)
    monkeypatch.setattr(main, "_fetch_direct_alpaca_positions", direct)
    monkeypatch.setattr(live_state, "get_live_state",
                        lambda r, conn, iid: calls.update(["row"]) or rows.get(iid))
    return main, calls, live, rows


def test_an_empty_account_read_cleanly_is_read_once(brokerage_api):
    main, calls, live, _rows = brokerage_api
    for n in range(17):
        live[f"i{n}"] = {"cash": 50.0, "positions": [], "recent_trades": [], "broker_fetch_error": None}
    res = main.api_brokerage_positions(BROKERAGE, conn=None, current_user={})
    assert res == {"brokerage_id": BROKERAGE, "instance_id": None, "cash": 50.0, "positions": []}
    assert (calls["live"], calls["get_instance"], calls["direct"]) == (1, 0, 0)
    calls.clear()
    orders = main.api_brokerage_orders(BROKERAGE, symbol="", limit=50, conn=None, current_user={})
    assert orders["orders"] == [] and (calls["live"], calls["get_instance"]) == (1, 0)


def test_after_a_failed_broker_read_the_other_instances_report_from_their_rows(brokerage_api):
    from interactive_utils import LiveInstanceNotFoundError
    main, calls, live, rows = brokerage_api
    live["i0"] = LiveInstanceNotFoundError("broker failed, no row")
    rows["i3"] = {"cash": 12.0, "positions": [{"symbol": "gld", "qty": 1, "market_value": 200.0}],
                  "recent_trades": [{"ts": "t", "symbol": "GLD", "side": "buy", "qty": 1, "price": 200.0,
                                     "order_id": "o1"}]}
    res = main.api_brokerage_positions(BROKERAGE, conn=None, current_user={})
    assert [(p["symbol"], p["marketValue"]) for p in res["positions"]] == [("GLD", 200.0)]
    assert res["cash"] == 12.0
    assert calls["live"] == 1 and calls["row"] == 3  # i1, i2, i3: rows only, never the broker again
    calls.clear()
    orders = main.api_brokerage_orders(BROKERAGE, symbol="", limit=50, conn=None, current_user={})
    assert [o["order_id"] for o in orders["orders"]] == ["o1"]
    assert calls["live"] == 1 and calls["row"] == 3


def test_an_empty_read_of_another_kind_does_not_answer_for_the_account(brokerage_api, monkeypatch):
    main, calls, live, _rows = brokerage_api
    monkeypatch.setattr(main, "action_instances", lambda conn: {"instances": [
        {"id": "crypto", "brokerage_id": BROKERAGE, "kind": "crypto"},
        {"id": "i0", "brokerage_id": BROKERAGE, "kind": None},
        {"id": "i1", "brokerage_id": BROKERAGE, "kind": None}]})
    live["crypto"] = {"cash": 1.0, "positions": [], "recent_trades": [], "broker_fetch_error": None}
    live["i0"] = {"cash": 50.0, "positions": [{"symbol": "spy", "qty": 1, "market_value": 600.0}],
                  "recent_trades": [{"ts": "t", "symbol": "SPY", "side": "buy", "qty": 1, "price": 600.0,
                                     "order_id": "o9"}], "broker_fetch_error": None}
    res = main.api_brokerage_positions(BROKERAGE, conn=None, current_user={})
    assert [p["symbol"] for p in res["positions"]] == ["SPY"] and res["cash"] == 50.0
    assert calls["live"] == 2 and calls["direct"] == 0
    calls.clear()
    orders = main.api_brokerage_orders(BROKERAGE, symbol="", limit=50, conn=None, current_user={})
    assert [o["order_id"] for o in orders["orders"]] == ["o9"] and calls["live"] == 2


# --- a cold live state reads its 1M history alongside the client's reads -----

def test_an_uncached_live_state_reads_its_history_alongside_the_client(monkeypatch):
    """The 1M history took a cold get_live_state to 1.4 s, read after the
    account, positions and orders. It now overlaps them, and the client is
    still used from one thread only."""
    from types import SimpleNamespace
    import live_broker_fetch as fetch

    client_threads, history_threads = set(), set()

    class Client:
        def _call(self):
            client_threads.add(threading.get_ident())
            time.sleep(0.2)

        def get_account(self):
            self._call()
            return SimpleNamespace(cash="100", equity="6100", buying_power="200", last_equity="6000",
                                   account_number="PA1", id="x")

        def get_all_positions(self):
            self._call()
            return []

        def get_orders(self, filter=None):
            self._call()
            return []

    def history(creds):
        history_threads.add(threading.get_ident())
        time.sleep(0.5)
        return [{"ts": "2026-12-01T00:00:00+00:00", "value": 6000.0}]

    monkeypatch.setattr(fetch, "_get_alpaca_client", lambda *_a: Client())
    monkeypatch.setattr(fetch, "_alpaca_portfolio_history", history)
    monkeypatch.setattr(fetch, "_ph_cache", {})
    pytest.importorskip("alpaca.trading.requests")  # imported before the clock starts
    started = time.perf_counter()
    state = fetch._fetch_alpaca("inst", {"paper": True})
    elapsed = time.perf_counter() - started
    assert state["portfolio_history"] == [{"ts": "2026-12-01T00:00:00+00:00", "value": 6000.0}]
    assert state["day_pnl"] == 100.0
    assert elapsed < 0.95, elapsed  # 3 x 0.2 s alongside 0.5 s, not 1.1 s in a row
    assert client_threads == {threading.get_ident()}
    assert history_threads and history_threads.isdisjoint(client_threads)
