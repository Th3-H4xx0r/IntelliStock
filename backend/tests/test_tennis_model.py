"""Model: fit, predict, contributions and the yearly walk-forward."""
from datetime import date

import numpy as np
import pytest

from tennis.history import FEATURES
from tennis.model import contributions, fit, predict, walk


def _data(n=4000, seed=7):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 18)) * np.linspace(0.5, 3, 18)
    true = np.linspace(-0.6, 0.6, 18)
    y = (rng.random(n) < 1 / (1 + np.exp(-x @ true))).astype("int8")
    return x, y, true


def test_predict_is_antisymmetric():
    x, y, _ = _data()
    w = fit(x, y)
    assert predict(w, x) + predict(w, -x) == pytest.approx(1, abs=1e-12)


def test_fit_recovers_the_direction_of_each_weight():
    x, y, true = _data(n=20000)
    w = fit(x, y)
    strong = np.abs(true) > 0.15
    assert (np.sign(w[strong]) == np.sign(true[strong])).all()


def test_fit_has_no_intercept_so_zero_features_give_one_half():
    x, y, _ = _data()
    assert predict(fit(x, y), np.zeros((1, 18)))[0] == 0.5


def test_contributions_sum_to_the_log_odds_and_sort_by_size():
    x, y, _ = _data()
    w = fit(x, y)
    c = contributions(w, x[0])
    assert [name for name, _ in c] != list(FEATURES)
    assert sorted(name for name, _ in c) == sorted(FEATURES)
    assert sum(v for _, v in c) == pytest.approx(float(x[0] @ w))
    assert [abs(v) for _, v in c] == sorted((abs(v) for _, v in c), reverse=True)


class _LabelGuard:
    """Stands in for the label array; fails on any read past the release cutoff."""

    def __init__(self, y, days, lag):
        self.y, self.days, self.lag, self.cutoffs = y, days, lag, []

    def __getitem__(self, key):
        assert isinstance(key, slice) and key.start is None and key.stop is not None
        self.cutoffs.append(int(self.days[key.stop - 1]))
        return self.y[key]


def _season(years=(1998, 1999, 2000, 2001), per_year=600, seed=3):
    rng = np.random.default_rng(seed)
    days = np.sort(np.concatenate([
        rng.integers(date(y, 1, 1).toordinal(), date(y + 1, 1, 1).toordinal(), per_year) for y in years]))
    x, y, _ = _data(n=len(days), seed=seed)
    return days, x, y


def test_walk_only_trains_on_labels_released_before_each_january():
    days, x, y = _season()
    guard = _LabelGuard(y, days, 28)
    scores, folds = walk(days, x, guard, 28, start_year=2000, stop_year=2001)
    assert [f["year"] for f in folds] == [2000, 2001]
    for fold, last_day in zip(folds, guard.cutoffs):
        assert last_day + 28 <= date(fold["year"], 1, 1).toordinal()
    assert scores.shape == (int((days >= date(2000, 1, 1).toordinal()).sum()), 4)


def test_walk_ignores_ungraded_labels_and_changing_test_year_labels():
    days, x, y = _season()
    base, _ = walk(days, x, y, 28, start_year=2000, stop_year=2001)
    y2 = y.copy()
    last_year = days >= date(2001, 1, 1).toordinal()
    y2[last_year] = 1 - y2[last_year]
    y2[days >= date(2001, 6, 1).toordinal()] = -1
    changed, _ = walk(days, x, y2, 28, start_year=2000, stop_year=2001)
    assert np.array_equal(base, changed)


def test_walk_columns_are_model_ranking_elo_frozen():
    days, x, y = _season()
    scores, folds = walk(days, x, y, 28, start_year=2000, stop_year=2001)
    test = x[days >= date(2000, 1, 1).toordinal()]
    assert scores[:, 2] == pytest.approx(1 / (1 + 10 ** (-test[:, 1] / 400)))
    first = np.array([folds[0][name] for name in FEATURES])
    assert scores[:, 3] == pytest.approx(predict(first, test))
    n0 = folds[0]["predictions"]
    assert scores[:n0, 0] == pytest.approx(scores[:n0, 3])
