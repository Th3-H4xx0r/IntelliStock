"""The worker cycle, driven with fake feeds, a fake clock and the in-memory store."""
import gc
import weakref
from datetime import date
from pathlib import Path

import pytest
import yaml

from tennis import aliases, data, forward, train, worker
from tennis.history import FEATURES
from tennis.identity import Directory, Player
from tennis.providers import Listing, ProviderError
from tennis.repository import Repository
from tennis.tournaments import Table

MON = date(2026, 12, 14).toordinal()
KEY = f"atp|1|2|{MON}"
T_LISTED, T_EARLY, T_DUE, T_AFTER = ("2026-12-15T12:00:00Z", "2026-12-17T08:00:00Z",
                                     "2026-12-17T09:05:00Z", "2026-12-17T18:00:00Z")


def history(tour="atp"):
    players = [Player(1, tour, "Alan Able", 727000, MON - 30), Player(2, tour, "Bob Baker", 728000, MON - 30)]
    return data.History(tour=tour, days=[], a=[], b=[], surface=[], labels=[], totals=[], dob={},
                        directory=Directory(players), table=Table([(tour, "Doha", "Hard", "250", "main", 20260216)]),
                        incomplete=set(), results={}, fingerprint="fp")


def listing(now, **over):
    base = dict(venue="polymarket", event_key="e1", tour="atp", names=("Bob Baker", "Alan Able"),
                competition="Doha", start="2026-12-17T15:00:00Z", state="open", best_of=None, round=None,
                contracts=("t0", "t1"), bid=0.40, ask=0.44, last=0.42, winner=None, void=False, observed_at=now)
    base.update(over)
    return Listing(**base)


class Feeds:
    def __init__(self):
        self.rank = {"atp": ("2026-12-01", [("e1", "Alan Able", 5), ("e2", "Bob Baker", 40)]), "wta": ("2026-12-01", [])}
        self.pm, self.kalshi, self.fail, self.crash, self.tracked = {}, {}, set(), set(), []
        self.venues = {"polymarket": self._read("polymarket", self.pm), "kalshi": self._read("kalshi", self.kalshi)}

    def rankings(self, tour):
        if "espn" in self.fail:
            raise ProviderError("espn down")
        return self.rank[tour]

    def _read(self, venue, source):
        def read(tour, now, tracked):
            if venue in self.fail:
                raise ProviderError(f"{venue} down")
            if venue in self.crash:
                raise KeyError(f"{venue} changed shape")
            self.tracked.append((venue, tour, list(tracked)))
            return [l for l in source.get(now, []) if l.tour == tour]
        return read


def artifact():
    tours = {t: {"weights": [0.2] + [0.0] * 17, "rank_weight": 0.3, "trained_on": 10,
                 "latest_training_day": "2025-12-01"} for t in ("atp", "wta")}
    return train.seal({"id": "ref18-2026", "kind": "reference", "features": list(FEATURES), "lag": 28,
                       "cutoff": "2026-01-01", "tours": tours, "manifest_sha256": "m", "status": "candidate"})


@pytest.fixture
def world(store):
    repo, feeds = Repository(store), Feeds()
    repo.save_model(artifact())
    repo.set_champion("ref18-2026", T_LISTED)
    histories = {"atp": history("atp"), "wta": history("wta")}
    for now in (T_LISTED, T_EARLY, T_DUE):
        feeds.pm[now] = [listing(now)]
        feeds.kalshi[now] = [listing(now, venue="kalshi", event_key="K1", names=("Alan Able", "Bob Baker"),
                                     bid=0.57, ask=0.59, start="2026-12-17T15:00:00Z")]
    run = lambda now, enabled=True: worker.cycle(repo, feeds, histories, now, enabled)     # noqa: E731
    return repo, feeds, run, histories


