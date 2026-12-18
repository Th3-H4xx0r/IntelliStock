"""Per-instance switch that keeps an instance off Alpaca's market-data websocket.

Alpaca allows ONE market-data websocket per login. f14-paper and
slow2x-etf-paper share a login, and after every restart f14-paper connected
first, so slow2x-etf-paper was refused ("connection limit exceeded") and an
operator had to hand the stream over by hand (2026-12-18).

f14-paper never needs the stream: its lane returns no decisions and the
forward mirror sends its orders straight to Alpaca at REST latest-trade
prices. slow2x-etf-paper does need it: its buys go through the unified order
gate, which wants a quote or trade mark at most 30 s old when the buy is
gated, and its lane does not retry a refused buy until the next weekly
rebalance.

``Instances.<id>.market_data_stream = false`` keeps an instance off the
websocket so the other instance on the login always gets it. These tests pin
that the switch works and that an instance WITHOUT the field (alpaca-main,
real money) behaves exactly as before.
"""
from __future__ import annotations

import ast
import os
import sys
import time
import types
from unittest.mock import MagicMock

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

_SRC = open(os.path.join(_BACKEND, "broker.py"), encoding="utf-8").read()
_TREE = ast.parse(_SRC)

import datetime as _dt  # broker.py does `import datetime`

_NS = {"_log": lambda *a, **k: None, "datetime": _dt}
_EXTRACT_FUNCS = {
    "_market_data_stream_enabled",
    "_live_candidate_marks_enabled",
    "_ensure_live_candidate_marks",
}
for _node in _TREE.body:
    if isinstance(_node, ast.FunctionDef) and _node.name in _EXTRACT_FUNCS:
        exec(compile(ast.Module(body=[_node], type_ignores=[]),
                     "broker.py", "exec"), _NS)
b = types.SimpleNamespace(**{n: _NS.get(n) for n in _EXTRACT_FUNCS})


# --- the adapter --------------------------------------------------------------

def _alpaca_client():
    c = MagicMock()
    c.get_account.return_value = MagicMock(
        cash="10000", buying_power="10000", daytrading_buying_power="10000",
        equity="10000", last_equity="10000", pattern_day_trader=False,
        daytrade_count=0, account_blocked=False, trading_blocked=False,
    )
    c.get_all_positions.return_value = []
    c.get_orders.return_value = []
    c._session = None
    return c


@pytest.fixture
def adapter():
    from broker_adapters._wal import InMemoryStore, LiveOrderWAL
    from broker_adapters.alpaca import AlpacaAdapter
    return AlpacaAdapter(
        api_key="k", api_secret="s", paper=True, instance_id="main",
        wal=LiveOrderWAL(InMemoryStore()), seed_trades_from_broker=False,
        initial_value=10000.0, _test_client=_alpaca_client(),
    )


@pytest.fixture
def stub_streams(monkeypatch):
    import alpaca_mark_stream

    created = []

    class StubMarkStream:
        def __init__(self, book, **kwargs):
            self.book = book
            self.kwargs = kwargs
            self.symbols = set()
            self.started = False
            self.stopped = False
            created.append(self)

        def set_symbols(self, symbols):
            self.symbols = {str(s).upper() for s in symbols}

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def subscribed_symbols(self):
            return set(self.symbols)

        def overflow_symbols(self):
            return set()

    monkeypatch.setattr(alpaca_mark_stream, "AlpacaMarkStream", StubMarkStream)
    return created


def test_an_adapter_opens_the_stream_by_default_exactly_as_before(adapter, stub_streams):
    assert adapter.market_data_stream_enabled is True
    status = adapter.start_market_marks(["SPY", "qqq"])
    assert len(stub_streams) == 1
    assert stub_streams[0].book is adapter._market_marks
    assert stub_streams[0].started is True
    assert stub_streams[0].kwargs == {"api_key": "k", "api_secret": "s",
                                      "feed": os.environ.get("ALPACA_DATA_FEED", "iex")}
    assert adapter._mark_stream is stub_streams[0]
    assert status == {"subscribed": ("QQQ", "SPY"), "overflow": ()}


