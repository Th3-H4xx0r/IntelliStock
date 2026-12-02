"""Strategy Lab paper forward test, round 2: the two live-path rules that made
the paper run unfaithful to the backtest, relaxed ONLY for a Strategy Lab
paper document's intraday legs.

1. PDT. FINRA retired the pattern-day-trader rule on 2026-06-04 and Alpaca
   implemented its intraday-margin framework that day (alpaca.markets blog
   "FINRA Retires the PDT Rule"; docs.alpaca.markets changelog 2026-06-03:
   daytrade_count and daytrading_buying_power removed from GET /v2/account on
   2026-07-06). The adapter's "equity < $25k and 3 day trades" pre-submit
   block is skipped for this lane on paper; it is unchanged for everyone else.
2. Same-day re-entry. Three layers refused a second same-day order in one
   symbol: the broker's restart guard (one order per side per symbol per day),
   the order identity (a BUY is keyed on the session date, so a re-entry
   collides with the morning's filled buy), and the lane's own rule. For the
   lane's TQQQ/SQQQ only, on paper: a per-symbol daily order ceiling replaces
   the restart guard, and a re-entry buy carries entry_sequence = the sells
   already sent today, so a replay still dedupes and a re-entry after an exit
   gets its own identity.
"""
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

import strategy_lab_live as live  # noqa: E402
from broker_adapters.errors import PDTRestricted  # noqa: E402
from live_orders.store import _intent_from_row, _intent_to_row  # noqa: E402
from live_orders.types import OrderIntent, OrderSide, OrderSource  # noqa: E402
from strategy_lab import DEFAULTS  # noqa: E402
from swing_alpaca_fakes import FakeTradingClient, account, enum, make_adapter, order_row  # noqa: E402
from swing_broker_harness import extract, source  # noqa: E402

T = datetime(2026, 12, 2, 15, 1, tzinfo=timezone.utc)
LAB = dict(DEFAULTS, strategy_lab_enabled=True, strategy_lab_paper_live_enabled=True, mode="blend")


def intent(side="buy", **changes):
    values = dict(account_id="acct", instance_id="strategy-lab-paper", source=OrderSource.STRATEGY,
                  reason="strategy signal", symbol="TQQQ", side=OrderSide(side),
                  quantity=Decimal("10"), reduce_only=(side == "sell"), decision_at=T, quote_at=T,
                  risk_snapshot_id="risk-1")
    values.update(changes)
    return OrderIntent(**values)


# ── the order identity ────────────────────────────────────────────────────

def test_entry_sequence_zero_leaves_every_existing_identity_and_row_unchanged():
    plain, zero = intent(), intent(entry_sequence=0)
    assert plain.idempotency_key == zero.idempotency_key
    assert plain.identity_payload == zero.identity_payload
    assert "entry_sequence" not in plain.identity_payload
    assert "entry_sequence" not in _intent_to_row(plain)
    sell = intent("sell")
    assert "entry_sequence" not in sell.identity_payload and "entry_sequence" not in _intent_to_row(sell)


def test_a_re_entry_after_an_exit_has_its_own_identity_and_a_replay_does_not():
    morning = intent(entry_sequence=0)
    re_entry = intent(entry_sequence=1, quantity=Decimal("12"))
    replay = intent(entry_sequence=1, quantity=Decimal("11"),
                    decision_at=T.replace(hour=16), risk_snapshot_id="risk-9")
    assert re_entry.idempotency_key != morning.idempotency_key
    assert replay.idempotency_key == re_entry.idempotency_key
    assert re_entry.idempotency_key.startswith(morning.idempotency_key[:8])


def test_entry_sequence_survives_the_store_round_trip():
    row = _intent_to_row(intent(entry_sequence=2))
    assert row["entry_sequence"] == 2
    back = _intent_from_row(row)
    assert back.entry_sequence == 2 and back.idempotency_key == intent(entry_sequence=2).idempotency_key
    assert _intent_from_row(_intent_to_row(intent())).entry_sequence == 0


@pytest.mark.parametrize("bad", [-1, True, 1.5, "2"])
def test_entry_sequence_must_be_a_non_negative_integer(bad):
    with pytest.raises((TypeError, ValueError)):
        intent(entry_sequence=bad)


def test_entry_sequence_is_for_equity_buys_only():
    with pytest.raises(ValueError):
        intent("sell", entry_sequence=1)


# ── the adapter: per-symbol counts, PDT preflight ─────────────────────────