def test_capture_runs_with_forecasting_off(world):
    repo, feeds, run, histories = world
    for now in (T_LISTED, T_DUE):
        summary = run(now, enabled=False)
    assert repo.fixture(KEY)["listings"].keys() == {"polymarket", "kalshi"}
    assert len(repo.observations("espn")) == 1                     # kept once; the empty WTA page is not stored
    assert [q["venue"] for q in repo.quotes(KEY)] == ["kalshi", "polymarket"]      # only inside 7 h of the start
    assert repo.forecast(f"forward:{KEY}:primary") is None and summary["forecasts"] == 0
    assert repo.health()["forecasts_enabled"] is False and repo.health()["last_cycle"] == T_DUE


def test_one_forecast_at_the_cutoff_and_never_a_second(world):
    repo, feeds, run, histories = world
    run(T_LISTED)
    assert run(T_EARLY)["forecasts"] == 0                           # seven hours out: wait
    assert run(T_DUE)["forecasts"] == 1
    first = repo.forecast(f"forward:{KEY}:primary")
    assert first["cohort"] == "h6" and first["issued_at"] == T_DUE and first["model_id"] == "ref18-2026"
    assert first["rank_day"] == "2026-12-04"                        # ranks as they stood ten days before the week began
    feeds.rank["atp"] = ("2026-12-02", [("e1", "Alan Able", 90), ("e2", "Bob Baker", 1)])
    again = run(T_DUE)                                              # same instant, again
    assert again["forecasts"] == 0 and again["quotes"] == 0
    feeds.pm["2026-12-17T09:20:00Z"] = [listing("2026-12-17T09:20:00Z", start="2026-12-17T16:00:00Z")]
    feeds.kalshi["2026-12-17T09:20:00Z"] = [listing("2026-12-17T09:20:00Z", venue="kalshi", event_key="K1",
                                                    names=("Alan Able", "Bob Baker"), start="2026-12-17T16:00:00Z")]
    assert run("2026-12-17T09:20:00Z")["forecasts"] == 0            # start moved: forecast stands
    assert repo.forecast(f"forward:{KEY}:primary") == first
    assert repo.fixture(KEY)["history"][-1]["was"] == {"scheduled_start": "2026-12-17T15:00:00Z"}


def test_a_match_seen_only_after_it_started_is_a_recorded_skip(world):
    repo, feeds, run, histories = world
    feeds.pm[T_AFTER] = [listing(T_AFTER, state="live")]
    run(T_AFTER)
    assert repo.forecast(f"forward:{KEY}:primary") is None
    assert repo.forecast(f"forward:{KEY}:skip:started")["status"] == "skipped"


def test_resolution_grades_provisionally_then_the_record_confirms(world):
    repo, feeds, run, histories = world
    run(T_LISTED); run(T_DUE)
    feeds.pm[T_AFTER] = [listing(T_AFTER, state="closed", winner=1, bid=None, ask=None)]     # Alan (A) won
    summary = run(T_AFTER)
    grade = repo.latest_grade(f"forward:{KEY}:primary")
    assert summary["grades"] == 1 and grade["correct"] is True and grade["final"] is False
    assert run("2026-12-17T18:05:00Z")["grades"] == 0               # nothing new: no new revision
    histories["atp"].results[frozenset((1, 2))] = [RECORD]
    assert run("2026-12-20T00:00:00Z")["grades"] == 1
    final = repo.latest_grade(f"forward:{KEY}:primary")
    assert final["final"] is True and final["correct"] is False and final["revision"] == 2
    assert [o["source"] for o in repo.outcomes(KEY)] == ["polymarket", "tml"]
    assert repo.fixture(KEY)["status"] == "closed"


RECORD = {"day": MON, "winner": 2, "score": "6-4 6-4", "best_of": 3, "tournament": "Doha"}
PRIMARY = f"forward:{KEY}:primary"


def test_last_weeks_meeting_is_never_taken_as_this_matchs_result(world):
    repo, feeds, run, histories = world
    histories["atp"].results[frozenset((1, 2))] = [{**RECORD, "day": MON - 7, "tournament": "Dubai"}]
    run(T_LISTED); run(T_DUE); run(T_AFTER)
    assert repo.outcomes(KEY) == [] and repo.latest_grade(PRIMARY) is None
    assert repo.fixture(KEY)["status"] == "open"


