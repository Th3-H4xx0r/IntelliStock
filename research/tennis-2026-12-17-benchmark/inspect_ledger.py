"""Recompute headline metrics from the compressed ledger independently of model objects."""

import pandas as pd
import numpy as np

d = pd.read_csv("ledger.csv.gz")
assert d.y.isin([-1, 0, 1]).all()
assert not d.duplicated(["tour", "a", "b", "tourney_id"]).any()
assert not d.duplicated(["tour", "a", "b", "day"]).any()
assert (d.a < d.b).all()
assert (pd.to_datetime(d.day) - pd.to_datetime(d.last_result)).dt.days.min() >= 28
assert (
    (pd.to_datetime(d.day) - pd.to_datetime(d.rank_date)).dt.days.between(10, 35).all()
)
g = d[d.y >= 0].copy()
stats = pd.read_csv("results/summary.csv")
for rule in ["model", "elo", "ranking", "lag16", "frozen"]:
    line = stats[(stats["sample"] == "all") & (stats.rule == rule)].iloc[0]
    assert len(g) == line.n and g[rule].between(0, 1).all()
    assert ((g[rule] > 0.5) == g.y).sum() == line.correct
    assert abs(((g[rule] - g.y) ** 2).mean() - line.brier) < 1e-10
bands = pd.read_csv("results/confidence.csv")
for row in bands[bands.scope == "all"].itertuples():
    conf = g.model.where(g.model >= 0.5, 1 - g.model)
    keep = conf >= row.sample
    if row.kind == "band":
        keep &= conf < (round(row.sample * 10) + 1) / 10
    assert (
        keep.sum() == row.n
        and ((g.model[keep] > 0.5) == g.y[keep]).sum() == row.correct
    )
print("Validated ledger and summary tables")
# Exploratory checks restricted to draw openings and results seen in the older study period.
rows = []
for label, retain in [
    ("main_R128", (g.tier == "main") & (g["round"] == "R128")),
    ("aux_Q1", (g.tier == "aux") & (g["round"] == "Q1")),
    (
        "main_2024_25_high",
        (g.tier == "main") & (g.day >= "2024") & (abs(g.model - 0.5) >= 0.4),
    ),
]:
    a = g[retain]
    rows.append(
        dict(
            sample=label,
            n=len(a),
            hits=((a.model > 0.5) == a.y).sum(),
            rank_hits=((a.ranking > 0.5) == a.y).sum(),
            elo_hits=((a.elo > 0.5) == a.y).sum(),
        )
    )
pd.DataFrame(rows).to_csv("results/rounds.csv", index=False)
print(rows)
