"""Strategy Lab paper lane, review fixes (PR #199). Each test drives the real
code: the AlpacaAdapter on a fake trading client, the LiveOrderService with
its gate and lifecycle store, and broker.py functions lifted out of the file
(broker.py cannot be imported under pytest)."""
import datetime as datetime_module
import os
import sys
import types
from datetime import datetime, timezone
from decimal import Decimal

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

import strategies.strategy_lab as lane  # noqa: E402
import strategy_lab_live as live  # noqa: E402
from live_orders import InMemoryLifecycleBackend, LifecycleState, LiveOrderService, OrderLifecycleStore  # noqa: E402
from live_order_task8_helpers import event, snapshot  # noqa: E402
from live_risk_state import RiskLimits  # noqa: E402
from strategy_lab import DEFAULTS  # noqa: E402
from swing_alpaca_fakes import FakeTradingClient, account, enum, make_adapter, order_row  # noqa: E402
from swing_broker_harness import extract, source  # noqa: E402

IID = "strategy-lab-paper"
LAB = dict(DEFAULTS, strategy_lab_enabled=True, strategy_lab_paper_live_enabled=True, mode="blend")
LAB_SPEC = {"strategy": "strategy_lab", "config": LAB}
OPEN = datetime(2026, 12, 2, 15, 1, tzinfo=timezone.utc)        # 10:01 ET, Wednesday


def broker_fns(**globals_):
    ns = {"mode": "live", "MODE_LIVE": "live", "live_broker_type": "alpaca",
          "live_broker_paper": True, "_log": lambda *a, **k: None, "datetime": datetime_module,
          "_build_bracket_intent": lambda *a, **k: None}
    ns.update(globals_)
    return extract(("_same_day_order_guard", "_strategy_lab_same_day_gate",
                    "_strategy_lab_paper_live_cfg", "_build_strategy_stock_intent",
                    "_swing_exit_held_after_close"), namespace=ns)


# ── 1. same-day re-entry, end to end ──────────────────────────────────────

class Rig:
    """One paper account: the real adapter as the service's transport."""

    def __init__(self):
        self.client = FakeTradingClient(account_row=account(cash="40000", equity="40000",
                                                            buying_power="40000"))
        self.adapter = make_adapter(self.client, instance_id=IID)
        self.store = OrderLifecycleStore(InMemoryLifecycleBackend())
        self.ns = broker_fns()
        self.service = LiveOrderService(
            account_id="PA3IBY5S84PG", instance_id=IID,
            snapshot_provider=self._snapshot, transport=self.adapter.submit_order,
            lookup_by_client_id=self.adapter.get_order_by_client_id, lifecycle_store=self.store)

    def _snapshot(self, order):
        return snapshot(order, observed_at=order.decision_at, quote_price=Decimal("50"),
                        quote_at=order.quote_at, positions_at=order.decision_at,
                        position_quantity=Decimal("100"), available_cash=Decimal("40000"),
                        max_order_notional=Decimal("40000"), max_position_quantity=Decimal("10000"),
                        kill_switch_at=order.decision_at, cash_at=order.decision_at,
                        calendar_at=order.decision_at, persistence_at=order.decision_at,
                        risk_state_at=order.decision_at, watchdog_at=order.decision_at)

    def send(self, side, when, cash=1000.0, sell_fraction=1.0, held=20.0):
        """What the broker's order loop does for one lab decision: the
        same-day guard, then the intent, then the service."""
        already, seq, _ = self.ns["_same_day_order_guard"]("TQQQ", side, self.adapter, [LAB_SPEC], when)
        if already:
            return None, None
        self.adapter._positions["TQQQ"] = held
        intent = self.ns["_build_strategy_stock_intent"](
            self.service, self.adapter, symbol="TQQQ", decision=1 if side == "buy" else -1,
            price=50.0, current_time=when, cash_to_use=cash, sell_fraction=sell_fraction,
            action_intents={"etf_sell"} if side == "sell" else set(), is_risk_exit=False,
            risk_snapshot_id="risk-1", quote_at=when,
            entry_sequence=seq if side == "buy" else 0)
        return intent, self.service.submit(intent)

    def fill(self, intent):
        self.service.apply_broker_event(event(intent, state=LifecycleState.FILLED,
                                              cumulative=intent.quantity, average=Decimal("50")))