def test_a_record_dated_on_the_match_day_is_found(world):
    repo, feeds, run, histories = world
    run(T_LISTED); run(T_DUE)
    histories["atp"].results[frozenset((1, 2))] = [{**RECORD, "day": MON + 3}]       # Thursday, the day played
    run("2026-12-20T00:00:00Z")
    assert repo.latest_grade(PRIMARY)["final"] is True


def test_no_record_decides_a_match_before_its_start(world):
    repo, feeds, run, histories = world
    histories["atp"].results[frozenset((1, 2))] = [RECORD]            # same event, earlier round-robin meeting
    run(T_LISTED); run(T_DUE)
    assert repo.forecast(PRIMARY) is not None and repo.outcomes(KEY) == []


def test_two_records_in_one_tournament_leave_the_grade_provisional(world):
    repo, feeds, run, histories = world
    run(T_LISTED); run(T_DUE)
    histories["atp"].results[frozenset((1, 2))] = [RECORD, {**RECORD, "day": MON + 3, "winner": 1}]
    run("2026-12-20T00:00:00Z")
    assert repo.outcomes(KEY) == []


def test_a_fixture_closed_by_the_record_stays_closed(world):
    repo, feeds, run, histories = world
    run(T_LISTED); run(T_DUE)
    histories["atp"].results[frozenset((1, 2))] = [RECORD]
    for now in ("2026-12-20T00:00:00Z", "2026-12-20T00:05:00Z", "2026-12-20T00:10:00Z"):
        feeds.pm[now] = [listing(now)]                               # the venue still shows it open
        run(now)
    fixture = repo.fixture(KEY)
    assert fixture["status"] == "closed"
    assert [h["was"].get("status") for h in fixture["history"] if "status" in h["was"]] == ["open"]


def test_an_expired_fixture_stays_expired_however_long_a_venue_lists_it(world):
    repo, feeds, run, histories = world
    run(T_LISTED)
    for now in ("2027-01-20T00:00:00Z", "2027-01-20T00:05:00Z", "2027-01-20T00:10:00Z"):
        feeds.pm[now] = [listing(now)]
        run(now)
    fixture = repo.fixture(KEY)
    assert fixture["status"] == "expired" and len(fixture["history"]) == 1


def test_a_match_already_forecast_under_another_key_gets_no_second_forecast(world):
    repo, feeds, run, histories = world
    other = f"atp|1|2|{MON - 7}"
    repo.insert_forecast({"id": f"forward:{other}:primary", "fixture_key": other, "tour": "atp", "status": "issued",
                          "run_type": "forward", "scheduled_start": "2026-12-17T03:00:00Z", "p_a": 0.6})
    run(T_LISTED)
    assert run(T_DUE)["forecasts"] == 0 and repo.forecast(PRIMARY) is None


def test_one_dead_key_does_not_lose_the_rest_of_a_venues_read():
    class Venue:
        def fetch(self, tour, now, *extra):
            return [listing(now, event_key="new")]

        def refresh(self, keys, tour, now, *extra):
            if "dead" in keys:
                raise ProviderError("404 for dead")
            return [listing(now, event_key=k) for k in keys]

        def milestones_since(self, since):
            return []

    feeds = object.__new__(worker.LiveFeeds)
    feeds._pm = feeds._kalshi = Venue()
    feeds._milestones, feeds.refresh_errors = (None, None), {}
    for read in (feeds._polymarket, feeds._kalshi_read):
        found = read("atp", T_LISTED, ["dead", "old"])
        assert sorted(l.event_key for l in found) == ["new", "old"]
    assert list(feeds.refresh_errors) == ["dead"]


