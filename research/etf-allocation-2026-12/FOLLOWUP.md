# Alternative exits, December 13, 2026

The first study showed the cost of always retaining some equity risk.
These six exploratory comparisons were specified **after** seeing that
result. Keep the primary result and the four fixed controls in the
[original study](README.md). All history here is retrospective.

Both exit rules keep the same weekly dates, three-point trading band,
next-close model, 35% per equity leg and 30% gold. Freed weights go to
BIL. The volatility and IEF switches are omitted. The 1x, 2x and 3x
choices use the same pairs of funds as the original experiment.

* Slow exit (`slow_2x` leads this follow-up) sells an equity leg only
  when its unleveraged ETF closes below both its 200-session average
  and its price 252 sessions ago. Otherwise it carries full weight.
* Multiple horizons (`multi_2x` and its leverage variants) deploy one
  third of each leg for every strictly positive 63-, 126- and 252-session
  price change. Both rules require 253 completed aligned closes.

## Independent total-return model

All windows through December 11, 2026. Each purchase or sale costs
5 basis points unless specified. Maximum losses are peak to trough.

| Profile | 5y annual | 10y annual | 10y max loss | 5y annual at 23.2 bp | 10y annual at 23.2 bp |
|---|---:|---:|---:|---:|---:|
| `SPY` | 9.88% | 13.80% | −33.72% | 9.88% | 13.80% |
| `QQQ` | 10.64% | 19.08% | −35.12% | 10.64% | 19.08% |
| `slow_1x` | 11.76% | 14.33% | −17.38% | 11.38% | 14.02% |
| `slow_2x` | 13.36% | 20.95% | −30.98% | 12.96% | 20.58% |
| `slow_3x` | 13.81% | 26.61% | −42.87% | 13.37% | 26.18% |
| `multi_1x` | 10.92% | 13.00% | −15.23% | 10.10% | 12.26% |
| `multi_2x` | 12.62% | 18.93% | −27.23% | 11.79% | 18.13% |
| `multi_3x` | 14.04% | 24.31% | −38.06% | 13.17% | 23.46% |

The three higher-return cases, Slow 2x, Slow 3x and Multi 3x, passed
the original trailing-return screen. A fixed 2x mix beat Slow 2x over
both windows but lost 68.78% from its peak in the long sample. Slow
2x lost 15.70% in 2008 and 21.40% in 2022. SPY lost 36.79% and 18.18%
respectively. Actual 3x funds begin too late to observe 2008 in this test.
Through December 11 of 2026, all four 2x and 3x follow-ups were down
while both stock benchmarks were up.

## Why this does not establish an edge

* **Window choice.** Slow 2x beat both benchmarks in 55.0% of rolling
  five-year and 36.1% of rolling ten-year windows since 2007. Slow 3x
  managed 85.5% and 100% respectively, using only data since 2010.
  Thousands of overlapping windows represent fewer than two disjoint
  decades. There is no independent live sample.
* **Exposure.** A constant mix set retrospectively to the Slow 2x
  average holdings returned 13.98% and 21.51% annualized, slightly
  ahead at both horizons. Substituting BIL for GLD pushed Slow 2x
  down to 9.89% and 17.74%. The result depends on gold and leveraged
  US large caps. This retrospective comparator cannot be selected.
* **Execution.** An extra session of delay takes Slow 2x to 19.07%
  and 23.77%. Moving the signal to Friday gives 15.06% and 18.52%.
  Keep the original execution specification. A favorable timing change
  chosen after inspection would exaggerate the evidence.
* **Input revisions.** Rebuilding leveraged market returns using
  [issuer distributions](https://www.proshares.com/our-etfs/leveraged-and-inverse/qld)
  shifts the five-year Slow 2x figure to 13.34%. A QLD distribution
  discrepancy on September 20, 2023 moves the October 30 fixed 2x
  gold weight deviation from 2.977 to 3.008 percentage points. The
  extra rebalance and later changes move its five-year result to 14.14%.
  Small data differences can alter discrete trading paths.
* **Multiplicity.** `expanded.csv` repeats the resampling with all
  14 profiles. With six-month blocks the Slow 2x annual log gap to
  QQQ was 0.40 percentage point with a pointwise 95% interval from
  −3.56 to +4.31. The family-adjusted one-sided p-value was 0.868.
  Slow 3x reached 0.025 against SPY but 0.145 against QQQ. The family
  omits other strategies previously tried. Historical excess returns
  alone do not support automatic promotion.

Use the same reproduction command in the [README](README.md). Extra
costs, weekday checks, delay, gold substitution and matched holdings
appear beside the original comparisons. Distribution reconstruction
is a separate data-quality check. This code has no trading permission.
