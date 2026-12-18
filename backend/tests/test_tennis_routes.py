"""The read-only tennis API: GET routes that exist only when the switch is on."""
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import tennis_routes
from tennis.repository import Repository

NOW = "2026-12-17T12:00:00Z"
ROUTES = {"/tennis/health": "tennis_health", "/tennis/forecasts": "tennis_forecasts",
          "/tennis/forecasts/{forecast_id}": "tennis_forecast", "/tennis/metrics": "tennis_metrics",
          "/tennis/models": "tennis_models", "/tennis/runs": "tennis_runs", "/tennis/runs/{run_id}": "tennis_run"}


def put(repo, i, start, p=0.7, y=None, tour="atp", status="issued"):
    key = f"k{i}"
    fid = f"forward:{key}:primary" if status == "issued" else f"forward:{key}:skip:missing_rank"
    doc = {"id": fid, "fixture_key": key, "run_type": "forward", "status": status, "tour": tour, "tier": "main",
           "surface": "Hard", "tournament": "Doha", "cohort": "h6", "scheduled_start": start,
           "issued_at": "2026-12-10T09:00:00Z", "a_name": f"A{i}", "b_name": f"B{i}", "model_id": "ref18-2026"}
    if status == "issued":
        doc.update(p_a=p, pick="a", p_rank=0.6, p_elo=0.55, features={"rank": 1.0},
                   contributions=[["rank", 0.4], ["elo", 0.2], ["serve", 0.1], ["form", 0.05], ["age", 0.01], ["h2h", 0.0]])
    else:
        doc["reason"] = "missing_rank"
    repo.insert_forecast(doc)
    repo.upsert_fixture({"id": key, "tour": tour, "scheduled_start": start, "status": "open", "listings": {}}, NOW)
    if y is not None:
        repo.add_outcome(key, {"winner": "a" if y else "b", "status": "completed", "final": True, "source": "tml"})
        repo.add_grade(fid, {"graded": True, "y": y, "correct": bool(y), "final": True})
    repo.add_quote({"fixture_key": key, "venue": "kalshi", "observed_at": "2026-12-10T09:00:00Z",
                    "mid_a": 0.66, "valid": True, "flags": []})


@pytest.fixture
def setup(store):
    repo = Repository(store)
    put(repo, 1, "2026-12-10T15:00:00Z", y=1)
    put(repo, 2, "2026-12-11T15:00:00Z", y=0, tour="wta")
    put(repo, 3, "2026-12-18T15:00:00Z")
    put(repo, 4, "2026-12-19T15:00:00Z", status="skipped")
    repo.save_model({"id": "ref18-2026", "status": "candidate", "tours": {"atp": {"weights": [1.0]}}})
    repo.set_champion("ref18-2026", NOW)
    repo.save_run({"id": "replay:28:2026-12-17T00:00:00Z", "kind": "replay", "created_at": NOW, "summary": {"graded": 9}})
    repo.set_health({"last_cycle": NOW, "providers": {"kalshi:atp": {"ok": True}}})
    state = {"user": {"username": "u"}}

    def current_user():
        if state["user"] is None:
            raise HTTPException(status_code=401, detail="login required")
        return state["user"]

    app = FastAPI()
    app.include_router(tennis_routes.build_router(current_user, repo=repo, clock=lambda: NOW))
    return TestClient(app), state, app


def test_every_route_is_a_read_only_get_with_an_operation_id(setup):
    found = {r.path: r for r in tennis_routes.build_router(lambda: {}).routes}
    assert set(found) == set(ROUTES)
    for path, route in found.items():
        assert route.methods == {"GET"} and route.operation_id == ROUTES[path]
        assert route.openapi_extra == {"x-mcp": {"class": "read"}}


def test_every_route_needs_a_session(setup):
    client, state, _ = setup
    state["user"] = None
    for path in ("/tennis/health", "/tennis/forecasts", "/tennis/forecasts/x", "/tennis/metrics",
                 "/tennis/models", "/tennis/runs", "/tennis/runs/x"):
        assert client.get(path).status_code == 401