def test_buy_sell_buy_in_one_session_are_all_accepted_with_distinct_identities():
    rig = Rig()
    buy1, s1 = rig.send("buy", OPEN)
    assert s1.accepted
    rig.fill(buy1)
    sell, s2 = rig.send("sell", OPEN.replace(hour=16))
    assert s2.accepted
    rig.fill(sell)
    buy2, s3 = rig.send("buy", OPEN.replace(hour=17), cash=1200.0)
    assert s3.accepted, s3.decision.reason_codes
    assert buy2.entry_sequence == 1
    assert len({buy1.idempotency_key, sell.idempotency_key, buy2.idempotency_key}) == 3
    assert len(rig.client.submitted) == 3
    # and a second round trip
    rig.fill(buy2)
    sell2, s4 = rig.send("sell", OPEN.replace(hour=18))
    rig.fill(sell2)
    buy3, s5 = rig.send("buy", OPEN.replace(hour=19))
    assert s4.accepted and s5.accepted and buy3.entry_sequence == 2


def test_without_the_sequence_the_re_entry_would_collide_with_the_morning_buy():
    rig = Rig()
    buy1, _ = rig.send("buy", OPEN)
    rig.fill(buy1)
    sell, _ = rig.send("sell", OPEN.replace(hour=16))
    rig.fill(sell)
    from dataclasses import replace
    collided = rig.service.submit(replace(buy1, entry_sequence=0, quantity=Decimal("24")))
    assert not collided.accepted
    assert "idempotency.terminal_requires_retry" in collided.decision.reason_codes


def test_a_replay_of_each_order_dedupes():
    rig = Rig()
    buy1, _ = rig.send("buy", OPEN)
    rig.fill(buy1)
    sent = len(rig.client.submitted)
    replay, sub = rig.send("buy", OPEN.replace(hour=15, minute=31), cash=900.0)   # no exit in between
    assert replay.idempotency_key == buy1.idempotency_key
    assert not sub.accepted and len(rig.client.submitted) == sent
    sell, _ = rig.send("sell", OPEN.replace(hour=16))
    rig.fill(sell)
    sent = len(rig.client.submitted)
    again, sub = rig.send("sell", OPEN.replace(hour=16, second=30))                # same minute
    assert again.idempotency_key == sell.idempotency_key
    assert not sub.accepted and len(rig.client.submitted) == sent
    buy2, _ = rig.send("buy", OPEN.replace(hour=17))
    rig.fill(buy2)
    sent = len(rig.client.submitted)
    replay2, sub = rig.send("buy", OPEN.replace(hour=17, minute=31), cash=777.0)
    assert replay2.idempotency_key == buy2.idempotency_key
    assert not sub.accepted and len(rig.client.submitted) == sent


def test_the_adapter_counts_each_accepted_submit_without_a_refresh():
    rig = Rig()
    assert rig.adapter.orders_today_count("TQQQ") == 0
    buy1, _ = rig.send("buy", OPEN)
    assert rig.adapter.orders_today_count("TQQQ", "buy") == 1
    rig.fill(buy1)
    rig.send("sell", OPEN.replace(hour=16))
    assert rig.adapter.orders_today_count("TQQQ", "sell") == 1
    assert rig.adapter.orders_today_count("TQQQ") == 2


def test_a_refused_submit_is_not_counted():
    rig = Rig()
    rig.client.submit_error = Exception("403 forbidden: insufficient buying power")
    _, sub = rig.send("buy", OPEN)
    assert not sub.accepted
    assert rig.adapter.orders_today_count("TQQQ") == 0


def test_the_counts_start_from_alpaca_truth_after_a_restart():
    client = FakeTradingClient(orders=[
        order_row(id="a", client_order_id="x-a", symbol="TQQQ", side=enum("buy"), status=enum("filled")),
        order_row(id="b", client_order_id="x-b", symbol="TQQQ", side=enum("sell"), status=enum("filled"))])
    adapter = make_adapter(client, instance_id=IID)
    adapter.refresh_orders_today()
    assert adapter.orders_today_count("TQQQ") == 2
    already, seq, _ = broker_fns()["_same_day_order_guard"]("TQQQ", "buy", adapter, [LAB_SPEC], OPEN)
    assert already is False and seq == 1


