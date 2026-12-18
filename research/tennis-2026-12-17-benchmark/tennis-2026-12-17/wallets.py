"""Infer simple, observable first-buy rules. One observation per account and market."""

import json
import pandas as pd
import numpy as np
from collect import wallets
from prices import epoch


def entries():
    ev = {
        m["conditionId"]: m
        for t in ("atp", "wta")
        for m in json.load(open(t + "_events.json"))
        if sorted(json.loads(m["outcomePrices"])) == ["0", "1"]
    }
    out = []
    for user in wallets:
        trades = pd.DataFrame(json.load(open(user + "_trades.json")))
        buys = trades[(trades.side == "BUY") & trades.condition_id.isin(ev)]
        for cid, g in buys.groupby("condition_id"):
            e = ev[cid]
            start = epoch(e["gameStartTime"])
            first = g[g.timestamp == g.timestamp.min()]
            if first.outcome_index.nunique() != 1 or not first["size"].sum() > 0:
                continue
            f = first.iloc[0]
            p = np.average(first.price, weights=first["size"])
            if not 0 < p < 1:
                continue
            lag = (start - f.timestamp) / 3600
            out.append(
                dict(
                    user=user,
                    condition=cid,
                    slug=e["slug"],
                    start=start,
                    hours_before=lag,
                    choice=f.outcome,
                    entry_price=p,
                    both_sides=g.outcome_index.nunique() > 1,
                    correct=int(json.loads(e["outcomePrices"])[int(f.outcome_index)]),
                )
            )
    return pd.DataFrame(out).sort_values("start")


if __name__ == "__main__":
    d = entries()
    d.to_csv("entries.csv", index=False)
    print(
        d.groupby("user").agg(
            {"correct": ["size", "mean"], "both_sides": "mean", "entry_price": "mean"}
        )
    )
    print(
        d.groupby(
            ["user", pd.cut(d.hours_before, [-np.inf, 0, 1, 6, np.inf], right=False)]
        )
        .agg(
            {
                "correct": ["size", "sum", "mean"],
                "both_sides": "mean",
                "entry_price": "mean",
            }
        )
        .to_string()
    )
    print(
        d[d.hours_before >= 6]
        .groupby(["user", pd.cut(d.entry_price, [0, 0.3, 0.5, 0.7, 1])])
        .correct.agg(["size", "mean"])
    )
