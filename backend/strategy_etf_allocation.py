"""Fixed ETF allocation rules for research/etf-allocation-2026-12.

Supply aligned *completed* daily closes, earliest first. Leverage belongs
to the funds. Portfolio weights themselves are long only and sum to one.
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence

EQUITY_PAIRS = {"1x": ("SPY", "QQQ"), "2x": ("SSO", "QLD"), "3x": ("UPRO", "TQQQ")}
ACTIVE = ("guarded_2x", "guarded_1x", "guarded_3x", "stack")
CONTROLS = ("fixed_2x", "fixed_1x", "fixed_3x", "fixed_stack")
EXPLORATORY = ("slow_2x", "slow_1x", "slow_3x", "multi_2x", "multi_1x", "multi_3x")
WINDOWED = ("smooth_1x", "smooth_2x", "smooth_3x", "band_2x", "reserve_2x", "barbell_2x")
SIGNALS = ("SPY", "QQQ", "IEF")
HISTORY = 200
BAND = 0.03


def etf_universe(profile: str) -> tuple[str, ...]:
    """Include the benchmarks and every potential use of released capital."""
    if profile not in ACTIVE + CONTROLS + EXPLORATORY + WINDOWED:
        raise ValueError(f"Unknown ETF profile {profile!r}")
    pair = EQUITY_PAIRS["3x" if profile.endswith("stack") else profile[-2:]]
    return tuple(sorted({*SIGNALS, *pair, "GLD", "BIL"}))


def history_length(profile: str, lookback: int = HISTORY) -> int:
    """A 252-session return needs 253 prices including the decision close."""
    if profile in WINDOWED:
        span = 63 if profile == "band_2x" else 1 if profile == "reserve_2x" else 20
        return max(253, lookback) + span - 1
    return max(253, lookback) if profile in EXPLORATORY else lookback


def allocation_weights(
    profile: str,
    closes: Mapping[str, Sequence[float]],
    *,
    lookback: int = HISTORY,
    stress: float = 0.30,
) -> dict[str, float]:
    """Compute the weekly target. Optional arguments are for sensitivity tests."""
    etf_universe(profile)
    if lookback < 22 or not math.isfinite(stress) or stress <= 0:
        raise ValueError("Invalid trend or volatility parameters")
    required = history_length(profile, lookback)
    above = {}
    for symbol in SIGNALS:
        history = closes[symbol][-required:]
        if len(history) != required or any(not math.isfinite(p) or p <= 0 for p in history):
            raise ValueError(f"Need {required} valid closes for {symbol}")
        above[symbol] = history[-1] - math.fsum(history[-lookback:]) / lookback

    if profile in WINDOWED:
        # Use a bounded history so results do not depend on a prior invocation
        # or the amount of history a data source happens to cache.
        funds = EQUITY_PAIRS[profile[-2:]]
        amounts = (0.35, 0.35)
        book = {"GLD": 0.30}
        if profile == "reserve_2x":
            amounts = (0.30, 0.30)
            book = {"GLD": 0.20}
        elif profile == "barbell_2x":
            amounts = (0.35, 0.45)
            funds = ("SPY", "QLD")
            book = {}
        for signal, fund, weight in zip(("SPY", "QQQ"), funds, amounts):
            p = closes[signal][-required:]
            active_days = 0
            enabled = True
            start = max(252, lookback - 1)
            for day in range(start, required):
                mean = math.fsum(p[day - lookback + 1:day + 1]) / lookback
                boundary = min(mean, p[day - 252])
                if profile == "band_2x":
                    if p[day] < 0.99 * boundary:
                        enabled = False
                    elif p[day] > 1.01 * boundary:
                        enabled = True
                else:
                    active_days += int(p[day] >= boundary)
            fraction = float(enabled) if profile == "band_2x" else active_days / (required - start)
            if fraction:
                book[fund] = weight * fraction
        reserve = 1.0 - math.fsum(book.values())
        if reserve > 1e-12:
            book["BIL"] = reserve
        return book

    if profile in EXPLORATORY:
        book = {"GLD": 0.30}
        for signal, fund in zip(("SPY", "QQQ"), EQUITY_PAIRS[profile[-2:]]):
            p = closes[signal]
            if profile.startswith("slow_"):
                fraction = 0.0 if above[signal] < 0 and p[-1] < p[-253] else 1.0
            else:
                fraction = sum(p[-1] > p[-h - 1] for h in (63, 126, 252)) / 3
            if fraction:
                book[fund] = 0.35 * fraction
        reserve = 1.0 - math.fsum(book.values())
        if reserve > 1e-12:
            book["BIL"] = reserve
        return book

    spy = closes["SPY"][-22:]
    volatility = statistics.stdev(b / a - 1 for a, b in zip(spy, spy[1:])) * math.sqrt(252)
    active = profile in ACTIVE
    cut = 0.5 if active and volatility > stress else 1.0
    if profile.endswith("stack"):
        book = {"UPRO": 0.25 * cut, "TQQQ": 0.25 * cut, "GLD": 0.25}
        book["IEF" if not active or above["IEF"] > 0 else "BIL"] = 0.25
        destination = "BIL"
    else:
        book = {"GLD": 0.30}
        for signal, fund in zip(("SPY", "QQQ"), EQUITY_PAIRS[profile[-2:]]):
            trim = 0.5 if active and above[signal] < 0 else 1.0
            book[fund] = 0.35 * trim * cut
        destination = "IEF" if above["IEF"] > 0 else "BIL"

    reserve = 1.0 - math.fsum(book.values())
    if reserve > 1e-12:
        book[destination] = book.get(destination, 0.0) + reserve
    return book


def needs_rebalance(current: Mapping[str, float], target: Mapping[str, float]) -> bool:
    """A triggered rebalance trades the entire book, including zero targets."""
    return any(abs(target.get(s, 0.0) - current.get(s, 0.0)) >= BAND - 1e-12
               for s in set(current) | set(target))
