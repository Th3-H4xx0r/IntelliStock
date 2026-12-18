"""Historical replay of the reference model over the pinned archive.

    python -m tennis.replay --raw DIR --out DIR [--lag 28] [--tour both]

Writes ledger.csv.gz (one row per forecast, graded or not) and summary.json.
This is a guarded retrospective replay: event dates are tournament starts, and
later-round pairs are conditioned on having happened. It measures the model
given a known pair; it is not a record of forecasts issued at the time.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from tennis import archive, metrics
from tennis.history import ordinal
from tennis.model import walk
from tennis.timeline import replay

FIRST_TEST_DAY = ordinal(20000101)
RULES = ("model", "ranking", "elo", "frozen")


@dataclass
class Run:
    meta: pd.DataFrame      # forecastable rows only, in replay order
    x: np.ndarray           # their 18 features
    y: np.ndarray           # 1 A won, 0 B won, -1 ungraded
    audit: np.ndarray       # rank day, last released day, min usable box scores
    scores: np.ndarray      # test rows only: model, ranking, elo, frozen
    folds: list
    flow: dict


def run_tour(raw_dir, tour: str, lag: int = 28, stop_year: int = 2025) -> Run:
    meta, labels, totals, flow = archive.fixtures(raw_dir, tour, end=stop_year)
    x, audit = replay(
        tour, meta, labels, totals, lag,
        archive.rankings(raw_dir, tour, int(meta.day.max()) - 10),
        archive.birthdates(raw_dir, tour))
    use = np.isfinite(x[:, 0])
    kept = meta[use].reset_index(drop=True)
    scores, folds = walk(kept.day.to_numpy(), x[use], labels[use], lag, stop_year=stop_year)
    return Run(kept, x[use], labels[use], audit[use], scores, folds, flow)


def ledger(tour: str, run: Run) -> pd.DataFrame:
    """One row per test-period forecast, probabilities for A, dates as ISO strings."""
    test = (run.meta.day >= FIRST_TEST_DAY).to_numpy()
    z = run.meta[test].reset_index(drop=True)
    z["tour"] = tour
    z[["rank_date", "last_result", "min_box"]] = run.audit[test]
    z[list(RULES)] = run.scores
    z["y"] = run.y[test]
    for column in ("day", "rank_date", "last_result"):
        z[column] = z[column].map(
            {v: date.fromordinal(int(v)).isoformat() for v in z[column].unique()})
    return z


def _block(g: pd.DataFrame) -> dict:
    y = g.y.to_numpy()
    model = g.model.to_numpy()
    out = {rule: metrics.score(g[rule].to_numpy(), y) for rule in RULES}
    out["thresholds"] = metrics.thresholds(
        model, y, {"ranking": g.ranking.to_numpy(), "elo": g.elo.to_numpy()})
    out["bands"] = metrics.bands(model, y)
    out["calibration"] = metrics.calibration_slope(model, y)
    return out


def summarise(ledger_frame: pd.DataFrame) -> dict:
    """Headline measures on graded rows, by tour and tier. Never pooled silently."""
    g = ledger_frame[ledger_frame.y >= 0]
    out = {"forecasts": len(ledger_frame), "graded": len(g), "all": _block(g)}
    for (tour, tier), part in g.groupby(["tour", "tier"]):
        out[f"{tour}/{tier}"] = _block(part)
    for tier, part in g.groupby("tier"):
        out[tier] = _block(part)
    recent = g[(g.tier == "main") & (g.day >= "2024-01-01")]
    out["main_2024_2025"] = _block(recent)
    return out


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--raw", required=True, help="directory holding the pinned archive files")
    parser.add_argument("--out", required=True, help="new or empty directory for results")
    parser.add_argument("--lag", type=int, default=28)
    parser.add_argument("--tour", choices=("atp", "wta", "both"), default="both")
    parser.add_argument("--save", action="store_true",
                        help="also store the summary so the dashboard can show it")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if (out / "ledger.csv.gz").exists():
        raise SystemExit(f"{out} already holds a ledger; choose a clean directory")
    archive.verify(args.raw)
    out.mkdir(parents=True, exist_ok=True)
    tours = ("atp", "wta") if args.tour == "both" else (args.tour,)
    frame = pd.concat([ledger(t, run_tour(args.raw, t, args.lag)) for t in tours], ignore_index=True)
    frame.to_csv(out / "ledger.csv.gz", index=False, float_format="%.12g")
    summary = summarise(frame)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    if args.save:
        from datetime import datetime, timezone

        from tennis.repository import Repository
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        Repository().save_run({"id": f"replay:{args.lag}:{at}", "kind": "replay", "lag": args.lag,
                               "tours": list(tours), "created_at": at, "summary": summary,
                               "archive_revision": archive.REVISION})
    top = summary["all"]["model"]
    print(f"graded {top['n']} correct {top['correct']} accuracy {top['accuracy']:.4f}")


if __name__ == "__main__":
    main()
