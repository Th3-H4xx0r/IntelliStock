"""The broker status a swing / wheel card shows after an approval.

The decision route answers `order` (state sending), the card polls GET
.../swing/signals/{id} until the broker answers, and every list row carries
the same block, so the status survives a reload. These tests drive the REAL
producers: the decision route over live_state's LiveCommands queue, the
broker's _execute_swing_approval (lifted from broker.py), LiveOrderService
and the LiveOrderLifecycle rows its store writes, then the worker's
complete/fail step, and read the card back over HTTP."""
import datetime as datetime_module
import threading
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

import interactive_utils
import live_state
import nexus_runtime_state
from broker_adapters.base import CashDTO
from broker_adapters.errors import InsufficientBuyingPower
from live_orders import BrokerOrderEvent, LifecycleState, OrderLifecycleStore
from live_orders.service import LiveOrderService
from swing_broker_harness import extract
from swing_live_fixtures import RTH, equity_snapshot
from swing_trader import notify, signals_store
from swing_trader.refdata import SIGNALS_TABLE

IID = "swing-paper"
LANES = [{"strategy": "strategy_swing", "config": {"strategy_swing_enabled": True}},
         {"strategy": "strategy_wheel", "config": {"strategy_wheel_enabled": True}}]
LIVE = 100.5


@pytest.fixture
def world(store, monkeypatch):
    from fastapi.testclient import TestClient

    from api import main

    for module in (interactive_utils, signals_store, live_state, nexus_runtime_state):
        monkeypatch.setattr(module, "store", store)
    monkeypatch.setattr(live_state, "ensure_tables", lambda r=None, conn=None: None)
    notices = []
    monkeypatch.setattr(notify, "_sink", lambda **kwargs: notices.append(kwargs))
    store.insert("Instances", [{"id": IID, "name": IID, "runCommand": True},
                               {"id": "other", "name": "other", "runCommand": True}])
    main.app.dependency_overrides[main.conn_dependency] = lambda: None
    main.app.dependency_overrides[main.get_current_user] = lambda: {"id": "u1",
                                                                    "username": "pranav"}
    try:
        yield NS(api=TestClient(main.app), store=store, notices=notices)
    finally:
        main.app.dependency_overrides.pop(main.conn_dependency, None)
        main.app.dependency_overrides.pop(main.get_current_user, None)


class Adapter:
    """What the approval handler and build_approved_order read."""
    _account_equity = 60_000.0

    def __init__(self, mark=LIVE):
        observed = NS(price=mark, observed_at=RTH) if mark is not None else None
        self._market_marks = NS(get=lambda symbol: observed)

    def fetch_rest_quote_marks(self, symbols):
        return tuple(symbols)

    def get_latest_trades(self, symbols):
        return {}

    def list_option_positions(self):
        return []

    def list_open_orders(self, limit=200):
        return []

    def refresh_cash(self):
        return CashDTO(cash=60_000.0, buying_power=60_000.0, daytrading_buying_power=0.0)

    def get_account_options(self):
        return {"cash": 60_000.0, "equity": 60_000.0}


def accepted(**kw):
    """Alpaca's answer to a POST it took: accepted, nothing filled."""
    return NS(broker_order_id="broker-1", id="broker-1",
              client_order_id=kw["client_order_id"], symbol=kw["symbol"],
              side=kw["side"], qty=kw["qty"], status="accepted", filled_qty="0",
              filled_avg_price=None)


def service(transport=accepted, **snapshot):
    """The unified order service over the Postgres lifecycle backend (the
    FakeStore here), so the rows are the ones the API reads in production."""
    limits = dict(quote_price=Decimal(str(LIVE)), available_cash=Decimal("60000"))
    limits.update(snapshot)
    return LiveOrderService(
        account_id="acct-1", instance_id=IID,
        snapshot_provider=lambda intent: equity_snapshot(intent, **limits),
        transport=transport,
        lifecycle_store=OrderLifecycleStore(nexus_runtime_state.PostgresLifecycleBackend()))


