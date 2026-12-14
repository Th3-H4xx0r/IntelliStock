"""Safety properties for the offline stock ranking."""

import numpy as np
import pandas as pd
import pytest

from stock_strength import prior_strength, stock_targets


def _panel_for_selection():
    days = pd.bdate_range("2016-01-04", periods=320)
    prices = pd.DataFrame({k: np.linspace(100, finish, len(days))
                           for k, finish in zip("ABCD", [150, 140, 130, 110])},
                          index=days)
    members = pd.DataFrame(True, index=days, columns=prices.columns)
    return prices, members, dict(zip("ABCD", "XXYZ"))


def test_month_skipped_and_signal_uses_only_past_data():
    p, m, ids = _panel_for_selection()
    before = prior_strength(p).iloc[253]
    np.testing.assert_allclose(before, p.iloc[231] / p.iloc[0] - 1)
    p.iloc[232:, 0] = .01
    pd.testing.assert_series_equal(before, prior_strength(p).iloc[253])
    assert prior_strength(p).iloc[:253].isna().to_numpy().all()
    d = p.index[[253]]
    w = stock_targets(p, m, ids, d, seats=1)
    assert w.at[d[0], "A"] == 1
    m.loc[d[0], "A"] = False
    pd.testing.assert_frame_equal(w, stock_targets(p, m, ids, d, seats=1))
    m.iloc[252, 0] = False
    assert stock_targets(p, m, ids, d, seats=1).at[d[0], "B"] == 1


def test_screen_cannot_invent_an_extra_seat():
    p, m, ids = _panel_for_selection()
    w = stock_targets(p, m, ids, p.index[-1:], seats=5)
    np.testing.assert_allclose(w.iloc[0], [.2, 0, .2, .2])
    assert w.sum(axis=1).iat[0] == pytest.approx(.6)
    with pytest.raises(ValueError):
        stock_targets(p, m, ids, p.index[-1:], seats=0)


def test_trend_can_withhold_capital():
    p, m, ids = _panel_for_selection()
    q = pd.Series(np.arange(len(p), 0, -1), index=p.index, dtype=float)
    q.iloc[-1] = 9999
    assert stock_targets(p, m, ids, p.index[-1:], trend=q).sum().sum() == 0
    q.iloc[-2] = 500
    assert stock_targets(p, m, ids, p.index[-1:], trend=q).sum().sum() > 0
    q.iloc[-2] = np.nan
    assert stock_targets(p, m, ids, p.index[-1:], trend=q).sum().sum() == 0


def test_index_history_and_dates_are_required():
    p, m, ids = _panel_for_selection()
    for bad in [m.iloc[1:], m.iloc[::-1], m.astype(str), m.drop(columns=["B"])]:
        with pytest.raises(ValueError):
            stock_targets(p, bad, ids, p.index[-1:])
    for bad in [p.index[[0]], p.index[[-1, -1]], p.index[[-1, -2]]]:
        with pytest.raises(ValueError):
            stock_targets(p, m, ids, bad)
    with pytest.raises(ValueError):
        stock_targets(p, m, {}, p.index[-1:])
    with pytest.raises(ValueError):
        prior_strength(p.iloc[::-1])


def test_bad_prices_and_multiple_classes_do_not_duplicate_issuers():
    p, m, ids = _panel_for_selection()
    w = stock_targets(p, m, ids, p.index[-1:], seats=2)
    np.testing.assert_allclose(w.iloc[0], [.5, 0, .5, 0])
    p.iloc[100, 0] = np.nan
    p.iloc[150, 2] = np.inf
    p.iloc[161, 3] = 0
    w = stock_targets(p, m, ids, p.index[-1:], seats=2)
    np.testing.assert_allclose(w.iloc[0], [0, .5, 0, 0])
