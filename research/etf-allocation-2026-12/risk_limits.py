"""Offline exposure controls. Use completed-session snapshots only.

Inputs must cover every scheduled session in the same timezone and include
net account values. A value observed at a close can inform a later order.
Actual fund orders still require separate funding and settlement checks.
"""
from numbers import Integral

import numpy as np
import pandas as pd


def prior_volatility_limit(equity, benchmark, lookback=63):
    """Return close-time exposure ratios from the last completed changes.

    The first lookback values are unavailable. An account with no variation
    keeps its target. A volatile account is only scaled down, never up.
    """
    if isinstance(lookback, bool) or not isinstance(lookback, Integral) or lookback < 2:
        raise ValueError("lookback must count at least two completed changes")
    for path in (equity, benchmark):
        if (not isinstance(path, pd.Series) or path.empty
                or not isinstance(path.index, pd.DatetimeIndex)
                or not path.index.is_unique or not path.index.is_monotonic_increasing
                or not path.index.equals(path.index.normalize())
                or not np.isfinite(path.to_numpy(dtype=float)).all() or (path <= 0).any()):
            raise ValueError("expected a positive daily account series")
    if not equity.index.equals(benchmark.index):
        raise ValueError("account calendars must match")
    vols = []
    for path in (equity, benchmark):
        changes = path.astype(float).pct_change(fill_method=None)
        if not np.isfinite(changes.iloc[1:]).all():
            raise ValueError("nonfinite account return")
        vols.append(changes.rolling(int(lookback)).std(ddof=1))
    own, market = vols
    limit = market.div(own.where(own > 0)).mask(own.eq(0), 1.)
    return limit.clip(lower=0., upper=1.)


def cash_limited_weights(weights, scale, reserve="BIL"):
    """Scale known target weights and direct the unused fraction to reserve.

    Existing unallocated cash stays proportional to the scale. Pass only
    rows with a full lookback. Warm-up or missing rows are never filled.
    """
    if (not isinstance(weights, pd.DataFrame) or weights.empty or not weights.columns.is_unique
            or not isinstance(scale, pd.Series) or not weights.index.equals(scale.index)
            or not isinstance(weights.index, pd.DatetimeIndex)
            or not weights.index.equals(weights.index.normalize())
            or not weights.index.is_monotonic_increasing or not weights.index.is_unique
            or not isinstance(reserve, str) or not reserve.strip()):
        raise ValueError("expected unique aligned daily targets and a reserve symbol")
    x = weights.astype(float)
    s = scale.astype(float)
    if (not np.isfinite(x.to_numpy()).all() or (x < 0).any().any()
            or (x.sum(axis=1) > 1 + 1e-10).any() or not s.between(0, 1).all()):
        raise ValueError("invalid allocations or scaling factor")
    result = x.mul(s, axis=0)
    result[reserve] = result.get(reserve, 0.) + (1. - s)
    return result
