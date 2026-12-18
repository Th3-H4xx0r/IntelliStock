"""The paper trader can reach one exchange: Kalshi's demo. Nothing else that trades."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "tennis_trader"
ALLOWED_TRADING = {"kalshi.client", "kalshi.fees"}
FORBIDDEN = ("kalshi", "broker", "broker_adapters", "broker_session", "live_orders", "live_pending_orders",
             "instance", "server", "priceBroker", "simulated_execution", "portfolio_emulator", "requests", "httpx")


def imports(source: str) -> set:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def test_the_trader_imports_only_the_kalshi_client_and_fee_table():
    bad = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        hits = sorted(name for name in imports(path.read_text()) if name not in ALLOWED_TRADING
                      and any(name == f or name.startswith(f + ".") for f in FORBIDDEN))
        if hits:
            bad[path.name] = hits
    assert not bad, bad


def test_every_client_is_built_for_the_demo_exchange():
    source = (PACKAGE / "service.py").read_text()
    calls = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "KalshiClient"]
    assert len(calls) == 1
    env = {k.arg: k.value for k in calls[0].keywords}["environment"]
    assert isinstance(env, ast.Constant) and env.value == "demo"
    others = [p.name for p in PACKAGE.rglob("*.py") if p.name != "service.py" and "KalshiClient" in p.read_text()]
    assert others == []


def test_the_demo_host_is_the_one_the_kalshi_client_uses():
    from tennis_trader import service
    client = (PACKAGE.parent / "kalshi" / "client.py").read_text()
    assert f'"demo": "{service.DEMO_HOST}"' in client