def test_resolved_fixtures_are_refetched_by_key_until_closed(world):
    repo, feeds, run, histories = world
    run(T_LISTED)
    feeds.tracked.clear()
    run(T_EARLY)
    assert ("polymarket", "atp", ["e1"]) in feeds.tracked and ("kalshi", "atp", ["K1"]) in feeds.tracked


def test_one_provider_failing_does_not_stop_the_others(world):
    repo, feeds, run, histories = world
    feeds.fail.update({"kalshi", "espn"})
    run(T_LISTED)
    assert set(repo.fixture(KEY)["listings"]) == {"polymarket"}
    health = repo.health()
    assert health["providers"]["kalshi:atp"]["ok"] is False and "down" in health["providers"]["kalshi:atp"]["error"]
    assert health["providers"]["polymarket:atp"]["ok"] is True and health["providers"]["espn:atp"]["ok"] is False


def test_unresolved_names_are_quarantined_once_and_an_approval_fixes_them(world):
    repo, feeds, run, histories = world
    feeds.pm[T_LISTED] = [listing(T_LISTED, names=("Bobby Baker", "Alan Able"))]
    feeds.kalshi[T_LISTED] = []
    run(T_LISTED)
    assert repo.fixture(KEY) is None
    held = repo.alias("polymarket", "atp", "bobby baker")
    assert held["status"] == "quarantined" and held["reason"] == "identity_unknown"
    aliases.approve(repo, "polymarket", "atp", "Bobby Baker", 2, T_LISTED)
    run(T_LISTED)
    assert repo.fixture(KEY)["b"] == 2
    assert repo.alias("polymarket", "atp", "bobby baker")["status"] == "approved"      # not re-quarantined


def test_missing_history_for_a_tour_is_reported_not_fatal(store):
    repo, feeds = Repository(store), Feeds()
    feeds.pm[T_LISTED] = [listing(T_LISTED)]
    summary = worker.cycle(repo, feeds, {"atp": None, "wta": None}, T_LISTED, True)
    assert summary["fixtures"] == 0 and repo.health()["data"]["atp"] == "missing"


def test_a_worker_without_the_lease_does_nothing(world, monkeypatch):
    repo, feeds, run, histories = world
    assert repo.acquire_lease("other", 1000.0, 600)
    ran = worker.run_once(repo, feeds, {"atp": history(), "wta": history("wta")}, T_LISTED, True,
                          owner="me", clock=1001.0, ttl=600)
    assert ran is None and repo.fixture(KEY) is None
    ran = worker.run_once(repo, feeds, {"atp": history(), "wta": history("wta")}, T_LISTED, True,
                          owner="other", clock=1002.0, ttl=600)
    assert ran["fixtures"] == 1


def test_switches_default_off(monkeypatch):
    monkeypatch.delenv("TENNIS_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("TENNIS_FORECASTS_ENABLED", raising=False)
    assert worker.enabled("TENNIS_WORKER_ENABLED") is False and worker.enabled("TENNIS_FORECASTS_ENABLED") is False
    monkeypatch.setenv("TENNIS_WORKER_ENABLED", "1")
    assert worker.enabled("TENNIS_WORKER_ENABLED") is True


def test_compose_service_is_off_by_default_and_has_no_trading_reach():
    compose = yaml.safe_load((Path(__file__).parents[2] / "docker-compose.yml").read_text())
    service = compose["services"]["tennis-worker"]
    env = dict(item.split("=", 1) for item in service["environment"])
    assert env["TENNIS_WORKER_ENABLED"] == "${TENNIS_WORKER_ENABLED:-0}"
    assert env["TENNIS_FORECASTS_ENABLED"] == "${TENNIS_FORECASTS_ENABLED:-0}"
    assert env["POSTGRES_HOST"] == "postgres" and "postgres" in service["depends_on"]
    assert service["command"] == ["python", "-m", "tennis.worker"]
    assert not any("docker.sock" in str(v) for v in service.get("volumes", []))
    assert "ports" not in service and "env_file" not in service       # no broker or venue credentials


def test_a_stopped_worker_gives_up_its_lease_so_the_next_one_starts_at_once(store):
    import signal

    repo = Repository(store)
    assert repo.acquire_lease("old", 1000.0, 900) is True
    before = signal.getsignal(signal.SIGTERM)

    def loop():                                   # docker stop sends SIGTERM mid-loop
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)

    try:
        with pytest.raises(SystemExit):
            worker.until_stopped(repo, "old", loop)
    finally:
        signal.signal(signal.SIGTERM, before)
    assert repo.acquire_lease("new", 1001.0, 900) is True


