"""Research only. python3 after_set_one.py [cache-directory] writes forecasts in cwd.

Data credit: Jeff Sackmann / Tennis Abstract, archived by micahp, CC BY-NC-SA 4.0.
https://github.com/micahp/tennis-point-by-point-archive
https://creativecommons.org/licenses/by-nc-sa/4.0/
Derived data here retain that license. Reads public history only, no trading.
"""

import math
import re
import sys
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
import pandas as pd
import requests
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

BASE = (
    "https://raw.githubusercontent.com/micahp/tennis-point-by-point-archive/"
    "83733587353df8a41f2fd4f516147d5aa83f5a8d/"
)
CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("slam_cache")
CACHE.mkdir(parents=True, exist_ok=True)
EVENTS = [
    (year, slam)
    for year in range(2015, 2025)
    for slam in ("usopen", "wimbledon")
    if (year, slam) != (2020, "wimbledon")
]
HISTORY = range(2011, 2025)
STATS = ["Ace", "DoubleFault", "UnfErr", "BreakPoint"]
POINTS = ["match_id", "SetNo", "SetWinner", "PointWinner", "PointServer", "GameWinner"]
POINTS += [f"P{i}{k}" for i in [1, 2] for k in STATS + ["GamesWon"]]


def fetch(name):
    dest = CACHE / Path(name).name
    if not dest.exists():
        r = requests.get(BASE + name, timeout=90)
        r.raise_for_status()
        dest.write_bytes(r.content)


def key(name):
    return re.sub("[^a-z]", "", unicodedata.normalize("NFKD", name).lower())


def history(tour):
    """Freeze ratings before each Slam, with a 14-day publication lag on tourney dates."""
    cols = [
        "tourney_name",
        "tourney_level",
        "tourney_date",
        "match_num",
        "winner_name",
        "loser_name",
        "winner_id",
        "loser_id",
        "winner_rank",
        "loser_rank",
        "score",
    ]
    df = pd.concat(
        [pd.read_csv(CACHE / f"{tour}_matches_{y}.csv", usecols=cols) for y in HISTORY],
        ignore_index=True,
    )
    df["day"] = pd.to_datetime(df.tourney_date, format="%Y%m%d")
    df = df[
        df.score.str.match(r"^\d+-\d+", na=False)
        & ~df.score.str.contains(r"RET|DEF|W/O|ABD", case=False, na=False)
    ]
    df = df.sort_values(["day", "match_num"], kind="stable")
    ratings = defaultdict(lambda: 1500.0)
    lookup = {}
    it = iter(df.itertuples())
    row = next(it)
    for day, slam in df[df.tourney_level == "G"].groupby("day"):
        label = key(slam.iloc[0].tourney_name)
        if (day.year, label) not in EVENTS:
            continue
        while row is not None and row.day + pd.Timedelta(days=14) < day:
            w, l = row.winner_id, row.loser_id
            change = 32 / (1 + 10 ** ((ratings[w] - ratings[l]) / 400))
            ratings[w] += change
            ratings[l] -= change
            row = next(it, None)
        for m in slam.itertuples():
            w, l = key(m.winner_name), key(m.loser_name)
            players = {
                w: (ratings[m.winner_id], m.winner_rank),
                l: (ratings[m.loser_id], m.loser_rank),
            }
            ix = (day.year, label, frozenset(players))
            assert ix not in lookup
            lookup[ix] = (players, w, m.score.split()[0].split("(")[0])
    return lookup