def test_a_disabled_adapter_never_builds_or_starts_a_stream(adapter, stub_streams):
    adapter.disable_market_data_stream()
    assert adapter.market_data_stream_enabled is False
    # Boot, the sleeve and the candidate path all call this; none may connect.
    for symbols in (["SPY"], ["SPY", "GLD"], ()):
        assert adapter.start_market_marks(symbols) == {"subscribed": (), "overflow": ()}
    assert stub_streams == []
    assert adapter._mark_stream is None
    adapter.stop_live_streams()   # nothing to stop, must not raise


def test_disabling_after_a_start_stops_the_running_stream(adapter, stub_streams):
    adapter.start_market_marks(["SPY"])
    running = stub_streams[0]
    adapter.disable_market_data_stream()
    assert running.stopped is True
    assert adapter._mark_stream is None
    adapter.start_market_marks(["SPY"])
    assert len(stub_streams) == 1


def test_rest_quotes_still_mark_when_the_stream_is_disabled(adapter):
    """The REST path is what a stream-less instance runs on."""
    from datetime import datetime, timezone
    from market_marks import MarkSource

    quote = types.SimpleNamespace(bid_price=56.0, ask_price=56.02, bid_size=2,
                                  ask_size=3, timestamp=datetime.now(timezone.utc),
                                  conditions=[])
    client = MagicMock()
    client.get_stock_latest_quote.return_value = {"SSO": quote}
    adapter._rest_quote_client = client
    adapter.disable_market_data_stream()
    assert adapter.fetch_rest_quote_marks(("SSO",)) == ("SSO",)
    assert adapter.get_market_marks()["SSO"].source is MarkSource.REST_QUOTE


# --- the Instances row --------------------------------------------------------

@pytest.mark.parametrize("row", [
    {}, None, {"market_data_stream": None}, {"market_data_stream": True},
    {"market_data_stream": "true"}, {"market_data_stream": "on"},
    {"market_data_stream": "garbage"}, {"clean_room_mode": True},
    "not a dict",
])
def test_an_absent_or_unclear_field_keeps_the_stream_on(row):
    assert b._market_data_stream_enabled is not None, "helper missing from broker.py"
    assert b._market_data_stream_enabled(row) is True


@pytest.mark.parametrize("value", [False, "false", "off", "0", "no", " OFF "])
def test_an_explicit_off_turns_the_stream_off(value):
    assert b._market_data_stream_enabled is not None, "helper missing from broker.py"
    assert b._market_data_stream_enabled({"market_data_stream": value}) is False


def _parents():
    parent = {}
    for node in ast.walk(_TREE):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    return parent


def _enclosing_if(node, parent, needle):
    while node in parent:
        node = parent[node]
        if isinstance(node, ast.If) and needle in ast.unparse(node.test):
            return node
    return None


def test_live_boot_disables_the_stream_only_when_the_row_says_so():
    """The switch is read from the Instances row live boot already loads, and
    it runs before the boot subscribe, inside the Alpaca-only branch."""
    disables = [n for n in ast.walk(_TREE)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "disable_market_data_stream"]
    assert len(disables) == 1, f"expected one call site, found {len(disables)}"
    parent = _parents()
    guard = _enclosing_if(disables[0], parent, "_market_data_stream_enabled")
    assert guard is not None, "the disable call is not behind the row check"
    assert ast.unparse(guard.test) == (
        "not _market_data_stream_enabled(_instance_row_for_clean_room)")
    boot = [n for n in ast.walk(_TREE)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "start_market_marks"
            and ast.unparse(n.func.value) == "live_adapter"
            and n.args and ast.unparse(n.args[0]) == "symbols or ()"]
    assert len(boot) == 1
    alpaca_branch = _enclosing_if(boot[0], parent, "_is_alpaca_runtime")
    assert alpaca_branch is not None
    assert _enclosing_if(disables[0], parent, "_is_alpaca_runtime") is alpaca_branch
    assert disables[0].lineno < boot[0].lineno


# --- buy candidates on a stream-less instance --------------------------------

