"""Chronological pre-match forecast. No exchange prices are used as features."""

import math, re
from collections import defaultdict, deque
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline


def build(tour):
    suffix = "_wta" if tour == "wta" else ""
    data = pd.concat(
        [pd.read_csv(f"{year}{suffix}.csv", dtype=str) for year in range(2015, 2027)],
        ignore_index=True,
    )
    data["day"] = pd.to_datetime(data.tourney_date, format="%Y%m%d")
    data = data[
        data.score.str.contains(r"^\d+-\d+", na=False)
        & ~data.score.str.contains(r"[A-Za-z/]", na=False)
        & data.surface.isin(["Hard", "Clay", "Grass"])
        & data.best_of.isin(["3", "5"])
    ]
    data = data.drop_duplicates(
        ["tourney_id", "winner_id", "loser_id", "round", "score"]
    )
    for col in data:
        if (
            col.endswith(
                (
                    "_rank",
                    "_age",
                    "_svpt",
                    "_1stWon",
                    "_2ndWon",
                    "_ace",
                    "_df",
                    "_1stIn",
                    "_bpSaved",
                    "_bpFaced",
                )
            )
            or col == "minutes"
        ):
            data[col] = pd.to_numeric(data[col], errors="coerce")
    order = "R128 R64 R32 R16 RR QF SF BR F".split()
    data["stage"] = data["round"].map({r: i for i, r in enumerate(order)})
    data = data.sort_values(["day", "stage"], kind="stable")
    elo = defaultdict(lambda: 1500.0)
    count = defaultdict(int)
    stats = defaultdict(deque)
    residuals = defaultdict(lambda: deque(maxlen=10))
    workload = defaultdict(deque)
    head = defaultdict(int)
    last = {}
    pending = deque()
    out = []
    prior = 0.64 if tour == "atp" else 0.58

    def observe(m):
        w, l, s = m.winner_id, m.loser_id, m.surface
        for surface in ("all", s):
            a, b = (w, surface), (l, surface)
            delta = 1 / (1 + 10 ** ((elo[a] - elo[b]) / 400))
            for key, sign in ((a, 1), (b, -1)):
                elo[key] += sign * delta * 250 / (5 + count[key]) ** 0.4
                count[key] += 1
                if surface == "all":
                    residuals[key[0]].append(sign * delta)
        head[w, l] += 1
        for name, k, o in [(w, "w_", "l_"), (l, "l_", "w_")]:
            last[name] = m.day
            workload[name].append((m.day, m.minutes if 0 < m.minutes < 800 else 100))
            sp, first, fwon, swon, aces, df, saved, faced = [
                getattr(m, k + c)
                for c in (
                    "svpt",
                    "1stIn",
                    "1stWon",
                    "2ndWon",
                    "ace",
                    "df",
                    "bpSaved",
                    "bpFaced",
                )
            ]
            rp, ofirst, osecond = [
                getattr(m, o + c) for c in ("svpt", "1stWon", "2ndWon")
            ]
            if (
                0 < first < sp
                and 0 <= fwon <= first
                and 0 <= swon <= sp - first
                and 0 <= ofirst + osecond <= rp
                and rp > 0
                and 0 <= aces <= sp
                and 0 <= df <= sp
                and 0 <= saved <= faced <= sp
            ):
                stats[name].append(
                    (
                        m.day,
                        np.array(
                            [
                                sp,
                                first,
                                fwon,
                                swon,
                                aces,
                                df,
                                rp,
                                rp - ofirst - osecond,
                                saved,
                                faced,
                            ],
                            float,
                        ),
                    )
                )

    def profile(i, day, s, rank, age):
        hist = stats[i]
        while hist and (day - hist[0][0]).days > 365:
            hist.popleft()
        while workload[i] and (day - workload[i][0][0]).days > 42:
            workload[i].popleft()
        sp, first, fw, sw, ace, df, rp, rw, save, face = sum(
            (v for _, v in hist), np.zeros(10)
        )
        return np.array(
            [
                -math.log(rank),
                elo[i, "all"],
                elo[i, s],
                (fw + sw + 200 * prior) / (sp + 200),
                (rw + 200 * (1 - prior)) / (rp + 200),
                (first + 126) / (sp + 200),
                (fw + 70) / (first + 100),
                (sw + 50) / (sp - first + 100),
                (ace + 12) / (sp + 200),
                (df + 8) / (sp + 200),
                (save + 18) / (face + 30),
                sum(residuals[i]) / (len(residuals[i]) + 3),
                sum(t for _, t in workload[i]),
                min(365, (day - last[i]).days) if i in last else 365,
                age if 14 < age < 60 else 26,
                math.log1p(count[i, "all"]),
            ]
        )

    for m in data.itertuples(index=False):
        # Date denotes the event, not the individual match. Freeze an entire draw.
        while pending and (m.day - pending[0].day).days >= 16:
            observe(pending.popleft())
        pending.append(m)
        if m.day.year < 2018 or not (m.winner_rank > 0 and m.loser_rank > 0):
            continue
        w, l = m.winner_id, m.loser_id
        left = m.winner_name.casefold() < m.loser_name.casefold()
        a, b = (m.winner_name, m.loser_name) if left else (m.loser_name, m.winner_name)
        sign = 1 if left else -1
        x = sign * (
            profile(w, m.day, m.surface, m.winner_rank, m.winner_age)
            - profile(l, m.day, m.surface, m.loser_rank, m.loser_age)
        )
        keys = "rank elo court serve return_pts first_in first_won second_won ace df bp_save form minutes absence age experience".split()
        row = dict(zip(keys, x))
        row["h2h"] = sign * (head[w, l] - head[l, w]) / (head[w, l] + head[l, w] + 3)
        row["bo5"] = int(m.best_of == "5") * row["elo"]
        row["blend"] = (row["elo"] + row["court"]) / 2
        out.append(
            dict(
                tour=tour,
                day=m.day,
                tournament=m.tourney_name,
                surface=m.surface,
                stage=m.round,
                a=a,
                b=b,
                y=int(left),
                **row,
            )
        )
    return pd.DataFrame(out)


