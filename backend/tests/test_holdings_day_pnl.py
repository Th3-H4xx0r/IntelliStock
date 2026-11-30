"""A holding's daily P&L is the broker's own figure for today."""

from types import SimpleNamespace

from api.main import normalize_alpaca_positions
from live_broker_fetch import _alpaca_position_payload


def _position(**overrides):
    fields = dict(
        symbol="SPY", qty="10", asset_class="us_equity", side="long",
        avg_entry_price="700", market_value="7294.5", current_price="729.45",
        unrealized_pl="294.5", unrealized_plpc="0.0421",
        unrealized_intraday_pl="11.3", unrealized_intraday_plpc="0.00155",
    )
    fields.update(overrides)
    return fields


def test_live_state_row_carries_the_brokers_day_pnl():
    row = _alpaca_position_payload(None, SimpleNamespace(**_position()))

    assert row["day_pnl"] == 11.3
    assert round(row["day_pnl_pct"], 3) == 0.155
    # The lifetime figures are untouched.
    assert row["unrealized_pnl"] == 294.5


def test_live_state_row_reports_null_when_the_broker_has_no_day_pnl():
    row = _alpaca_position_payload(
        None,
        SimpleNamespace(**_position(unrealized_intraday_pl=None, unrealized_intraday_plpc=None)),
    )

    assert row["day_pnl"] is None
    assert row["day_pnl_pct"] is None


def test_direct_positions_carry_the_brokers_day_pnl():
    with_day, without = normalize_alpaca_positions([
        _position(),
        {"symbol": "QQQ", "qty": "1", "market_value": "650"},
    ])

    assert with_day["dayPnl"] == 11.3
    assert with_day["dayPnlPct"] == 0.155
    assert without["dayPnl"] is None
    assert without["dayPnlPct"] is None
