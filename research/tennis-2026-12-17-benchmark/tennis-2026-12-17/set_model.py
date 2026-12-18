"""Reconstruct the ranking-points and remaining-sets algorithm from Commodus67.
Use the exact binomial probabilities that the described Monte Carlo approximates.
"""

import re
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit


def posterior(p, leading, five):
    lo = np.zeros_like(p)
    hi = np.ones_like(p)
    for step in range(45):
        q = (lo + hi) / 2
        m = np.where(five, 10 * q**3 - 15 * q**4 + 6 * q**5, 3 * q**2 - 2 * q**3)
        lo = np.where(m < p, q, lo)
        hi = np.where(m < p, hi, q)
    ahead = np.where(five, 1 - (1 - q) ** 3 * (1 + 3 * q), 1 - (1 - q) ** 2)
    behind = np.where(five, q**3 * (4 - 3 * q), q**2)
    return np.where(leading, ahead, behind)


def records(tour):
    suffix = "_wta" if tour == "wta" else ""
    df = pd.concat(
        [pd.read_csv(f"{year}{suffix}.csv", dtype=str) for year in range(2018, 2027)]
    )
    df = df.drop_duplicates(["tourney_id", "winner_id", "loser_id", "round", "score"])
    for r in df.itertuples():
        if r.best_of not in ("3", "5") or re.search("[A-Za-z/]", str(r.score)):
            continue
        if pd.isna(r.winner_rank_points) or pd.isna(r.loser_rank_points):
            continue
        w, l = float(r.winner_rank_points), float(r.loser_rank_points)
        if min(w, l) <= 0:
            continue
        sets = [(int(a), int(b)) for a, b in re.findall(r"(\d+)-(\d+)", str(r.score))]
        target = int(r.best_of) // 2 + 1
        if (
            not sets
            or sets[-1][0] <= sets[-1][1]
            or sum(a > b for a, b in sets) != target
            or len(sets) >= 2 * target
            or max(sets[0]) not in (6, 7)
            or any(a == b for a, b in sets)
        ):
            continue
        y = r.winner_name.casefold() < r.loser_name.casefold()
        a, b = (r.winner_name, r.loser_name) if y else (r.loser_name, r.winner_name)
        yield dict(
            tour=tour,
            day=r.tourney_date,
            a=a,
            b=b,
            y=int(y),
            five=target == 3,
            ratio=np.log(w / l) * (1 if y else -1),
            leader=(sets[0][0] > sets[0][1]) == y,
        )


def estimate(d):
    train = d[d.day < "20231216"]
    test = d[d.day >= "20240101"].copy()

    def prob(theta, x):
        power, shrink = theta
        return (1 - shrink) * expit(power * x) + shrink * 0.5

    def loss(theta):
        p = prob(theta, train.ratio)
        return -np.log(np.where(train.y, p, 1 - p)).mean()

    fit = minimize(loss, [1, 0.1], bounds=[(0.01, 5), (0, 0.95)])
    assert fit.success
    print(d.tour.iloc[0], len(train), len(test), "power, shrink", fit.x)
    test["pre"] = prob(fit.x, test.ratio)
    test["updated"] = posterior(test.pre.values, test.leader.values, test.five.values)
    return test


if __name__ == "__main__":
    assert np.allclose(
        posterior(np.array([0.5, 0.5]), [True, False], [False, True]), [0.75, 0.3125]
    )
    d = pd.concat([estimate(pd.DataFrame(records(t))) for t in ("atp", "wta")])
    for name, g in [("all", d), *d.groupby("tour")]:
        for k in ("pre", "leader", "updated"):
            print(
                name,
                k,
                len(g),
                sum((g[k] > 0.5) == g.y),
                ((g[k] > 0.5) == g.y).mean(),
                ((g[k] - g.y) ** 2).mean(),
            )
    d.to_csv("set_forecasts.csv", index=False)