def test_everything_else_keeps_the_restart_guard_exactly():
    adapter = types.SimpleNamespace(ordered_today=lambda s, side: True, orders_today_count=lambda *a: 0)
    guard = broker_fns()["_same_day_order_guard"]
    assert guard("SPY", "buy", adapter, [LAB_SPEC], OPEN) == (True, 0, "")
    assert guard("TQQQ", "buy", adapter, [{"strategy": "strategy_eb", "config": {}}], OPEN) == (True, 0, "")
    assert broker_fns(live_broker_paper=False)["_same_day_order_guard"](
        "TQQQ", "buy", adapter, [LAB_SPEC], OPEN) == (True, 0, "")
    assert broker_fns(mode="backtest")["_same_day_order_guard"](
        "TQQQ", "buy", adapter, [LAB_SPEC], OPEN) == (False, 0, "")
    never = types.SimpleNamespace(ordered_today=lambda s, side: False)
    assert guard("AAPL", "sell", never, [LAB_SPEC], OPEN) == (False, 0, "")


def test_the_order_loop_calls_the_guard_and_forwards_the_sequence():
    src = source()
    assert src.count("= _same_day_order_guard(") == 1
    assert "portfolio_emulator.ordered_today(symbol, _side_word)" not in src     # one guard, in the helper
    call = src.index("= _same_day_order_guard(")
    site = src.index("_build_strategy_stock_intent(\n", call)
    assert "entry_sequence=_lab_entry_seq if decision == 1 else 0" in src[site:site + 3000]


# ── 2. sells are never refused; only accepted orders count ───────────────

class Counts:
    def __init__(self, **by):
        self.by = by

    def orders_today_count(self, symbol, side=None):
        row = self.by.get(symbol, {})
        return sum(row.values()) if side is None else row.get(side, 0)


def test_a_sell_is_never_refused_by_the_ceiling():
    for n in (15, 16, 40):
        allowed, seq, _ = live.same_day_order_gate(LAB, "TQQQ", "sell", counts=Counts(TQQQ={"buy": n, "sell": n}))
        assert allowed is True and seq == 0


def test_a_failed_flatten_sell_can_be_retried_every_tick():
    rig = Rig()
    buy, _ = rig.send("buy", OPEN)
    rig.fill(buy)
    rig.client.submit_error = Exception("403 forbidden: market data unavailable")
    for minute in (46, 51, 56):
        _, sub = rig.send("sell", OPEN.replace(hour=20, minute=minute))
        assert not sub.accepted
    rig.client.submit_error = None
    _, sub = rig.send("sell", OPEN.replace(hour=20, minute=58))
    assert sub.accepted


def test_a_buy_stops_where_only_the_exit_slot_is_left():
    ceiling = LAB["live_max_orders_per_symbol_day"]
    assert live.same_day_order_gate(LAB, "TQQQ", "buy", counts=Counts(TQQQ={"buy": 7, "sell": 7}))[0]
    assert not live.same_day_order_gate(LAB, "TQQQ", "buy", counts=Counts(TQQQ={"buy": 8, "sell": 7}))[0]
    assert ceiling == 16


# ── 3. the envelope and cap: verified paper and an enabled lane only ─────

EB_DOC = [{"strategy": "strategy_eb", "config": {"strategy_eb_enabled": True, "honour_single_position_cap": True,
                                                 "broker_max_single_position_pct": 0.95}}]
EB_ENVELOPE = RiskLimits(max_order_fraction="0.70", max_symbol_fraction="0.70",
                         max_leveraged_fraction="0.70", soft="0.25", hard="0.35", kill="0.45")