def examples():
    tables = {t: history(t) for t in ("atp", "wta")}
    for yr, event in EVENTS:
        stub = f"{yr}-{event}"
        matches = pd.read_csv(CACHE / f"{stub}-matches.csv").set_index("match_id")
        points = pd.read_csv(CACHE / f"{stub}-points.csv", usecols=POINTS)
        for mid, match in points.groupby("match_id", sort=False):
            m = matches.loc[mid]
            tour = "atp" if int(m.match_num) // 1000 == 1 else "wta"
            names = {1: m.player1, 2: m.player2}
            ids = {i: key(str(n)) for i, n in names.items()}
            record = tables[tour].get((yr, event, frozenset(ids.values())))
            if record is None:
                continue
            players, winner, opening = record
            # Outcome and source checks only. All in-play predictors below use set 1.
            sets = match[match.SetWinner.isin([1, 2])]
            target = 3 if tour == "atp" else 2
            if sets.empty or not (
                sets.SetNo.tolist() == list(range(1, len(sets) + 1))
                and (sets.SetWinner == sets.SetWinner.iloc[-1]).sum() == target
                and ids[sets.SetWinner.iloc[-1]] == winner
            ):
                continue
            first = match[(match.SetNo == 1) & match.PointWinner.isin([1, 2])]
            if first.empty or not first.PointServer.isin([1, 2]).all():
                continue
            last = first.iloc[-1]
            if last.SetWinner not in [1, 2] or last.SetWinner != last.PointWinner:
                continue
            a = int(last.SetWinner)
            b = 3 - a
            games = {i: int(last[f"P{i}GamesWon"]) for i in [1, 2]}
            if games[a] <= games[b] or any(
                (first.GameWinner == i).sum() != games[i] for i in [1, 2]
            ):
                continue
            final_winner = a if ids[a] == winner else b
            if opening != f"{games[final_winner]}-{games[3-final_winner]}":
                continue
            ea, ra = players[ids[a]]
            eb, rb = players[ids[b]]
            if not (ra > 0 and rb > 0):
                continue
            server = first.PointServer.to_numpy()
            won = first.PointWinner.to_numpy()
            if min((server == i).sum() for i in [1, 2]) < 8:
                continue
            serves = {i: (won[server == i] == i).mean() for i in [1, 2]}
            differences = {
                k: first[f"P{a}{k}"].sum() - first[f"P{b}{k}"].sum() for k in STATS
            }
            yield dict(
                match_id=mid,
                year=yr,
                tour=tour,
                event=event,
                leader=names[a],
                trailer=names[b],
                leader_won=int(ids[a] == winner),
                margin=games[a] - games[b],
                elo_gap=ea - eb,
                log_rank=math.log(rb / ra),
                serve_gap=serves[a] - serves[b],
                recent=(won[-10:] == a).mean(),
                **differences,
            )


def evaluate(data):
    score = ["margin"]
    skill = score + ["elo_gap", "log_rank"]
    models = {
        "score": score,
        "skill": skill,
        "serve": skill + ["serve_gap"],
        "full": skill + ["serve_gap", "recent"] + STATS,
    }
    tests = []
    for tour, rows in data.groupby("tour"):
        train, test = rows[rows.year < 2022], rows[rows.year >= 2022].copy()
        print(tour, "train", len(train), "test", len(test))
        test["leader_only"] = train.leader_won.mean()
        for name, features in models.items():
            clf = make_pipeline(
                StandardScaler(), LogisticRegression(C=0.1, max_iter=1000)
            )
            clf.fit(train[features], train.leader_won)
            test[name] = clf.predict_proba(test[features])[:, 1]
        tests.append(test)
    out = pd.concat(tests).sort_values("match_id")
    assert out.match_id.is_unique
    out.to_csv("after_set_one_predictions.csv", index=False, float_format="%.8f")
    for group, d in [("all", out), *out.groupby("tour"), *out.groupby("year")]:
        print(group, "n", len(d), "correct, accuracy, Brier, log loss")
        y = d.leader_won.to_numpy()
        for model in ["leader_only", *models]:
            p = d[model].to_numpy()
            hit = (p >= 0.5) == y
            loss = -np.log(np.where(y, p, 1 - p))
            print(
                model,
                hit.sum(),
                "%.4f %.5f %.5f" % (hit.mean(), ((p - y) ** 2).mean(), loss.mean()),
            )
    for a, b in [
        ("skill", "score"),
        ("serve", "skill"),
        ("full", "skill"),
        ("full", "leader_only"),
    ]:
        delta = (out[a] - out.leader_won) ** 2 - (out[b] - out.leader_won) ** 2
        print(
            a,
            "minus",
            b,
            "Brier by year and event",
            delta.groupby([out.year, out.event]).mean().round(5).tolist(),
        )


if __name__ == "__main__":
    files = [
        f"slam_pointbypoint/{y}-{s}-{k}.csv"
        for y, s in EVENTS
        for k in ["matches", "points"]
    ]
    files += [
        f"{tour}/{tour}_matches_{y}.csv" for tour in ("atp", "wta") for y in HISTORY
    ]
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(fetch, files))
    evaluate(pd.DataFrame(examples()))
