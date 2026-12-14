"""Offline cross-sectional strength targets. The caller supplies a dated universe."""

import numpy as np
import pandas as pd


def prior_strength(prices):
    """Rank by 12-to-1 momentum. Row t is for execution after the t-1 close."""
    if (not isinstance(prices.index, pd.DatetimeIndex) or prices.index.hasnans
            or not prices.index.is_unique or not prices.index.is_monotonic_increasing
            or prices.empty or not prices.columns.is_unique):
        raise ValueError("expected one price per security per ordered exchange session")
    clean = prices.where(np.isfinite(prices) & (prices > 0))
    complete = clean.rolling(232, min_periods=232).mean().shift(22).notna()
    return (clean.shift(22) / clean.shift(253) - 1).where(
        complete & clean.shift(1).notna())


def stock_targets(prices, members, issuers, trade_dates, *, seats=5, trend=None):
    """Return target fractions on scheduled days, leaving unfilled seats in cash.

    Membership is indexed by the day on which it was known. Each security
    column must denote a continuous instrument history, including delistings.
    Use a shared issuer identifier for multiple classes. Optional trend is a
    benchmark close series. Stake sizing, fills and settlement are separate.
    """
    if (type(seats) is not int or seats < 1
            or not members.index.equals(prices.index)
            or not members.columns.equals(prices.columns)
            or not all(pd.api.types.is_bool_dtype(v) for v in members.dtypes)
            or members.isna().any().any()
            or any(not issuers.get(k) for k in prices.columns)):
        raise ValueError("invalid seat count, membership panel or issuer map")
    scores = prior_strength(prices)
    dates = pd.DatetimeIndex(trade_dates)
    pos = prices.index.get_indexer(dates)
    if (dates.empty or not dates.is_unique or not dates.is_monotonic_increasing
            or (pos < 1).any()):
        raise ValueError("each trade needs an earlier, known membership snapshot")
    eligible = members.iloc[pos - 1].copy()
    eligible.index = dates
    ranks = scores.loc[dates].where(eligible)
    if trend is not None:
        if not isinstance(trend, pd.Series) or not trend.index.equals(prices.index):
            raise ValueError("the benchmark needs the same calendar")
        prior = trend.where(np.isfinite(trend) & (trend > 0)).shift(1)
        ranks.loc[~(prior > prior.rolling(200).mean()).loc[dates]] = np.nan
    targets = pd.DataFrame(0., index=dates, columns=prices.columns)
    for day, values in ranks.iterrows():
        seen = set()
        for symbol in values.dropna().sort_index().sort_values(
                ascending=False, kind="stable").index:
            issuer = issuers[symbol]
            if issuer in seen:
                continue
            seen.add(issuer)
            targets.at[day, symbol] = 1 / seats
            if len(seen) == seats:
                break
    return targets
