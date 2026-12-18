"""Create match-level audit data and paired estimates. Times are UTC epoch seconds."""

from prices import norm, epoch, json, Path, defaultdict
from sample import selected
from prematch import models, pd, np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline


def match_prices(d):
    pairs = defaultdict(list)
    for r in d[d.day.dt.year == 2026].itertuples():
        pairs[r.tour, frozenset([norm(r.a), norm(r.b)])].append(r)
    out = []
    for tour in ("atp", "wta"):
        kal = {
            m["ticker"]: m
            for tag in ["historical", ""]
            for m in json.load(open(f"{tour}_{tag}.json"))
        }
        for e in json.load(open(tour + "_events.json")):
            names = list(map(norm, json.loads(e["outcomes"])))
            if (
                sorted(json.loads(e["outcomePrices"])) != ["0", "1"]
                or len(set(names)) != 2
            ):
                continue
            start = epoch(e["gameStartTime"])
            if epoch(e["closedTime"]) < start:
                continue
            cand = [
                r
                for r in pairs[tour, frozenset(names)]
                if -2
                <= (pd.to_datetime(start, unit="s").normalize() - r.day).days
                <= 16
            ]
            if len(cand) != 1:
                continue
            r = cand[0]
            first = norm(r.a) == names[0]
            win = int(json.loads(e["outcomePrices"])[0])
            if win != (r.y if first else 1 - r.y):
                continue
            cutoff = (start // 3600 - 6) * 3600
            cid = e["conditionId"]
            row = dict(
                ix=r.Index, condition=cid, slug=e["slug"], start=start, cutoff=cutoff
            )
            for source in ("p", "h", "k"):
                path = Path("quotes", cid + source + ".json")
                if not path.exists() or (source != "p" and not selected(cid)):
                    continue
                token, end, hist = json.loads(path.read_text())
                assert cutoff == end and end <= start - 21600
                if not hist:
                    continue
                if source == "p":
                    assert token == json.loads(e["clobTokenIds"])[0]
                    q = hist[-1]
                    price = q["price"]
                    if not (
                        0 < q["resolution_seconds"] <= 10800
                        and 0 <= end - q["timestamp"] <= 86400
                        and 0 < price < 1
                    ):
                        continue
                    row.update(
                        poly=price if first else 1 - price,
                        poly_time=q["timestamp"],
                        grain=q["resolution_seconds"],
                    )
                else:
                    if kal[token]["result"] != ("yes" if win else "no"):
                        continue
                    q = hist[-1]
                    if q["end_period_ts"] != end:
                        continue
                    field = "close_dollars" if source == "k" else "close"
                    bid, ask = [
                        float(q["yes_" + side][field] or 0) for side in ("bid", "ask")
                    ]
                    if not 0 < bid <= ask < 1 or ask - bid > 0.1000001:
                        continue
                    mid = (bid + ask) / 2
                    row.update(
                        kalshi=mid if first else 1 - mid,
                        kalshi_ticker=token,
                        spread=ask - bid,
                    )
            out.append(row)
    m = pd.DataFrame(out).drop_duplicates("ix", keep=False)
    m = d.join(m.set_index("ix"), how="inner").sort_values("start")
    assert m.condition.is_unique
    return m


def correct(d, k):
    return ((d[k] > 0.5) == d.y).astype(int)


def performance(label, d, keys):
    for k in keys:
        p = d[k]
        metrics.append(
            dict(
                sample=label,
                rule=k,
                n=len(d),
                hits=correct(d, k).sum(),
                accuracy=correct(d, k).mean(),
                brier=((p - d.y) ** 2).mean(),
            )
        )


def paired(label, d, k):
    delta = correct(d, "full") - correct(d, k)
    b = (d.full - d.y) ** 2 - (d[k] - d.y) ** 2
    g = (
        pd.DataFrame(dict(n=1, accuracy=delta, brier=b))
        .groupby([d.tour, d.tournament, d.day.dt.year])
        .sum()
        .values
    )
    rng = np.random.default_rng(42)
    sums = rng.multinomial(len(g), np.ones(len(g)) / len(g), size=5000) @ g
    ci = np.percentile(sums[:, 1:] / sums[:, 0:1], [2.5, 97.5], axis=0)
    print(
        label,
        k,
        "model only, other only",
        sum(delta == 1),
        sum(delta == -1),
        "diff",
        delta.mean().round(5),
        b.mean().round(6),
        "95% intervals",
        ci.round(5).T.tolist(),
    )


def wallet_test(m):
    w = pd.read_csv("entries.csv")
    s = w.merge(m, on=["condition", "slug", "start"])
    s = s[s.apply(lambda r: norm(r.choice) in (norm(r.a), norm(r.b)), axis=1)].copy()
    s["chose_a"] = (s.choice.map(norm) == s.a.map(norm)).astype(int)
    assert ((s.chose_a == s.y) == s.correct).all()
    # Infer the first direction only once a traded match is known. Ignore selections,
    # all live prices, subsequent exposure, and the entry price as predictors.
    s = s[(s.hours_before < 5) & s.poly.notna() & (s.poly != 0.5) & (s.user == "TRCM")]
    s = s.sort_values("start")
    split = pd.Timestamp("2026-09-01", tz="UTC").timestamp()
    train = s[s.start < split - 86400]
    test = s[s.start >= split].copy()
    cols = ["rank", "elo", "court", "serve", "return_pts", "form", "full", "poly"]
    s = s.copy()

    def design(x):
        return x[cols].assign(full=x.full - 0.5, poly=x.poly - 0.5)

    clf = make_pipeline(
        StandardScaler(with_mean=False), LogisticRegression(fit_intercept=False)
    )
    clf.fit(design(train), train.chose_a)
    test["imitate"] = clf.predict_proba(design(test))[:, 1]
    print("TRCM training / test", len(train), len(test))
    for sample in [train, test]:
        print(
            "underdog first",
            sum((sample.poly < 0.5) == sample.chose_a),
            "of",
            len(sample),
            "purchased both",
            sample.both_sides.sum(),
        )
    print("test first buys at or after start", sum(test.hours_before <= 0))
    for k in ["poly", "full", "imitate"]:
        print(
            k,
            "matched side",
            sum((test[k] > 0.5) == test.chose_a),
            "correct winner",
            sum(correct(test, k)),
        )
    print("TRCM first buy won", test.correct.sum())
    test[
        [
            "slug",
            "choice",
            "hours_before",
            "a",
            "b",
            "chose_a",
            "y",
            "poly",
            "full",
            "imitate",
        ]
    ].to_csv("imitation.csv", index=False)


if __name__ == "__main__":
    d = pd.read_csv("predictions.csv", parse_dates=["day"])
    metrics = []
    performance("all", d, models)
    for key in ("ranking", "base"):
        paired("all", d, key)
    for col in [d.day.dt.year, d.tour, d.surface]:
        for group, chunk in d.groupby(col):
            performance(group, chunk, ["ranking", "base", "full"])
    confidence = d.full.where(d.full > 0.5, 1 - d.full)
    print(
        pd.DataFrame({"confidence": confidence, "hit": correct(d, "full")})
        .groupby(pd.cut(confidence, [0.5, 0.6, 0.7, 0.8, 0.9, 1], right=False))
        .agg({"hit": ["size", "sum", "mean"], "confidence": "mean"})
    )
    m = match_prices(d)
    print("match joins", len(m), m.groupby("tour")[["poly", "kalshi"]].count())
    m[
        [
            "tour",
            "day",
            "a",
            "b",
            "y",
            "full",
            "ranking",
            "slug",
            "condition",
            "start",
            "cutoff",
            "poly",
            "poly_time",
            "grain",
            "kalshi",
            "kalshi_ticker",
            "spread",
        ]
    ].to_csv("markets.csv", index=False)
    for key in ("poly", "kalshi"):
        s = m[m[key].notna() & ~np.isclose(m[key], 0.5)].copy()
        performance(key, s, ["ranking", "full", key])
        paired(key, s, key)
        for t, g in s.groupby("tour"):
            performance(key + "_" + t, g, ["full", key])
    both = m[
        m.poly.notna()
        & m.kalshi.notna()
        & ~np.isclose(m.poly, 0.5)
        & ~np.isclose(m.kalshi, 0.5)
    ]
    performance("both", both, ["full", "poly", "kalshi"])
    pd.DataFrame(metrics).to_csv("metrics.csv", index=False)
    print(pd.DataFrame(metrics).round(5).to_string(index=False))
    wallet_test(m)