def test_health_reports_the_worker_and_the_champion(setup):
    body = setup[0].get("/tennis/health").json()
    assert body["enabled"] is True and body["champion"] == "ref18-2026"
    assert body["worker"]["last_cycle"] == NOW and body["now"] == NOW


def test_upcoming_and_results_pages(setup):
    client = setup[0]
    up = client.get("/tennis/forecasts", params={"when": "upcoming"}).json()
    assert [r["fixture_key"] for r in up["rows"]] == ["k3", "k4"] and up["next_offset"] is None
    assert up["rows"][1]["status"] == "skipped" and up["rows"][1]["reason"] == "missing_rank"
    row = up["rows"][0]
    assert row["p_a"] == 0.7 and row["grade"] is None and len(row["top_contributors"]) == 5
    assert row["quotes"]["kalshi"]["mid_a"] == 0.66 and "features" not in row
    done = client.get("/tennis/forecasts", params={"when": "results"}).json()
    assert [r["fixture_key"] for r in done["rows"]] == ["k2", "k1"]              # newest first
    assert done["rows"][1]["grade"]["correct"] is True
    page = client.get("/tennis/forecasts", params={"when": "results", "limit": 1}).json()
    assert len(page["rows"]) == 1 and page["next_offset"] == 1
    assert client.get("/tennis/forecasts", params={"when": "results", "tour": "wta"}).json()["rows"][0]["fixture_key"] == "k2"
    assert client.get("/tennis/forecasts", params={"when": "results", "tournament": "nowhere"}).json()["rows"] == []


def test_forecast_detail_and_missing(setup):
    client = setup[0]
    body = client.get("/tennis/forecasts/forward:k1:primary").json()
    assert body["forecast"]["features"] == {"rank": 1.0} and body["fixture"]["id"] == "k1"
    assert len(body["grades"]) == 1 and len(body["outcomes"]) == 1 and len(body["quotes"]) == 1
    assert client.get("/tennis/forecasts/nope").status_code == 404


@pytest.mark.parametrize("params", [
    {"when": "sometime"}, {"limit": 0}, {"limit": 10000}, {"offset": -1}, {"tour": "nba"},
    {"date_from": "yesterday"}, {"date_from": "2020-01-01", "date_to": "2026-12-31"}, {"min_confidence": 0.2},
])
def test_bad_parameters_are_a_400_not_a_500(setup, params):
    assert setup[0].get("/tennis/forecasts", params=params).status_code in (400, 422)
    if "when" not in params and "limit" not in params and "offset" not in params:
        assert setup[0].get("/tennis/metrics", params=params).status_code in (400, 422)


def test_metrics_default_window_and_filters(setup):
    client = setup[0]
    body = client.get("/tennis/metrics").json()
    assert body["counts"]["graded"] == 2 and body["model"]["correct"] == 1
    assert body["filters"]["cohort"] == "h6" and body["window"]["to"] > body["window"]["from"]
    assert client.get("/tennis/metrics", params={"tour": "wta"}).json()["model"]["n"] == 1
    empty = client.get("/tennis/metrics", params={"date_from": "2025-01-01", "date_to": "2025-02-01"}).json()
    assert empty["counts"]["fixtures"] == 0 and empty["model"]["accuracy"] is None


def test_models_and_runs(setup):
    client = setup[0]
    models = client.get("/tennis/models").json()
    assert models["champion"] == "ref18-2026" and models["models"][0]["id"] == "ref18-2026"
    assert "tours" not in models["models"][0]                        # weights stay out of the list
    runs = client.get("/tennis/runs").json()["runs"]
    assert runs[0]["id"] == "replay:28:2026-12-17T00:00:00Z" and "summary" not in runs[0]
    assert client.get("/tennis/runs/replay:28:2026-12-17T00:00:00Z").json()["summary"] == {"graded": 9}
    assert client.get("/tennis/runs/worker:lease").status_code == 404


def test_the_api_mounts_the_routes_only_under_the_switch(monkeypatch):
    monkeypatch.delenv("TENNIS_ENABLED", raising=False)
    assert tennis_routes.enabled() is False
    monkeypatch.setenv("TENNIS_ENABLED", "1")
    assert tennis_routes.enabled() is True
    main = (Path(__file__).parents[1] / "api" / "main.py").read_text()
    assert "if tennis_routes.enabled():\n    app.include_router(tennis_routes.build_router(get_current_user))" in main


