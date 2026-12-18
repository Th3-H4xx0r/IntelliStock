"""Fitting and sealing model artifacts.

    python -m tennis.train reference --raw DIR [--year 2026] [--save]

The reference artifact is the benchmark recipe fitted on labels released by
1 January of the year. It is a candidate: nothing here promotes a model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date

import numpy as np

from tennis import archive
from tennis.history import FEATURES
from tennis.model import fit, validate_artifact
from tennis.timeline import replay


def fit_as_of(days, x, y, lag: int, cutoff_day: int):
    """(weights, ranking-only weight, rows used), from labels released by cutoff_day.

    days must be sorted. A label is released lag days after its event day; the
    slice is cut on dates alone, before any label is examined.
    """
    days = np.asarray(days)
    if (np.diff(days) < 0).any():
        raise ValueError("days must be sorted")
    limit = int(days.searchsorted(cutoff_day - lag, side="right"))
    labels = np.asarray(y[:limit])
    mask = labels >= 0
    train = np.asarray(x[:limit])[mask]
    return fit(train, labels[mask]), float(fit(train[:, :1], labels[mask])[0]), int(mask.sum())


def seal(doc: dict) -> dict:
    """Add the checksum of everything else in the document."""
    body = {k: v for k, v in doc.items() if k != "sha256"}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return {**body, "sha256": digest}


def reference_artifact(raw_dir, year: int = 2026, lag: int = 28, tours=("atp", "wta")) -> dict:
    archive.verify(raw_dir)
    cutoff = date(year, 1, 1).toordinal()
    fitted = {}
    for tour in tours:
        meta, labels, totals, _ = archive.fixtures(raw_dir, tour, end=year - 1)
        x, _ = replay(tour, meta, labels, totals, lag,
                      archive.rankings(raw_dir, tour, int(meta.day.max()) - 10),
                      archive.birthdates(raw_dir, tour))
        use = np.isfinite(x[:, 0])
        days = meta.day.to_numpy()[use]
        weights, rank_weight, n = fit_as_of(days, x[use], labels[use], lag, cutoff)
        last = days[: int(days.searchsorted(cutoff - lag, side="right"))][-1]
        fitted[tour] = {"weights": [float(w) for w in weights], "rank_weight": rank_weight,
                        "trained_on": n,
                        "latest_training_day": date.fromordinal(int(last)).isoformat()}
    return seal({
        "id": f"ref18-{year}", "kind": "reference", "features": list(FEATURES), "lag": lag,
        "cutoff": date(year, 1, 1).isoformat(), "tours": fitted,
        "manifest_sha256": hashlib.sha256(archive.MANIFEST.read_bytes()).hexdigest(),
        "status": "candidate"})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tennis.train")
    sub = parser.add_subparsers(dest="command", required=True)
    ref = sub.add_parser("reference", help="fit the reference model for a year")
    ref.add_argument("--raw", required=True)
    ref.add_argument("--year", type=int, default=2026)
    ref.add_argument("--save", action="store_true", help="store it as a candidate")
    args = parser.parse_args(argv)
    doc = reference_artifact(args.raw, args.year)
    validate_artifact(doc)
    if args.save:
        from tennis.repository import Repository
        Repository().save_model(doc)
    print(json.dumps({k: v for k, v in doc.items() if k != "tours"}
                     | {"trained_on": {t: v["trained_on"] for t, v in doc["tours"].items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