def handler():
    return extract(
        ("_execute_swing_approval", "_lane_config", "_approval_live_price",
         "_build_bracket_intent", "_build_option_intent",
         "_refresh_option_quote", "_truthy", "_merged_strategy_settings",
         "_swing_exit_held_after_close"),
        assigns=("_live_option_quotes", "_LANE_ENABLE_FLAGS"),
        namespace={"datetime": datetime_module,
                   "_live_order_dependency_lock": threading.Lock(),
                   "_live_order_dependency_state": {"risk_snapshot_id": "risk-1"},
                   "_approval_control_overlay":
                       lambda adapter, *, instance_key, now_utc=None: {}},
        check=("_execute_swing_approval", "_lane_config",
               "_approval_live_price"))["_execute_swing_approval"]


def pending(symbol="AAPL", *, lane="swing", instance_id=IID, regrade=None):
    doc = signals_store.new_signal(
        instance_id=instance_id, lane=lane, symbol=symbol, session="2026-10-05",
        score=62, recommendation="review", reasoning="r", key_risks=[],
        size_adjustment=1.0,
        proposal={"entry": 98.0, "stop": 92.12, "target": 106.82, "shares": 76},
        status="pending", created_at="2026-10-05T13:00:00+00:00")
    if regrade is not None:
        doc["regrade"] = regrade
    signals_store.insert_signal(doc)
    return doc["id"]


def approve(world, sid, decision="approve"):
    res = world.api.post(f"/instances/{IID}/swing/signals/{sid}/decision",
                         json={"decision": decision})
    assert res.status_code == 200, res.text
    # The approval was made at 10:59 ET on the fixtures' trading day, which
    # is the day the broker handler runs on (it places only today's).
    world.store.update(SIGNALS_TABLE, sid, {"decided_at": (RTH - timedelta(minutes=1)).isoformat()})
    return res.json()


def broker_runs(world, command_id, order_service, adapter=None):
    """The broker's command worker: run the handler, then complete or fail
    the command with what it returned (broker._live_state_command_worker)."""
    cmd = live_state.get_command(None, None, command_id)
    ok, error, result = handler()(adapter or Adapter(), cmd["payload"], order_service,
                                  cached_strategies=LANES, now_utc=RTH)
    if ok:
        live_state.complete_command(None, None, command_id, result=result)
    else:
        live_state.fail_command(None, None, command_id, error=error)
    return ok, error


def card(world, sid):
    res = world.api.get(f"/instances/{IID}/swing/signals/{sid}")
    assert res.status_code == 200, res.text
    return res.json()["signal"]


def broker_event(order_service, sid, state, *, qty="0", price=None, reason=""):
    """An Alpaca trade update for the signal's order, through the service."""
    key = signals_store.get_signal(sid)["order_client_id"]
    record = order_service.lifecycle_store.get(key)
    order_service.apply_broker_event(BrokerOrderEvent(
        event_id=f"{state.value}-{qty}", account_id="acct-1", instance_id=IID,
        client_order_id=key, broker_order_id="broker-1", symbol=record.intent.symbol,
        side=record.intent.side, state=state, cumulative_quantity=Decimal(qty),
        cumulative_average_price=Decimal(price) if price else None,
        cumulative_fees=Decimal("0"), occurred_at=RTH + timedelta(minutes=1),
        reason=reason))


# -- the approval's own answer ------------------------------------------------------

def test_an_approval_answers_sending_beside_the_old_fields(world):
    sid = pending()
    body = approve(world, sid)
    # The published iOS build reads signal and command_id; both are unchanged.
    assert body["command_id"] and body["signal"]["status"] == "approved"
    order = body["order"]
    assert (order["state"], order["waiting"], order["terminal"], order["reason"],
            order["command_id"]) == ("sending", True, False, None, body["command_id"])
    assert body["signal"]["order"] == order
    # Nothing has reached a broker yet: the card says so, never "sent".
    assert card(world, sid)["order"]["state"] == "sending"


