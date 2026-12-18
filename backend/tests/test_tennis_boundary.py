"""The tennis package predicts; it must never be able to trade.

Every module under backend/tennis is parsed, and the test fails on any import
of order, broker, signing or instance code, and on any HTTP call that is not a
GET.
"""
import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "tennis"
FORBIDDEN = (
    "kalshi.client", "kalshi.signing", "kalshi.engine", "kalshi.runner", "kalshi.live",
    "broker", "broker_adapters", "broker_session", "live_orders", "live_pending_orders",
    "instance", "server", "priceBroker", "simulated_execution", "portfolio_emulator",
    "tennis_trader",        # the paper trader reads the forecaster, never the other way round
)
WRITE_VERBS = {"post", "put", "patch", "delete"}


def violations(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        for name in names:
            if any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN):
                found.append(f"import {name}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in WRITE_VERBS and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id in {"requests", "httpx", "session", "client"}:
                found.append(f"{node.func.value.id}.{node.func.attr}()")
            if node.func.attr == "request" and node.args and isinstance(node.args[0], ast.Constant) \
                    and str(node.args[0].value).upper() != "GET":
                found.append(f"request({node.args[0].value!r})")
    return found


@pytest.mark.parametrize("source,expected", [
    ("import broker", ["import broker"]),
    ("from kalshi.client import KalshiClient", ["import kalshi.client", "import kalshi.client.KalshiClient"]),
    ("from kalshi import signing", ["import kalshi.signing"]),
    ("import live_orders.submit as s", ["import live_orders.submit"]),
    ("import requests\nrequests.post('u')", ["requests.post()"]),
    ("session.request('DELETE', 'u')", ["request('DELETE')"]),
    ("import requests\nrequests.get('u')\nfrom tennis.history import State\nimport brokerage_notes", []),
])
def test_the_scanner_catches_what_it_should(source, expected):
    assert violations(source) == expected


def test_no_tennis_module_can_reach_trading_code_or_write_over_http():
    files = sorted(PACKAGE.rglob("*.py"))
    assert files, "backend/tennis has no modules to check"
    bad = {str(f.relative_to(PACKAGE)): v for f in files if (v := violations(f.read_text()))}
    assert not bad, bad


def test_importing_every_tennis_module_loads_no_trading_code():
    """Catches indirect imports the source scan cannot see."""
    import subprocess
    import sys
    modules = sorted(
        "tennis." + ".".join(f.relative_to(PACKAGE).with_suffix("").parts)
        for f in PACKAGE.rglob("*.py") if f.name != "__init__.py")
    code = (
        "import importlib, sys\n"
        f"[importlib.import_module(m) for m in {modules!r}]\n"
        f"bad = sorted(m for m in sys.modules for f in {FORBIDDEN!r} if m == f or m.startswith(f + '.'))\n"
        "print(bad)\nsys.exit(1 if bad else 0)\n")
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=PACKAGE.parent, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
