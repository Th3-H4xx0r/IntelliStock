"""The logistic model: fit, predict, explain, and the yearly walk-forward.

Matches the verified benchmark (research/tennis-2026-12-17-benchmark/forecast.py):
StandardScaler without centring, then LogisticRegression(C=1) with no intercept.
The artifact is the 18 effective weights coefficient / scale, so inference is a
dot product and never loads a serialized estimator.
"""
from __future__ import annotations

import warnings
from datetime import date

import numpy as np

from tennis.history import FEATURES

TEMPERATURE_RANGE = (0.25, 4.0)


def fit(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Effective weights for p(A) = sigmoid(x @ w). y must be 0 or 1."""
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    y = np.asarray(y)
    if len(y) != len(x) or not np.isin(y, [0, 1]).all():
        raise ValueError("labels must be 0 or 1 and aligned with the features")
    model = make_pipeline(
        StandardScaler(with_mean=False),
        LogisticRegression(C=1, fit_intercept=False, max_iter=1000),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(x, y)
    return model[1].coef_[0] / model[0].scale_


def predict(weights: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Probability that player A wins."""
    return 1 / (1 + np.exp(-(np.asarray(x) @ np.asarray(weights))))


def probability(entry: dict, x, tier=None) -> float:
    """p(A) from one tour's artifact entry, with its per-tier temperature if it has one.

    A temperature T scales the log-odds, so it changes confidence and never the pick.
    """
    scale = (entry.get("temperature") or {}).get(tier, 1.0)
    return float(1 / (1 + np.exp(-scale * float(np.asarray(x, dtype=float) @ np.asarray(entry["weights"])))))


def contributions(weights: np.ndarray, row) -> list[tuple[str, float]]:
    """Signed log-odds contribution of each feature, largest first.

    Inputs are correlated (three of them are ratings), so these describe the
    arithmetic of one forecast, not the causal weight of an indicator.
    """
    parts = np.asarray(row, dtype=float) * np.asarray(weights, dtype=float)
    return sorted(zip(FEATURES, map(float, parts)), key=lambda kv: -abs(kv[1]))


def validate_artifact(doc: dict) -> None:
    """Raise ValueError unless doc is an intact artifact this code can serve."""
    import hashlib
    import json

    body = {k: v for k, v in doc.items() if k != "sha256"}
    if hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() != doc.get("sha256"):
        raise ValueError("model artifact checksum does not match its contents")
    if tuple(doc.get("features") or ()) != FEATURES or doc.get("lag") != 28:
        raise ValueError("model artifact has unexpected features or result lag")
    for tour in ("atp", "wta"):
        entry = (doc.get("tours") or {}).get(tour) or {}
        values = [*(entry.get("weights") or []), entry.get("rank_weight")]
        if len(values) != len(FEATURES) + 1 or not all(
                isinstance(v, (int, float)) and np.isfinite(v) for v in values):
            raise ValueError(f"model artifact has unusable weights for {tour}")
        for value in (entry.get("temperature") or {}).values():
            if not (isinstance(value, (int, float)) and TEMPERATURE_RANGE[0] <= value <= TEMPERATURE_RANGE[1]):
                raise ValueError(f"model artifact has an unusable temperature for {tour}")


def walk(days, x, y, lag: int, start_year: int = 2000, stop_year: int = 2025):
    """Refit every 1 January on labels released by then; score that year frozen.

    days must be sorted. A label is released lag days after its event day, so
    the slice is cut before any label is examined. Returns (scores, folds) with
    score columns model, ranking-only, raw Elo, and the first fold's weights
    held fixed.
    """
    days = np.asarray(days)
    if (np.diff(days) < 0).any() or not np.isfinite(x).all():
        raise ValueError("days must be sorted and features finite")
    scores, folds, frozen = [], [], None
    for year in range(start_year, stop_year + 1):
        start = date(year, 1, 1).toordinal()
        left, right = np.searchsorted(days, [start, date(year + 1, 1, 1).toordinal()])
        limit = int(days.searchsorted(start - lag, side="right"))
        if not 0 < limit <= left < right:
            raise ValueError(f"no usable training or test rows for {year}")
        train_labels = np.asarray(y[:limit])
        mask = train_labels >= 0
        train, test = x[:limit][mask], x[left:right]
        coef = fit(train, train_labels[mask])
        rank = fit(train[:, :1], train_labels[mask])
        if frozen is None:
            frozen = coef.copy()
        scores.append(np.column_stack([
            predict(coef, test),
            predict(rank, test[:, :1]),
            1 / (1 + 10 ** (-test[:, 1] / 400)),
            predict(frozen, test),
        ]))
        folds.append(dict(
            year=year,
            train=int(mask.sum()),
            latest_training_event=date.fromordinal(int(days[:limit][mask][-1])).isoformat(),
            first_forecast_event=date.fromordinal(int(days[left])).isoformat(),
            predictions=int(right - left),
            **dict(zip(FEATURES, map(float, coef))),
        ))
    return np.vstack(scores), folds
