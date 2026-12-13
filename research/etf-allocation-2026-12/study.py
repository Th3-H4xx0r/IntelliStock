"""Reproducible total-return replay for PROTOCOL.md.

    python study.py --prices /tmp/etf-prices --fetch --out /tmp/etf-study

The research code has no database, live broker or account dependency.
Requires Python 3.11+, numpy, pandas and (to refresh only) yfinance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from strategy_etf_allocation import (  # noqa: E402
    ACTIVE, CONTROLS, EXPLORATORY, SIGNALS, allocation_weights, etf_universe,
    history_length, needs_rebalance,
)

FUNDS = ("SPY", "QQQ", "IEF", "SSO", "QLD", "UPRO", "TQQQ", "GLD", "BIL")
BASIC = ("SPY", "QQQ", "SSO", "half_each")
END = "2026-12-11"
START = "2007-06-01"
COMMON = "2010-03-01"
STRESSES = (5.0, 23.2, 50.0)


def fetch_funds(path: Path, end: str) -> None:
    """Keep downloads separate from the published results and reject short data."""
    import yfinance as yf

    path.mkdir(parents=True, exist_ok=True)
    for symbol in FUNDS:
        data = yf.download(symbol, start="1950-01-01",
                           end=str((pd.Timestamp(end) + pd.Timedelta(days=1)).date()),
                           auto_adjust=False, progress=False, actions=True, threads=False)
        if data.empty:
            raise ValueError(f"No history for {symbol}")
        if isinstance(data.columns, pd.MultiIndex):
            data.columns = data.columns.get_level_values(0)
        data.index = pd.to_datetime(data.index).tz_localize(None).normalize()
        data.to_csv(path / f"{symbol}.csv")


def ingest_prices(path: Path, end: str = END) -> tuple[pd.DataFrame, pd.DataFrame]:
    """No forward fills or interpolation. Only the signal funds need a warmup."""
    data = {}
    for symbol in FUNDS:
        raw = pd.read_csv(path / f"{symbol}.csv", index_col=0, parse_dates=True)
        if not raw.index.is_unique or not raw.index.is_monotonic_increasing:
            raise ValueError(f"Unordered or duplicate observations for {symbol}")
        data[symbol] = raw.loc[:end, ["Close", "Adj Close"]]
    sessions = data["SPY"].loc["2006-01-01":].index
    if sessions.empty or sessions[-1] != pd.Timestamp(end):
        raise ValueError(f"Incomplete data through {end}")
    for symbol, raw in data.items():
        start = ("2006-01-01" if symbol in SIGNALS else
                 "2010-02-26" if symbol in ("UPRO", "TQQQ") else "2007-05-31")
        relevant = raw.reindex(sessions[sessions >= start]).to_numpy()
        if not np.isfinite(relevant).all() or (relevant <= 0).any():
            raise ValueError(f"Missing or invalid {symbol} history")
    close = pd.DataFrame({s: data[s]["Close"] for s in SIGNALS}, index=sessions)
    tr = pd.DataFrame({s: data[s]["Adj Close"] for s in FUNDS}, index=sessions)
    return close, tr


def fund_account(before: np.ndarray, target: np.ndarray, cost: float) -> tuple[np.ndarray, float]:
    """Solve invested + fee * |new positions - old positions| = pre-trade NAV.

    Both inputs are weights relative to pre-trade capital or the new target
    portfolio respectively. Residual cash is implicit before the initial buy.
    """
    if (target < 0).any() or abs(target.sum() - 1) > 1e-10 or not 0 <= cost <= 0.01:
        raise ValueError("A fully funded target and a cost in [0, 1%] are required")
    invested = 1.0
    for _ in range(9):
        traded = float(np.abs(invested * target - before).sum())
        invested = 1.0 - traded * cost
    return target * invested, traded


def replay_allocation(
    close: pd.DataFrame, tr: pd.DataFrame, profile: str, *, cost_bps: float = 5,
    start: str | None = None, lag: int = 1, weekday: int = 0,
    lookback: int = 200, stress: float = 0.30, no_gold: bool = False,
    static: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Mark yesterday's book, fill precommitted orders, then decide at the close.

    No decision or trading-band check sees the fill price. Fills idealize
    fractional, simultaneous at-close target execution. The native engine
    tests actual queue delays, partial cash funding and different prices.
    """
    if not close.index.equals(tr.index) or lag < 1 or not 0 <= weekday <= 6:
        raise ValueError("Unaligned dates or invalid timing")
    simple = profile in BASIC
    universe = (("SPY", "QQQ") if profile == "half_each" else (profile,)) if simple else etf_universe(profile)
    if start is None:
        start = COMMON if "TQQQ" in universe else START
    base = int(tr.index.searchsorted(start)) - 1
    required = history_length(profile, lookback)
    if base < required or base >= len(tr) - 1:
        raise ValueError("Insufficient warm-up or empty replay")
    idx = tr.index[base:]
    levels = tr.loc[idx, list(universe)].to_numpy(dtype=float)
    if not np.isfinite(levels).all() or (levels <= 0).any():
        raise ValueError("Invalid returns, check fund inception dates and completeness")
    relatives = levels[1:] / levels[:-1]
    x = {s: close[s].tolist() for s in SIGNALS}
    n, k = levels.shape
    out = np.zeros((n, 3 + k))
    holdings, cash = np.zeros(k), 1.0
    cost = cost_bps * 0.0001
    out[0, 0] = 1.0
    if simple:
        # Buy and hold the whole period, with initial commission included.
        holdings, out[1, 1] = fund_account(holdings, np.full(k, 1 / k), cost)
        out[1, 2] = out[1, 1] * cost
        cash = 0.0
    # The first observed session on/after the chosen weekday. Monday is
    # the registered rule. Holiday weeks need no future calendar lookup.
    anchors = idx - pd.to_timedelta((idx.weekday - weekday) % 7, unit="D")
    new_week = anchors[1:] != anchors[:-1]
    pending = {}
    for i in range(1, n):
        holdings *= relatives[i - 1]
        nav = float(holdings.sum() + cash)
        if i in pending:
            new, amount = fund_account(holdings / nav, pending.pop(i), cost)
            holdings, cash = new * nav, 0.0
            out[i, 1:3] = amount, amount * cost * nav
            nav = float(holdings.sum())
        out[i, 0] = nav
        out[i, 3:] = holdings / nav
        if simple or not new_week[i - 1]:
            continue
        j = base + i + 1
        history = {s: x[s][j - required:j] for s in SIGNALS}
        target = (dict(static) if static is not None else
                  allocation_weights(profile, history, lookback=lookback, stress=stress))
        if no_gold:
            target["BIL"] = target.get("BIL", 0) + target.pop("GLD", 0)
        if needs_rebalance(dict(zip(universe, out[i, 3:])), target):
            pending[i + lag] = np.array([target.get(s, 0.0) for s in universe])
    return pd.DataFrame(out, index=idx, columns=["nav", "turnover", "cost", *universe])


