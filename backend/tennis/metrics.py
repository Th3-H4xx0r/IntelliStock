"""Audit measures for binary forecasts. p is always the probability that A wins.

A pick is for A only when p > 0.5, as in the benchmark; exactly one half is a
pick for B. Empty samples return None, never zero, so a missing result cannot
be mistaken for a bad one.
"""
from __future__ import annotations

import math

import numpy as np

EDGES = (0.5, 0.6, 0.7, 0.8, 0.9)
_EPS = 1e-12


def _hits(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    if not np.isin(y, (0, 1)).all():
        raise ValueError("outcomes must be 0 or 1; drop ungraded rows before scoring")
    return (p > 0.5) == (y == 1)


def score(p, y) -> dict:
    p, y = np.asarray(p, dtype=float), np.asarray(y)
    n = len(y)
    hits = _hits(p, y)
    if n == 0:
        return {"n": 0, "correct": 0, "accuracy": None, "brier": None, "log_loss": None}
    clipped = np.clip(p, _EPS, 1 - _EPS)
    return {
        "n": n,
        "correct": int(hits.sum()),
        "accuracy": float(hits.mean()),
        "brier": float(((p - y) ** 2).mean()),
        "log_loss": float(-(y * np.log(clipped) + (1 - y) * np.log(1 - clipped)).mean()),
    }


def wilson(correct: int, n: int, z: float = 1.96):
    """Wilson score interval for a proportion; None when there is no sample."""
    if n <= 0:
        return None
    p = correct / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return centre - half, centre + half


def bands(p, y, edges=EDGES) -> list[dict]:
    """Non-overlapping confidence bands: [edge, next edge), the last open-ended."""
    p, y = np.asarray(p, dtype=float), np.asarray(y)
    conf, hits = np.maximum(p, 1 - p), _hits(p, y)
    out = []
    for lo, hi in zip(edges, (*edges[1:], math.inf)):
        m = (conf >= lo) & (conf < hi)
        k = int(m.sum())
        out.append({
            "min_confidence": lo,
            "n": k,
            "mean_confidence": float(conf[m].mean()) if k else None,
            "hit_rate": float(hits[m].mean()) if k else None,
        })
    return out


def thresholds(p, y, baselines: dict | None = None, edges=EDGES) -> list[dict]:
    """Cumulative cut-offs. Each row's baselines are scored on exactly its matches."""
    p, y = np.asarray(p, dtype=float), np.asarray(y)
    conf, hits = np.maximum(p, 1 - p), _hits(p, y)
    out = []
    for lo in edges:
        m = conf >= lo
        k = int(m.sum())
        out.append({
            "min_confidence": lo,
            "n": k,
            "correct": int(hits[m].sum()),
            "accuracy": float(hits[m].mean()) if k else None,
            "coverage": k / len(y) if len(y) else None,
            "baselines": {
                name: (float(_hits(np.asarray(q, dtype=float)[m], y[m]).mean()) if k else None)
                for name, q in (baselines or {}).items()
            },
        })
    return out


def calibration_slope(p, y):
    """Slope and intercept of the outcome on forecast log-odds.

    A slope below one means the forecasts are too confident. None when the
    sample lacks both outcomes.
    """
    p, y = np.asarray(p, dtype=float), np.asarray(y)
    if len(y) < 2 or len(np.unique(y)) < 2:
        return None
    from sklearn.linear_model import LogisticRegression

    clipped = np.clip(p, 1e-9, 1 - 1e-9)
    z = np.log(clipped / (1 - clipped)).reshape(-1, 1)
    m = LogisticRegression(C=1e9).fit(z, y)
    return float(m.coef_[0, 0]), float(m.intercept_[0])