def limits(**globals_):
    ns = {"_log": lambda *a, **k: None, "_live_risk_limits_last_reason": "",
          "_core_sleeve_cfg_raw": lambda specs: {}, "mode": "live", "MODE_LIVE": "live",
          "live_broker_type": "alpaca", "live_broker_paper": True}
    ns.update(globals_)
    return extract(("_strategy_eb_risk_limits", "_strategy_eb_single_position_pct",
                    "_truthy", "_merged_strategy_settings", "_strategy_lab_paper_live_cfg",
                    "_strategy_lab_paper_live_verified"),
                   assigns=("_LANE_ENABLE_FLAGS",), namespace=ns)


def test_a_real_money_document_carrying_the_flag_keeps_its_limits():
    real = limits(live_broker_paper=False)
    assert real["_strategy_eb_risk_limits"]([LAB_SPEC]) is None
    assert real["_strategy_eb_single_position_pct"]([LAB_SPEC]) is None
    assert real["_strategy_eb_risk_limits"](EB_DOC + [LAB_SPEC]) == EB_ENVELOPE
    assert real["_strategy_eb_single_position_pct"](EB_DOC + [LAB_SPEC]) == 0.95


def test_a_disabled_lab_with_the_flag_keeps_the_limits_even_on_paper():
    off = {"strategy": "strategy_lab", "config": dict(LAB, strategy_lab_enabled=False)}
    paper = limits()
    assert paper["_strategy_eb_risk_limits"]([off]) is None
    assert paper["_strategy_eb_single_position_pct"](EB_DOC + [off]) == 0.95


def test_a_backtest_never_sees_the_lab_registration():
    bt = limits(mode="backtest")
    assert bt["_strategy_eb_single_position_pct"]([LAB_SPEC]) is None


def test_the_verified_paper_lab_still_gets_its_envelope():
    paper = limits()
    assert paper["_strategy_eb_single_position_pct"]([LAB_SPEC]) == 1.0
    assert paper["_strategy_eb_risk_limits"]([LAB_SPEC]) == RiskLimits(
        max_order_fraction=1.0, max_symbol_fraction=1.0, max_leveraged_fraction=1.0,
        soft=0.25, hard=0.35, kill=0.45)


# ── 4. a leg with no price, or NAV <= 0, is still sold at the close ──────

def test_an_unpriced_leg_is_flattened_by_quantity():
    day = datetime(2026, 12, 2).date()
    legs, why = live.stray_noise_legs(LAB, {"TQQQ": 12.0}, day, 15 * 60 + 46)
    assert legs == ["TQQQ"]
    legs, _ = live.stray_noise_legs(LAB, {"TQQQ": 0.0, "SQQQ": -1.0}, day, 15 * 60 + 46)
    assert legs == []


def test_the_live_tick_flattens_an_unpriced_leg_at_nav_zero(live_world):
    adapter = Adapter({"TQQQ": 12.0})
    when = datetime(2026, 12, 2, 20, 46, tzinfo=timezone.utc)                # 15:46 ET
    out = lane.StrategyLab().run_once(["QQQ"], {}, when, LAB, {}, data=None, portfolio_emulator=adapter,
                                      strategy_cache={}, mode="FULL")
    assert out.get("TQQQ") == -1
    assert out["_nexus_position_sizes"]["TQQQ"]["sell_fraction"] == 1.0


# ── 5. the paper check uses the broker's own instance id ─────────────────

PAPER_INSTANCE = {"id": IID, "brokerage_id": "bk"}
PAPER_BROKERAGE = {"id": "bk", "brokerage_type": "alpaca", "alpaca_paper": True,
                   "alpaca_base_url": "https://paper-api.alpaca.markets",
                   "alpaca_account_number": "PA3IBY5S84PG"}
REAL_INSTANCE = {"id": "alpaca-main", "brokerage_id": "live"}
REAL_BROKERAGE = {"id": "live", "brokerage_type": "alpaca", "alpaca_paper": False,
                  "alpaca_base_url": "https://api.alpaca.markets", "alpaca_account_number": "165399789"}
ROWS = {("Instances", IID): PAPER_INSTANCE, ("BrokerageAccounts", "bk"): PAPER_BROKERAGE,
        ("Instances", "alpaca-main"): REAL_INSTANCE, ("BrokerageAccounts", "live"): REAL_BROKERAGE}


