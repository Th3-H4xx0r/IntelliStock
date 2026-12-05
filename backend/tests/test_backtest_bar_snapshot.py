# backend/tests/test_backtest_bar_snapshot.py
import datetime as _dt
import importlib
import pytest


@pytest.fixture(autouse=True)
def _reset_state():
    from backend import backtest_bar_snapshot
    importlib.reload(backtest_bar_snapshot)
    yield


def test_no_snapshot_returns_none():
    from backend.backtest_bar_snapshot import restore, has_snapshot
    assert has_snapshot() is False
    assert restore() is None


def test_capture_and_restore_roundtrip():
    from backend.backtest_bar_snapshot import capture, restore, has_snapshot
    caches = {"nexus": {"key": "value", "list": [1, 2, 3]}}
    portfolio = {"cash": 100000.0, "positions": {"AAPL": 10}}
    ts = _dt.datetime(2025, 5, 10, tzinfo=_dt.timezone.utc)

    capture(strategy_caches=caches, portfolio_emulator=portfolio, current_time=ts)
    assert has_snapshot() is True

    restored = restore()
    assert restored is not None
    r_caches, r_portfolio, r_time = restored
    assert r_caches == caches
    assert r_portfolio == portfolio
    assert r_time == ts


def test_capture_overwrites_previous_snapshot():
    from backend.backtest_bar_snapshot import capture, restore
    t1 = _dt.datetime(2025, 5, 10, tzinfo=_dt.timezone.utc)
    t2 = _dt.datetime(2025, 5, 11, tzinfo=_dt.timezone.utc)
    capture(strategy_caches={"a": 1}, portfolio_emulator={}, current_time=t1)
    capture(strategy_caches={"a": 2}, portfolio_emulator={}, current_time=t2)
    r_caches, _, r_time = restore()
    assert r_caches == {"a": 2}
    assert r_time == t2


def test_portfolio_is_deep_copied():
    """Mutating the restored portfolio must not affect the live one."""
    from backend.backtest_bar_snapshot import capture, restore
    portfolio = {"cash": 100000.0, "positions": {"AAPL": 10}}
    ts = _dt.datetime(2025, 5, 10, tzinfo=_dt.timezone.utc)
    capture(strategy_caches={}, portfolio_emulator=portfolio, current_time=ts)
    portfolio["cash"] = 0  # mutate live
    _, r_portfolio, _ = restore()
    assert r_portfolio["cash"] == 100000.0  # restored kept original


def test_discard():
    from backend.backtest_bar_snapshot import capture, restore, discard, has_snapshot
    ts = _dt.datetime(2025, 5, 10, tzinfo=_dt.timezone.utc)
    capture(strategy_caches={"x": 1}, portfolio_emulator={}, current_time=ts)
    assert has_snapshot() is True
    discard()
    assert has_snapshot() is False
    assert restore() is None


def test_strategy_cache_serialize_skips_unpicklable():
    """Reuse the existing _serialize_cache_for_blob, which marks unpicklable
    entries via __skipped_fields__. Confirm a lambda doesn't blow up capture."""
    from backend.backtest_bar_snapshot import capture, restore
    ts = _dt.datetime(2025, 5, 10, tzinfo=_dt.timezone.utc)
    caches = {"nexus": {"data": 42, "unpicklable_lambda": lambda x: x}}
    capture(strategy_caches=caches, portfolio_emulator={}, current_time=ts)
    r_caches, _, _ = restore()
    # The picklable parts survive; the lambda is dropped via __skipped_fields__
    assert r_caches["nexus"]["data"] == 42
    assert "unpicklable_lambda" not in r_caches["nexus"]


# ---- snapshot_enabled: which documents need the per-bar rewind snapshot ----
#
# The capture deep-copies the emulator, whose snapshot history grows by one
# entry a bar, so on a long intraday run it was ~85% of the wall time. It
# only matters after an LLMCriticalFailure, so a document whose every lane is
# a verified no-LLM lane skips it; everything else keeps the old default.