def test_a_rejection_reaches_no_broker_and_has_no_order(world):
    sid = pending()
    res = world.api.post(f"/instances/{IID}/swing/signals/{sid}/decision",
                         json={"decision": "reject"})
    assert res.status_code == 200
    assert res.json()["order"] is None and res.json()["signal"]["order"] is None
    assert card(world, sid)["order"] is None


# -- success, and an outcome that arrives later ----------------------------------------

def test_an_accepted_order_reads_working_then_partially_filled_then_filled(world):
    sid = pending()
    command_id = approve(world, sid)["command_id"]
    svc = service()
    assert broker_runs(world, command_id, svc) == (True, "")
    order = card(world, sid)["order"]
    assert (order["state"], order["waiting"], order["terminal"]) == ("working", False, False)
    assert (order["qty"], order["filled_qty"], order["broker_order_id"]) == (74.0, 0.0,
                                                                            "broker-1")
    assert order["client_order_id"] == signals_store.get_signal(sid)["order_client_id"]
    broker_event(svc, sid, LifecycleState.PARTIAL, qty="30", price="100.55")
    order = card(world, sid)["order"]
    assert (order["state"], order["filled_qty"], order["avg_price"]) == (
        "partially_filled", 30.0, 100.55)
    broker_event(svc, sid, LifecycleState.FILLED, qty="74", price="100.6")
    order = card(world, sid)["order"]
    assert (order["state"], order["terminal"], order["qty"], order["filled_qty"],
            order["avg_price"], order["reason"]) == ("filled", True, 74.0, 74.0, 100.6, None)


def test_a_list_read_carries_the_same_status_so_it_survives_a_reload(world):
    sid = pending()
    svc = service()
    broker_runs(world, approve(world, sid)["command_id"], svc)
    broker_event(svc, sid, LifecycleState.FILLED, qty="74", price="100.6")
    rows = world.api.get(f"/instances/{IID}/swing/signals",
                         params={"status": "submitted"}).json()["signals"]
    (row,) = rows
    assert row["id"] == sid and row["order"]["state"] == "filled"
    assert row["order"] == card(world, sid)["order"]


# -- refusals -------------------------------------------------------------------------

def test_a_broker_refusal_reads_rejected_with_the_reason_in_plain_words(world):
    def refuse(**kw):
        raise InsufficientBuyingPower("insufficient buying power for order")

    sid = pending()
    ok, error = broker_runs(world, approve(world, sid)["command_id"], service(refuse))
    assert ok is False and "broker.rejected.InsufficientBuyingPower" in error
    signal = card(world, sid)
    assert signal["status"] == "failed"
    order = signal["order"]
    assert (order["state"], order["reason"], order["terminal"], order["waiting"]) == (
        "rejected", "Not enough buying power.", True, False)


def test_a_rejection_after_acceptance_reads_rejected_with_the_brokers_message(world):
    sid = pending()
    svc = service()
    broker_runs(world, approve(world, sid)["command_id"], svc)
    broker_event(svc, sid, LifecycleState.REJECTED,
                 reason="insufficient qty available for order")
    signal = card(world, sid)
    # The signal still reads submitted (the handler never hears of it); the
    # card reads the broker's own state.
    assert signal["status"] == "submitted"
    assert (signal["order"]["state"], signal["order"]["reason"]) == (
        "rejected", "Insufficient qty available for order.")


def test_a_lasting_gate_refusal_reads_failed_with_plain_words(world):
    sid = pending()
    ok, _error = broker_runs(world, approve(world, sid)["command_id"],
                             service(max_order_notional=Decimal("100")))
    assert ok is False
    order = card(world, sid)["order"]
    assert (order["state"], order["reason"], order["terminal"]) == (
        "failed", "Larger than the per-order limit.", True)


