"""Transport-only tests for the Strategy Lab setup. No network, no engine."""
import importlib.util
import os
import sys

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(_BACKEND)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from strategy_lab import DEFAULTS  # noqa: E402


def _module():
    """Load scripts/strategy_lab_setup.py without importing scripts._api,
    which reads .env and would try to log in."""
    path = os.path.join(_ROOT, "scripts", "strategy_lab_setup.py")
    spec = importlib.util.spec_from_file_location("_lab_strategy_lab_setup", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_lane_is_a_run_once_lane_carrying_enabled_defaults():
    setup = _module()
    lane = setup.lane(setup.config_for("ibs_overlay"))
    assert lane["strategy"] == "strategy_lab" and lane["execution_scope"] == "run_once"
    assert lane["weight"] == 1.0 and lane["conditions"] == {}
    assert lane["config"]["strategy_lab_enabled"] is True
    assert lane["config"]["mode"] == "ibs_overlay"
    assert set(lane["config"]) == set(DEFAULTS)
    # the engine reads these two from the DOCUMENT, not from module defaults
    assert lane["config"]["broker_max_single_position_pct"] == 1.0
    assert lane["config"]["honour_single_position_cap"] is True
    assert lane["config"]["backtest_credit_pending_sell_proceeds"] is True
    assert lane["config"]["backtest_credit_sell_proceeds_enabled"] is True


def test_the_stocks_are_the_mode_universe_plus_spy():
    setup = _module()
    assert setup.stocks_for(setup.config_for("noise_momentum")) == ["QQQ", "SPY", "SQQQ", "TQQQ"]
    assert setup.stocks_for(setup.config_for("calendar_overlay")) == ["BIL", "SPY", "SSO", "TMF"]
    with pytest.raises(SystemExit):
        setup.config_for("yolo")


def test_a_protected_doc_id_is_refused_outright():
    setup = _module()
    for doc_id in (200, "200", 201, "201"):
        with pytest.raises(SystemExit):
            setup.assert_writable(doc_id)
    assert setup.assert_writable(555) == 555


def _fake(setup, seen, existing_doc=None, existing_instance=None):
    def call(method, path, body=None, **kwargs):
        seen.append((method, path, body))
        if (method, path) == ("GET", "/strategies"):
            return 200, {"strategies": [existing_doc] if existing_doc else []}
        if (method, path) == ("POST", "/strategies"):
            return 200, {"id": 555}
        if method == "PUT":
            return 200, {"id": existing_doc["id"]}
        if path == f"/instances/{setup.INSTANCE_ID}" and method == "GET":
            if existing_instance is None and not any(m == "POST" and p == "/instances" for m, p, _ in seen):
                raise SystemExit("HTTP 404 not found")
            return 200, existing_instance or {"id": setup.INSTANCE_ID}
        if path == "/instances/strategy-eb":
            return 200, {"brokerage_id": "brk-1"}
        return 200, {}
    return call


def test_a_fresh_setup_creates_a_doc_and_a_15_minute_instance_and_starts_nothing():
    setup = _module()
    seen = []
    assert setup.main(call=_fake(setup, seen), argv=["--mode", "calendar_overlay"]) == 0
    doc = next(b for m, p, b in seen if (m, p) == ("POST", "/strategies"))
    assert doc["name"] == "Strategy Lab"
    assert doc["strategies"][0]["config"]["mode"] == "calendar_overlay"
    inst = next(b for m, p, b in seen if (m, p) == ("POST", "/instances"))
    assert inst["granularity"] == "900" and inst["strategy_id"] == 555
    assert inst["stocks"] == ["BIL", "SPY", "SSO", "TMF"]
    for method, path, _ in seen:
        assert "backtest" not in path and "/start" not in path and "/run" not in path, path


def test_an_existing_doc_is_updated_in_place_and_a_protected_one_is_refused():
    setup = _module()
    seen = []
    instance = {"id": setup.INSTANCE_ID, "strategy_id": 555, "granularity_time_increment": 900}
    assert setup.main(call=_fake(setup, seen, {"id": 555, "name": setup.DOC_NAME}, instance), argv=[]) == 0
    assert any((m, p) == ("PUT", "/strategies/555") for m, p, _ in seen)
    assert not any((m, p) == ("POST", "/strategies") for m, p, _ in seen)
    with pytest.raises(SystemExit):
        setup.main(call=_fake(setup, [], {"id": 200, "name": setup.DOC_NAME}, instance), argv=[])



def test_blend_setup_adds_every_sleeves_symbols_to_the_instance():
    setup = _module()
    cfg = setup.config_for("blend")
    assert cfg["mode"] == "blend" and cfg["blend_sleeves"] == DEFAULTS["blend_sleeves"]
    assert setup.stocks_for(cfg) == ["QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"]
    seen = []
    instance = {"id": setup.INSTANCE_ID, "strategy_id": 555, "granularity_time_increment": 900}
    assert setup.main(call=_fake(setup, seen, {"id": 555, "name": setup.DOC_NAME}, instance),
                      argv=["--mode", "blend"]) == 0
    added = [b["symbol"] for m, p, b in seen if m == "POST" and p == f"/instances/{setup.INSTANCE_ID}/stocks"]
    assert added == ["QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"]
    doc = next(b for m, p, b in seen if (m, p) == ("PUT", "/strategies/555"))
    assert doc["strategies"][0]["config"]["mode"] == "blend"
    fresh = []
    assert setup.main(call=_fake(setup, fresh), argv=["--mode", "blend"]) == 0
    inst = next(b for m, p, b in fresh if (m, p) == ("POST", "/instances"))
    assert inst["stocks"] == ["QQQ", "SPY", "SQQQ", "TQQQ", "UPRO"]