def _orders(*rows):
    return [order_row(id=f"o{i}", client_order_id=f"c{i}", symbol=s, side=enum(side), status=enum(st))
            for i, (s, side, st) in enumerate(rows)]


def test_the_adapter_counts_todays_orders_per_symbol_and_side():
    adapter = make_adapter(FakeTradingClient(orders=_orders(
        ("TQQQ", "buy", "filled"), ("TQQQ", "sell", "filled"), ("TQQQ", "buy", "filled"),
        ("TQQQ", "sell", "canceled"), ("SQQQ", "buy", "new"))))
    assert adapter.refresh_orders_today() == {"TQQQ": {"buy", "sell"}, "SQQQ": {"buy"}}
    assert adapter.orders_today_count("TQQQ") == 3
    assert adapter.orders_today_count("TQQQ", "buy") == 2
    assert adapter.orders_today_count("tqqq", "sell") == 1
    assert adapter.orders_today_count("SPY") == 0


def _pdt_adapter(paper=True):
    adapter = make_adapter(FakeTradingClient(account_row=account(equity="9600", cash="9600",
                                                                  daytrade_count=3)))
    adapter._paper = paper
    adapter.refresh_account()
    return adapter


def _preflight(adapter):
    adapter._preflight_buy(symbol="TQQQ", qty=10.0, notional=None, limit_price=50.0,
                           client_order_id="strategy-x-0")


def test_the_pdt_preflight_still_blocks_everyone_else():
    with pytest.raises(PDTRestricted):
        _preflight(_pdt_adapter())


def test_the_pdt_preflight_is_skipped_for_the_lab_on_paper_only():
    adapter = _pdt_adapter()
    adapter._pdt_preflight_exempt = True
    _preflight(adapter)                       # no raise
    real = _pdt_adapter(paper=False)
    real._pdt_preflight_exempt = True
    with pytest.raises(PDTRestricted):
        _preflight(real)


def test_the_cash_check_still_applies_to_the_lab():
    adapter = _pdt_adapter()
    adapter._pdt_preflight_exempt = True
    from broker_adapters.errors import InsufficientBuyingPower
    with pytest.raises(InsufficientBuyingPower):
        adapter._preflight_buy(symbol="TQQQ", qty=1000.0, notional=None, limit_price=50.0,
                               client_order_id="strategy-x-0")


# ── the same-day gate ─────────────────────────────────────────────────────

class Counts:
    def __init__(self, **by_symbol):
        self.by = by_symbol

    def orders_today_count(self, symbol, side=None):
        row = self.by.get(symbol, {})
        return sum(row.values()) if side is None else row.get(side, 0)


def gate(symbol, side, counts, local=None, cfg=LAB):
    return live.same_day_order_gate(cfg, symbol, side, counts=counts,
                                    local=local if local is not None else {}, day="2026-12-02")


def test_only_the_intraday_legs_are_exempt():
    for sym in ("SPY", "UPRO", "QQQ", "AAPL"):
        assert gate(sym, "buy", Counts()) is None


def test_a_re_entry_buy_carries_the_sells_already_sent_today():
    allowed, seq, _ = gate("TQQQ", "buy", Counts(TQQQ={"buy": 1, "sell": 1}))
    assert allowed and seq == 1
    allowed, seq, _ = gate("TQQQ", "buy", Counts())
    assert allowed and seq == 0


