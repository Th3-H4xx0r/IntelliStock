"""Strategy Lab's broker wiring for its Alpaca PAPER forward test.

Two things in broker.py, both inert unless a document enables strategy_lab
with strategy_lab_paper_live_enabled:

  * The lane is registered for the live envelope and the live single-position
    cap under that flag. Unregistered, a live tick keeps the module risk
    defaults (10% per order, 10% leveraged, 5% soft drawdown) and the 15%
    failsafe, and every 33-50%-of-NAV TQQQ buy is blocked.
  * The live scheduler wakes on the lane's 5-minute grid (one minute after
    each 15-minute bar). On the default 20-minute grid the 15:45 decisions
    never run before the close and the intraday leg is held overnight.
"""
import os
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from live_risk_state import RiskLimits  # noqa: E402
from strategy_lab import DEFAULTS  # noqa: E402
from swing_broker_harness import extract, module_assign, source  # noqa: E402

LAB_PAPER = {"strategy": "strategy_lab",
             "config": {**DEFAULTS, "strategy_lab_enabled": True, "mode": "blend",
                        "strategy_lab_paper_live_enabled": True}}
LAB_BACKTEST = {"strategy": "strategy_lab",
                "config": {**DEFAULTS, "strategy_lab_enabled": True, "mode": "blend"}}
EB_DOC_200 = [{"strategy": "strategy_eb",
               "config": {"strategy_eb_enabled": True, "honour_single_position_cap": True,
                          "broker_max_single_position_pct": 0.95}}]
EB_DOC_200_ENVELOPE = RiskLimits(max_order_fraction="0.70", max_symbol_fraction="0.70",
                                 max_leveraged_fraction="0.70", soft="0.25", hard="0.35", kill="0.45")


def _limits():
    """The envelope functions as a LIVE broker on a PAPER account runs them
    (the lab entry counts only there; see test_strategy_lab_review_fixes)."""
    return extract(("_strategy_eb_risk_limits", "_strategy_eb_single_position_pct",
                    "_truthy", "_merged_strategy_settings", "_strategy_lab_paper_live_cfg",
                    "_strategy_lab_paper_live_verified"),
                   assigns=("_LANE_ENABLE_FLAGS",),
                   namespace={"_log": lambda *a, **k: None,
                              "_live_risk_limits_last_reason": "",
                              "_core_sleeve_cfg_raw": lambda specs: {},
                              "mode": "live", "MODE_LIVE": "live",
                              "live_broker_type": "alpaca", "live_broker_paper": True})


def test_the_lab_is_registered_under_its_paper_live_flag_only():
    flags = module_assign("_LANE_ENABLE_FLAGS")
    assert flags["strategy_lab"] == flags["strategylab"] == "strategy_lab_paper_live_enabled"


def test_the_paper_lab_declares_its_live_envelope_and_cap():
    ns = _limits()
    assert ns["_strategy_eb_risk_limits"]([LAB_PAPER]) == RiskLimits(
        max_order_fraction=1.0, max_symbol_fraction=1.0, max_leveraged_fraction=1.0,
        soft=0.25, hard=0.35, kill=0.45)
    assert ns["_strategy_eb_single_position_pct"]([LAB_PAPER]) == 1.0


def test_a_backtest_lab_document_is_untouched():
    """Docs 209/210 without the flag: no envelope, no live cap (the backtest
    engine still passes its own 1.0 cap through the environment)."""
    ns = _limits()
    assert ns["_strategy_eb_risk_limits"]([LAB_BACKTEST]) is None
    assert ns["_strategy_eb_single_position_pct"]([LAB_BACKTEST]) is None


def test_the_eb_document_is_unchanged_by_a_lab_sibling_without_the_flag():
    ns = _limits()
    assert ns["_strategy_eb_risk_limits"](EB_DOC_200 + [LAB_BACKTEST]) == EB_DOC_200_ENVELOPE
    assert ns["_strategy_eb_single_position_pct"](EB_DOC_200 + [LAB_BACKTEST]) == 0.95


def test_the_defaults_row_exists_for_both_spellings():
    import ast
    from swing_broker_harness import tree
    fn = next(n for n in tree().body if isinstance(n, ast.FunctionDef)
              and n.name == "_strategy_eb_risk_limits")
    node = next(n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "defaults_by_lane" for t in n.targets))
    assert {"strategy_lab", "strategylab"} <= {k.value for k in node.value.keys}


def _schedule(**globals_):
    ns = {"mode": "live", "MODE_LIVE": "live", "live_broker_type": "alpaca",
          "live_broker_paper": True, "_log": lambda *a, **k: None}
    ns.update(globals_)
    return extract(("_strategy_lab_live_schedule",), namespace=ns)["_strategy_lab_live_schedule"]


def test_a_paper_lab_document_gets_the_lanes_tick_grid():
    sched = _schedule()([LAB_PAPER])
    assert sched["monitor_interval_min"] == 5 and sched["open_pt_min"] == 386


def test_no_other_instance_gets_a_new_grid():
    assert _schedule()([LAB_BACKTEST]) is None
    assert _schedule()(EB_DOC_200) is None
    assert _schedule()(None) is None
    assert _schedule(live_broker_paper=False)([LAB_PAPER]) is None      # real money
    assert _schedule(live_broker_paper=None)([LAB_PAPER]) is None
    assert _schedule(live_broker_type="robinhood")([LAB_PAPER]) is None
    assert _schedule(mode="backtest")([LAB_PAPER]) is None


def test_the_live_loop_asks_for_the_lab_grid_only_when_no_crypto_grid_applies():
    src = source()
    hook = "_sched_cfg = _strategy_lab_live_schedule(_cached_strategies)"
    assert src.count(hook) == 1
    before = src.split(hook, 1)[0]
    assert before.rstrip().endswith("if _sched_cfg is None:")
    # the hook sits right after the crypto grid and right before the scheduler call
    assert "crypto_scheduler_config(" in before[-1200:]
    after = src.split(hook, 1)[1]
    assert 0 <= after.find("_scheduler_get_next_wake(") < 200