def test_a_transient_refusal_reads_not_sent_on_the_pending_card(world):
    sid = pending()
    ok, _error = broker_runs(world, approve(world, sid)["command_id"], service(),
                             Adapter(mark=None))
    assert ok is False
    signal = card(world, sid)
    assert signal["status"] == "pending"           # approving again is safe
    order = signal["order"]
    assert (order["state"], order["terminal"], order["reason"]) == (
        "not_sent", True, "No live price for AAPL. Approve again after the open.")
    (row,) = world.api.get(f"/instances/{IID}/swing/signals",
                           params={"status": "pending"}).json()["signals"]
    assert row["order"] == order
    # The retry is the ordinary approval, and it reads sending again.
    assert approve(world, sid)["order"]["state"] == "sending"


# -- an outcome the broker has not confirmed --------------------------------------------

def test_a_transport_failure_reads_unknown_and_keeps_waiting(world):
    def lost(**kw):
        raise ConnectionError("socket closed after send")

    sid = pending()
    ok, error = broker_runs(world, approve(world, sid)["command_id"], service(lost))
    assert ok is False and "outcome unknown" in error
    order = card(world, sid)["order"]
    assert (order["state"], order["waiting"], order["terminal"]) == ("unknown", True, False)
    assert order["reason"] == "The broker has not confirmed the order yet."


def test_a_submission_that_raised_reads_unknown_never_success(world):
    class Raising:
        account_id, instance_id = "acct-1", IID

        def enqueue(self, intent, *, snapshot_overlay=None):
            raise RuntimeError("socket closed after send")

    sid = pending()
    ok, error = broker_runs(world, approve(world, sid)["command_id"], Raising())
    assert ok is False and "outcome unknown" in error
    signal = card(world, sid)
    assert signal["status"] == "submitted" and not signal["order_client_id"]
    assert (signal["order"]["state"], signal["order"]["waiting"]) == ("unknown", True)
    assert "Check open orders" in signal["order"]["reason"]


# -- 412 and the route's edges ----------------------------------------------------------

def test_a_regraded_card_is_still_412_and_queues_nothing(world):
    sid = pending("APH", lane="wheel", regrade={"count": 1, "status": "done"})
    res = world.api.post(f"/instances/{IID}/swing/signals/{sid}/decision",
                         json={"decision": "approve", "expect_regrade_count": 0})
    assert res.status_code == 412
    assert res.json() == {"detail": "This card was regraded since you opened it; review "
                                    "the new terms and approve again."}
    signal = card(world, sid)
    assert signal["status"] == "pending" and signal["order"] is None


def test_an_unknown_or_foreign_signal_is_404(world):
    assert world.api.get(f"/instances/{IID}/swing/signals/nope").status_code == 404
    other = pending(instance_id="other")
    assert world.api.get(f"/instances/{IID}/swing/signals/{other}").status_code == 404
    assert world.api.get(f"/instances/nope/swing/signals/{other}").status_code == 404


def test_unreadable_queue_and_lifecycle_never_break_the_list(world, monkeypatch):
    sid = pending()
    svc = service()
    broker_runs(world, approve(world, sid)["command_id"], svc)

    def down(*a, **k):
        raise ConnectionError("db down")

    monkeypatch.setattr(interactive_utils, "_swing_latest_approval_commands", down)
    monkeypatch.setattr(interactive_utils, "_swing_lifecycle_rows", down)
    (row,) = world.api.get(f"/instances/{IID}/swing/signals",
                           params={"status": "submitted"}).json()["signals"]
    # Without the lifecycle row the order key alone says the broker took it.
    assert row["order"]["state"] == "working"


# -- the view and the words, directly -----------------------------------------------------

def _row(status, **extra):
    return dict({"id": "s", "status": status, "created_at": "2026-10-05T13:00:00+00:00",
                 "decided_at": "2026-10-05T14:59:00+00:00", "order_client_id": None},
                **extra)


