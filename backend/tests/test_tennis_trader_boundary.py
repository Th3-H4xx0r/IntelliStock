"""The paper trader can reach one exchange: Kalshi's demo. Nothing else that trades."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "tennis_trader"
ALLOWED_TRADING = {"kalshi.client", "kalshi.fees"}
NEWS_FEED = {"news.py": {"requests"}}      # the news check's one HTTP client, pinned to Google News below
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
        allowed = ALLOWED_TRADING | NEWS_FEED.get(path.name, set())
        hits = sorted(name for name in imports(path.read_text()) if name not in allowed
                      and any(name == f or name.startswith(f + ".") for f in FORBIDDEN))
        if hits:
            bad[path.name] = hits
    assert not bad, bad


def test_the_news_check_reads_google_news_and_nothing_else():
    import pytest
    from tennis_trader import news
    assert news.SEARCH.startswith("https://news.google.com/rss/search?")
    assert news.search_url("Alan Able").startswith(news.SEARCH)
    for url in ("https://api.elections.kalshi.com/trade-api/v2/portfolio/orders", "https://news.google.com.evil.example/rss",
                "http://news.google.com/rss/search?q=x"):
        with pytest.raises(ValueError):
            news.http_get(url)                       # refused before any request is made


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
