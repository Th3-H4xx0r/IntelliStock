"""Timeline: what a forecast may know. These are the leakage tests."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tennis.timeline import Timeline, replay

LAG = 28
START = date(1993, 6, 7).toordinal()          # a Monday


def season(weeks=150, players=40, per_week=12, seed=11):
    """A synthetic tour: weekly events, weekly rankings, latent skill."""
    rng = np.random.default_rng(seed)
    skill = rng.normal(size=players + 1)
    rows, labels, totals, releases = [], [], [], []
    for w in range(weeks):
        day = START + 7 * w
        order = np.argsort(-(skill[1:] + rng.normal(scale=0.3, size=players))) + 1
        ranked = [int(p) for p in order if p != 7]          # player 7 is never ranked
        releases.append((day, {p: i + 1 for i, p in enumerate(ranked)}))
        seen = set()
        while len(seen) < per_week:
            a, b = sorted(int(v) for v in rng.choice(np.arange(1, players + 1), 2, replace=False))
            if (a, b) in seen:
                continue
            seen.add((a, b))
            rows.append((day, a, b, ("Hard", "Clay", "Grass")[w % 3], 5 if w % 10 == 0 else 3))
            won = rng.random() < 1 / (1 + np.exp(skill[b] - skill[a]))
            labels.append(-1 if rng.random() < 0.04 else int(won))
            sp = rng.integers(40, 110, 2)
            first = (sp * rng.uniform(0.5, 0.7, 2)).astype(int)
            fw = (first * rng.uniform(0.6, 0.8, 2)).astype(int)
            sw = ((sp - first) * rng.uniform(0.4, 0.6, 2)).astype(int)
            box = lambda i: [sp[i], first[i], fw[i], sw[i], 3, 2, 2, 4]
            totals.append([rng.integers(50, 200), *box(0), *box(1)])
    meta = pd.DataFrame(rows, columns=["day", "a", "b", "surface", "best_of"])
    return meta, np.array(labels, dtype="int8"), np.array(totals, dtype=float), releases


def run(meta, labels, totals, releases):
    return replay("atp", meta, labels, totals, LAG, iter(releases), {})


def test_replay_produces_rows_only_from_1994_for_ranked_pairs():
    meta, y, t, rel = season()
    x, audit = run(meta, y, t, rel)
    made = np.isfinite(x[:, 0])
    assert made.any() and np.isfinite(x[made]).all()
    assert not made[meta.day.to_numpy() < date(1994, 1, 1).toordinal()].any()
    assert not made[((meta.a == 7) | (meta.b == 7)).to_numpy()].any()
    days = meta.day.to_numpy()[made]
    assert ((days - audit[made, 0] >= 10) & (days - audit[made, 0] <= 35)).all()
    assert (audit[made, 1] + LAG <= days).all()


def test_a_prefix_of_history_gives_the_same_forecasts():
    meta, y, t, rel = season()
    full, _ = run(meta, y, t, rel)
    k = len(meta) * 2 // 3
    part, _ = run(meta.iloc[:k], y[:k], t[:k], rel)
    assert np.array_equal(part, full[:k], equal_nan=True)


def test_corrupting_later_results_cannot_change_earlier_forecasts():
    meta, y, t, rel = season()
    full, _ = run(meta, y, t, rel)
    days = meta.day.to_numpy()
    cutoff = START + 7 * 100
    after = days >= cutoff
    y2, t2 = y.copy(), t.copy()
    y2[after] = np.where(y[after] == 1, 0, 1)        # flip winners, grade the ungraded
    t2[after] = np.nan
    bad, _ = run(meta, y2, t2, rel)
    safe = days < cutoff + LAG
    assert np.array_equal(bad[safe], full[safe], equal_nan=True)
    assert not np.array_equal(bad[~safe], full[~safe], equal_nan=True)


def test_shuffling_later_outcomes_cannot_change_earlier_forecasts():
    meta, y, t, rel = season()
    full, _ = run(meta, y, t, rel)
    days = meta.day.to_numpy()
    cutoff = START + 7 * 90
    after = np.flatnonzero(days >= cutoff)
    perm = np.random.default_rng(5).permutation(after)
    y2, t2 = y.copy(), t.copy()
    y2[after], t2[after] = y[perm], t[perm]
    bad, _ = run(meta, y2, t2, rel)
    safe = days < cutoff + LAG
    assert np.array_equal(bad[safe], full[safe], equal_nan=True)


class Guard:
    """An array that refuses to be read before its row has been released."""

    def __init__(self, values, days):
        self.values, self.days, self.clock, self.reads = values, days, None, 0

    def __getitem__(self, key):
        assert self.days[key] + LAG <= self.clock.today, "read before release"
        self.reads += 1
        return self.values[key]


def test_results_and_statistics_are_never_read_before_release():
    meta, y, t, rel = season()
    days = meta.day.to_numpy()
    gy, gt = Guard(y, days), Guard(t, days)
    tl = Timeline("atp", {}, LAG, iter(rel), gy, gt)
    gy.clock = gt.clock = tl
    for j, (day, a, b, s, best) in enumerate(meta.itertuples(index=False, name=None)):
        tl.advance(day)
        tl.push(day, a, b, s, j)
        tl.row(a, b, s, best)
    assert gy.reads > gt.reads > 0


def _one_release(day):
    return iter([(day, {1: 3, 2: 9})])


@pytest.mark.parametrize("age,made", [(9, False), (10, True), (35, True), (36, False)])
def test_a_ranking_must_be_10_to_35_days_old(age, made):
    release = date(1995, 3, 6).toordinal()
    tl = Timeline("atp", {}, LAG, _one_release(release), [], [])
    tl.advance(release + age)
    assert (tl.row(1, 2, "Hard", 3) is not None) is made


def test_an_unranked_match_still_updates_state_after_its_lag():
    day = date(1995, 3, 6).toordinal()
    box = np.array([90, 60, 40, 30, 10, 5, 2, 3, 4, 70, 42, 25, 12, 3, 4, 5, 9], dtype=float)
    tl = Timeline("atp", {}, LAG, _one_release(day + 5), [1], [box])
    tl.advance(day)
    assert tl.row(1, 2, "Hard", 3) is None                      # no ranking yet
    tl.push(day, 1, 2, "Hard", 0)
    tl.advance(day + LAG - 1)
    assert tl.row(1, 2, "Hard", 3)[15] == 0                     # not released yet
    tl.advance(day + LAG)
    row = tl.row(1, 2, "Hard", 3)
    assert row[16] == pytest.approx(1 / 4) and row[1] > 0


def test_same_day_matches_cannot_inform_each_other():
    meta, y, t, rel = season(weeks=60)
    last = meta.day.max()
    idx = np.flatnonzero(meta.day.to_numpy() == last)
    swapped = np.arange(len(meta))
    swapped[idx] = idx[::-1]
    x1, _ = run(meta, y, t, rel)
    x2, _ = run(meta.iloc[swapped].reset_index(drop=True), y[swapped], t[swapped], rel)
    assert np.array_equal(x1[idx], x2[idx][::-1], equal_nan=True)


def test_swapping_the_players_negates_the_row():
    meta, y, t, rel = season(weeks=60)
    tl = Timeline("atp", {}, LAG, iter(rel), y, t)
    for j, (day, a, b, s, best) in enumerate(meta.itertuples(index=False, name=None)):
        tl.advance(day)
        tl.push(day, a, b, s, j)
    day = int(meta.day.max()) + 7
    tl.advance(day)
    ab, ba = tl.row(3, 12, "Hard", 5), tl.row(12, 3, "Hard", 5)
    assert np.array(ab) == pytest.approx(-np.array(ba), abs=1e-12)


def test_a_row_is_always_built_on_the_clocks_day_so_it_cannot_see_past_its_anchor():
    # A forward forecast anchored on an earlier day must be built by a timeline
    # advanced only that far. row() takes no day: there is nothing to get wrong.
    import inspect
    assert list(inspect.signature(Timeline.row).parameters) == ["self", "a", "b", "surface", "best_of"]


def test_building_rows_does_not_depend_on_what_was_asked_before():
    meta, y, t, rel = season(weeks=80)

    def build():
        tl = Timeline("atp", {}, LAG, iter(rel), y, t)
        for j, (day, a, b, s, best) in enumerate(meta.itertuples(index=False, name=None)):
            tl.advance(day)
            tl.push(day, a, b, s, j)
        tl.advance(int(meta.day.max()) + 14)
        return tl

    one, two = build(), build()
    two.row(5, 9, "Clay", 3)
    two.row(3, 12, "Grass", 5)
    assert one.row(3, 12, "Hard", 5) == two.row(3, 12, "Hard", 5)


def test_matches_must_be_pushed_in_date_order_even_after_the_queue_empties():
    day = date(1995, 3, 6).toordinal()
    box = np.zeros(17)
    tl = Timeline("atp", {}, LAG, iter([]), [1, 1], [box, box])
    tl.push(day, 1, 2, "Hard", 0)
    tl.advance(day + LAG)                       # released: the queue is empty again
    with pytest.raises(ValueError, match="date order"):
        tl.push(day - 7, 1, 2, "Hard", 1)


def test_the_clock_cannot_run_backwards():
    tl = Timeline("atp", {}, LAG, iter([]), [], [])
    tl.advance(100)
    with pytest.raises(ValueError, match="backwards"):
        tl.advance(99)
