"""Yearly walk-forward. Only past released outcomes enter fit. Save forecasts ungraded."""

from history import np, pd, Path, ordinal, FEATURES, date
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
import hashlib, json, sys, warnings
from sklearn.exceptions import ConvergenceWarning


def predict_year(fit_x, fit_y, test_x):
    assert len(fit_y) == len(fit_x) and np.isin(fit_y, [0, 1]).all()
    model = make_pipeline(
        StandardScaler(with_mean=False),
        LogisticRegression(C=1, fit_intercept=False, max_iter=1000),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(fit_x, fit_y)
    weights = model[1].coef_[0] / model[0].scale_
    prob = model.predict_proba(test_x)[:, 1]
    np.testing.assert_allclose(prob + model.predict_proba(-test_x)[:, 1], 1, atol=1e-12)
    np.testing.assert_allclose(prob, 1 / (1 + np.exp(-test_x @ weights)), atol=1e-12)
    return prob, weights


def walk(days, x, y, lag, stop=2025):
    assert (np.diff(days) >= 0).all() and np.isfinite(x).all()
    folds = []
    scores = []
    for year in range(2000, stop + 1):
        start = date(year, 1, 1).toordinal()
        left, right = np.searchsorted(days, [start, date(year + 1, 1, 1).toordinal()])
        limit = days.searchsorted(start - lag, side="right")
        assert (
            0 < limit <= left < right and days[limit - 1] + lag <= start <= days[left]
        )
        # Slice before testing label availability, including for the scaler.
        train_labels = y[:limit]
        mask = train_labels >= 0
        train = x[:limit][mask]
        test = x[left:right]
        p, coef = predict_year(train, train_labels[mask], test)
        rank, _ = predict_year(train[:, :1], train_labels[mask], test[:, :1])
        if year == 2000:
            frozen = coef.copy()
        fixed = 1 / (1 + np.exp(-test @ frozen))
        elo = 1 / (1 + 10 ** (-test[:, 1] / 400))
        scores.append(np.column_stack([p, rank, elo, fixed]))
        folds.append(
            dict(
                year=year,
                train=int(mask.sum()),
                latest_training_event=date.fromordinal(
                    int(days[:limit][mask][-1])
                ).isoformat(),
                first_forecast_event=date.fromordinal(int(days[left])).isoformat(),
                predictions=len(p),
                **dict(zip(FEATURES, coef))
            )
        )
    return np.vstack(scores), folds


if __name__ == "__main__":
    tour, delay = sys.argv[1:]
    path = Path(tour + delay)
    meta = pd.read_csv(path / "meta.csv")
    x = np.load(path / "features.npy")
    ledger = np.load(path / "labels.npy", mmap_mode="r")
    scores, folds = walk(meta.day.to_numpy(), x, ledger, int(delay))
    assert len(scores) == sum(meta.day >= ordinal(20000101))
    np.save(path / "forecasts", scores)
    pd.DataFrame(folds).to_csv(path / "folds.csv", index=False)
    print(path, len(scores), hashlib.sha256(scores.tobytes()).hexdigest())
