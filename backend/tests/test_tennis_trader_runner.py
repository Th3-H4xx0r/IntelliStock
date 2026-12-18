"""A tennis instance: its row, one step of its loop, and how the server launches it."""
from pathlib import Path

import pytest

from tennis.repository import Repository
from tennis_trader import runner, strategy

NOW = "2026-12-20T04:10:00Z"


def test_an_instance_row_is_created_stopped_with_a_clamped_strategy():
    doc = runner.instance_doc("i1", name=" Underdogs ", preset="underdog-value", config={"kelly_fraction": 9},
                              brokerage_id=None)
    assert (doc["id"], doc["kind"], doc["name"], doc["runCommand"]) == ("i1", "tennis", "Underdogs", False)
    assert doc["brokerage_id"] is None
    assert doc["tennis_config"] == {**strategy.normalize({"side": "underdog", "min_edge": 0.06, "kelly_fraction": 1.0}),
                                    "preset": "underdog-value"}


def test_an_unknown_preset_is_refused():
    with pytest.raises(ValueError):
        runner.instance_doc("i1", name="x", preset="martingale", config={}, brokerage_id=None)


def test_a_step_runs_the_instances_own_strategy_and_reports_health(store):
    repo = Repository(store)
    store.insert("Instances", runner.instance_doc("i1", name="A", preset="edge-quarter-kelly", config={}, brokerage_id=None))
    seen = []
    done = runner.step(repo, store, "i1", NOW, client_for=lambda row: seen.append(row))
    assert done == {"bets": 0, "skips": 0, "settled": 0} and seen == [None]
    health = repo.trader_health("i1")
    assert health["last_cycle"] == NOW and health["account"] is None and health["error"] is None


def test_a_bad_account_leaves_the_instance_on_paper_and_says_why(store):
    repo = Repository(store)
    store.insert("BrokerageAccounts", {"id": "b1", "brokerage_type": "kalshi", "kalshi_environment": "live",
                                       "account_name": "Real money"})
    store.insert("Instances", runner.instance_doc("i1", name="A", preset="edge-quarter-kelly", config={}, brokerage_id="b1"))
    assert runner.step(repo, store, "i1", NOW) == {"bets": 0, "skips": 0, "settled": 0}
    assert "demo account only" in repo.trader_health("i1")["error"]


def test_a_step_refuses_an_instance_of_another_kind(store):
    store.insert("Instances", {"id": "eq", "name": "equities"})
    with pytest.raises(ValueError):
        runner.step(Repository(store), store, "eq", NOW)


def test_the_server_launches_a_tennis_instance_with_the_tennis_runner():
    source = (Path(__file__).resolve().parents[1] / "server.py").read_text()
    assert "elif kind == \"tennis\":\n            cmd = ['python', '-m', 'tennis_trader.runner', str(instance_id)]" in source
