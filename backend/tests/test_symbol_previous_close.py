"""A day's change is measured from the previous close, not from the open."""

from api.main import _previous_close_before, _session_date, fetch_symbol_historicals


def _bars(symbols, range_name):
    return {
        "SPY": [
            {"ts": "2026-11-30T09:30:00-05:00", "value": 731.60},
            {"ts": "2026-11-30T09:35:00-05:00", "value": 729.45},
        ]
    }


def test_one_day_history_carries_the_previous_close():
    seen = []

    def previous(results):
        seen.append(results)
        return {"SPY": 728.28}

    result = fetch_symbol_historicals(
        "SPY", "1D", history_provider=_bars, previous_close_provider=previous
    )

    assert result["previous_close"] == {"SPY": 728.28}
    assert seen == [result["results"]]
    # 729.45 is up 0.16% on the previous close though it is below the open.
    last = result["results"]["SPY"][-1]["value"]
    assert round((last / 728.28 - 1) * 100, 2) == 0.16
    assert last < result["results"]["SPY"][0]["value"]


def test_longer_ranges_have_no_previous_close():
    def previous(results):
        raise AssertionError("only a 1D range has a previous close")

    result = fetch_symbol_historicals(
        "SPY", "1W", history_provider=_bars, previous_close_provider=previous
    )

    assert "previous_close" not in result


def test_a_failed_previous_close_lookup_still_returns_the_bars():
    def previous(results):
        raise RuntimeError("provider down")

    result = fetch_symbol_historicals(
        "SPY", "1D", history_provider=_bars, previous_close_provider=previous
    )

    assert result["previous_close"] == {}
    assert len(result["results"]["SPY"]) == 2


def test_previous_close_is_the_last_daily_close_before_the_session():
    daily = [("2026-11-25", 720.0), ("2026-11-27", 728.28), ("2026-11-30", 729.45)]

    assert _previous_close_before(daily, "2026-11-30") == 728.28
    # Before the open the 1D bars are still Friday's: its baseline is Wednesday.
    assert _previous_close_before(daily, "2026-11-27") == 720.0
    assert _previous_close_before(daily, "2026-11-25") is None


def test_session_date_is_the_first_bars_exchange_date():
    assert _session_date(_bars([], "1D")["SPY"]) == "2026-11-30"
    assert _session_date([]) is None
    assert _session_date([{"ts": None, "value": 1.0}]) is None
