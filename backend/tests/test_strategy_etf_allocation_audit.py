"""Deployment invariants for the isolated weekly ETF experiment."""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_both_etf_allocation_files_are_verified_on_deploy():
    expected = {"strategy_etf_allocation.py", "strategies/strategy_etf_allocation.py"}
    for path, name, prefix in (
        ("backend/api/main.py", "_CODE_FINGERPRINT_FILES", ""),
        ("scripts/check_deployed_code.py", "FILES", "backend/"),
    ):
        top = ast.parse((ROOT / path).read_text()).body
        files, = (ast.literal_eval(stmt.value) for stmt in top
                  if isinstance(stmt, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets))
        for target in expected:
            assert files.count(prefix + target) == 1
            assert (ROOT / "backend" / target).is_file()


def test_disabled_etf_adapter_is_backtest_only_in_the_catalog():
    text = (ROOT / "backend/strategies/strategy_etf_allocation.py").read_text()
    schema, description = text.splitlines()[:2]
    metadata = json.loads(schema.removeprefix("# INTELLISTOCK_SCHEMA: "))
    assert metadata["strategy"] == "strategy_etf_allocation"
    assert metadata["config"]["strategy_etf_allocation_enabled"] is False
    assert metadata["execution_scope"] == "run_once"
    assert "backtest only" in description.lower() and "86400" in description
