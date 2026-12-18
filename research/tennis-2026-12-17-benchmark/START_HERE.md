# Starting prompt for Claude

Implement a prediction-only tennis engine in my IntelliStock repository. The goal is to measure how reliably we can predict match winners and how our forecasts compare with Kalshi and Polymarket.

Read the repository’s AGENTS.md, then read [CLAUDE_HANDOFF.md](CLAUDE_HANDOFF.md) in full. This folder contains the unpacked audit, the [ZIP package](IntelliStock-tennis-Claude.zip), the [prediction ledger](ledger.csv.gz) and the [earlier research](tennis-2026-12-17/README.md). Use these local paths wherever the handoff refers to the original research directories.

## Validate the evidence first

Reproduce the historical backtest from a clean directory using the handoff instructions. Independently check data quality, leakage, survivorship bias, probability calibration and model overfitting. Audit feature availability, chronological splits and cutoff times. Explain discrepancies before proceeding.

| Minimum confidence | Historical accuracy |
|---|---:|
| All 593,718 graded predictions | 67.29% |
| 60% | 73.49% |
| 70% | 80.01% |
| 80% | 86.67% |
| 90% | 93.94% |

Treat these figures as historical benchmarks. At 90% confidence the model covered only 3.36% of graded matches, and ranking alone got 93.44% on those same matches. Compare against ranking, Elo and contemporaneous exchange prices on matched fixtures. Keep an untouched evaluation period for any proposed improvements.

## Plan and implement

Inspect the existing soccer, Kalshi, database, model training, scheduling, backtesting, API, web and iOS code. Follow GitNexus impact and change-detection requirements. Produce an implementation plan with dependencies, risks, tests and rollback steps. Then proceed through the supported phases autonomously. You may use parallel subagents for research, implementation, testing and independent review.

1. Reproduce the 18-feature pre-match model for ATP and WTA singles. Preserve the verified benchmark alongside any experimental variants.
2. Build dated data ingestion, player identity resolution, feature generation and isolated historical replay. Ensure information available after each prediction cannot affect it. Include adversarial leakage tests.
3. Add immutable, timestamped forward forecasts and automatic grading. Record all eligible matches and skips. Preserve original forecasts through corrections and model changes.
4. Add read-only Kalshi and Polymarket comparisons. Store observed prices, quote times, model version, probabilities and results. Display matched coverage and missing data.
5. Build the web dashboard and iOS views. Show upcoming matches, contributors to predictions, results, calibration, accuracy, Brier score, log loss, sample sizes and confidence intervals. Support filters by tour, tournament, surface, confidence and date. Enable historical replay and forward tracking.
6. Implement model versioning and controlled retraining with genuine held-out evaluation. Keep promotion manual initially.
7. Separately research point-by-point feeds, prices, licensing, latency and historical availability. Once reliable data are available, evaluate live updates using score, serve and return performance, break opportunities, errors and momentum. Compare Bayesian and Markov approaches with the first-set leader and live market prices. Keep this cohort separate from pre-match results.

Preserve existing strategies and running instances. Do not place orders, access trading accounts, purchase subscriptions, deploy or modify production. Keep the feature disabled by default. Document external blockers and continue independent work. Finish with test results, remaining limitations and a concise summary of changes.
