# Replaying portfolio risk limits and small option budgets

This directory contains standalone research code. The examples use historical
inputs supplied by the researcher. There is no connection to an account,
order router, scheduling service or live strategy.

## Volatility comparison

Start a shadow portfolio and its passive benchmark on the same date. Use
cash-account equity after settlement, dividends, charges and trading costs, with
the same history cutoffs for both. Keep the shadow portfolio separate from the
scaled account so its measured volatility cannot feed back through the cap.

```python
from risk_limits import prior_volatility_limit, cash_limited_weights

scale = prior_volatility_limit(shadow_nav, benchmark_nav, 63).dropna()
targets = cash_limited_weights(original_targets.loc[scale.index], scale)
```

The ratio uses 63 daily changes through the decision close and the sample
standard deviation. A market less volatile than the shadow reduces allocation.
Extra funds go to the reserve fund. There is no borrowing. The caller must
check a complete exchange calendar and use only information available when
deciding. The first possible decision requires 64 fully observed account
levels. A scale of one can still imply substantial exposure to a leveraged
product. Measure realized risk separately.

Use the weekly rebalance mechanism of `cash_audit.prefunded_replay` with
a separate funded ledger for each candidate. Orders generated at or after
a close are eligible only in a later session. The simulation must account
for the minimum ticket size, band, settlement, distributions and sale taxes
or fees in its own jurisdiction. Include market controls with identical
start and end dates, also preserving the passive entry convention.

## Long options only

1. Select the underlying and direction using information through the signal
   session. Validate the exchange calendar, timestamps, contract deliverable
   and underlying prices. Restrict the input to regular 100-share contracts
   on an underlying without adjustments during the proposed hold. Supply
   all listed expiries on both sides. A missing series can affect eligibility.
2. Pass the held-out later date, current spot, one session's sized quotes and
   the smallest of available settled dollars, remaining annual debit budget
   and single-ticket cap to `choose_debit_limit`. Record a skipped decision
   if the function returns `None`. Never rerank an earlier choice with a
   later chain. The decision assumes a maximum 20% spread relative to midpoint.
3. Compare a quote for that exact series on the intended session using
   `observed_debit_cross`. A true result means a sized offer was visible
   at the limit or better. A daily snapshot cannot establish priority,
   earlier intraday fills or actual liquidity. For a hypothetical purchase
   charge the full frozen debit, even when the later ask is lower.
4. Simulate sales at an observable bid with sufficient size, the explicit
   extra allowance and sell-side `retail_option_fee`. A sale needs its own
   settlement event. Model missing exits, expiry, broker liquidation and
   exercise risks separately. A full premium loss still assumes that
   exercise and an unintended stock position were prevented. Current fees
   carried across earlier years are a scenario, never an exact invoice.

## Checks

Run `python -m pytest -q test_risk_limits.py test_debit_limits.py` from
this directory with NumPy, pandas and pytest installed. The tests include
a future-data rewrite, calendar mismatch, frozen limit, changed strike,
invalid or unavailable quotes and cash boundaries.

For the motivation and caveats see [Moreira and Muir](https://www.nber.org/papers/w22208),
[Cederburg et al.](https://www.sciencedirect.com/science/article/abs/pii/S0304405X2030132X),
[Alpaca's fee schedule](https://files.alpaca.markets/disclosures/BrokFeeSched.pdf),
[options data sources](https://docs.alpaca.markets/us/docs/historical-option-data)
and [expiration handling](https://docs.alpaca.markets/us/docs/options-expiration-0-dte-faq).
These implementation checks make no claim about future profitability.
