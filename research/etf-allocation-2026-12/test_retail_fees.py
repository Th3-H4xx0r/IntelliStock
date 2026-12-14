from decimal import Decimal

import pytest

from retail_fees import fee_in_cents, retail_equity_fee, retail_option_fee


def test_retail_option_fees():
    assert retail_option_fee("buy", 1, 300) == {
        "sec": 0, "taf": 0, "cat": 1, "orf": 2, "occ": 3, "index": 0
    }
    assert retail_option_fee("sell", 1, 500) == {
        "sec": 2, "taf": 1, "cat": 1, "orf": 2, "occ": 3, "index": 0
    }
    assert retail_option_fee("sell", 2, 1000, index_option=True) == {
        "sec": 3, "taf": 1, "cat": 1, "orf": 3, "occ": 5, "index": 100
    }
    assert retail_option_fee("buy", 50, 50, multiplier=100)["cat"] == 2


def test_retail_equity_fees():
    assert retail_equity_fee("sell", 100, 6000) == {"sec": 13, "taf": 2, "cat": 1}
    assert retail_equity_fee("sell", 100_000, 300_000)["taf"] == 979
    assert retail_equity_fee("buy", .00001, .01) == {"sec": 0, "taf": 0, "cat": 1}
    assert retail_equity_fee("sell", 1, 500_000)["sec"] == 1030


def test_bad_fee_inputs():
    for side, n, value in (("hold", 2, 10), ("buy", 0, 5), ("sell", 1, -1),
                           ("sell", 2, float("nan")), ("buy", 1, float("inf"))):
        with pytest.raises(ValueError):
            retail_option_fee(side, n, value)
        with pytest.raises(ValueError):
            retail_equity_fee(side, n, value)
    for qty in [.1, True, -3]:
        with pytest.raises(ValueError):
            retail_option_fee("buy", qty, 10)


def test_batch_rounding():
    assert fee_in_cents({"a": Decimal(".01"), "b": Decimal(".01001")}) == {"a": 1, "b": 2}
    for n in range(1, 51):
        batch = retail_option_fee("sell", n, 500 * n)
        single = retail_option_fee("sell", 1, 500)
        assert all(batch[k] <= n * single[k] for k in batch)