_FLAG = "backtest_bar_snapshot_enabled"


def _spec(strategy, weight=1.0, **config):
    return {"strategy": strategy, "weight": weight, "execution_position": 10,
            "decision_phase": "pre", "execution_scope": "run_once",
            "conditions": {}, "config": dict(config)}


def test_an_llm_lane_keeps_the_snapshot_on():
    from backend.backtest_bar_snapshot import snapshot_enabled
    for llm in ("graph_nexus_analysis", "ai_trading_decision",
                "nexus_analyst_panel", "earnings", "ml_news", "google_news",
                "strategy_swing", "strategy_trend_research", "strategy_wheel"):
        assert snapshot_enabled([_spec(llm)]) is True, llm
        assert snapshot_enabled([_spec("strategy_lab"), _spec(llm)]) is True, llm


def test_a_document_of_allow_listed_lanes_only_turns_it_off():
    from backend.backtest_bar_snapshot import NO_REWIND_LANES, snapshot_enabled
    assert NO_REWIND_LANES == {
        "strategy_lab", "strategy_ht", "strategy_eb", "strategy_x",
        "strategy_xs", "strategy_hx", "strategy_pairs", "strategy_vwap_cross",
        "outlier_sleeve"}
    for name in NO_REWIND_LANES:
        assert snapshot_enabled([_spec(name)]) is False, name
    assert snapshot_enabled([_spec("strategy_eb"), _spec("strategy_x"),
                             _spec(" outlier_sleeve ")]) is False


def test_the_strategy_lab_document_as_the_setup_script_builds_it_is_off():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "..", "scripts",
                        "strategy_lab_setup.py")
    spec = importlib.util.spec_from_file_location("_lab_setup", path)
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    from backend.backtest_bar_snapshot import snapshot_enabled
    doc = setup.doc_payload(setup.config_for(setup.DEFAULTS["mode"]))
    assert snapshot_enabled(doc["strategies"]) is False


def test_a_weight_zero_llm_lane_still_keeps_it_on():
    """A weight-0 graph_nexus spec never runs as a lane, but it still runs the
    LLM historic-lookback prepass (no weight check) -- so it counts."""
    from backend.backtest_bar_snapshot import snapshot_enabled
    assert snapshot_enabled([_spec("strategy_eb"),
                             _spec("graph_nexus_analysis", weight=0)]) is True


def test_the_explicit_flag_wins_both_ways():
    from backend.backtest_bar_snapshot import snapshot_enabled
    # allow-listed only, explicit True: on
    assert snapshot_enabled([_spec("strategy_lab", **{_FLAG: True})]) is True
    # LLM lane, explicit False on the graph_nexus spec (the legacy location)
    assert snapshot_enabled([_spec("graph_nexus_analysis", **{_FLAG: False})]) is False
    # LLM lane, explicit False on ANY other spec
    assert snapshot_enabled([_spec("ai_trading_decision", **{_FLAG: False})]) is False
    assert snapshot_enabled([_spec("graph_nexus_analysis"),
                             _spec("strategy_lab", **{_FLAG: False})]) is False
    # the graph_nexus spec's own key outranks every other spec's
    assert snapshot_enabled([_spec("graph_nexus_analysis", **{_FLAG: True}),
                             _spec("strategy_lab", **{_FLAG: False})]) is True
    assert snapshot_enabled([_spec("graph_nexus_analysis", **{_FLAG: False}),
                             _spec("strategy_lab", **{_FLAG: True})]) is False
    # two other specs that disagree: the safe answer
    assert snapshot_enabled([_spec("strategy_lab", **{_FLAG: False}),
                             _spec("strategy_eb", **{_FLAG: True})]) is True


def test_an_unknown_or_malformed_lane_keeps_it_on():
    from backend.backtest_bar_snapshot import snapshot_enabled
    assert snapshot_enabled([_spec("strategy_lab"), _spec("my_new_lane")]) is True
    assert snapshot_enabled([_spec("StrategyLab")]) is True   # exact names only
    assert snapshot_enabled([_spec("")]) is True
    assert snapshot_enabled([{"weight": 1.0}]) is True
    assert snapshot_enabled([_spec("strategy_lab"), "strategy_lab"]) is True
    assert snapshot_enabled(object()) is True


