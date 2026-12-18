"""The repository is the only code that touches the tennis tables."""
import pytest

from tennis.repository import Repository


@pytest.fixture
def repo(store):
    return Repository(store)


def fixture(**over):
    doc = {"id": "atp|1|2|739000", "tour": "atp", "scheduled_start": "2026-12-20T10:00:00Z",
           "status": "open", "tournament": "Doha", "first_seen": "2026-12-18T00:00:00Z"}
    doc.update(over)
    return doc


def forecast(**over):
    doc = {"id": "forward:atp|1|2|739000:primary", "fixture_key": "atp|1|2|739000",
           "run_type": "forward", "status": "issued", "tour": "atp",
           "scheduled_start": "2026-12-20T10:00:00Z", "p_a": 0.61}
    doc.update(over)
    return doc


def test_a_forecast_is_written_once_and_never_changed(repo):
    assert repo.insert_forecast(forecast()) is True
    assert repo.insert_forecast(forecast(p_a=0.99)) is False
    assert repo.forecast("forward:atp|1|2|739000:primary")["p_a"] == 0.61


def test_forecasts_are_listed_by_scheduled_start_window(repo):
    repo.insert_forecast(forecast())
    repo.insert_forecast(forecast(id="forward:x:primary", fixture_key="x",
                                  scheduled_start="2026-12-25T10:00:00Z"))
    got = repo.forecasts_between("2026-12-19T00:00:00Z", "2026-12-21T00:00:00Z")
    assert [f["fixture_key"] for f in got] == ["atp|1|2|739000"]


def test_fixture_changes_are_kept_as_history(repo):
    repo.upsert_fixture(fixture(), "2026-12-18T00:00:00Z")
    repo.upsert_fixture(fixture(), "2026-12-18T00:05:00Z")                 # nothing changed
    got = repo.upsert_fixture(fixture(scheduled_start="2026-12-20T12:30:00Z"), "2026-12-18T01:00:00Z")
    assert got["scheduled_start"] == "2026-12-20T12:30:00Z"
    assert got["first_seen"] == "2026-12-18T00:00:00Z"
    assert got["history"] == [{"at": "2026-12-18T01:00:00Z",
                               "was": {"scheduled_start": "2026-12-20T10:00:00Z"}}]
    assert repo.fixture("atp|1|2|739000") == got


def test_first_seen_is_never_moved_by_a_later_listing(repo):
    repo.upsert_fixture(fixture(), "2026-12-18T00:00:00Z")
    got = repo.upsert_fixture(fixture(first_seen="2026-12-19T00:00:00Z"), "2026-12-19T00:00:00Z")
    assert got["first_seen"] == "2026-12-18T00:00:00Z"


def test_fixtures_can_be_listed_open_or_by_window(repo):
    repo.upsert_fixture(fixture(), "t")
    repo.upsert_fixture(fixture(id="k2", status="closed", scheduled_start="2026-12-10T10:00:00Z"), "t")
    assert [f["id"] for f in repo.open_fixtures()] == ["atp|1|2|739000"]
    assert [f["id"] for f in repo.fixtures_between("2026-12-01T00:00:00Z", "2026-12-15T00:00:00Z")] == ["k2"]


def test_outcomes_and_grades_are_revisions_not_overwrites(repo):
    assert repo.latest_outcome("k") is None
    assert repo.add_outcome("k", {"winner": "a", "source": "polymarket"}) == 1
    assert repo.add_outcome("k", {"winner": None, "source": "tml", "status": "retired"}) == 2
    assert repo.latest_outcome("k")["status"] == "retired"
    assert len(repo.outcomes("k")) == 2
    repo.add_grade("f1", {"correct": True, "final": False})
    repo.add_grade("f1", {"correct": None, "final": True})
    assert repo.latest_grade("f1") == {"id": "f1:0002", "forecast_id": "f1", "revision": 2,
                                       "correct": None, "final": True}


def test_quotes_come_back_in_time_order_and_do_not_duplicate(repo):
    for at in ("2026-12-18T03:00:00Z", "2026-12-18T01:00:00Z", "2026-12-18T01:00:00Z"):
        repo.add_quote({"fixture_key": "k", "venue": "kalshi", "observed_at": at, "bid": 0.5})
    repo.add_quote({"fixture_key": "other", "venue": "kalshi", "observed_at": "2026-12-18T02:00:00Z"})
    assert [q["observed_at"] for q in repo.quotes("k")] == ["2026-12-18T01:00:00Z", "2026-12-18T03:00:00Z"]


def test_quotes_observed_before_a_cutoff_are_pruned(repo):
    for at in ("2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z", "2026-12-18T01:00:00Z"):
        repo.add_quote({"fixture_key": "k", "venue": "kalshi", "observed_at": at})
    assert repo.prune_quotes("2026-10-02T00:00:00Z") == 1          # [lo, cutoff): the cutoff itself stays
    assert [q["observed_at"] for q in repo.quotes("k")] == ["2026-10-02T00:00:00Z", "2026-12-18T01:00:00Z"]


def test_an_observation_is_kept_as_first_seen(repo):
    assert repo.save_observation({"id": "espn:atp:2026-12-10", "provider": "espn", "rows": [1]}) is True
    assert repo.save_observation({"id": "espn:atp:2026-12-10", "provider": "espn", "rows": [2]}) is False
    assert repo.observations("espn")[0]["rows"] == [1]


def test_aliases_round_trip(repo):
    assert repo.alias("kalshi", "atp", "jan kumstat") is None
    repo.save_alias({"provider": "kalshi", "tour": "atp", "key": "jan kumstat",
                     "status": "quarantined", "raw": "Jan Kumstat"})
    assert repo.alias("kalshi", "atp", "jan kumstat")["status"] == "quarantined"
    assert len(repo.aliases("quarantined")) == 1


def test_models_and_the_champion_pointer(repo):
    assert repo.champion() is None
    repo.save_model({"id": "ref18-2026", "status": "candidate"})
    assert repo.champion() is None                      # saving is not promoting
    repo.set_champion("ref18-2026", "2026-12-18T00:00:00Z")
    assert repo.champion()["id"] == "ref18-2026"
    with pytest.raises(ValueError):
        repo.set_champion("missing", "2026-12-18T00:00:00Z")
    with pytest.raises(ValueError):
        repo.save_model({"id": "ref18-2026", "status": "changed"})      # artifacts are immutable


def test_only_one_owner_holds_the_lease_until_it_expires(repo):
    assert repo.acquire_lease("w1", 1000.0, 60) is True
    assert repo.acquire_lease("w2", 1010.0, 60) is False
    assert repo.acquire_lease("w1", 1020.0, 60) is True            # the holder renews
    assert repo.acquire_lease("w2", 1081.0, 60) is True            # expired at 1080
    assert repo.acquire_lease("w1", 1082.0, 60) is False
    repo.release_lease("w1")                                       # not the holder: no effect
    assert repo.acquire_lease("w1", 1083.0, 60) is False
    repo.release_lease("w2")
    assert repo.acquire_lease("w1", 1084.0, 60) is True


def test_health_merges_patches(repo):
    assert repo.health() == {}
    repo.set_health({"kalshi": {"ok": True}})
    repo.set_health({"espn": {"ok": False, "error": "HTTP 500"}})
    assert repo.health()["kalshi"] == {"ok": True} and repo.health()["espn"]["ok"] is False
