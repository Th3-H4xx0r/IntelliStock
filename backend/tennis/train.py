"""Fitting and sealing model artifacts.

    python -m tennis.train reference --raw DIR [--year 2026] [--save]
    python -m tennis.train candidate --raw DIR [--save]
    python -m tennis.train list
    python -m tennis.train promote MODEL_ID [--confirm] [--override REASON]

The reference artifact is the benchmark recipe fitted on labels released by
1 January of the year. A candidate is the same weights with a confidence
scale per tier, and carries its own held-out evaluation. Saving stores a
candidate; only `promote --confirm`, run by a person, changes what forecasts.

Held-out discipline: the scale is fitted on walk-forward scores for 2015-2023
whose results were released by 1 January 2024, judged on 2024-2025, and 2026
is never read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date

import numpy as np

from tennis import archive
from tennis.history import FEATURES
from tennis.model import TEMPERATURE_RANGE, fit, validate_artifact, walk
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


CALIBRATE = (2015, 2023)
SELECT = (2024, 2025)
TIERS = ("main", "aux")


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-12, 1 - 1e-12)
    return np.log(p / (1 - p))


def _losses(z, y):
    return np.logaddexp(0, -np.where(y == 1, z, -z))


def temperature(p, y) -> float:
    """The scale on the log-odds of p that minimises log loss against y."""
    from scipy.optimize import minimize_scalar

    y = np.asarray(y)
    if len(y) == 0 or y.min() == y.max():
        return 1.0
    z = _logit(p)
    return float(minimize_scalar(lambda t: _losses(t * z, y).mean(), bounds=TEMPERATURE_RANGE,
                                 method="bounded", options={"xatol": 1e-6}).x)


def _tier_temperatures(scores, days, y, tiers, first, released_by, lag) -> dict:
    """One scale per tier from walk-forward scores of first.. whose labels were out by released_by."""
    use = (days >= date(first, 1, 1).toordinal()) & (days + lag <= released_by) & (y >= 0)
    return {tier: temperature(scores[use & (tiers == tier)], y[use & (tiers == tier)]) for tier in TIERS}


def _measure(z, y) -> dict:
    return {"accuracy": float(((z > 0) == (y == 1)).mean()), "log_loss": float(_losses(z, y).mean()),
            "brier": float(((1 / (1 + np.exp(-z)) - y) ** 2).mean())}


def held_out(days, x, y, tiers, lag: int) -> dict:
    """Test the per-tier confidence scale on years it never saw.

    Every score is walk-forward (refit each 1 January on released labels). The
    scale is fitted on CALIBRATE and judged on SELECT. It passes only if the
    main tour's log loss falls by more than resampling noise and the lower
    tiers are not made worse by more than noise.
    """
    days, y, tiers = np.asarray(days), np.asarray(y), np.asarray(tiers)
    first = int(days.searchsorted(date(CALIBRATE[0], 1, 1).toordinal()))
    stop = int(days.searchsorted(date(SELECT[1] + 1, 1, 1).toordinal()))
    scores, folds = walk(days[:stop], x[:stop], y[:stop], lag, CALIBRATE[0], SELECT[1])
    d, labels, tier, p = days[first:stop], y[first:stop], tiers[first:stop], scores[:, 0]
    cutoff = date(SELECT[0], 1, 1).toordinal()
    scale = _tier_temperatures(p, d, labels, tier, CALIBRATE[0], cutoff, lag)
    fold = next(f for f in folds if f["year"] == SELECT[0])
    rng = np.random.default_rng(0)
    select, reasons = {}, []
    for name in TIERS:
        rows = (d >= cutoff) & (labels >= 0) & (tier == name)
        z, won = _logit(p[rows]), labels[rows]
        change = _losses(scale[name] * z, won) - _losses(z, won)
        draws = change[rng.integers(0, len(change), (1000, len(change)))].mean(axis=1) if len(change) else [0.0]
        lo, hi = (float(v) for v in np.percentile(draws, [2.5, 97.5]))
        select[name] = {"n": int(rows.sum()), "reference": _measure(z, won),
                        "candidate": _measure(scale[name] * z, won),
                        "log_loss_change": float(change.mean()) if len(change) else 0.0,
                        "log_loss_change_ci": [lo, hi]}
    if not select["main"]["log_loss_change_ci"][1] < 0:
        reasons.append("main tour log loss did not fall by more than resampling noise")
    if select["aux"]["log_loss_change_ci"][0] > 0:
        reasons.append("lower tiers got worse by more than resampling noise")
    return {
        "windows": {"fit_until": date(SELECT[0], 1, 1).isoformat(), "calibrate": list(CALIBRATE),
                    "select": list(SELECT)},
        "fit": {"trained_on": fold["train"], "latest_training_event": fold["latest_training_event"]},
        "temperature": scale, "select": select,
        "verdict": "fail" if reasons else "pass", "reasons": reasons,
    }


def _replayed(raw_dir, tour, year, lag):
    meta, labels, totals, _ = archive.fixtures(raw_dir, tour, end=year - 1)
    x, _ = replay(tour, meta, labels, totals, lag,
                  archive.rankings(raw_dir, tour, int(meta.day.max()) - 10),
                  archive.birthdates(raw_dir, tour))
    use = np.isfinite(x[:, 0])
    return meta.day.to_numpy()[use], x[use], labels[use], meta.tier.to_numpy()[use]


def candidate_artifact(raw_dir, year: int = 2026, lag: int = 28) -> dict:
    """The reference weights for the year plus a per-tier scale, with its held-out evaluation.

    The evaluated scale stops at 2023. The served scale is the same recipe
    rolled forward: walk-forward scores from 2015 whose labels were out by
    1 January of the year.
    """
    base = reference_artifact(raw_dir, year, lag)
    cutoff = date(year, 1, 1).toordinal()
    evaluation, verdicts = {}, []
    for tour, entry in base["tours"].items():
        days, x, y, tiers = _replayed(raw_dir, tour, year, lag)
        evaluation[tour] = held_out(days, x, y, tiers, lag)
        verdicts.append(evaluation[tour]["verdict"])
        first = int(days.searchsorted(date(CALIBRATE[0], 1, 1).toordinal()))
        scores, _ = walk(days, x, y, lag, CALIBRATE[0], year - 1)
        entry["temperature"] = _tier_temperatures(scores[:, 0], days[first:], y[first:], tiers[first:],
                                                  CALIBRATE[0], cutoff, lag)
    evaluation["verdict"] = "pass" if set(verdicts) == {"pass"} else "fail"
    return seal({**base, "id": f"temp18-{year}", "kind": "temperature", "parent": base["id"],
                 "evaluation": evaluation})


def promote(repo, model_id: str, confirm: bool, now: str, override: str | None = None) -> bool:
    """Make a stored model the one that forecasts. Only ever run by a person.

    Earlier forecasts keep the model id they were issued with. A model other
    than the reference needs a passing held-out evaluation, or a stated reason.
    """
    doc = repo.model(model_id)
    if doc is None:
        raise ValueError(f"no such model: {model_id}")
    validate_artifact(doc)
    verdict = (doc.get("evaluation") or {}).get("verdict")
    if doc.get("kind") != "reference" and verdict != "pass" and not override:
        raise ValueError(f"{model_id} did not pass its held-out evaluation (verdict: {verdict}); "
                         "promote it only with --override and a reason")
    if not confirm:
        current = repo.champion()
        print(f"Would promote {model_id} (now: {current['id'] if current else 'none'}). "
              "Nothing changed. Run again with --confirm to do it.")
        return False
    repo.set_champion(model_id, now, note=override)
    return True


def reference_artifact(raw_dir, year: int = 2026, lag: int = 28, tours=("atp", "wta")) -> dict:
    archive.verify(raw_dir)
    cutoff = date(year, 1, 1).toordinal()
    fitted = {}
    for tour in tours:
        days, x, labels, _ = _replayed(raw_dir, tour, year, lag)
        weights, rank_weight, n = fit_as_of(days, x, labels, lag, cutoff)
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
    cand = sub.add_parser("candidate", help="fit and evaluate the per-tier confidence scale")
    cand.add_argument("--raw", required=True)
    cand.add_argument("--year", type=int, default=2026)
    cand.add_argument("--save", action="store_true", help="store it as a candidate")
    sub.add_parser("list", help="stored models and the one that forecasts")
    pro = sub.add_parser("promote", help="make a stored model the one that forecasts")
    pro.add_argument("model_id")
    pro.add_argument("--confirm", action="store_true")
    pro.add_argument("--override", help="reason for promoting a model that did not pass")
    args = parser.parse_args(argv)
    if args.command in ("list", "promote"):
        from datetime import datetime, timezone

        from tennis.repository import Repository
        repo = Repository()
        if args.command == "promote":
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            print("promoted" if promote(repo, args.model_id, args.confirm, now, args.override) else "not promoted")
        else:
            champion = repo.champion()
            for doc in repo.models():
                print(json.dumps({"id": doc["id"], "kind": doc.get("kind"), "cutoff": doc.get("cutoff"),
                                  "verdict": (doc.get("evaluation") or {}).get("verdict"),
                                  "forecasting": bool(champion and champion["id"] == doc["id"])}))
        return 0
    doc = (candidate_artifact if args.command == "candidate" else reference_artifact)(args.raw, args.year)
    validate_artifact(doc)
    if args.save:
        from tennis.repository import Repository
        Repository().save_model(doc)
    print(json.dumps({k: v for k, v in doc.items() if k != "tours"}
                     | {"trained_on": {t: v["trained_on"] for t, v in doc["tours"].items()},
                        "temperature": {t: v.get("temperature") for t, v in doc["tours"].items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