def test_the_routes_module_cannot_write_or_trade():
    source = (Path(__file__).parents[1] / "api" / "tennis_routes.py").read_text()
    for banned in ("router.post", "router.put", "router.delete", "router.patch", "insert", "upsert",
                   "save_", "add_", "set_", "broker", "kalshi.client", "requests"):
        assert banned not in source, banned


def test_a_match_with_no_forecast_shows_its_latest_reason_not_its_first(setup, store):
    client, _state, _app = setup
    repo = Repository(store)
    base = {"fixture_key": "k9", "run_type": "forward", "status": "skipped", "tour": "atp", "tier": "main",
            "surface": "Hard", "tournament": "Doha", "cohort": "h6", "scheduled_start": "2026-12-18T16:00:00Z",
            "a_name": "A9", "b_name": "B9"}
    repo.upsert_fixture({"id": "k9", "tour": "atp", "scheduled_start": "2026-12-18T16:00:00Z", "status": "open", "listings": {}}, NOW)
    repo.insert_forecast({**base, "id": "forward:k9:skip:no_model", "reason": "no_model", "issued_at": "2026-12-16T09:00:00Z"})
    repo.insert_forecast({**base, "id": "forward:k9:skip:ranking_stale", "reason": "ranking_stale", "issued_at": "2026-12-17T09:00:00Z"})
    repo.insert_forecast({**base, "id": "forward:k9:skip:missing_rank", "reason": "missing_rank", "issued_at": "2026-12-16T12:00:00Z"})
    rows = [r for r in client.get("/tennis/forecasts?when=upcoming").json()["rows"] if r["fixture_key"] == "k9"]
    assert [r["reason"] for r in rows] == ["ranking_stale"]


def test_a_row_says_whether_the_match_is_live(setup, store):
    client, _state, _app = setup
    repo = Repository(store)
    repo.upsert_fixture({**repo.fixture("k3"), "state": "live"}, NOW)
    rows = {r["fixture_key"]: r for r in client.get("/tennis/forecasts?when=upcoming").json()["rows"]}
    assert rows["k3"]["state"] == "live" and rows["k4"]["state"] is None


def test_a_match_that_began_keeps_the_reason_it_was_not_forecast(setup, store):
    client, _state, _app = setup
    repo = Repository(store)
    base = {"fixture_key": "k8", "run_type": "forward", "status": "skipped", "tour": "atp", "tier": "main",
            "surface": "Hard", "tournament": "Doha", "cohort": "h6", "scheduled_start": "2026-12-16T16:00:00Z",
            "a_name": "A8", "b_name": "B8"}
    repo.upsert_fixture({"id": "k8", "tour": "atp", "scheduled_start": "2026-12-16T16:00:00Z", "status": "open", "listings": {}}, NOW)
    repo.insert_forecast({**base, "id": "forward:k8:skip:missing_rank", "reason": "missing_rank", "issued_at": "2026-12-16T10:00:00Z"})
    repo.insert_forecast({**base, "id": "forward:k8:skip:started", "reason": "started", "issued_at": "2026-12-16T16:05:00Z"})
    rows = [r for r in client.get("/tennis/forecasts?when=results").json()["rows"] if r["fixture_key"] == "k8"]
    assert [r["reason"] for r in rows] == ["missing_rank"]


def test_a_price_first_seen_after_the_forecast_is_shown_and_marked_late(setup, store):
    client, _state, _app = setup
    Repository(store).add_quote({"fixture_key": "k3", "venue": "polymarket", "observed_at": "2026-12-10T11:00:00Z",
                                 "mid_a": 0.58, "valid": True, "flags": []})
    row = client.get("/tennis/forecasts?when=upcoming").json()["rows"][0]
    assert row["quotes"]["polymarket"] == {"mid_a": 0.58, "observed_at": "2026-12-10T11:00:00Z", "late": True}
    assert row["quotes"]["kalshi"] == {"mid_a": 0.66, "observed_at": "2026-12-10T09:00:00Z", "late": False}
