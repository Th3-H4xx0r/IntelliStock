"""Read locked forecasts and attach grades. All probabilities refer to the lower player ID."""

from history import *
import json

OUT = Path("results")
OUT.mkdir(exist_ok=True)


def assemble(tour):
    path = Path(tour + "28")
    m = pd.read_csv(path / "meta.csv")
    test = m.day >= ordinal(20000101)
    z = m[test].reset_index(drop=True)
    z["tour"] = tour
    z[["rank_date", "last_result", "min_box"]] = np.load(path / "audit.npy")[test]
    z[["model", "ranking", "elo", "frozen"]] = np.load(path / "forecasts.npy")
    assert (z.day - z.rank_date).between(10, 35).all() and (
        z.day - z.last_result >= 28
    ).all()
    alt = Path(tour + "16")
    assert pd.read_csv(alt / "meta.csv").equals(m)
    z["lag16"] = np.load(alt / "forecasts.npy")[:, 0]
    assert (z.day - np.load(alt / "audit.npy")[test, 1] >= 16).all()
    z["y"] = np.load(path / "labels.npy")[test]
    assert np.array_equal(z.y, np.load(alt / "labels.npy")[test])
    for c in ["day", "rank_date", "last_result"]:
        z[c] = z[c].map(
            {v: date.fromordinal(int(v)).isoformat() for v in z[c].unique()}
        )
    return z


def intervals(g):
    # Resample whole calendar quarters across both tours, keeping pairs intact.
    v = g[["y", "model", "ranking"]].copy()
    v["n"] = 1
    v["hits"] = ((g.model > 0.5) == g.y).astype(int)
    v["gain"] = v.hits - ((g.ranking > 0.5) == g.y).astype(int)
    v["brier_delta"] = (g.model - g.y) ** 2 - (g.ranking - g.y) ** 2
    blocks = v.groupby(g.quarter)[["n", "hits", "gain", "brier_delta"]].sum().values
    rng = np.random.default_rng(20261217)
    samples = (
        rng.multinomial(len(blocks), np.ones(len(blocks)) / len(blocks), size=5000)
        @ blocks
    )
    return np.percentile(
        samples[:, 1:] / samples[:, 0, None], [2.5, 97.5], axis=0
    ).T.flatten()


def summary(label, g, key="model", den=None, ci=False):
    p = g[key].to_numpy()
    y = g.y.to_numpy()
    hit = (p > 0.5) == y
    conf = np.maximum(p, 1 - p)
    fav = (g.ranking.to_numpy() > 0.5) == y
    loss = -np.log(np.clip(np.where(y, p, 1 - p), 1e-15, 1))
    row = dict(
        sample=label,
        rule=key,
        n=len(g),
        correct=hit.sum(),
        wrong=(~hit).sum(),
        accuracy=hit.mean(),
        mean_confidence=conf.mean(),
        brier=np.mean((p - y) ** 2),
        log_loss=loss.mean(),
        rank_accuracy=fav.mean(),
        corrected=(hit & ~fav).sum(),
        lost=(~hit & fav).sum(),
        coverage=len(g) / (len(g) if den is None else den),
    )
    if ci:
        row.update(
            dict(
                zip(
                    "lower upper gain_lower gain_upper brier_delta_lower brier_delta_upper".split(),
                    intervals(g),
                )
            )
        )
    return row


def tables(d):
    d = d.copy()
    day = pd.to_datetime(d.day)
    d["year"] = day.dt.year
    d["quarter"] = day.dt.to_period("Q")
    d["conf"] = np.maximum(d.model, 1 - d.model)
    main = d[d.tier == "main"]
    scopes = {
        "all": d,
        "main": main,
        "aux": d[d.tier == "aux"],
        "ATP": d[d.tour == "atp"],
        "WTA": d[d.tour == "wta"],
        "both_box": d[d.min_box >= 1],
        "both_5": d[d.min_box >= 5],
        "missing_box": d[d.min_box == 0],
        "main_both_5": main[main.min_box >= 5],
        "2000-2014": d[d.year <= 2014],
        "2015-2023": d[d.year.between(2015, 2023)],
        "2024-2025": d[d.year >= 2024],
        "main_2024-2025": main[main.year >= 2024],
    }
    for (t, k), g in d.groupby(["tour", "tier"]):
        scopes[t + "_" + k] = g
    for s, g in d.groupby("surface"):
        scopes[s] = g
    rows = [summary(label, g, ci=True) for label, g in scopes.items()]
    for label in ["all", "main", "both_5", "main_2024-2025"]:
        rows.extend(
            summary(label, scopes[label], key)
            for key in ["ranking", "elo", "frozen", "lag16"]
        )
    pd.DataFrame(rows).to_csv(OUT / "summary.csv", index=False)
    bands = []
    for scope in ["all", "main", "both_5", "main_2024-2025", "ATP", "WTA", "aux"]:
        g = scopes[scope]
        for k in range(5, 10):
            lo, hi = k / 10, (k + 1) / 10
            for name, sub in [
                ("band", g[(g.conf >= lo) & (g.conf < hi)]),
                ("threshold", g[g.conf >= lo]),
            ]:
                if len(sub):
                    bands.append(
                        dict(
                            scope=scope,
                            kind=name,
                            **summary(
                                str(lo), sub, den=len(g), ci=scope in ("all", "main")
                            )
                        )
                    )
    pd.DataFrame(bands).to_csv(OUT / "confidence.csv", index=False)
    annual = [
        dict(scope=scope, **summary(year, g))
        for scope in ["all", "main", "aux", "ATP", "WTA"]
        for year, g in scopes[scope].groupby("year")
    ]
    pd.DataFrame(annual).to_csv(OUT / "years.csv", index=False)
    print(
        pd.DataFrame(rows)[
            [
                "sample",
                "rule",
                "n",
                "correct",
                "accuracy",
                "brier",
                "log_loss",
                "rank_accuracy",
            ]
        ].to_string(index=False)
    )
    print(
        pd.DataFrame(bands)
        .iloc[:20][
            [
                "scope",
                "kind",
                "sample",
                "n",
                "correct",
                "accuracy",
                "mean_confidence",
                "rank_accuracy",
                "coverage",
            ]
        ]
        .to_string(index=False)
    )


if __name__ == "__main__":
    d = pd.concat([assemble(t) for t in ["atp", "wta"]], ignore_index=True)
    assert not d.duplicated(["tour", "day", "a", "b"]).any()
    d.to_csv(
        "ledger.csv.gz",
        index=False,
        float_format="%.12g",
        compression={"method": "gzip", "compresslevel": 3, "mtime": 0},
    )
    pd.DataFrame(
        [
            {"tour": t, **json.loads(Path(t + "28", "flow.json").read_text())}
            for t in ["atp", "wta"]
        ]
    ).to_csv(OUT / "coverage.csv", index=False)
    pd.concat(
        [
            pd.read_csv(Path(t + str(lag), "folds.csv")).assign(tour=t, lag=lag)
            for t in ["atp", "wta"]
            for lag in (28, 16)
        ]
    ).to_csv(OUT / "fits.csv", index=False)
    tables(d[d.y >= 0])
