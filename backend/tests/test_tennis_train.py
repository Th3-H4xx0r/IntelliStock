"""The reference artifact: fitted only on labels released by the cutoff, and validated."""
import os
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from tennis import model, train
from tennis.history import FEATURES

RAW = os.environ.get("TENNIS_RAW_DIR")


def data(n=4000, seed=3):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 18))
    y = (rng.random(n) < 1 / (1 + np.exp(-(x[:, 0] - 0.5 * x[:, 1])))).astype(int)
    days = np.sort(rng.integers(730000, 731000, n))
    return days, x, y


def test_labels_released_after_the_cutoff_never_reach_the_fit():
    days, x, y = data()
    cutoff, lag = 730600, 28
    weights, rank_weight, n = train.fit_as_of(days, x, y, lag, cutoff)
    late = days + lag > cutoff
    assert n == int((~late).sum()) and 0 < n < len(y)
    flipped = y.copy()
    flipped[late] = 1 - flipped[late]
    again, _, _ = train.fit_as_of(days, x, flipped, lag, cutoff)
    assert np.array_equal(weights, again)
    early = y.copy()
    early[~late] = 1 - early[~late]
    changed, _, _ = train.fit_as_of(days, x, early, lag, cutoff)
    assert not np.allclose(weights, changed)
    assert len(weights) == 18 and np.isfinite(rank_weight)


def test_ungraded_rows_are_left_out_of_the_fit():
    days, x, y = data()
    y = y.copy()
    y[::7] = -1
    _, _, n = train.fit_as_of(days, x, y, 28, 731500)
    assert n == int((y >= 0).sum())


def artifact():
    tours = {t: {"weights": [0.1 * (i + 1) for i in range(18)], "rank_weight": 0.4,
                 "trained_on": 1000, "latest_training_day": "2025-12-01"} for t in ("atp", "wta")}
    return train.seal({"id": "ref18-2026", "kind": "reference", "features": list(FEATURES),
                       "lag": 28, "cutoff": "2026-01-01", "tours": tours,
                       "manifest_sha256": "abc", "status": "candidate"})


def test_a_sealed_artifact_validates():
    model.validate_artifact(artifact())


@pytest.mark.parametrize("damage", [
    lambda a: a["tours"]["atp"]["weights"].pop(),
    lambda a: a["tours"]["atp"]["weights"].__setitem__(3, float("nan")),
    lambda a: a["tours"]["wta"]["weights"].__setitem__(0, 0.11),
    lambda a: a["features"].reverse(),
    lambda a: a["tours"].pop("wta"),
    lambda a: a.__setitem__("lag", 16),
    lambda a: a.pop("sha256"),
])
def test_a_damaged_artifact_is_rejected(damage):
    doc = artifact()
    damage(doc)
    with pytest.raises(ValueError):
        model.validate_artifact(doc)


@pytest.mark.skipif(not RAW, reason="set TENNIS_RAW_DIR to the verified archive")
def test_reference_fit_reproduces_the_benchmark_fold():
    import pandas as pd
    fits = pd.read_csv(Path(__file__).parents[2] / "research/tennis-2026-12-17-benchmark/results/fits.csv")
    doc = train.reference_artifact(RAW, year=2025, tours=("atp",))
    want = fits[(fits.tour == "atp") & (fits.lag == 28) & (fits.year == 2025)].iloc[0]
    got = doc["tours"]["atp"]
    assert got["trained_on"] == int(want.train)
    assert np.allclose(got["weights"], [want[f] for f in FEATURES], atol=1e-6)
    assert doc["cutoff"] == date(2025, 1, 1).isoformat() and doc["id"] == "ref18-2025"