def test_the_ceiling_always_leaves_room_for_the_exit():
    ceiling = LAB["live_max_orders_per_symbol_day"]
    near = Counts(TQQQ={"buy": ceiling // 2 - 1, "sell": ceiling // 2 - 1})    # ceiling - 2 orders
    assert gate("TQQQ", "buy", near)[0] is True
    full = Counts(TQQQ={"buy": ceiling // 2, "sell": ceiling // 2 - 1})          # ceiling - 1
    assert gate("TQQQ", "buy", full)[0] is False
    assert gate("TQQQ", "sell", full)[0] is True
    assert gate("TQQQ", "sell", Counts(TQQQ={"buy": ceiling // 2, "sell": ceiling // 2}))[0] is False


def test_the_ceiling_counts_this_process_too_so_a_stale_broker_count_cannot_run_away():
    local = {}
    allowed = 0
    for _ in range(100):
        ok, _, _ = gate("SQQQ", "buy", Counts(), local=local)
        allowed += bool(ok)
    assert allowed == LAB["live_max_orders_per_symbol_day"] - 1


def test_the_default_ceiling_fits_the_noise_grid():
    """12 decision slots (10:00-15:30 every 30 min) plus the 15:45 flatten give
    at most 13 orders per leg per session; the ceiling leaves a few retries."""
    ceiling = DEFAULTS["live_max_orders_per_symbol_day"]
    assert 13 <= ceiling <= 20


def test_no_ceiling_means_no_exemption():
    for bad in (0, 1, -3, "x"):
        assert gate("TQQQ", "buy", Counts(), cfg=dict(LAB, live_max_orders_per_symbol_day=bad))[0] is False


def test_the_pdt_floor_now_defaults_to_the_reg_t_minimum():
    assert DEFAULTS["live_min_equity_usd"] == 2000.0
    assert live.min_equity_refusal(LAB, 9600.0) == ""
    assert live.min_equity_refusal(LAB, 1500.0)


# ── broker wiring ─────────────────────────────────────────────────────────

def _broker_fns(**globals_):
    ns = {"mode": "live", "MODE_LIVE": "live", "live_broker_type": "alpaca",
          "live_broker_paper": True, "_log": lambda *a, **k: None,
          "_strategy_lab_orders_seen": {}}
    ns.update(globals_)
    return extract(("_strategy_lab_paper_live_cfg", "_strategy_lab_same_day_gate",
                    "_strategy_lab_paper_exemptions"), namespace=ns)


LAB_SPEC = {"strategy": "strategy_lab", "config": LAB}
EB_SPEC = {"strategy": "strategy_eb", "config": {"strategy_eb_enabled": True}}


def test_the_broker_gate_applies_to_a_paper_lab_document_only():
    ns = _broker_fns()
    now = datetime(2026, 12, 2, 16, 1, tzinfo=timezone.utc)
    assert ns["_strategy_lab_same_day_gate"]("TQQQ", "buy", Counts(), [LAB_SPEC], now)[0] is True
    assert ns["_strategy_lab_same_day_gate"]("SPY", "buy", Counts(), [LAB_SPEC], now) is None
    assert ns["_strategy_lab_same_day_gate"]("TQQQ", "buy", Counts(), [EB_SPEC], now) is None
    off = dict(LAB_SPEC, config=dict(LAB, strategy_lab_paper_live_enabled=False))
    assert ns["_strategy_lab_same_day_gate"]("TQQQ", "buy", Counts(), [off], now) is None
    for real in ({"live_broker_paper": False}, {"live_broker_paper": None}, {"mode": "backtest"},
                 {"live_broker_type": "robinhood"}):
        assert _broker_fns(**real)["_strategy_lab_same_day_gate"](
            "TQQQ", "buy", Counts(), [LAB_SPEC], now) is None


def test_the_broker_marks_the_adapter_pdt_exempt_for_a_paper_lab_document_only():
    adapter = SimpleNamespace(_pdt_preflight_exempt=True)
    _broker_fns(live_adapter=adapter)["_strategy_lab_paper_exemptions"]([EB_SPEC])
    assert adapter._pdt_preflight_exempt is False
    _broker_fns(live_adapter=adapter)["_strategy_lab_paper_exemptions"]([LAB_SPEC])
    assert adapter._pdt_preflight_exempt is True
    _broker_fns(live_adapter=adapter, live_broker_paper=False)["_strategy_lab_paper_exemptions"]([LAB_SPEC])
    assert adapter._pdt_preflight_exempt is False


def test_the_restart_guard_site_consults_the_lab_gate_and_resets_the_sequence_per_symbol():
    src = source()
    guard = src.index("portfolio_emulator.ordered_today(symbol, _side_word)")
    block = src[guard - 600:guard + 2500]
    assert "_lab_entry_seq = 0" in block[:900]
    assert "_strategy_lab_same_day_gate(" in block
    site = src.index("_build_strategy_stock_intent(\n", guard)
    assert "entry_sequence=_lab_entry_seq if decision == 1 else 0" in src[site:site + 3000]


def test_the_intent_builder_forwards_the_entry_sequence():
    fn = source()
    start = fn.index("def _build_strategy_stock_intent(")
    body = fn[start:fn.index("\ndef ", start + 10)]
    assert "entry_sequence=0):" in body[:600]
    assert "entry_sequence=int(entry_sequence or 0) if decision == 1 else 0" in body


def test_the_tick_sets_the_adapter_exemption_next_to_the_schedule():
    src = source()
    hook = src.index("_sched_cfg = _strategy_lab_live_schedule(_cached_strategies)")
    assert "_strategy_lab_paper_exemptions(_cached_strategies)" in src[hook:hook + 400]