blocks = {
    "rank": ["rank"],
    "elo": ["elo"],
    "surface": ["court"],
    "points": ["serve", "return_pts"],
    "detail": ["first_in", "first_won", "second_won", "ace", "df", "bp_save"],
    "recent": ["form", "minutes", "absence"],
    "other": ["age", "experience", "h2h", "bo5"],
}
all_features = sum(blocks.values(), [])
models = {
    "ranking": ["rank"],
    "overall": ["elo"],
    "surface50": ["blend"],
    "base": ["rank", "elo", "court"],
    "serve_return": ["rank", "elo", "court", "serve", "return_pts"],
    "full": all_features,
}
models.update(
    {
        "drop_" + n: [f for f in all_features if f not in block]
        for n, block in blocks.items()
    }
)


def fit(d):
    train = d[d.day < "2023-12-16"]
    test = d[d.day.dt.year >= 2024].copy()
    assert train.day.max() + pd.Timedelta(days=16) <= test.day.min()
    for name, cols in models.items():
        model = make_pipeline(
            StandardScaler(with_mean=False),
            LogisticRegression(C=1, fit_intercept=False, max_iter=1000),
        )
        model.fit(train[cols], train.y)
        test[name] = model.predict_proba(test[cols])[:, 1]
        assert np.allclose(test[name] + model.predict_proba(-test[cols])[:, 1], 1)
    print(d.tour.iloc[0], len(train), len(test))
    return test


if __name__ == "__main__":
    data = pd.concat([build(t) for t in ("atp", "wta")], ignore_index=True)
    print(data.groupby(["tour", data.day.dt.year]).size())
    data.to_csv("features.csv", index=False)
    pd.concat([fit(d) for _, d in data.groupby("tour")]).to_csv(
        "predictions.csv", index=False
    )