def test_a_player_outside_the_list_is_ranked_from_his_recent_matches(world):
    repo, feeds, run, histories = world
    feeds.rank["atp"] = ("2026-12-01", [("e1", "Alan Able", 5)])              # Bob Baker is not on the list
    histories["atp"].rank_obs = [(MON - 21, 2, 300)]
    run(T_LISTED)
    assert run(T_DUE)["forecasts"] == 1
    assert repo.forecast(f"forward:{KEY}:primary")["features"]["rank"] != 0


def test_a_deep_ranking_list_is_stored_once(world):
    repo, feeds, run, histories = world
    feeds.deep_tours = ("wta",)
    feeds.deep_rankings = lambda tour: ("2026-12-07", [("w1", "Wendy Wide", 301)])
    run(T_LISTED); run(T_EARLY)
    assert [(o["id"], o["rows"]) for o in repo.observations("wta")] == [("wta:wta:2026-12-07", [["w1", "Wendy Wide", 301]])]


def test_an_unexpected_venue_error_costs_only_that_venue(world):
    repo, feeds, run, histories = world
    feeds.crash.add("kalshi")
    run(T_LISTED)
    assert set(repo.fixture(KEY)["listings"]) == {"polymarket"}
    kalshi = repo.health()["providers"]["kalshi:atp"]
    assert kalshi["ok"] is False and kalshi["error"].startswith("KeyError")


def test_one_failing_step_is_recorded_and_the_other_steps_and_tour_still_run(world, monkeypatch):
    repo, feeds, run, histories = world
    real, graded = worker._forecast, []

    def forecast(repo, history, tour, *rest):
        if tour == "atp":
            raise RuntimeError("boom")
        return real(repo, history, tour, *rest)

    monkeypatch.setattr(worker, "_forecast", forecast)
    monkeypatch.setattr(worker, "_grade", lambda repo, history, tour, now, done: graded.append(tour))
    run(T_LISTED)
    summary = run(T_DUE)
    health = repo.health()
    assert graded == ["atp", "wta", "atp", "wta"]                   # atp's grade and all of wta still ran
    assert health["last_cycle"] == T_DUE and summary["fixtures"] == 1
    assert health["step_errors"] == [{"step": "forecast", "tour": "atp", "error": "RuntimeError: boom"}]
    monkeypatch.setattr(worker, "_forecast", real)
    run(T_DUE)
    assert repo.health()["step_errors"] == []                       # a clean cycle clears it
    assert repo.forecast(PRIMARY) is not None


def test_a_clean_cycle_clears_the_last_cycle_failure(world):
    repo, feeds, run, histories = world
    repo.set_health({"error": "RuntimeError: old", "error_at": T_LISTED})
    run(T_DUE)
    health = repo.health()
    assert health.get("error") is None and health.get("error_at") is None


def test_the_lease_is_renewed_between_tours_and_a_lost_lease_stops_the_cycle(world):
    repo, feeds, run, histories = world
    answers = iter([True, False])
    summary = worker.cycle(repo, feeds, histories, T_LISTED, True, renew=lambda: next(answers))
    assert summary["lease_lost"] == 1 and repo.fixture(KEY) is not None   # the first tour ran
    assert all(tour == "atp" for _, tour, _ in feeds.tracked)            # the second never started
    assert "last_cycle" not in repo.health()                            # and nothing more was written


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at