class _Book:
    def __init__(self):
        self.marked = set()

    def get(self, symbol):
        if symbol not in self.marked:
            return None
        from datetime import datetime, timezone
        from market_marks import MarkQuality, MarkSource, MarketMark, classify_session
        now = datetime.now(timezone.utc)
        return MarketMark(symbol=symbol, price=56.0, bid=55.99, ask=56.01,
                          bid_size=1, ask_size=1, observed_at=now, received_at=now,
                          source=MarkSource.REST_QUOTE, feed="iex",
                          quality=MarkQuality.SINGLE_EXCHANGE,
                          session=classify_session(now))


class _CandidateAdapter:
    """The surface _ensure_live_candidate_marks reads on AlpacaAdapter."""

    def __init__(self):
        self._market_marks = _Book()
        self._mark_stream = None
        self.rest_calls = []

    def start_market_marks(self, symbols):
        return {"subscribed": (), "overflow": ()}

    def fetch_rest_quote_marks(self, symbols):
        self.rest_calls.append(tuple(symbols))
        self._market_marks.marked.update(symbols)
        return tuple(symbols)


class _StreamlessAdapter(_CandidateAdapter):
    market_data_stream_enabled = False


class _StreamingAdapter(_CandidateAdapter):
    market_data_stream_enabled = True


def _buys(*symbols):
    spec = {"strategy": "strategy_etf_allocation", "config": {}}
    return [(spec, {s: 1 for s in symbols}, {}, {})]


def test_a_streamless_instance_goes_straight_to_rest_quotes():
    """No websocket will ever mark these, so waiting for one only ages the
    tick: the REST fallback runs at once."""
    a = _StreamlessAdapter()
    started = time.monotonic()
    new, still = b._ensure_live_candidate_marks(
        a, _buys("SSO", "QLD"), [], wait_seconds=5.0)
    assert time.monotonic() - started < 2.0
    assert a.rest_calls == [("QLD", "SSO")]
    assert (new, still) == (["QLD", "SSO"], [])


@pytest.mark.parametrize("cls", [_CandidateAdapter, _StreamingAdapter])
def test_a_streaming_or_unflagged_instance_still_waits_for_the_stream_first(cls):
    """alpaca-main's adapter carries no flag change: it waits for the stream
    exactly as before, and only then asks REST."""
    a = cls()
    started = time.monotonic()
    new, still = b._ensure_live_candidate_marks(
        a, _buys("SSO"), [], wait_seconds=1.0)
    assert time.monotonic() - started >= 0.9
    assert a.rest_calls == [("SSO",)]
    assert (new, still) == (["SSO"], [])


# --- the API: how an operator sets it -----------------------------------------

ADMIN = {"id": "admin-1", "username": "root", "role": "admin"}


@pytest.fixture
def patched(monkeypatch):
    from fastapi.testclient import TestClient

    from api import main
    import interactive_utils as iu

    seen: dict = {}
    monkeypatch.setattr(iu, "ensure_instances_table", lambda conn: None)
    monkeypatch.setattr(iu, "_resolve_instance_doc",
                        lambda conn, iid: {"id": iid, "name": "old"})
    monkeypatch.setattr(iu.store, "update",
                        lambda table, key, patch: seen.update(table=table, key=key,
                                                              patch=dict(patch)))
    monkeypatch.setattr(iu.store, "get", lambda table, key: {"id": key})
    main.app.dependency_overrides[main.get_current_user] = lambda: ADMIN
    main.app.dependency_overrides[main.conn_dependency] = lambda: None
    try:
        yield TestClient(main.app), seen
    finally:
        main.app.dependency_overrides.clear()


def test_patch_turns_the_stream_off_for_one_instance(patched):
    client, seen = patched
    res = client.patch("/instances/f14-paper", json={"market_data_stream": False})
    assert res.status_code == 200, res.text
    assert seen["table"] == "Instances" and seen["key"] == "f14-paper"
    assert seen["patch"] == {"market_data_stream": False}


def test_patch_can_turn_it_back_on(patched):
    client, seen = patched
    res = client.patch("/instances/f14-paper", json={"market_data_stream": True})
    assert res.status_code == 200, res.text
    assert seen["patch"] == {"market_data_stream": True}


def test_a_patch_without_the_field_never_writes_it(patched):
    client, seen = patched
    res = client.patch("/instances/alpaca-main", json={"name": "EB live"})
    assert res.status_code == 200, res.text
    assert seen["patch"] == {"name": "EB live"}