def test_an_empty_document_keeps_it_on():
    from backend.backtest_bar_snapshot import snapshot_enabled
    assert snapshot_enabled([]) is True
    assert snapshot_enabled(None) is True


def test_every_graph_nexus_document_reads_exactly_as_before():
    """The old gate: bool(<first graph_nexus spec's config>.get(flag, True)).
    No document containing graph_nexus and no other spec's flag may change."""
    from backend.backtest_bar_snapshot import snapshot_enabled

    def legacy(specs):
        for spec in specs or []:
            if "graph_nexus" in str((spec or {}).get("strategy", "")).lower():
                return bool(dict(spec.get("config") or {}).get(_FLAG, True))
        return True

    values = ({}, {_FLAG: True}, {_FLAG: False}, {_FLAG: None}, {_FLAG: 0},
              {_FLAG: "false"})
    for cfg in values:
        for others in ([], [_spec("strategy_lab")], [_spec("strategy_eb", weight=0)],
                       [_spec("earnings")]):
            for doc in ([_spec("graph_nexus_analysis", **cfg)] + others,
                        others + [_spec("graph_nexus_analysis", **cfg)]):
                assert snapshot_enabled(doc) is legacy(doc), doc


def test_no_allow_listed_lane_can_reach_an_llm_or_the_critical_guard():
    """The allow-list is only safe while these modules cannot raise
    LLMCriticalFailure. Walk each lane's static import closure, imports
    inside functions included, and refuse any LLM or critical-guard module
    and any dynamic import."""
    import ast
    import os
    from backend.backtest_bar_snapshot import NO_REWIND_LANES
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    forbidden = {"llm_utils", "llm_critical_guard", "openrouter_client",
                 "bedrock_client", "ollama_client", "chatbot", "self_learning",
                 "trend_research", "swing_trader", "engines",
                 "strategies.graph_nexus_analysis", "strategies.nexus_analyst_panel",
                 "strategies.ai_trading_decision", "openai", "anthropic",
                 "google", "litellm", "boto3", "importlib"}

    def path_of(name):
        name = name[len("backend."):] if name.startswith("backend.") else name
        parts = name.split(".")
        for i in range(len(parts), 0, -1):
            base = os.path.join(backend, *parts[:i])
            for cand in (base + ".py", os.path.join(base, "__init__.py")):
                if os.path.isfile(cand):
                    return ".".join(parts[:i]), cand
        return None, None

    for lane_name in sorted(NO_REWIND_LANES):
        seen, stack = set(), ["strategies." + lane_name]
        while stack:
            mod = stack.pop()
            if mod in seen:
                continue
            seen.add(mod)
            _, path = path_of(mod)
            assert path, (lane_name, mod)
            tree = ast.parse(open(path, encoding="utf-8").read())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:   # relative: resolve against the package
                        pkg = mod.split(".")
                        if not path.endswith("__init__.py"):
                            pkg = pkg[:-1]
                        pkg = pkg[:len(pkg) - (node.level - 1)]
                        base = ".".join(pkg + ([base] if base else []))
                    names = [(base + "." + a.name) if base else a.name
                             for a in node.names]
                elif isinstance(node, ast.Call):
                    fn = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                    assert fn not in ("__import__", "import_module"), (lane_name, mod)
                for name in names:
                    bare = name[len("backend."):] if name.startswith("backend.") else name
                    for bad in forbidden:
                        assert not (bare == bad or bare.startswith(bad + ".")), (
                            lane_name, mod, name)
                    resolved, _ = path_of(name)
                    if resolved:
                        stack.append(resolved)
        assert "strategies." + lane_name in seen


# ---- capture() is inert: a deterministic lane, snapshot on vs off ----------

