"""Only completed observations enter the next decision."""
import numpy as np
import pandas as pd
import pytest

from risk_limits import cash_limited_weights, prior_volatility_limit


def test_scale_uses_completed_sample():
    dates = pd.bdate_range("2024-01-02", periods=6)
    index = pd.Series([100., 101., 99., 104., 102., 90.], index=dates)
    risk = pd.Series([100., 102., 98., 110., 104., 82.], index=dates)
    scale = prior_volatility_limit(risk, index, lookback=3)
    assert scale.iloc[:3].isna().all()
    assert 0 < scale.iloc[3] < 1
    expected = index.pct_change().iloc[1:4].std() / risk.pct_change().iloc[1:4].std()
    assert scale.iloc[3] == pytest.approx(expected)
    assert prior_volatility_limit(index, risk, 3).dropna().eq(1).all()
    assert prior_volatility_limit(risk, risk * 0 + 1, 3).dropna().eq(0).all()
    assert prior_volatility_limit(index * 0 + 1, index, 3).dropna().eq(1).all()


def test_equity_prefix_is_invariant():
    dates = pd.bdate_range("2022-01-03", periods=130)
    index = pd.Series(np.exp(np.sin(np.arange(130)) * .01), index=dates)
    equity = index ** 2
    expected = prior_volatility_limit(equity.iloc[:100], index.iloc[:100])
    equity.iloc[100:] *= 1_000
    index.iloc[100:] /= 1_000
    pd.testing.assert_series_equal(prior_volatility_limit(equity, index).iloc[:100],
                                   expected, check_exact=True)


def test_exposure_rejects_invalid_data():
    dates = pd.bdate_range("2022-01-03", periods=5)
    x = pd.Series([1., 2., 3., 4., 5.], index=dates)
    for malformed in (x.iloc[1:], x.iloc[::-1], x * 0, x * np.inf, x * np.nan,
                      x.rename(index={dates[0]: dates[1]})):
        with pytest.raises(ValueError):
            prior_volatility_limit(x, malformed, 3)
    for n in (True, -1, 0, 1, 1.7):
        with pytest.raises(ValueError):
            prior_volatility_limit(x, x, n)


def test_remainder_goes_to_reserve():
    dates = pd.bdate_range("2023-01-03", periods=3)
    f = pd.DataFrame({"A": [.6, .5, .7], "BIL": [.4, .5, .2]}, index=dates)
    g = cash_limited_weights(f, pd.Series([.5, 0, 1], index=dates))
    np.testing.assert_allclose(g.A, [.3, 0, .7])
    np.testing.assert_allclose(g.BIL, [.7, 1, .2])
    np.testing.assert_allclose(f.A, [.6, .5, .7])
    h = cash_limited_weights(f[["A"]], pd.Series([0., .5, 1.], index=dates))
    np.testing.assert_allclose(h.BIL, [1., .5, 0.])


def test_weights_require_exact_sessions():
    dates = pd.bdate_range("2023-01-03", periods=3)
    w = pd.DataFrame({"A": 1.}, index=dates)
    scale = pd.Series(.5, index=dates)
    for s in (scale * 3, -scale, scale * np.nan, scale.iloc[:2], scale.iloc[::-1]):
        with pytest.raises(ValueError):
            cash_limited_weights(w, s)
    for frame in (w * -1, w * np.nan, w * 1.01, pd.concat([w, w], axis=1)):
        with pytest.raises(ValueError):
            cash_limited_weights(frame, scale)
