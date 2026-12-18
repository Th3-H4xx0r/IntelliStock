"""Parity with the verified benchmark. Opt-in: needs the pinned archive.

    TENNIS_RAW_DIR=/path/to/raw python -m pytest backend/tests/test_tennis_parity.py

parity_sample.csv.gz holds every 500th forecastable row of the reference run
(research/tennis-2026-12-17-benchmark, Python 3.14, lag 28): its 18 features and
the reference model probability. Data by Jeff Sackmann / Tennis Abstract,
CC BY-NC-SA 4.0.
"""
import os
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tennis.history import FEATURES
from tennis.model import predict
from tennis.replay import ledger, run_tour

RAW = os.environ.get("TENNIS_RAW_DIR")
pytestmark = pytest.mark.skipif(not RAW, reason="TENNIS_RAW_DIR not set (pinned archive needed)")

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SAMPLE = HERE / "fixtures" / "tennis" / "parity_sample.csv.gz"
FITS = REPO / "research" / "tennis-2026-12-17-benchmark" / "results" / "fits.csv"


@pytest.fixture(scope="module")
def runs():
    return {tour: run_tour(RAW, tour) for tour in ("atp", "wta")}


@pytest.fixture(scope="module")
def matched(runs):
    """Sample rows joined to our rows: (tour, sample frame, our row index)."""
    sample = pd.read_csv(SAMPLE)
    out = []
    for tour, run in runs.items():
        s = sample[sample.tour == tour].reset_index(drop=True)
        ours = run.meta[["day", "a", "b"]].reset_index().rename(columns={"index": "row"})
        joined = s.merge(ours, on=["day", "a", "b"], how="left")
        assert joined.row.notna().all(), "a reference forecast has no counterpart"
        out.append((tour, s, joined.row.to_numpy(dtype=int)))
    return out


def test_features_match_the_reference(runs, matched):
    for tour, s, rows in matched:
        diff = np.abs(runs[tour].x[rows] - s[list(FEATURES)].to_numpy())
        assert diff.max() <= 1e-9, (tour, FEATURES[int(diff.max(axis=0).argmax())], diff.max())


def _test_rows(run, s, rows):
    in_test = s.model.notna().to_numpy()
    first = int((run.meta.day < date(2000, 1, 1).toordinal()).sum())
    return in_test, rows[in_test] - first


def test_stored_fold_weights_reproduce_the_reference_probabilities(runs, matched):
    fits = pd.read_csv(FITS)
    for tour, s, rows in matched:
        run = runs[tour]
        in_test, _ = _test_rows(run, s, rows)
        years = pd.to_datetime(s.day[in_test].map(date.fromordinal)).dt.year.to_numpy()
        weights = fits[(fits.tour == tour) & (fits.lag == 28)].set_index("year")[list(FEATURES)]
        x = run.x[rows[in_test]]
        p = np.array([predict(weights.loc[year].to_numpy(), row) for year, row in zip(years, x)])
        assert np.abs(p - s.model[in_test].to_numpy()).max() <= 1e-9


def test_our_refit_reproduces_the_reference_probabilities(runs, matched):
    for tour, s, rows in matched:
        run = runs[tour]
        in_test, at = _test_rows(run, s, rows)
        ours, ref = run.scores[at, 0], s.model[in_test].to_numpy()
        assert np.abs(ours - ref).max() <= 1e-6
        clear = np.abs(ref - 0.5) > 1e-6
        assert ((ours > 0.5) == (ref > 0.5))[clear].all()


def test_headline_totals_are_exact(runs):
    frame = pd.concat([ledger(t, r) for t, r in runs.items()], ignore_index=True)
    graded = frame[frame.y >= 0]
    p, y = graded.model.to_numpy(), graded.y.to_numpy()
    hit = (p > 0.5) == (y == 1)
    sure = np.maximum(p, 1 - p) >= 0.9
    assert (len(frame), len(graded), int(hit.sum())) == (617636, 593718, 399531)
    assert (int(sure.sum()), int(hit[sure].sum())) == (19975, 18764)
    assert int(((graded.ranking > 0.5) == (graded.y == 1)).sum()) == 380930
    assert int(((graded.elo > 0.5) == (graded.y == 1)).sum()) == 394969
