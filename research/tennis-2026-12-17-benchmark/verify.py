"""Leakage checks, including full 2025 suffix corruption and prefix-only replay."""

from history import *
from forecast import walk
import sys


class Guard:
    def __init__(self, y, dates, lag):
        self.y = y
        self.days = dates
        self.lag = lag
        self.read = 0

    def __getitem__(self, key):
        # replay must not read any current result or pending statistic.
        frame = sys._getframe(1).f_locals
        assert self.days[key] + self.lag <= frame["day"] and key < frame["j"]
        self.read += 1
        return self.y[key]


class FitGuard:
    def __init__(self, y, dates, lag):
        self.y = y
        self.days = dates
        self.lag = lag

    def __getitem__(self, key):
        assert isinstance(key, slice) and key.start is None and key.stop is not None
        cutoff = sys._getframe(1).f_locals["start"]
        assert self.days[key.stop - 1] + self.lag <= cutoff
        return self.y[key]


def audit(tour):
    lag = 28
    p = Path(tour + "28")
    meta, y, t, _ = fixtures(tour)
    full = np.load(p / "features.npy")
    saved = np.load(p / "forecasts.npy")
    dates = meta.day.to_numpy()
    # Stop part way through a season. Mask ranks at source through replay's until.
    end = ordinal(20020701)
    prefix = meta[meta.day < end].copy()
    length = len(prefix)
    yg = Guard(y[:length], dates[:length], lag)
    tg = Guard(t[:length], dates[:length], lag)
    f, timing = replay(tour, prefix, yg, tg, lag)
    valid = np.isfinite(f[:, 0])
    np.testing.assert_array_equal(f[valid], full[: valid.sum()])
    assert yg.read > tg.read > 0
    print(
        tour,
        "prefix identical",
        valid.sum(),
        "result and stats reads checked",
        yg.read,
        tg.read,
        flush=True,
    )
    # Corrupt all earlier/current score-bearing fields from a chosen date on.
    # For the remaining delay, the original probabilities must be bitwise unchanged.
    start = ordinal(20250101)
    after = dates >= start
    mutated = y.copy()
    mutated[after] = np.where(y[after] == 1, 0, 1)
    t = t.copy()
    t[after] = np.nan
    yspy = Guard(mutated, dates, lag)
    tspy = Guard(t, dates, lag)
    z, clock = replay(tour, meta, yspy, tspy, lag)
    keep = np.isfinite(z[:, 0])
    z = z[keep]
    ds = dates[keep]
    np.testing.assert_array_equal(z[ds < start + lag], full[ds < start + lag])
    assert not np.array_equal(z[ds >= start + lag], full[ds >= start + lag])
    # 2025 weights cannot change from corrupting 2025 outcomes.
    prob, folds = walk(ds, z, FitGuard(mutated[keep], ds, lag), lag)
    dtest = ds[ds >= ordinal(20000101)]
    np.testing.assert_array_equal(prob[dtest < start + lag], saved[dtest < start + lag])
    assert not np.array_equal(prob[dtest >= start + lag], saved[dtest >= start + lag])
    print(
        tour,
        "2025 outcome/finish flips and blank stats",
        after.sum(),
        "unchanged prediction rows",
        (dtest < start + lag).sum(),
        "including first 28 days",
        ((dtest >= start) & (dtest < start + lag)).sum(),
        "guarded reads",
        yspy.read,
        tspy.read,
        "later changes detected",
        flush=True,
    )
    assert not meta.duplicated(["a", "b", "day"]).any()
    assert not meta.duplicated(["a", "b", "tourney_id"]).any()
    assert (meta.a < meta.b).all()
    assert (clock[keep, 0] <= ds - 10).all() and (clock[keep, 0] >= ds - 35).all()
    assert (clock[keep, 1] <= ds - lag).all()
    assert np.array_equal(np.load(p / "labels.npy"), y[keep])
    print(tour, "timing, symmetry, label alignment and unique fixture checks passed")


if __name__ == "__main__":
    assert valid_result("7-6(4) 3-6 6-1", 3)
    assert not any(
        valid_result(s, 3)
        for s in ("W/O", "6-3 6-7", "6-0 6-0 RET", "6-4 3-6 0-1", "6-1 6-2 6-0")
    )
    for tour in ["atp", "wta"]:
        audit(tour)
