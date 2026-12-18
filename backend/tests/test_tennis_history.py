"""Player state: the reference formulas, pinned by hand calculation."""
import math

import numpy as np
import pytest

from tennis.history import FEATURES, State, ordinal, valid_result

DAY = ordinal(20200106)
# minutes, then winner's 8 box-score fields, then loser's 8:
# svpt 1stIn 1stWon 2ndWon ace df bpSaved bpFaced
BOX = np.array([90, 60, 40, 30, 10, 5, 2, 3, 4, 70, 42, 25, 12, 3, 4, 5, 9], dtype=float)


def test_feature_order_is_the_reference_order():
    assert FEATURES == tuple(
        "rank elo court serve return_pts first_in first_won second_won ace df "
        "bp_save form minutes absence age experience h2h bo5".split())


def test_valid_result_accepts_a_completed_match():
    assert valid_result("7-6(4) 3-6 6-1", 3)


@pytest.mark.parametrize("score", ["W/O", "6-3 6-7", "6-0 6-0 RET", "6-4 3-6 0-1", "6-1 6-2 6-0", None, float("nan")])
def test_valid_result_rejects_unfinished_or_odd_scores(score):
    assert not valid_result(score, 3)


def test_fresh_player_profile_is_the_priors():
    for tour, serve in (("atp", 0.64), ("wta", 0.58)):
        p = State(tour, {}).profile(1, DAY, "Hard", 10)
        assert p == pytest.approx([
            -math.log(10), 1500.0, 1500.0, serve, 1 - serve, 126 / 200, 70 / 100,
            50 / 100, 12 / 200, 8 / 200, 18 / 30, 0.0, 0.0, 365, 26, 0.0])
        assert np.isfinite(p).all()


def test_first_elo_update_uses_the_kovalchik_step():
    s = State("atp", {})
    s.update(DAY, 1, 2, "Clay", BOX)
    step = 0.5 * 250 / 5 ** 0.4
    assert s.elo[1, "all"] == pytest.approx(1500 + step)
    assert s.elo[2, "all"] == pytest.approx(1500 - step)
    assert s.elo[1, "Clay"] == pytest.approx(1500 + step)
    assert s.elo[1, "Hard"] == 1500.0


def test_profile_after_one_match_pools_serve_and_return_points():
    s = State("atp", {1: DAY - int(30 * 365.25)})
    s.update(DAY, 1, 2, "Hard", BOX)
    p = s.profile(1, DAY + 28, "Hard", 5)
    # winner served 60 points, 40 first serves in, won 30 + 10; returned 70, opponent won 25 + 12
    assert p[3] == pytest.approx((40 + 200 * 0.64) / 260)
    assert p[4] == pytest.approx((70 - 37 + 200 * 0.36) / 270)
    assert p[5] == pytest.approx((40 + 126) / 260)
    assert p[6] == pytest.approx((30 + 70) / 140)
    assert p[7] == pytest.approx((10 + 50) / 120)
    assert p[8] == pytest.approx((5 + 12) / 260)
    assert p[9] == pytest.approx((2 + 8) / 260)
    assert p[10] == pytest.approx((3 + 18) / 34)
    assert p[11] == pytest.approx(0.5 / 4)          # one residual of +0.5 over (1 + 3)
    assert p[12] == 90                              # minutes inside the 42-day window
    assert p[13] == 28
    assert p[14] == pytest.approx(30 + 28 / 365.25, abs=0.01)
    assert p[15] == pytest.approx(math.log1p(1))


def test_invalid_box_score_counts_workload_but_not_serve_stats():
    s = State("atp", {})
    bad = BOX.copy()
    bad[2] = 99                                     # first serves in exceeds serve points
    s.update(DAY, 1, 2, "Hard", bad)
    assert s.box_count(1) == 0
    assert s.box_count(2) == 1
    assert s.profile(1, DAY + 1, "Hard", 5)[3] == pytest.approx(0.64)
    assert s.profile(1, DAY + 1, "Hard", 5)[12] == 90


@pytest.mark.parametrize("minutes", [0, -5, 800, float("nan")])
def test_implausible_minutes_count_as_100(minutes):
    s = State("atp", {})
    box = BOX.copy()
    box[0] = minutes
    s.update(DAY, 1, 2, "Hard", box)
    assert s.profile(1, DAY + 1, "Hard", 5)[12] == 100


def test_windows_expire():
    s = State("atp", {})
    s.update(DAY, 1, 2, "Hard", BOX)
    assert s.profile(1, DAY + 43, "Hard", 5)[12] == 0
    assert s.profile(1, DAY + 366, "Hard", 5)[3] == pytest.approx(0.64)
    assert s.profile(1, DAY + 500, "Hard", 5)[13] == 365


def test_features_carry_head_to_head_and_best_of_five():
    s = State("atp", {})
    s.update(DAY, 1, 2, "Hard", BOX)
    ranks = {1: 5, 2: 50}
    f3 = s.features(DAY + 28, 1, 2, "Hard", 3, ranks)
    f5 = s.features(DAY + 28, 1, 2, "Hard", 5, ranks)
    assert len(f3) == 18
    assert f3[16] == pytest.approx(1 / 4)
    assert f3[17] == 0
    assert f5[17] == pytest.approx(f5[1])
    assert f3[0] == pytest.approx(math.log(50) - math.log(5))


def test_swapping_players_negates_every_feature():
    s = State("wta", {})
    s.update(DAY, 1, 2, "Grass", BOX)
    ranks = {1: 5, 2: 50}
    ab = np.array(s.features(DAY + 28, 1, 2, "Grass", 3, ranks))
    ba = np.array(s.features(DAY + 28, 2, 1, "Grass", 3, ranks))
    assert ab == pytest.approx(-ba, abs=1e-12)
