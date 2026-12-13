# ETF allocation experiment, 2026-12-13

This specification precedes computing the new rules' historical results.
The markets and earlier experiments are already familiar. A chronological
split here measures stability. Only future observations can be truly unseen.

## Hypothesis

Keeping a diversified equity position during weak trends may limit the cost
of missing sharp rebounds. Partial cuts in sustained declines and volatility
spikes may reduce the damage from using daily leverage. Gold is a persistent
concentration risk. A separate test will replace it with bills.

## Fixed rules

* **Guarded 2x** is the primary rule. Start with 35% SSO, 35% QLD and 30%
  GLD. Halve the SSO allocation when SPY closes below its 200-session mean.
  Halve QLD independently on the same QQQ condition. When the annualized
  sample standard deviation of 21 daily SPY simple returns exceeds 30%,
  halve both remaining equity allocations. Use 252 sessions per year.
  Put released capital into IEF if IEF is above its own 200-session mean,
  otherwise BIL. No borrowing, short sales or derivatives at account level.
* **Guarded 1x** and **Guarded 3x** replace the two equity funds with SPY
  and QQQ, or UPRO and TQQQ respectively. Signals still use SPY and QQQ.
  This isolates what the leverage buys and what it costs.
* **Stack** holds 25% UPRO, 25% TQQQ, 25% GLD and 25% IEF. Apply the
  same volatility cut but no equity moving-average cut. Replace IEF with BIL
  below or at its mean. Put any released equity capital into BIL.
* Controls hold the unmodified starting allocations at each leverage level
  and the four equal weights. Also compare buy-and-hold SPY, QQQ, an equal
  blend of SPY and QQQ, and SSO alone. A retrospective control holding
  average portfolio weights is a diagnostic, ineligible for selection.

Use the first observed close of each ISO week as the signal. At the next
close rebalance the entire book if any weight is at least three percentage
points away from target. Exact daily fund returns include path dependence,
fees inside fund prices and distributions. Use split-adjusted closing prices
for signals, adjusted close for returns and no future prices for sizing.
Measure turnover as purchases plus sales per unit of equity. Charge 5 basis
points per side, including initial entry, and repeat at 23.2 and 50.
No annual resets, taxes, cash contributions or hand-picked exclusions.
Use a cash-funded independent simulation. The separate IntelliStock engine
test uses the broker's own delayed fills, cash availability, quotes, order
minimums and transaction model. Record and explain any differences.

## Evaluation before selection

* Use actual funds with a common primary start in June 2007, and from
  March 2010 for rules requiring 3x funds. End at the last complete session
  through December 11, 2026. Compare 5 and 10 trailing calendar years,
  all available rolling 5- and 10-year windows, pre-2020 and 2020 onward.
  Use continuous daily curves and matching benchmark closes. Separate
  pre-inception proxy stress tests from realizable history.
* Measure annual compound return, maximum peak-to-trough loss including
  the initial balance, volatility, turnover, time under water, annual returns
  and monthly participation. Classify months by same-month SPY total return
  above +2%, below -2% or between. Those labels are descriptive only.
* Compare the timing rule to static mixes, replacing gold with BIL,
  moving the signal day, changing the average to 150 or 250 sessions,
  moving the volatility threshold to 25% or 35%, and delaying execution
  an extra session. These are diagnostics. No picking new parameters.
* Quantify uncertainty by resampling common blocks of monthly returns.
  Report simultaneous inference across the active family and test whether
  simple market exposure explains apparent outperformance. Treat overlapping
  rolling windows as descriptive, never independent observations.
* Research screen for a strong candidate, set before results, is at least
  three percentage points annualized over SPY and positive excess over QQQ
  over **both** trailing horizons after 5 bp costs, still ahead of SPY under
  the 23.2 bp stress. Show losses and period dependence even on a pass.
  An advantage attributable to market leverage or one asset is a risk
  exposure, not evidence of prediction. A screen pass cannot authorize
  trading. No automatic promotion and no change to existing strategies.
* Record any subsequent ideas, changes and failed trials separately. Keep
  the primary result regardless of whether another rule finishes ahead.