def _lab_slice(monkeypatch, *, snapshot):
    """Drive the real Strategy Lab lane against the real PortfolioEmulator
    over three sessions of 15-minute bars, the way the broker's backtest
    loop does: capture (or not) right before the lane runs, execute what it
    returns, then record the bar's portfolio snapshot."""
    import math
    import random
    from datetime import date, datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    import strategies.strategy_lab as lane
    from backend import backtest_bar_snapshot as bbs
    from portfolio_emulator import PortfolioEmulator
    from strategy_lab import DEFAULTS

    monkeypatch.setattr(lane, "_engine_run_mode", lambda: "backtest")
    ny = ZoneInfo("America/New_York")

    def utc(d, minute):
        return datetime(d.year, d.month, d.day, minute // 60, minute % 60,
                        tzinfo=ny).astimezone(timezone.utc).replace(tzinfo=None)

    days, d = [], date(2026, 9, 1)
    while len(days) < 19:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    rng = random.Random(7)
    bars = {"QQQ": [], "TQQQ": [], "SQQQ": []}
    q = 100.0
    for day in days:
        for minute in range(240, 1200, 15):
            if 570 <= minute < 960:
                q *= 1.0 + rng.uniform(-0.006, 0.006)
            t = utc(day, minute)
            stamp = t.strftime("%Y-%m-%dT%H:%M:%SZ")
            for sym, px in (("QQQ", q), ("TQQQ", q ** 3 / 2e4), ("SQQQ", 2e5 / q ** 2)):
                bars[sym].append({"t": stamp, "o": px, "h": px, "l": px, "c": px,
                                  "v": 1000.0, "_dt": t})
    config = dict(DEFAULTS, strategy_lab_enabled=True)
    emu = PortfolioEmulator(initial_cash=10000.0)
    cache = {}
    for day in days[-3:]:
        for minute in range(570, 960, 15):
            now = utc(day, minute)
            visible = {s: [{k: v for k, v in b.items() if k != "_dt"}
                           for b in rows if b["_dt"] < now] for s, rows in bars.items()}
            prices = {s: rows[-1]["c"] for s, rows in visible.items()}
            if snapshot:
                bbs.capture(strategy_caches={"strategy_lab": cache},
                            portfolio_emulator=emu, current_time=now)
            out = lane.StrategyLab().run_once(
                ["QQQ"], prices, now, config, {}, data=visible,
                portfolio_emulator=emu, strategy_cache=cache)
            sizes = out.get("_nexus_position_sizes") or {}
            for sym, score in sorted(out.items()):
                if score == -1 and emu.get_positions().get(sym):
                    held = emu.get_positions()[sym]
                    frac = float((sizes.get(sym) or {}).get("sell_fraction", 1.0))
                    emu.sell(sym, held * frac, prices[sym], timestamp=now)
            for sym, score in sorted(out.items()):
                if score == 1:
                    cash = float((sizes.get(sym) or {}).get("buy_cash", 0.0))
                    shares = math.floor(cash / prices[sym])
                    emu.buy(sym, shares, prices[sym], timestamp=now)
            emu.save_portfolio_snapshot(prices, timestamp=now)
    return emu, cache, bbs.has_snapshot()


def test_a_deterministic_lane_slice_is_identical_with_the_snapshot_on_or_off(monkeypatch):
    import copy
    on_emu, on_cache, on_has = _lab_slice(monkeypatch, snapshot=True)
    from backend import backtest_bar_snapshot as bbs
    bbs.discard()
    off_emu, off_cache, off_has = _lab_slice(monkeypatch, snapshot=False)
    assert on_has is True and off_has is False          # the switch did switch
    trades = on_emu.get_trade_history()
    assert len(trades) >= 2, "anti-vacuity: the slice must trade"
    assert trades == off_emu.get_trade_history()
    assert on_emu.get_portfolio_history() == off_emu.get_portfolio_history()
    assert on_emu.get_cash() == off_emu.get_cash()
    assert on_emu.get_positions() == off_emu.get_positions()
    assert copy.deepcopy(on_cache) == copy.deepcopy(off_cache)