def test_an_approval_whose_command_finished_without_placing_reads_stalled():
    view = interactive_utils._swing_order_view(
        _row("approved"), {"id": "c", "status": "failed",
                           "created_at": "2026-10-05T15:00:00+00:00",
                           "error": "signal s could not be read: ConnectionError: down"})
    assert (view["state"], view["waiting"], view["terminal"]) == ("stalled", False, False)


def test_an_approval_whose_command_is_older_than_it_still_reads_sending():
    # The newest command is an earlier approval's (reset to pending since).
    view = interactive_utils._swing_order_view(
        _row("approved"), {"id": "c", "status": "failed",
                           "created_at": "2026-10-05T14:00:00+00:00", "error": "x"})
    assert view["state"] == "sending"


def test_a_pending_card_never_shows_a_refusal_older_than_itself():
    view = interactive_utils._swing_order_view(
        _row("pending", created_at="2026-10-06T13:00:00+00:00"),
        {"id": "c", "status": "failed", "created_at": "2026-10-05T15:00:00+00:00",
         "error": "no live price for AAPL — approve again after the open"})
    assert view is None


@pytest.mark.parametrize("status", ["rejected", "ai_rejected", "auto_approved"])
def test_statuses_with_no_broker_side_have_no_order(status):
    assert interactive_utils._swing_order_view(_row(status)) is None


def test_a_swept_failure_with_no_command_says_to_check_open_orders():
    view = interactive_utils._swing_order_view(_row("failed"))
    assert view["state"] == "failed" and "Check open orders" in view["reason"]


@pytest.mark.parametrize("raw,said", [
    ("order gate blocked: market.closed — approve again after the open",
     "The market is closed. Approve again after the open."),
    ("order gate blocked: broker.rejected.InsufficientBuyingPower", "Not enough buying power."),
    ("order gate blocked: broker.rejected.SomethingNew", "The broker refused the order."),
    ("order gate blocked: dependency.kill_switch.stale,cash.insufficient",
     "A safety check wasn't ready (kill switch). Not enough cash."),
    ("order gate blocked: option.collateral_insufficient", "Not enough cash to secure the put."),
    ("order gate blocked: some.new_code", "Blocked by the order checks (some.new_code)."),
    ("swing approval failed: ValueError: the swing budget $120.00 buys no whole share of AAPL",
     "The swing budget $120.00 buys no whole share of AAPL."),
    ("the order gate's controls could not be re-read — approve again (RuntimeError: boom)",
     "The order gate's controls could not be re-read. Approve again."),
    ("InsufficientBuyingPower: broker refused before acceptance", "Not enough buying power."),
    ("ConnectionError: transport outcome unknown", "The broker has not confirmed the order yet."),
    ("approval from 2026-12-02 — approve a fresh signal",
     "Approval from 2026-12-02. Approve a fresh signal."),
    ("order outcome unknown (RuntimeError: x); the next reconcile resolves it",
     "The broker has not confirmed the order yet."),
    ("", None),
    (None, None),
])
def test_reasons_read_in_plain_words(raw, said):
    assert interactive_utils._swing_plain_reason(raw) == said


# -- dismissing a card whose order was not placed (feat/swing-dismiss-card) ----------

def dismiss(world, sid):
    return world.api.post(f"/instances/{IID}/swing/signals/{sid}/dismiss")


def listed(world, status):
    return [r["id"] for r in world.api.get(f"/instances/{IID}/swing/signals",
                                           params={"status": status}).json()["signals"]]


def test_a_broker_rejected_card_is_dismissed_for_good_and_kept_for_history(world):
    def refuse(**kw):
        raise InsufficientBuyingPower("insufficient buying power for order")

    sid = pending()
    broker_runs(world, approve(world, sid)["command_id"], service(refuse))
    assert sid in listed(world, "failed")
    res = dismiss(world, sid)
    assert res.status_code == 200, res.text
    body = res.json()["signal"]
    assert body["dismissed_by"] == "pranav" and body["dismissed_at"]
    assert body["order"]["state"] == "rejected"
    # Gone from the list after a reload; the row stays, stamped, for history.
    assert sid not in listed(world, "failed")
    row = signals_store.get_signal(sid)
    assert row["status"] == "failed" and row["dismissed_at"] == body["dismissed_at"]
    # Again: the same answer, nothing new written.
    again = dismiss(world, sid)
    assert again.status_code == 200 and again.json()["signal"]["dismissed_at"] == body["dismissed_at"]