def strict_window(df: pd.DataFrame, start, end=None) -> pd.DataFrame:
    """Use the last close on or before a calendar cutoff as the starting NAV."""
    if pd.Timestamp(start) < df.index[0]:
        raise ValueError(f"Cannot measure from {start}")
    i = int(df.index.searchsorted(pd.Timestamp(start), side="right")) - 1
    return df.iloc[i:].loc[:end]


def mark_metrics(nav: pd.Series) -> dict:
    """All returns and drawdowns are fractions. Include starting NAV in peaks."""
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    r = nav.pct_change(fill_method=None).iloc[1:]
    dd = nav / nav.cummax() - 1
    trough = dd.idxmin()
    peak = nav.loc[:trough].idxmax()
    # Only count a peak-to-recovery interval if the book actually dipped.
    # An unrecovered dip is censored at the last observation.
    starts = np.flatnonzero((dd.shift(1) == 0) & (dd < 0)) - 1
    ends = np.flatnonzero((dd.shift(1) < 0) & (dd == 0))
    if dd.iloc[-1] < 0:
        ends = np.append(ends, len(dd) - 1)
    days = (nav.index[ends] - nav.index[starts]).days
    return {"base": str(nav.index[0].date()), "end": str(nav.index[-1].date()),
            "total": nav.iloc[-1] / nav.iloc[0] - 1,
            "cagr": (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1,
            "dd": dd.min(), "peak": str(peak.date()), "trough": str(trough.date()),
            "underwater_days": int(days.max()) if len(days) else 0,
            "vol": r.std() * np.sqrt(252), "worst_day": r.min(), "years": years}


def performance_table(books: dict[str, pd.DataFrame], cost_bps: float) -> pd.DataFrame:
    rows = []
    for name, book in books.items():
        for label, start, end in (
            ("all", book.index[0], None),
            ("common", "2010-02-26", None),
            ("before_2020", book.index[0], "2019-12-31"),
            ("common_before_2020", "2010-02-26", "2019-12-31"),
            ("since_2020", "2019-12-31", None),
            ("10y", book.index[-1] - pd.DateOffset(years=10), None),
            ("5y", book.index[-1] - pd.DateOffset(years=5), None),
            ("1y", book.index[-1] - pd.DateOffset(years=1), None),
        ):
            window = strict_window(book, start, end)
            nav = window.nav
            if name == "half_each" and window.index[0] != book.index[0]:
                # Start each reported comparison at 50/50, without allowing
                # the 2007 buy-and-hold book to drift into an unintended tilt.
                pair = pd.concat([books[s].nav.reindex(window.index) for s in ("SPY", "QQQ")], axis=1)
                nav = (pair / pair.iloc[0]).mean(axis=1)
            m = mark_metrics(nav)
            traded = window.turnover.iloc[1:]
            rows.append(dict(profile=name, window=label, cost_bps=cost_bps, **m,
                             turnover_pa=traded.sum() / m["years"], trade_days=int((traded > 0).sum())))
    return pd.DataFrame(rows)


def rolling_wins(books: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Overlapping calendar windows. Never interpret their count as sample size."""
    rows = []
    for name, frame in books.items():
        idx = frame.index
        levels = np.column_stack([b.nav.reindex(idx).to_numpy()
                                  for b in (frame, books["SPY"], books["QQQ"])])
        for years in (5, 10):
            start = idx.searchsorted(idx - pd.DateOffset(years=years), side="right") - 1
            valid = start >= 0
            gross = levels[valid] / levels[start[valid]]
            if name == "half_each":
                gross[:, 0] = gross[:, 1:].mean(axis=1)
            rates = gross ** (1 / years) - 1
            diff = rates[:, :1] - rates[:, 1:]
            rows.append(dict(profile=name, horizon=years, windows=int(valid.sum()),
                             vs_spy=(diff[:, 0] > 1e-10).mean(), vs_qqq=(diff[:, 1] > 1e-10).mean(),
                             vs_both=(diff.min(axis=1) > 1e-10).mean(),
                             median_spy=np.median(diff[:, 0]), worst_spy=diff[:, 0].min(),
                             median_qqq=np.median(diff[:, 1]), worst_qqq=diff[:, 1].min()))
    return pd.DataFrame(rows)


def annual_statistics(curves: pd.DataFrame) -> pd.DataFrame:
    returns = curves.pct_change(fill_method=None)
    results = (1 + returns).groupby(curves.index.year).prod(min_count=1) - 1
    results["half_each"] = results[["SPY", "QQQ"]].mean(axis=1)
    # Hide partial inception years for later entrants, e.g. 3x funds in 2010.
    for name in curves:
        start = curves[name].first_valid_index()
        if start > curves.index[0]:
            results.loc[start.year, name] = np.nan
    return results


def regime_statistics(monthly: pd.DataFrame) -> pd.DataFrame:
    """Same-month labels are never supplied to the rules."""
    groups = np.select([monthly.SPY > 0.02, monthly.SPY < -0.02], ["up", "down"], "sideways")
    rows = []
    for regime, segment in monthly.groupby(groups):
        for name in monthly.columns:
            rows.append(dict(regime=regime, profile=name, months=len(segment),
                             mean=segment[name].mean(), worst=segment[name].min(),
                             win_spy=(segment[name] > segment.SPY + 1e-10).mean(),
                             win_qqq=(segment[name] > segment.QQQ + 1e-10).mean()))
    return pd.DataFrame(rows)


def month_blocks(monthly: pd.DataFrame, block: int, samples: int = 10000,
                 profiles: tuple[str, ...] = ACTIVE) -> pd.DataFrame:
    """Paired circular blocks. Center the return differences jointly.

    The family p-value compares the maximum *null* annualized mean log gap
    to each observed gap. Unadjusted percentile intervals apply individually.
    """
    rng = np.random.default_rng(12132026)
    n = len(monthly)
    starts = rng.integers(0, n, (samples, (n + block - 1) // block))
    steps = (starts[:, :, None] + np.arange(block)) % n
    indices = steps.reshape(samples, -1)[:, :n]
    logs = np.log1p(monthly)
    rows = []
    for benchmark in ("SPY", "QQQ"):
        x = logs[list(profiles)].subtract(logs[benchmark], axis=0).to_numpy()
        observed = 12 * x.mean(axis=0)
        draws = np.column_stack([12 * col[indices].mean(axis=1) for col in x.T])
        null_max = (draws - observed).max(axis=1)
        for i, name in enumerate(profiles):
            low, high = np.quantile(draws[:, i], [0.025, 0.975])
            rows.append(dict(profile=name, benchmark=benchmark, block=block,
                             annual_log_gap=observed[i], low=low, high=high,
                             p_family=(1 + (null_max >= observed[i]).sum()) / (samples + 1)))
    return pd.DataFrame(rows)


def estimate_factor_risk(curves: pd.DataFrame, tr: pd.DataFrame) -> pd.DataFrame:
    """Diagnostic regressions on excess daily fund returns with HAC(21) errors."""
    r = curves.pct_change(fill_method=None).iloc[1:]
    etf = tr.pct_change(fill_method=None).reindex(r.index)
    rf = etf["BIL"]
    rows = []
    for cols in (["SPY"], ["SPY", "QQQ", "GLD", "IEF"]):
        factors = etf[cols].subtract(rf, axis=0)
        x = np.column_stack([np.ones(len(r)), factors.to_numpy()])
        inv = np.linalg.inv(x.T @ x)
        for name in ACTIVE + CONTROLS + EXPLORATORY:
            y = (r[name] - rf).to_numpy()
            coeff = np.linalg.lstsq(x, y, rcond=None)[0]
            z = x * (y - x @ coeff)[:, None]
            cov = z.T @ z
            for k in range(1, 22):
                cross = z[k:].T @ z[:-k]
                cov += (1 - k / 22) * (cross + cross.T)
            se = np.sqrt(max(0, (inv @ cov @ inv)[0, 0]))
            rows.append(dict(profile=name, factors="+".join(cols),
                             intercept_pa=coeff[0] * 252,
                             intercept_t=coeff[0] / se if se else np.nan,
                             **dict(zip(cols, coeff[1:]))))
    return pd.DataFrame(rows)


def timing_tests(close, tr, books):
    """One change at a time. The retrospective mean mix is not deployable."""
    rows = []
    for name in ACTIVE + CONTROLS + EXPLORATORY:
        w = books[name].iloc[1:, 3:].mean()
        matched = (w / w.sum()).to_dict()
        for check, kwargs in [
            ("original", {}), ("no_gold", {"no_gold": True}),
            ("wednesday", {"weekday": 2}), ("friday", {"weekday": 4}),
            ("ma150", {"lookback": 150}), ("ma250", {"lookback": 250}),
            ("stress25", {"stress": 0.25}), ("stress35", {"stress": 0.35}),
            ("lag2", {"lag": 2}), ("ex_post_mix", {"static": matched}),
        ]:
            if name in EXPLORATORY and ("stress" in kwargs or "lookback" in kwargs):
                continue
            replay = replay_allocation(close, tr, name, **kwargs)
            for horizon in (0, 5, 10):
                d = replay.index[-1] - pd.DateOffset(years=horizon) if horizon else replay.index[0]
                rows.append(dict(profile=name, check=check, horizon=horizon,
                                 **mark_metrics(strict_window(replay, d).nav)))
    return pd.DataFrame(rows)


def run_study(prices: Path, out: Path, end: str = END) -> None:
    close, tr = ingest_prices(prices, end)
    out.mkdir(parents=True, exist_ok=True)
    metadata = {"end": end, "numpy": np.__version__, "pandas": pd.__version__,
                "sha256": {s: hashlib.sha256((prices / f"{s}.csv").read_bytes()).hexdigest()
                           for s in FUNDS}}
    (out / "inputs.json").write_text(json.dumps(metadata, indent=2) + "\n")
    metrics = []
    for cost in STRESSES:
        books = {name: replay_allocation(close, tr, name, cost_bps=cost)
                 for name in BASIC + ACTIVE + CONTROLS + EXPLORATORY}
        table = performance_table(books, cost)
        metrics.append(table)
        print(table.loc[table.window.isin(["5y", "10y"]),
                        ["profile", "window", "cost_bps", "cagr", "dd"]].to_string(index=False),
              flush=True)
        curves = pd.DataFrame({name: b.nav for name, b in books.items()})
        curves.to_csv(out / f"daily_{cost:g}.csv", index_label="date", float_format="%.12g")
        rolling_wins(books).to_csv(out / f"rolling_{cost:g}.csv", index=False)
        if cost != 5:
            continue
        base_books = books
        annual_statistics(curves).to_csv(out / "years.csv", index_label="year")
        common = curves.dropna()
        month_end = common.groupby(common.index.to_period("M")).last()
        monthly = month_end.pct_change(fill_method=None).iloc[1:-1]
        monthly["half_each"] = monthly[["SPY", "QQQ"]].mean(axis=1)
        monthly.to_csv(out / "monthly.csv", index_label="month")
        regime_statistics(monthly).to_csv(out / "months_by_market.csv", index=False)
        pd.concat([month_blocks(monthly, block) for block in (1, 3, 6, 12)]).to_csv(
            out / "bootstrap.csv", index=False)
        pd.concat([month_blocks(monthly, block, profiles=ACTIVE + CONTROLS)
                   for block in (1, 3, 6, 12)]).to_csv(out / "all_profiles.csv", index=False)
        pd.concat([month_blocks(monthly, block, profiles=ACTIVE + CONTROLS + EXPLORATORY)
                   for block in (1, 3, 6, 12)]).to_csv(out / "expanded.csv", index=False)
        estimate_factor_risk(common, tr).to_csv(out / "regressions.csv", index=False)
        for name in ACTIVE + CONTROLS + EXPLORATORY:
            books[name].to_csv(out / f"book_{name}.csv", index_label="date")
    pd.concat(metrics).to_csv(out / "performance.csv", index=False)
    timing_tests(close, tr, base_books).to_csv(out / "sensitivity.csv", index=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--end", default=END)
    args = parser.parse_args()
    if args.fetch:
        fetch_funds(args.prices, args.end)
    run_study(args.prices, args.out, args.end)