def verify(cfg, broker_iid, adapter_iid=None):
    adapter = types.SimpleNamespace(_paper=True, _instance_id=adapter_iid or broker_iid)
    broker = types.SimpleNamespace(live_broker_paper=True, instance_id=broker_iid)
    return live.verify_paper_account(cfg, adapter, lookup=lambda t, i: ROWS.get((t, i)), broker_module=broker)


def test_a_stored_instance_id_in_the_document_cannot_redirect_the_check():
    assert verify({"instance_id": IID}, "alpaca-main")                 # the broker's id wins: refused
    assert verify({"instance_id": "alpaca-main"}, IID) == ""
    assert verify({}, IID) == ""


def test_no_broker_instance_id_or_a_mismatched_adapter_refuses():
    assert verify({"instance_id": IID}, "")
    assert verify({}, IID, adapter_iid="alpaca-main")


# ── 6. refused with an open intraday leg: alarm, never trade ─────────────

class Adapter:
    def __init__(self, positions, paper=True):
        self._positions = dict(positions)
        self._paper = paper
        self._cash = 0.0

    def get_positions(self):
        return dict(self._positions)

    def get_cash(self):
        return self._cash

    def get_portfolio_value(self, prices=None):
        return 0.0


@pytest.fixture
def live_world(monkeypatch):
    sent = []
    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "live")
    monkeypatch.setattr(lane, "_notify", lambda iid, message: sent.append((iid, message)))
    monkeypatch.setattr(lane, "_store_lookup", lambda t, i: ROWS.get((t, i)))
    monkeypatch.setitem(sys.modules, "broker", types.SimpleNamespace(
        mode="live", live_broker_paper=True, instance_id=IID, fetch_alpaca_historical_bars=None))
    lane._OPEN_LEG_ALERTS.clear()
    return sent


def tick(cfg, adapter, cache):
    return lane.StrategyLab().run_once(["QQQ"], {"TQQQ": 50.0}, OPEN, cfg, {}, data=None,
                                       portfolio_emulator=adapter, strategy_cache=cache, mode="FULL")


def test_switching_the_flag_off_with_a_leg_open_alarms_and_never_trades(live_world, capsys):
    cache = {"_strategy_lab_live": {"day": "2026-12-02"}}
    off = dict(LAB, strategy_lab_paper_live_enabled=False)
    for _ in range(3):
        assert tick(off, Adapter({"TQQQ": 10.0}), cache) == {}
    out = capsys.readouterr().out
    assert out.count("NOT be sold by the lane") == 3                     # red, every tick
    assert len(live_world) == 1 and "TQQQ" in live_world[0][1]           # one notification a session
    assert cache == {"_strategy_lab_live": {"day": "2026-12-02"}}


def test_a_failing_paper_check_with_a_leg_open_alarms_and_never_trades(live_world, capsys):
    sys.modules["broker"].live_broker_paper = False
    cache = {"_strategy_lab_live": {"day": "2026-12-02"}}
    assert tick(LAB, Adapter({"SQQQ": 5.0}), cache) == {}
    assert "NOT be sold by the lane" in capsys.readouterr().out
    assert len(live_world) == 1


def test_the_notification_goes_through_the_loaded_live_alerts(monkeypatch):
    sent = []
    monkeypatch.setitem(sys.modules, "live_alerts", types.SimpleNamespace(
        alert_strategy_error=lambda **kw: sent.append(kw)))
    lane._notify(IID, "TQQQ open")
    assert sent == [{"instance_id": IID, "tag": "strategy-lab-open-leg", "message": "TQQQ open"}]
    monkeypatch.delitem(sys.modules, "live_alerts")
    lane._notify(IID, "TQQQ open")                 # not loaded: log only, no raise


def test_a_lane_that_never_ran_live_raises_no_alarm(live_world, capsys):
    """alpaca-main holds TQQQ for EB: a lab entry that never traded live there
    must not page about it."""
    off = dict(LAB, strategy_lab_paper_live_enabled=False)
    assert tick(off, Adapter({"TQQQ": 10.0}), {}) == {}
    assert "NOT be sold" not in capsys.readouterr().out and live_world == []
