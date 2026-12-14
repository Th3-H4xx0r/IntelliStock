# Offline tests of stock selection, options and funding

These modules are for testing hypotheses using data supplied by the researcher.
They have no broker connection, account configuration, network calls or order
routing. Run `python -m pytest -q` in this directory with pandas, NumPy and
pytest installed. No history or user-specific records are required for the
tests. The tests check accounting and chronology. Predictive performance
requires separate evidence.

## Before scoring a candidate

Record the calendar, start and end rules, initial contribution, eligible
universe, release times, execution assumptions and comparisons before measuring
results. Compare the same principal, window and cost assumptions to buy and
hold and to a risk-matched alternative. Preserve every variant and zero-trade
path. Keep selected examples and overlapping windows separate from any
prospective sample.

## Independent ETF ledger

Use `cash_study.allocation_panel` to calculate unlagged close weights.
`cash_audit.prefunded_replay` fixes dollar purchases and sell quantities
after the first close each week. Execution occurs at least one session later.
It permits no borrowing, no immediate reuse of unsettled sales and no use of
dividend cash before payment. Inventory on the evening before ex-date determines
entitlement. The ledger distinguishes receivables, settled cash, holdings,
assumed trading friction and regulatory charges. The caller must supply the
exchange sessions and settlement calendar, nominal-to-adjusted share factors
and separate distribution events in matching units. Use the unadjusted
execution basis for fees. Fractions at a price proxy require separate live
feasibility checks. Market gaps can invalidate a fee reserve, in which case
the simulation stops. Ending holdings remain marked, without a fictitious exit.

## Stocks

`stock_strength.stock_targets` ranks the price change from t−253 to t−22
for execution at t. Membership must be known by t−1. The latest month is
skipped. Multiple share classes share one issuer seat. Missing seats stay
in cash. The optional broad trend filter also uses only the previous close.
Use a historically dated member list, verify corporate events and retain
delisted securities. The ranker cannot repair an incomplete universe.

## Calls

`call_scenarios.replay_call` is a descriptive comparison using a chain
observed on the modeled entry date. Its allowance is an approximation.
For a decision made before the execution session, use
`prior_calls.plan_prior_call` on the signal chain with cash known at that
time. Select one contract by expiry then distance from the target strike.
Reject weak, ambiguous or unaffordable quotes. Lock its prior ask as the
maximum price. Present at most one order per session, selected before learning
whether it fills. Do not try another strike or ticker after observing an outcome.

`prior_calls.replay_prior_call` evaluates an unchanged contract against
a subsequent observation. Charge the entire limit if the displayed ask is
at or below it. Sell at the later bid with sufficient size. Both sides carry
a separate per-contract execution allowance and explicit fees. A missing sale
takes a full loss and `call_scenarios.settled_trials` keeps the position
blocked through expiry. This assumes nonexercise is effective. Actual exercise
and broker liquidation can lead to different obligations. No option writing
or margin is modeled. Quote snapshots cannot prove fills, even with size.
Supply a net, contemporaneous share multiple to compare shares. An expired
contract database with stable identifiers is needed to verify deliverables.

## Assumed fees

[Alpaca's published retail schedule](https://files.alpaca.markets/disclosures/BrokFeeSched.pdf)
and [regulatory fee documentation](https://docs.alpaca.markets/us/docs/regulatory-fees)
define the constant fee scenario in `retail_fees.py`. The
[SEC rate notice](https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2)
illustrates why rates cannot be treated as historical constants when
reconstructing brokerage statements. The scenario rounds each fee component
up separately on each modeled fill. This can exceed daily aggregation.
Update rates and verify account terms before any future analysis. Taxes,
subscription costs and special routing are outside the simulation.