def test_a_gate_failure_and_a_never_sent_approval_can_be_dismissed(world):
    failed_sid = pending("MSFT")
    stalled_sid = pending("NVDA")
    world.store.update(SIGNALS_TABLE, failed_sid, {"status": "failed",
                                                   "decided_at": RTH.isoformat()})
    world.store.update(SIGNALS_TABLE, stalled_sid, {"status": "approved",
                                                    "decided_at": RTH.isoformat()})
    for sid in (failed_sid, stalled_sid):
        assert dismiss(world, sid).status_code == 200
    assert failed_sid not in listed(world, "failed")
    assert stalled_sid not in listed(world, "approved")


@pytest.mark.parametrize("state,qty", [(LifecycleState.ACKNOWLEDGED, None),
                                       (LifecycleState.PARTIAL, "30"),
                                       (LifecycleState.FILLED, "74")])
def test_a_working_or_filled_order_is_409_and_stays_listed(world, state, qty):
    sid = pending()
    svc = service()
    broker_runs(world, approve(world, sid)["command_id"], svc)
    if state is not LifecycleState.ACKNOWLEDGED:
        broker_event(svc, sid, state, qty=qty, price="100.6")
    res = dismiss(world, sid)
    assert res.status_code == 409
    assert "cannot be dismissed" in res.json()["detail"]
    assert "dismissed_at" not in signals_store.get_signal(sid)
    assert sid in listed(world, "submitted")


def test_a_canceled_order_with_shares_is_409_but_unfilled_is_dismissed(world):
    part, none = pending("AAPL"), pending("MSFT")
    svc = service()
    for sid in (part, none):
        broker_runs(world, approve(world, sid)["command_id"], svc)
    broker_event(svc, part, LifecycleState.PARTIAL, qty="20", price="100.5")
    broker_event(svc, part, LifecycleState.CANCELED, qty="20", price="100.5")
    broker_event(svc, none, LifecycleState.CANCELED)
    assert dismiss(world, part).status_code == 409
    assert dismiss(world, none).status_code == 200


def test_a_pending_or_operator_rejected_signal_is_409(world):
    sid = pending()
    assert dismiss(world, sid).status_code == 409
    world.api.post(f"/instances/{IID}/swing/signals/{sid}/decision", json={"decision": "reject"})
    res = dismiss(world, sid)
    assert res.status_code == 409 and "not an approved card" in res.json()["detail"]


def test_dismiss_never_touches_the_broker_or_the_queue(world, monkeypatch):
    sid = pending()
    world.store.update(SIGNALS_TABLE, sid, {"status": "failed", "decided_at": RTH.isoformat()})

    def forbidden(*a, **k):
        raise AssertionError("dismiss queued a broker command")

    monkeypatch.setattr(live_state, "submit_command", forbidden)
    monkeypatch.setattr(interactive_utils, "action_submit_live_command", forbidden)
    assert dismiss(world, sid).status_code == 200


def test_a_dismissed_card_whose_order_goes_live_is_listed_again(world):
    sid = pending()
    svc = service()
    world_cmd = approve(world, sid)["command_id"]
    # Dismissed while it still read "sending" (the page stopped waiting) ...
    assert dismiss(world, sid).status_code == 200
    assert sid not in listed(world, "approved")
    # ... then the broker placed it: a live order is never hidden.
    broker_runs(world, world_cmd, svc)
    assert sid in listed(world, "submitted")


def test_an_unknown_or_foreign_signal_is_404_on_dismiss(world):
    assert dismiss(world, "nope").status_code == 404
    sid = pending(instance_id="other")
    assert dismiss(world, sid).status_code == 404
