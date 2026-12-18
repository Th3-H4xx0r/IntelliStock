"""How much does the first set tell us? A set-level stand-in for in-play forecasting.

    cd backend && PYTHONPATH=. python ../docs/superpowers/research/2026-12-17-tennis-inplay/first_set.py RAW_DIR

Uses only the pinned archive (final set scores, no point data). For main-tour
matches it compares, on 2024-2025:
  pre-match   the walk-forward 18-input model before play
  leader      "whoever won the first set wins"
  updated     the pre-match log-odds plus a first-set term, fitted on 2015-2023
The update is fitted on years before the test years. Research only.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from tennis import metrics
from tennis.history import ordinal
from tennis.replay import run_tour

FIRST = re.compile(r"^(\d+)-(\d+)")


def first_sets(raw_dir, tour):
    """{(day, a, b): +1 if A won the first set, -1 if B did} for main-tour matches."""
    out = {}
    for year in range(2014, 2026):
        m = pd.read_csv(Path(raw_dir) / f"{tour}_matches_{year}.csv",
                        usecols=["tourney_date", "winner_id", "loser_id", "score"])
        for day, w, l, score in zip(m.tourney_date, m.winner_id, m.loser_id, m.score):
            hit = FIRST.match(str(score))
            if not hit or hit[1] == hit[2]:
                continue
            leader = w if int(hit[1]) > int(hit[2]) else l
            out[(ordinal(day), min(w, l), max(w, l))] = 1 if leader == min(w, l) else -1
    return out


def logit(p):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return np.log(p / (1 - p))


def study(raw_dir, tour):
    run = run_tour(raw_dir, tour)
    test = (run.meta.day >= date(2000, 1, 1).toordinal()).to_numpy()
    meta, y, p = run.meta[test].reset_index(drop=True), run.y[test], run.scores[:, 0]
    sets = first_sets(raw_dir, tour)
    s = np.array([sets.get(k, 0) for k in zip(meta.day, meta.a, meta.b)])
    keep = (meta.tier == "main").to_numpy() & (y >= 0) & (s != 0)
    day, y, p, s, bo5 = meta.day.to_numpy()[keep], y[keep], p[keep], s[keep], (meta.best_of == 5).to_numpy()[keep]
    fit = (day >= date(2015, 1, 1).toordinal()) & (day < date(2024, 1, 1).toordinal() - 28)
    held = day >= date(2024, 1, 1).toordinal()
    cols = np.column_stack([logit(p), s, s * bo5])
    model = LogisticRegression(C=1e6, fit_intercept=False).fit(cols[fit], y[fit])
    updated = model.predict_proba(cols[held])[:, 1]
    rate = float((s[fit] == np.where(y[fit] == 1, 1, -1)).mean())
    leader = np.where(s[held] == 1, rate, 1 - rate)
    return {
        "fit_matches": int(fit.sum()), "test_matches": int(held.sum()),
        "leader_win_rate_fit_years": rate,
        "coefficients": dict(zip(["prematch_log_odds", "first_set", "first_set_best_of_5"], map(float, model.coef_[0]))),
        "pre_match": metrics.score(p[held], y[held]),
        "leader": metrics.score(leader, y[held]),
        "updated": metrics.score(updated, y[held]),
        "favourite_lost_first_set": {
            "matches": int(((p[held] > 0.5) != (s[held] == 1)).sum()),
            "favourite_still_won": float((((p[held] > 0.5) == (y[held] == 1))[(p[held] > 0.5) != (s[held] == 1)]).mean()),
            "updated_accuracy": float((((updated > 0.5) == (y[held] == 1))[(p[held] > 0.5) != (s[held] == 1)]).mean()),
        },
    }


if __name__ == "__main__":
    print(json.dumps({tour: study(sys.argv[1], tour) for tour in ("atp", "wta")}, indent=1))
