"""Direct retail fee scenario for offline comparisons in USD.

Snapshot of https://files.alpaca.markets/disclosures/BrokFeeSched.pdf
(September 17, 2026), plus https://docs.alpaca.markets/us/docs/regulatory-fees
and https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2 .

Rates are held constant across history. This is a planning assumption, not
a historical invoice. The broker aggregates accrued fees at end of day.
For cash safety we instead round each component of each execution UP to
one cent. Standard retail routing, US NMS shares and US listed options
only. No professional, partner, margin or special-routing rates.
"""

from decimal import Decimal, ROUND_CEILING
from numbers import Integral

_CENT = Decimal("0.01")
_SEC = Decimal("0.0000206")
_CAT = Decimal("0.000003")


def fee_in_cents(amounts):
    """Return conservative component amounts in integer USD cents."""
    result = {}
    for name, value in amounts.items():
        if not value.is_finite() or value < 0:
            raise ValueError("expected nonnegative finite fees")
        result[name] = int(value.quantize(_CENT, rounding=ROUND_CEILING) * 100)
    return result


def retail_option_fee(side, contracts, premium, *, index_option=False, multiplier=100):
    """Fees in cents for one leg. Premium is the total USD fill consideration."""
    if (side not in ("buy", "sell") or type(index_option) is not bool
            or any(isinstance(v, bool) or not isinstance(v, Integral) or v <= 0
                   for v in (contracts, multiplier))):
        raise ValueError("invalid option execution")
    value = Decimal(str(premium))
    if not value.is_finite() or value <= 0:
        raise ValueError("expected a positive total premium")
    n = int(contracts)
    return fee_in_cents({
        "sec": value * _SEC * (side == "sell"),
        "taf": Decimal("0.00329") * n * (side == "sell"),
        "cat": _CAT * n * int(multiplier),
        "orf": Decimal("0.015") * n,
        "occ": Decimal("0.025") * n,
        "index": Decimal("0.50") * n * index_option,
    })


def retail_equity_fee(side, shares, gross):
    """Fees in cents. Use actual fill-date share units, including fractions."""
    if side not in ("buy", "sell"):
        raise ValueError("invalid side")
    qty, value = Decimal(str(shares)), Decimal(str(gross))
    if any(not v.is_finite() or v <= 0 for v in (qty, value)):
        raise ValueError("expected a positive quantity and USD amount")
    return fee_in_cents({
        "sec": value * _SEC * (side == "sell"),
        "taf": min(Decimal("0.000195") * qty, Decimal("9.79")) * (side == "sell"),
        "cat": _CAT * qty,
    })
