"""Exploratory chronological test of the model alongside each market price."""

import numpy as np
import pandas as pd
from scipy.special import logit
from sklearn.linear_model import LogisticRegression

data = pd.read_csv("markets.csv")
cut = pd.Timestamp("2026-09-01", tz="UTC").timestamp()
samples = []
for venue in ["poly", "kalshi"]:
    rows = data[data[venue].notna() & ~np.isclose(data[venue], 0.5)].copy()
    train = rows[rows.start < cut - 86400]
    test = rows[rows.start >= cut].copy()
    test["raw"] = test[venue]
    print(venue, len(train), "train", len(test), "test")
    for rule, cols in [("calibrated", [venue]), ("combined", [venue, "full"])]:
        model = LogisticRegression(fit_intercept=False)
        model.fit(logit(train[cols]), train.y)
        test[rule] = model.predict_proba(logit(test[cols]))[:, 1]
        print(rule, "weights", model.coef_[0])
    for rule in ["raw", "calibrated", "combined", "full"]:
        print(
            rule,
            "correct",
            sum((test[rule] > 0.5) == test.y),
            "Brier",
            round(((test[rule] - test.y) ** 2).mean(), 5),
        )
    test["venue"] = venue
    samples.append(
        test[["venue", "slug", "a", "b", "y", "raw", "calibrated", "combined", "full"]]
    )
pd.concat(samples).to_csv("combined.csv", index=False)