def tick(repo, feeds, state, now, load, clock, owner="me"):
    return worker.tick(repo, feeds, state, now, owner=owner, ttl=900, clock=clock, load=load,
                       forecasts_enabled=False)


def test_the_lease_is_renewed_after_the_history_load(store):
    repo, feeds, clock = Repository(store), Feeds(), Clock(1000.0)
    state = {"histories": {}, "loaded_on": None}

    def load():                                   # the load takes most of the lease's life
        clock.at = 1800.0
        return {"atp": history("atp"), "wta": history("wta")}

    assert tick(repo, feeds, state, T_LISTED, load, clock) is not None
    assert store.get("TennisRuns", "worker:lease")["expires"] == 1800.0 + 900


def test_a_lease_lost_during_the_history_load_skips_the_cycle(store):
    repo, feeds, clock = Repository(store), Feeds(), Clock(1000.0)
    feeds.pm[T_LISTED] = [listing(T_LISTED)]
    state = {"histories": {}, "loaded_on": None}

    def load():                                   # past the lease's end, and another worker took it
        clock.at = 2000.0
        assert repo.acquire_lease("other", 2000.0, 900)
        return {"atp": history("atp"), "wta": history("wta")}

    assert tick(repo, feeds, state, T_LISTED, load, clock) is None
    assert repo.fixture(KEY) is None and "last_cycle" not in repo.health()


def test_a_successful_history_load_clears_the_last_load_failure(store):
    repo, feeds, clock = Repository(store), Feeds(), Clock(1000.0)
    state = {"histories": {}, "loaded_on": None}

    def broken():
        raise OSError("disk")

    tick(repo, feeds, state, T_LISTED, broken, clock)
    assert repo.health()["data_error"] == "OSError: disk" and state["loaded_on"] is None
    tick(repo, feeds, state, "2026-12-15T12:05:00Z", lambda: {"atp": history("atp"), "wta": history("wta")}, clock)
    health = repo.health()
    assert health.get("data_error") is None and health.get("data_error_at") is None
    assert state["loaded_on"] == "2026-12-15"


def test_yesterdays_histories_are_released_before_todays_are_built(store):
    repo, feeds, clock = Repository(store), Feeds(), Clock(1000.0)
    state = {"histories": {"atp": history("atp"), "wta": history("wta")}, "loaded_on": "2026-12-14"}
    old, alive = weakref.ref(state["histories"]["wta"]), []

    def load():
        gc.collect()
        alive.append(old() is not None)
        return {"atp": history("atp"), "wta": history("wta")}

    tick(repo, feeds, state, T_LISTED, load, clock)
    assert alive == [False]


def test_the_larger_tour_is_loaded_first_one_at_a_time(monkeypatch, tmp_path):
    from tennis import archive, data
    from tennis.providers import tml

    def offline():
        raise ProviderError("offline")

    order = []
    monkeypatch.setattr(archive, "verify", lambda raw: None)
    monkeypatch.setattr(tml, "listing", offline)
    monkeypatch.setattr(data, "load", lambda raw, season, tour: order.append(tour) or history(tour))
    loaded = worker.load_histories(tmp_path, tmp_path)
    assert order == ["wta", "atp"] and {t: h.tour for t, h in loaded.items()} == {"atp": "atp", "wta": "wta"}


def test_quotes_past_the_retention_window_are_pruned_once_a_day(store, monkeypatch):
    monkeypatch.delenv("RETAIN_TENNIS_QUOTES_DAYS", raising=False)
    repo, feeds, clock = Repository(store), Feeds(), Clock(1000.0)
    for at in ("2025-11-01T00:00:00Z", "2026-12-14T00:00:00Z"):
        repo.add_quote({"fixture_key": "k", "venue": "kalshi", "observed_at": at})
    state = {"histories": {}, "loaded_on": None}
    tick(repo, feeds, state, T_LISTED, lambda: {"atp": history("atp"), "wta": history("wta")}, clock)
    assert [q["observed_at"] for q in repo.quotes("k")] == ["2026-12-14T00:00:00Z"]
