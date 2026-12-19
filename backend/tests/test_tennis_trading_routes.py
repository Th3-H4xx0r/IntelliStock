"""Tennis instances over the API: create, edit, list, and read a book."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import tennis_trading_routes as routes
from tennis.repository import Repository

NOW = "2026-12-20T04:10:00Z"


@pytest.fixture
def api(store):
    store.insert("BrokerageAccounts", {"id": "demo1", "brokerage_type": "kalshi", "kalshi_environment": "demo",
                                       "account_name": "Tennis demo", "kalshi_private_key": "secret"})
    store.insert("BrokerageAccounts", {"id": "live1", "brokerage_type": "kalshi", "kalshi_environment": "live",
                                       "account_name": "Real"})
    store.insert("Instances", {"id": "eq", "name": "equities"})
    app = FastAPI()
    app.include_router(routes.build_router(lambda: {"username": "u"}, db=store, repo=Repository(store),
                                           clock=lambda: NOW, new_id=iter(["t1", "t2", "t3"]).__next__))
    return TestClient(app), store


def test_strategies_lists_the_presets_and_the_default_settings(api):
    body = api[0].get("/tennis/strategies").json()
    assert body["defaults"]["min_edge"] == 0.04
    assert [p["id"] for p in body["presets"]][0] == "edge-quarter-kelly"


def test_create_makes_a_stopped_tennis_instance(api):
    client, store = api
    made = client.post("/tennis/instances", json={"name": "Underdogs", "preset": "underdog-value",
                                                  "config": {"bankroll_dollars": 500}})
    assert made.status_code == 200 and made.json()["id"] == "t1"
    row = store.get("Instances", "t1")
    assert (row["kind"], row["runCommand"], row["tennis_config"]["side"]) == ("tennis", False, "underdog")
    assert row["tennis_config"]["bankroll_dollars"] == 500.0


@pytest.mark.parametrize("body,status", [
    ({"name": "x", "brokerage_id": "live1"}, 400),          # never a live account
    ({"name": "x", "brokerage_id": "nope"}, 404),
    ({"name": "x", "preset": "martingale"}, 400),
    ({"name": "  "}, 400),
    ({"name": "x", "brokerage_id": "demo1"}, 200),
])
def test_create_checks_its_inputs(api, body, status):
    assert api[0].post("/tennis/instances", json=body).status_code == status


def test_list_shows_only_tennis_instances_with_their_books(api):
    client, store = api
    client.post("/tennis/instances", json={"name": "A", "brokerage_id": "demo1"})
    store.insert("TennisTrades", {"id": "trade:t1:f1", "instance_id": "t1", "action": "buy", "status": "settled",
                                  "decided_at": NOW, "stake_cents": 4980, "fee_cents": 140, "pnl_cents": 3180, "won": True})
    rows = client.get("/tennis/instances").json()["instances"]
    assert [r["id"] for r in rows] == ["t1"]
    assert rows[0]["running"] is False and rows[0]["account"] == {"id": "demo1", "name": "Tennis demo"}
    assert rows[0]["summary"]["equity_cents"] == 103_180 and rows[0]["config"]["min_edge"] == 0.04
    assert "secret" not in str(rows)


def test_edit_changes_the_strategy_and_keeps_what_was_not_sent(api):
    client, store = api
    client.post("/tennis/instances", json={"name": "A", "preset": "favourites"})
    assert client.patch("/tennis/instances/t1", json={"name": "B", "config": {"min_edge": 0.08}}).status_code == 200
    row = store.get("Instances", "t1")
    assert (row["name"], row["tennis_config"]["min_edge"], row["tennis_config"]["side"]) == ("B", 0.08, "favorite")
    assert client.patch("/tennis/instances/eq", json={"name": "B"}).status_code == 404
    assert client.patch("/tennis/instances/t1", json={"brokerage_id": "live1"}).status_code == 400


def test_trades_returns_the_book_newest_first(api):
    client, store = api
    client.post("/tennis/instances", json={"name": "A"})
    for n, at in ((1, "2026-12-19T04:00:00Z"), (2, "2026-12-20T04:00:00Z")):
        store.insert("TennisTrades", {"id": f"trade:t1:f{n}", "instance_id": "t1", "action": "skip", "status": "skipped",
                                      "reason": "no_edge", "decided_at": at})
    body = client.get("/tennis/instances/t1/trades").json()
    assert [t["id"] for t in body["trades"]] == ["trade:t1:f2", "trade:t1:f1"]
    assert body["summary"]["skipped"] == 2 and body["instance"]["name"] == "A"
    assert client.get("/tennis/instances/eq/trades").status_code == 404


def _open_bet(client, store):
    client.post("/tennis/instances", json={"name": "A"})
    store.insert("TennisTrades", {"id": "trade:t1:f1", "instance_id": "t1", "action": "buy", "status": "open", "side": "b",
                                  "p": 0.78, "edge": 0.1, "contracts": 89, "price_cents": 57, "stake_cents": 5073,
                                  "fee_cents": 153, "fixture_key": "k", "decided_at": "2026-12-18T06:33:00Z"})
    repo = Repository(store)
    repo.upsert_fixture({"id": "k", "tour": "atp", "scheduled_start": "2026-12-18T09:00:00Z", "status": "open",
                         "state": "live", "listings": {}}, NOW)
    for venue, mid, at in (("kalshi", 0.45, "2026-12-18T07:00:00Z"), ("polymarket", 0.2, "2026-12-18T07:05:00Z")):
        repo.add_quote({"fixture_key": "k", "venue": venue, "observed_at": at, "mid_a": mid, "valid": True, "flags": []})


def test_an_open_bet_carries_its_live_price_and_what_it_is_worth(api):
    client, store = api
    _open_bet(client, store)
    body = client.get("/tennis/instances/t1/trades").json()
    bet = body["trades"][0]
    assert (bet["mark_cents"], bet["value_cents"], bet["unrealized_cents"]) == (55.0, 4895, 4895 - 5073 - 153)
    assert bet["to_win_cents"] == 3674 and bet["state"] == "live" and bet["mark_at"] == "2026-12-18T07:00:00Z"
    assert body["summary"]["unrealized_cents"] == -331 and body["summary"]["marked_equity_cents"] == 100_000 - 331
    assert client.get("/tennis/instances").json()["instances"][0]["summary"]["marked_equity_cents"] == 100_000 - 331


def test_equity_is_the_value_of_the_book_over_time(api):
    client, store = api
    _open_bet(client, store)
    body = client.get("/tennis/instances/t1/equity").json()
    assert body["start_cents"] == 100_000
    assert body["points"] == [{"t": "2026-12-18T06:33:00Z", "equity_cents": 99_847},
                              {"t": "2026-12-18T07:00:00Z", "equity_cents": 99_669},
                              {"t": NOW, "equity_cents": 99_669}]
    assert client.get("/tennis/instances/eq/equity").status_code == 404


def test_the_book_table_is_made_before_it_is_read(store):
    made = []
    app = FastAPI()
    app.include_router(routes.build_router(lambda: {"username": "u"}, db=store, repo=Repository(store),
                                           ensure=lambda: made.append("TennisTrades")))
    client = TestClient(app)
    client.get("/tennis/instances")
    client.get("/tennis/instances")
    assert made == ["TennisTrades"]


def test_the_news_settings_round_trip_on_create_and_edit(api):
    client, store = api
    made = client.post("/tennis/instances", json={"name": "News", "preset": "news-check",
                                                  "config": {"news_model": "Haiku 4.5 Low", "news_max_shift": 0.05}})
    assert made.status_code == 200
    config = store.get("Instances", "t1")["tennis_config"]
    assert (config["news_mode"], config["news_model"], config["news_max_shift"]) == ("adjust", "Haiku 4.5 Low", 0.05)
    assert client.patch("/tennis/instances/t1", json={"config": {"news_model": "openai/gpt-5.4-nano"}}).status_code == 200
    shown = client.get("/tennis/instances").json()["instances"][0]["config"]
    assert (shown["news_mode"], shown["news_model"], shown["news_max_shift"]) == ("adjust", "openai/gpt-5.4-nano", 0.05)
    client.patch("/tennis/instances/t1", json={"config": {"news_mode": "off"}})
    assert store.get("Instances", "t1")["tennis_config"]["news_mode"] == "off"
    defaults = client.get("/tennis/strategies").json()["defaults"]
    assert (defaults["news_mode"], defaults["news_model"], defaults["news_max_shift"]) == ("off", "", 0.08)


def test_trades_carry_what_the_news_check_read(api):
    client, store = api
    client.post("/tennis/instances", json={"name": "A", "preset": "news-check"})
    news = {"assessment": {"a": {"concern": "major", "kind": "injury", "evidence": "Able withdraws"},
                           "b": {"concern": "none", "kind": "", "evidence": ""},
                           "summary": "Able withdrew last week.", "model": "openai/gpt-5.4-nano"},
            "shift": -0.08, "headlines": {"a": [{"title": "Able withdraws", "source": "X", "published": "2026-12-19"}],
                                          "b": []}}
    store.insert("TennisTrades", {"id": "trade:t1:f1", "instance_id": "t1", "action": "skip", "status": "skipped",
                                  "reason": "no_edge", "decided_at": NOW, "news": news})
    assert client.get("/tennis/instances/t1/trades").json()["trades"][0]["news"] == news
