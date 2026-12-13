# Weekly ETF allocation research

The [cash-funded extension](CASH.md) adds six backtest profiles, a settled-cash
ETF ledger and offline simulations for whole-contract options.

This is a backtest-only experiment. The [protocol](PROTOCOL.md) fixes the
rules, the primary comparison and the sensitivity checks. The broker adapter
requires a positive backtest process flag. It has no live or paper order path.

The [exploratory follow-up](FOLLOWUP.md) compares six additional exits
and includes the sensitivity of the results to issuer distribution data.

## Results through December 11, 2026

The primary trend and volatility rule reduced the largest losses of its
fixed mix. Its five-year advantage over SPY fell short of the three-point
research screen. Some fixed allocations passed that return screen, at the
cost of much larger losses. This experiment establishes no reliable way to
time regimes or consistently beat either index.

| Profile | 5-year CAGR | 10-year CAGR | 10-year maximum loss | Full-sample maximum loss |
|---|---:|---:|---:|---:|
| SPY | 9.88% | 13.80% | −33.72% | −55.19% |
| QQQ | 10.64% | 19.08% | −35.12% | −53.40% |
| Guarded 1x | 10.32% | 14.07% | −20.22% | −21.06% |
| Fixed 1x | 12.44% | 15.68% | −23.94% | −39.94% |
| Guarded 2x, primary | 11.53% | 20.94% | −33.97% | −37.97% |
| Fixed 2x | 13.79% | 22.85% | −42.95% | −68.78% |
| Guarded 3x | 11.25% | 26.39% | −47.69% | −47.69%* |
| Fixed 3x | 13.03% | 27.84% | −59.01% | −59.01%* |
| Stack | 7.50% | 19.98% | −47.10% | −47.10%* |
| Fixed stack | 11.56% | 22.55% | −47.28% | −47.28%* |

Independent daily total-return model at 5 basis points per dollar bought
or sold. All windows end December 11, 2026. The five-year base is December
10, 2021 and the ten-year base is December 9, 2016. Full history starts
at the May 31, 2007 close. Asterisks mark a later base of February 26,
2010 because the actual 3x funds do not cover the financial crisis. Use
the `common` rows in the output to compare all funds from that later date.

**Dependence on gold matters.** Substituting BIL for GLD cut the primary
five-year CAGR to 8.03% and the fixed 2x version to 10.44%. In complete
months from March 2010 through November 2026, the primary and fixed 2x
averaged −6.13% and −7.30% respectively when SPY lost more than 2%.
SPY averaged −5.04% in those months. Leverage can amplify the first leg
of a selloff before a weekly signal responds.

Do not read the fund multiple as a multiday return target. The
[SEC's investor bulletin](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-alerts/sec)
explains daily resets and the effect of path and volatility. The 2x mix
starts with approximately 140% combined equity exposure, and the 3x mix
with 210%, plus 30% gold in both. The names refer to the equity funds.

## Reproduce the research

Run from the repository root with Python 3.11+, NumPy, pandas and yfinance.
The embedded fund fees and daily leverage effects are in market prices.
The model assumes reinvested distributions, fractional simultaneous fills
at the next close and no taxes. The trading decision and weight trigger
are fixed at the prior close. Auction execution at those exact target
weights is an idealization. No raw vendor data is published here.

```sh
python3 research/etf-allocation-2026-12/study.py --fetch \
  --prices /tmp/etf-prices --out /tmp/etf-results
python3 -m pytest -q backend/tests/test_strategy_etf_allocation.py \
  research/etf-allocation-2026-12/test_study.py
```

Omit `--fetch` to reuse the frozen downloads. Each input is a CSV with
session date, `Close` and `Adj Close`. Check `inputs.json` for file hashes
and package versions. Vendor revisions can change the last digits.

* `performance.csv` gives all profiles, controls, periods and costs. Columns
  for returns, drawdowns and turnover use fractions. A turnover of 1 means
  purchases plus sales totaling one portfolio value.
* `daily_*.csv` are continuous wealth paths. `half_each` initially buys
  half SPY and half QQQ and then drifts. Window, annual, rolling and monthly
  comparisons start that benchmark at equal dollar weights for each period.
  Annual rows for 2007 and 2026 are partial. Later funds omit 2010.
* `rolling_*.csv` count overlapping historical windows. They do not
  estimate a probability of future success. `months_by_market.csv` uses
  descriptive labels determined only after the month has closed.
* `bootstrap.csv` resamples the four active profiles jointly in circular
  blocks. `all_profiles.csv` adds the four fixed controls. The intervals
  are pointwise annual log-return gaps. The one-sided p-values adjust for
  the best result in each specified family against one benchmark. Neither
  covers every prior idea tried on this platform.
* `regressions.csv` estimates simple annualized intercepts on daily excess
  returns with 21-lag HAC errors. `sensitivity.csv` uses the full-period
  mean book as an ex-post control. Horizon 0 denotes the entire history.

## IntelliStock replay

Create a separate **stopped** research instance attached to paper market
data. Use the single `strategy_etf_allocation` schema, set
`strategy_etf_allocation_enabled` to true and select a profile. Use
`run_once` with daily granularity `86400`. Include every ticker below.

| Profiles | Required tickers |
|---|---|
| `guarded_1x`, `fixed_1x`, `slow_1x`, `multi_1x` | SPY QQQ IEF GLD BIL |
| `guarded_2x`, `fixed_2x`, `slow_2x`, `multi_2x` | SPY QQQ IEF GLD BIL SSO QLD |
| `guarded_3x`, `fixed_3x`, `slow_3x`, `multi_3x`, `stack`, `fixed_stack` | SPY QQQ IEF GLD BIL UPRO TQQQ |

The adapter requires two consecutive completed exchange sessions and
200 aligned signal closes (253 for Slow and Multi). A missing or stale series can suppress a
decision. Check actual fills and dates. The native emulator queues
orders at the next event, waits for selling proceeds, reserves a cost
haircut and skips orders below $10. Portfolio marks and dividend handling
can differ from the independent replay. Treat a no-trade run as invalid.
