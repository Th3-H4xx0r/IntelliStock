"""Forward logic: season merging, fixtures, cutoffs, forecasts, quotes and grades."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tennis import data, forward, train
from tennis.history import FEATURES
from tennis.identity import Directory, Player
from tennis.providers import Listing
from tennis.tournaments import Table

MON = date(2026, 12, 14).toordinal()                 # a Monday
TABLE = Table([("atp", "Doha", "Hard", "250", "main", 20260216),
               ("atp", "Roland Garros", "Clay", "G", "main", 20260525)])
PLAYERS = [Player(1, "atp", "Alan Able", 727000, MON - 30), Player(2, "atp", "Bob Baker", 728000, MON - 30),
           Player(3, "atp", "Cy Clone", 729000, MON - 30), Player(4, "atp", "Cy Clone", 729500, MON - 30),
           Player("tml:Z9", "atp", "Dan Dare", 730000, MON - 30)]
DIRECTORY = Directory(PLAYERS)


def listing(**over):
    base = dict(venue="polymarket", event_key="e1", tour="atp", names=("Bob Baker", "Alan Able"),
                competition="Doha", start="2026-12-17T15:00:00Z", state="open", best_of=None,
                round=None, contracts=("t0", "t1"), bid=0.40, ask=0.44, last=0.42, winner=None,
                void=False, observed_at="2026-12-16T00:00:00Z")
    base.update(over)
    return Listing(**base)


def merged(listings, existing=None):
    existing = existing or {}
    events = {(v, e["event_key"]): f for f in existing.values() for v, e in f["listings"].items()}
    return forward.merge(listings, DIRECTORY, TABLE, existing, events=events)


def artifact():
    tours = {t: {"weights": [0.2] + [0.0] * 17, "rank_weight": 0.3, "trained_on": 10,
                 "latest_training_day": "2025-12-01"} for t in ("atp", "wta")}
    return train.seal({"id": "ref18-2026", "kind": "reference", "features": list(FEATURES), "lag": 28,
                       "cutoff": "2026-01-01", "tours": tours, "manifest_sha256": "m", "status": "candidate"})


def history(ranks=None, incomplete=()):
    return data.History(tour="atp", days=[], a=[], b=[], surface=[], labels=[], totals=[], dob={},
                        directory=DIRECTORY, table=TABLE, incomplete=set(incomplete), results={},
                        fingerprint="fp", rankings=[(MON - 14, ranks if ranks is not None else {1: 5, 2: 40})])


# anchors and keys ---------------------------------------------------------------
def test_anchor_is_the_monday_on_or_before_the_scheduled_date():
    assert forward.anchor_day("2026-12-14T00:00:00Z") == MON
    assert forward.anchor_day("2026-12-20T23:59:59Z") == MON
    assert forward.anchor_day("2026-12-21T00:00:00Z") == MON + 7


def test_fixture_key_ignores_listing_order():
    assert forward.fixture_key("atp", 2, 1, MON) == forward.fixture_key("atp", 1, 2, MON) == f"atp|1|2|{MON}"


# merging listings -----------------------------------------------------------------
def test_two_venues_listing_one_match_make_one_fixture():
    fixtures, quarantined = merged([
        listing(),
        listing(venue="kalshi", event_key="K1", names=("Alan Able", "Bob Baker"),
                start="2026-12-17T14:30:00Z", best_of=3, observed_at="2026-12-15T12:00:00Z")])
    (f,) = fixtures
    assert quarantined == []
    assert f["id"] == f"atp|1|2|{MON}" and (f["a"], f["b"]) == (1, 2)
    assert f["scheduled_start"] == "2026-12-17T14:30:00Z"          # the earliest listed start
    assert f["first_seen"] == "2026-12-15T12:00:00Z"
    assert f["listings"]["polymarket"]["a_index"] == 1 and f["listings"]["kalshi"]["a_index"] == 0
    assert (f["surface"], f["tournament"], f["best_of"], f["tier"]) == ("Hard", "Doha", 3, "main")
    assert f["status"] == "open" and f["state"] == "open"


def test_best_of_five_only_for_mens_grand_slam_main_draws():
    (f,), _ = merged([listing(competition="French Open Men Singles", best_of=3)])
    assert f["best_of"] == 5 and f["surface"] == "Clay"


def test_unresolved_names_are_quarantined_never_guessed():
    fixtures, quarantined = merged([listing(names=("Cy Clone", "Alan Able")),
                                    listing(event_key="e2", names=("Nobody Known", "Alan Able"))])
    assert fixtures == []
    assert [(q["reason"], q["raw"]) for q in quarantined] == [
        ("identity_ambiguous", "Cy Clone"), ("identity_unknown", "Nobody Known")]
    assert quarantined[0]["event_key"] == "e1" and quarantined[0]["provider"] == "polymarket"


def test_an_approved_alias_resolves_a_name_the_directory_cannot():
    approved = {("polymarket", "atp", "danny dare"): "tml:Z9"}
    fixtures, quarantined = forward.merge([listing(names=("Danny Dare", "Alan Able"))], DIRECTORY, TABLE, {}, approved)
    assert quarantined == [] and fixtures[0]["b"] == "tml:Z9" and fixtures[0]["b_name"] == "Dan Dare"
    stale = {("polymarket", "atp", "danny dare"): "gone"}
    fixtures, quarantined = forward.merge([listing(names=("Danny Dare", "Alan Able"))], DIRECTORY, TABLE, {}, stale)
    assert fixtures == [] and quarantined[0]["reason"] == "identity_unknown"


def test_an_approved_alias_overrides_the_directory():
    # the archive can hold two records for one man; the operator points a venue's spelling at the right one
    approved = {("polymarket", "atp", "bob baker"): "tml:Z9"}
    (f,), _ = forward.merge([listing()], DIRECTORY, TABLE, {}, approved)
    assert {f["a"], f["b"]} == {1, "tml:Z9"}


def test_an_event_whose_player_was_corrected_joins_the_fixture_of_that_pair():
    (wrong,), _ = merged([listing(venue="kalshi", event_key="k1")])                   # Bob Baker v Alan Able
    (right,), _ = merged([listing(names=("Dan Dare", "Alan Able"))])                  # the other venue's fixture
    known = {wrong["id"]: wrong, right["id"]: right}
    events = {(v, e["event_key"]): f for f in known.values() for v, e in f["listings"].items()}
    approved = {("kalshi", "atp", "bob baker"): "tml:Z9"}
    (f,), _ = forward.merge([listing(venue="kalshi", event_key="k1")], DIRECTORY, TABLE, known, approved, events)
    assert f["id"] == right["id"] and set(f["listings"]) == {"kalshi", "polymarket"}


def test_a_listing_without_a_start_cannot_be_anchored():
    fixtures, quarantined = merged([listing(start=None)])
    assert fixtures == [] and quarantined[0]["reason"] == "start_unknown"


def test_an_unknown_tournament_still_makes_a_fixture_without_a_surface():
    (f,), _ = merged([listing(competition="Some New Event")])
    assert f["surface"] is None and f["tournament"] == "Some New Event"


def test_a_reschedule_by_the_same_venue_keeps_the_fixture():
    (old,), _ = merged([listing()])
    (new,), _ = merged([listing(start="2026-12-18T09:00:00Z")], {old["id"]: old})
    assert new["id"] == old["id"] and new["scheduled_start"] == "2026-12-18T09:00:00Z"


def test_a_start_moved_across_monday_keeps_the_fixture():
    (old,), _ = merged([listing(start="2026-12-20T23:00:00Z")])                      # Sunday night
    (new,), _ = merged([listing(start="2026-12-21T01:30:00Z")], {old["id"]: old})    # now Monday
    assert new["id"] == old["id"] and new["anchor_day"] == MON + 7


def test_a_start_moved_by_days_keeps_the_fixture_by_its_event():
    (old,), _ = merged([listing()])
    (new,), _ = merged([listing(start="2026-12-23T15:00:00Z")], {old["id"]: old})
    assert new["id"] == old["id"]


def test_two_venues_either_side_of_monday_are_one_fixture():
    fixtures, _ = merged([listing(start="2026-12-20T23:30:00Z"),
                          listing(venue="kalshi", event_key="K1", start="2026-12-21T01:00:00Z")])
    assert len(fixtures) == 1 and set(fixtures[0]["listings"]) == {"polymarket", "kalshi"}
    fixtures, _ = merged([listing(venue="kalshi", event_key="K1", start="2026-12-21T01:00:00Z"),
                          listing(start="2026-12-20T23:30:00Z")])
    assert len(fixtures) == 1


def test_a_match_relisted_under_a_new_event_is_the_same_fixture():
    (old,), _ = merged([listing()])
    (new,), _ = merged([listing(event_key="e2", start="2026-12-17T16:00:00Z")], {old["id"]: old})
    assert new["id"] == old["id"] and new["listings"]["polymarket"]["event_key"] == "e2"


def test_a_venue_missing_from_one_cycle_keeps_its_listing():
    (old,), _ = merged([listing(), listing(venue="kalshi", event_key="K1")])
    (new,), _ = merged([listing()], {old["id"]: old})
    assert set(new["listings"]) == {"polymarket", "kalshi"}


def test_a_second_meeting_in_the_same_week_is_a_second_fixture():
    (first,), _ = merged([listing(state="closed", winner=0)])
    fixtures, _ = merged([listing(event_key="e9", start="2026-12-19T15:00:00Z")], {first["id"]: first})
    (second,) = fixtures
    assert second["id"] == first["id"] + "|2"
    (again,), _ = merged([listing(event_key="e9", start="2026-12-19T16:00:00Z")],
                         {first["id"]: first, second["id"]: second})
    assert again["id"] == second["id"]


def test_fixture_state_follows_the_venues():
    (f,), _ = merged([listing(state="live")])
    assert (f["status"], f["state"]) == ("open", "live")
    (f,), _ = merged([listing(state="closed", winner=1)])
    assert (f["status"], f["state"]) == ("closed", "closed")


# cutoffs --------------------------------------------------------------------------
def fx(**over):
    (f,), _ = merged([listing()])
    f.update(over)
    return f                                   # start 15:00, cutoff 09:00 on 2026-12-17


@pytest.mark.parametrize("now,want", [
    ("2026-12-17T08:59:59Z", "wait"),
    ("2026-12-17T09:00:00Z", "h6"),
    ("2026-12-17T09:29:59Z", "h6"),
    ("2026-12-17T09:30:00Z", "missed_cutoff"),
    ("2026-12-17T14:59:59Z", "missed_cutoff"),
    ("2026-12-17T15:00:00Z", "started"),
])
def test_decide_on_the_clock(now, want):
    assert forward.decide(fx(), now) == want


def test_a_match_first_listed_inside_the_cutoff_is_a_late_listing():
    f = fx(first_seen="2026-12-17T09:10:00Z")
    assert forward.decide(f, "2026-12-17T09:15:00Z") == "late_listing"


def test_a_live_or_closed_match_is_never_forecast():
    assert forward.decide(fx(state="live"), "2026-12-17T09:05:00Z") == "started"
    assert forward.decide(fx(state="closed"), "2026-12-17T09:05:00Z") == "started"


def test_a_start_moved_earlier_past_the_cutoff_is_not_backdated():
    f = fx(scheduled_start="2026-12-17T10:00:00Z")           # cutoff is now 04:00, long gone
    assert forward.decide(f, "2026-12-17T09:05:00Z") == "missed_cutoff"


# forecasts --------------------------------------------------------------------------
NOW = "2026-12-17T09:05:00Z"


def issue(fixture=None, hist=None, art=None, cohort="h6"):
    hist = hist or history()
    clock = forward.Clock(hist)
    return forward.forecast(fixture or fx(), cohort, clock, hist, art or artifact(), NOW)


def test_an_issued_forecast_carries_what_was_known_and_no_outcome():
    doc = issue()
    assert doc["status"] == "issued" and doc["id"] == f"forward:atp|1|2|{MON}:primary"
    assert doc["cohort"] == "h6" and doc["issued_at"] == NOW and doc["lead_seconds"] == 21300
    assert doc["model_id"] == "ref18-2026" and doc["model_sha256"] == artifact()["sha256"]
    assert list(doc["features"]) == list(FEATURES)
    rank = doc["features"]["rank"]
    assert rank == pytest.approx(np.log(40 / 5))               # A is ranked 5, B 40
    assert doc["p_a"] == pytest.approx(1 / (1 + np.exp(-0.2 * rank)))
    assert doc["p_rank"] == pytest.approx(1 / (1 + np.exp(-0.3 * rank)))
    assert doc["p_elo"] == pytest.approx(0.5) and doc["pick"] == "a"
    assert doc["rank_day"] == date.fromordinal(MON - 14).isoformat()
    assert doc["anchor_day"] == "2026-12-14" and doc["history_fingerprint"] == "fp"
    assert doc["contributions"][0][0] == "rank"
    assert not {"winner", "outcome", "y", "correct"} & set(doc)


def test_each_reason_not_to_forecast_is_a_recorded_skip():
    def reason(fixture=None, hist=None, art=artifact(), cohort="h6"):
        hist = hist or history()
        doc = forward.forecast(fixture or fx(), cohort, forward.Clock(hist), hist, art, NOW)
        assert doc["status"] == "skipped" and "p_a" not in doc
        assert doc["id"] == f"forward:atp|1|2|{MON}:skip:{doc['reason']}"
        return doc["reason"]

    assert reason(fixture=fx(surface=None)) == "surface_unknown"
    assert reason(hist=history(ranks={1: 5})) == "missing_rank"
    assert reason(hist=history(incomplete=[2])) == "history_incomplete"
    assert reason(art=None) == "no_model"
    assert reason(cohort="started") == "started"


def test_a_stale_ranking_is_a_skip():
    hist = history()
    hist.rankings = [(MON - 60, {1: 5, 2: 40})]
    doc = forward.forecast(fx(), "h6", forward.Clock(hist), hist, artifact(), NOW)
    assert doc["reason"] == "ranking_stale"


def test_a_damaged_model_is_refused():
    bad = artifact()
    bad["tours"]["atp"]["weights"][0] = 9.9
    hist = history()
    with pytest.raises(ValueError):
        forward.forecast(fx(), "h6", forward.Clock(hist), hist, bad, NOW)


def test_clock_releases_only_results_old_enough():
    box = [100.0] + [60, 40, 30, 12, 5, 2, 3, 5] * 2
    hist = history()
    hist.days, hist.a, hist.b = [MON - 28, MON - 21], [1, 2], [2, 1]
    hist.surface, hist.labels, hist.totals = ["Hard", "Hard"], [1, 1], [box, box]
    clock = forward.Clock(hist)
    clock.at(MON)
    assert clock.timeline.last_released == MON - 28            # the 21-day-old result is still held
    assert clock.timeline.state.n[(1, "all")] == 1
    with pytest.raises(ValueError):
        clock.at(MON - 7)


def test_espn_snapshots_become_ranking_releases_by_name():
    obs = [{"id": "espn:atp:2026-12-10", "provider": "espn", "tour": "atp", "as_of": "2026-12-10",
            "rows": [["e1", "Alan Able", 1], ["e2", "Cy Clone", 2], ["e3", "Stranger", 3], ["e4", "Bob Baker", 4]]},
           {"id": "espn:wta:2026-12-10", "provider": "espn", "tour": "wta", "as_of": "2026-12-10", "rows": []}]
    assert forward.snapshot_releases(obs, DIRECTORY, "atp") == [
        (date(2026, 12, 10).toordinal(), {1: 1, 2: 4})]
    approved = {("espn", "atp", "stranger"): "tml:Z9"}
    assert forward.snapshot_releases(obs, DIRECTORY, "atp", approved)[0][1] == {1: 1, 2: 4, "tml:Z9": 3}


# quotes ---------------------------------------------------------------------------------
def test_quote_is_expressed_for_player_a():
    f = fx()                                          # polymarket lists Bob (B) first
    q = forward.quote_doc(listing(), f, "2026-12-16T00:05:00Z")
    assert (q["bid_a"], q["ask_a"]) == (pytest.approx(0.56), pytest.approx(0.60))
    assert q["mid_a"] == pytest.approx(0.58) and q["valid"] is True and q["flags"] == []
    assert q["fixture_key"] == f["id"] and q["venue"] == "polymarket"


@pytest.mark.parametrize("over,now,flag", [
    (dict(bid=None), "2026-12-16T00:05:00Z", "empty"),
    (dict(bid=0.5, ask=0.5), "2026-12-16T00:05:00Z", "crossed"),
    (dict(bid=0.30, ask=0.45), "2026-12-16T00:05:00Z", "wide"),
    (dict(), "2026-12-16T00:15:01Z", "stale"),
    (dict(state="live"), "2026-12-16T00:05:00Z", "closed"),
])
def test_quote_flags(over, now, flag):
    q = forward.quote_doc(listing(**over), fx(), now)
    assert flag in q["flags"] and q["valid"] is False


# outcomes and grades ------------------------------------------------------------------------
def test_venue_outcome_is_provisional_and_expressed_for_a_and_b():
    f = fx()
    assert forward.outcome_from_listing(listing(), f) is None
    won = forward.outcome_from_listing(listing(state="closed", winner=0), f)       # Bob is B
    assert (won["winner"], won["status"], won["final"], won["source"]) == ("b", "completed", False, "polymarket")
    void = forward.outcome_from_listing(listing(state="closed", void=True), f)
    assert (void["winner"], void["status"]) == (None, "void")


def test_the_record_decides_and_a_retirement_is_excluded():
    f = fx()
    done = forward.outcome_from_record({"winner": 1, "score": "6-4 6-4", "best_of": 3, "day": MON}, f)
    assert (done["winner"], done["status"], done["final"], done["source"]) == ("a", "completed", True, "tml")
    retired = forward.outcome_from_record({"winner": 1, "score": "6-4 2-0 RET", "best_of": 3, "day": MON}, f)
    assert (retired["winner"], retired["status"], retired["final"]) == (None, "incomplete", True)


def test_grades():
    doc = issue()                                             # p_a about 0.60
    win = forward.grade(doc, {"winner": "a", "status": "completed", "final": False, "source": "kalshi", "revision": 1})
    assert win["graded"] and win["correct"] and win["y"] == 1 and win["final"] is False
    assert win["brier"] == pytest.approx((1 - doc["p_a"]) ** 2)
    assert win["log_loss"] == pytest.approx(-np.log(doc["p_a"]))
    assert win["rank_correct"] is True and win["elo_correct"] is False       # 0.5 is a pick for B
    loss = forward.grade(doc, {"winner": "b", "status": "completed", "final": True, "source": "tml", "revision": 2})
    assert loss["correct"] is False and loss["final"] is True and loss["outcome_revision"] == 2
    out = forward.grade(doc, {"winner": None, "status": "incomplete", "final": True, "source": "tml", "revision": 3})
    assert out["graded"] is False and out["excluded"] == "incomplete" and "correct" not in out


# merging TennisMyLife seasons into the archive history ----------------------------------------
def season(rows):
    cols = ["tourney_date", "tourney_id", "winner_id", "loser_id", "round", "score", "surface", "best_of",
            "minutes", "tourney_name", "tourney_level", "winner_name", "loser_name", "winner_age", "loser_age"]
    frame = pd.DataFrame(rows, columns=cols)
    for side in ("w_", "l_"):
        for f, v in zip(("svpt", "1stIn", "1stWon", "2ndWon", "ace", "df", "bpSaved", "bpFaced"),
                        (60, 40, 30, 12, 5, 2, 3, 5)):
            frame[side + f] = v
    frame["tier"] = "main"
    return frame


def test_season_rows_join_the_archive_players_by_name_and_age():
    base = [Player(1, "atp", "Alan Able", date(2000, 1, 1).toordinal(), MON - 400),
            Player(3, "atp", "Cy Clone", date(1995, 1, 1).toordinal(), MON - 400),
            Player(4, "atp", "Cy Clone", date(2001, 6, 1).toordinal(), MON - 400)]
    frame = season([
        [20260105, "t1", "A0AA", "N0NN", "R32", "6-4 6-4", "Hard", 3, 90, "Doha", "250", "Alan Able", "New Kid", 26.01, 19.0],
        [20260105, "t1", "C0CC", "A0AA", "R16", "6-4 3-6 7-5", "Hard", 3, 120, "Doha", "250", "Cy Clone", "Alan Able", 31.01, 26.01],
        [20260112, "t2", "A0AA", "X0XX", "R32", "6-1 2-0 RET", "Hard", 3, 30, "Doha", "250", "Alan Able", "Cy Clone", 26.03, 27.5],
        [20260112, "t2", "A0AA", "N0NN", "R16", "6-1 6-1", "Carpet", 3, 50, "Doha", "250", "Alan Able", "New Kid", 26.03, 19.02],
    ])
    out = data.merge_season("atp", Directory(base), frame)
    assert out.a == [1, 3, 1] and out.b == ["tml:N0NN", 1, "tml:X0XX"]      # carpet row dropped
    assert out.labels == [1, 1, -1]                                           # the retirement is ungraded
    assert out.totals[0][0] == 90 and len(out.totals[0]) == 17
    new = {p.key: p for p in out.new_players}
    assert set(new) == {"tml:N0NN", "tml:X0XX"} and new["tml:N0NN"].name == "New Kid"
    assert abs(new["tml:N0NN"].dob_day - (date(2026, 1, 5).toordinal() - 19 * 365.25)) < 2
    assert out.incomplete == set()        # 27.5 fits neither Cy Clone: a new, separate player
    assert out.results[frozenset((1, "tml:N0NN"))][0]["score"] == "6-4 6-4"


def test_a_name_two_archive_players_could_own_is_dropped_and_flagged():
    base = [Player(3, "atp", "Cy Clone", date(1995, 1, 1).toordinal(), MON - 400),
            Player(4, "atp", "Cy Clone", date(1995, 1, 20).toordinal(), MON - 400),
            Player(1, "atp", "Alan Able", date(2000, 1, 1).toordinal(), MON - 400)]
    frame = season([[20260105, "t1", "C0CC", "A0AA", "R16", "6-4 6-4", "Hard", 3, 90, "Doha", "250",
                     "Cy Clone", "Alan Able", 31.01, 26.01]])
    out = data.merge_season("atp", Directory(base), frame)
    assert out.a == [] and out.incomplete == {3, 4, 1}


def test_wta_season_ids_are_the_archive_numbers():
    base = [Player(201, "wta", "Ann One", date(2000, 1, 1).toordinal(), MON - 400)]
    frame = season([[20260105, "t1", "201", "999", "R32", "6-4 6-4", "Hard", 3, 90, "Doha", "250",
                     "Ann One", "Bea Two", 26.01, 19.0]])
    out = data.merge_season("wta", Directory(base), frame)
    assert (out.a, out.b) == ([201], [999]) and [p.key for p in out.new_players] == [999]


def test_a_wta_season_id_that_names_someone_else_is_not_trusted():
    base = [Player(201, "wta", "Ann One", date(2000, 1, 1).toordinal(), MON - 400),
            Player(202, "wta", "Val Other", date(1999, 1, 1).toordinal(), MON - 400)]
    frame = season([[20260105, "t1", "201", "202", "R32", "6-4 6-4", "Hard", 3, 90, "Doha", "250",
                     "One Ann", "Mary Stone", 26.01, 21.0]])
    out = data.merge_season("wta", Directory(base), frame)
    assert (out.a, out.b) == ([201], ["tml:202"])                  # word order is fine; a different name is not
    assert [p.name for p in out.new_players] == ["Mary Stone"]
    assert out.results[frozenset((201, "tml:202"))][0]["tournament"] == "Doha"


def test_a_probable_name_variant_of_an_archive_player_is_flagged_not_trusted():
    base = [Player(9, "atp", "Soonwoo Kwon", date(1997, 12, 2).toordinal(), MON - 400),
            Player(1, "atp", "Alan Able", date(2000, 1, 1).toordinal(), MON - 400)]
    age = (date(2026, 1, 5).toordinal() - date(1997, 12, 2).toordinal()) / 365.25
    frame = season([[20260105, "t1", "K0KK", "A0AA", "R32", "6-4 6-4", "Hard", 3, 90, "Doha", "250",
                     "Kwon Sunu", "Alan Able", round(age, 3), 26.01]])
    out = data.merge_season("atp", Directory(base), frame)
    assert out.a == ["tml:K0KK"] and "tml:K0KK" in out.incomplete and 9 in out.incomplete
    assert out.suspects == [("tml:K0KK", "Kwon Sunu", 9)]


def test_same_family_name_and_birth_date_links_a_respelled_given_name():
    base = [Player(7, "atp", "Alexander Shevchenko", date(2000, 11, 29).toordinal(), MON - 400),
            Player(1, "atp", "Alan Able", date(2000, 1, 1).toordinal(), MON - 400)]
    age = (date(2026, 1, 5).toordinal() - date(2000, 11, 29).toordinal()) / 365.25
    frame = season([[20260105, "t1", "S0SS", "A0AA", "R32", "6-4 6-4", "Hard", 3, 90, "Doha", "250",
                     "Aleksandr Shevchenko", "Alan Able", round(age, 3), 26.01]])
    out = data.merge_season("atp", Directory(base), frame)
    assert out.a == [7] and out.incomplete == set() and out.new_players == []
    assert out.linked == [("S0SS", "Aleksandr Shevchenko", 7)]


def test_season_rows_carry_each_players_rank_that_week():
    born_a, born_b = date(2000, 1, 1).toordinal(), date(1999, 1, 1).toordinal()
    base = [Player(1, "atp", "Alan Able", born_a, MON - 400), Player(2, "atp", "Bob Baker", born_b, MON - 400)]
    day = date(2026, 11, 16).toordinal()
    frame = season([[20261116, "t1", "A1", "B2", "R32", "6-4 6-4", "Hard", 3, 80, "Doha", "C",
                     "Alan Able", "Bob Baker", (day - born_a) / 365.25, (day - born_b) / 365.25]])
    assert data.merge_season("atp", Directory(base), frame).ranks == []          # a file without rank columns
    frame["winner_rank"], frame["loser_rank"] = [230.0], [float("nan")]
    assert data.merge_season("atp", Directory(base), frame).ranks == [(day, 1, 230)]


def test_each_player_is_ranked_by_the_latest_rank_seen_in_the_last_25_days():
    d = lambda m, dd: date(2026, m, dd).toordinal()                      # noqa: E731
    lists = [{"id": "espn:atp:2026-11-26", "provider": "espn", "tour": "atp", "as_of": "2026-11-26",
              "rows": [["e1", "Alan Able", 5]]},
             {"id": "wta:wta:2026-11-23", "provider": "wta", "tour": "wta", "as_of": "2026-11-23",
              "rows": [["w1", "Alan Able", 1]]}]
    seen = [(d(11, 16), 2, 230), (d(11, 30), 2, 229), (d(10, 19), "tml:Z9", 440), (d(11, 26), 1, 9)]
    out = dict(forward.rank_releases(lists, seen, DIRECTORY, "atp"))
    assert out[d(11, 13)] == {"tml:Z9": 440}                             # 25 days old: still counted
    assert out[d(11, 25)] == {2: 230}                                    # 26 days old: dropped
    assert out[d(12, 4)] == {1: 5, 2: 229}                               # a list beats a match row of its day
    assert out[d(12, 22)] == {2: 229}
    assert max(out) == d(11, 30) + 26 and out[max(out)] == {}            # nothing is carried past 25 days
    assert sorted(out) == list(range(min(out), max(out) + 1))            # one table a day
    assert forward.rank_releases([], [], DIRECTORY, "atp") == []
