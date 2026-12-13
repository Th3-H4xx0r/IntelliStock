# Verify a daily ETF allocation replay

`audit.py` reads saved JSON and CSV files offline. It has no credentials, API connection or permission to place orders. Use the same daily files as the [research replay](README.md), Python 3.11+, pandas 2+, NumPy and exchange-calendars 4.x.

1. After deployment, run `python3 scripts/check_deployed_code.py origin/main` against a freshly fetched reference. Both allocation modules must match the server.
2. Export the finished backtest's full summary and graph data into a private directory. The graph must include portfolio history, prices and transactions. The short equity-curve preview is insufficient. Keep account exports and price files out of Git.
3. Run the offline check. A missing first fill, missing session, wrong fund or failed ledger check exits with an error.

```sh
python3 research/etf-allocation-2026-12/audit.py /private/summary.json /private/graph.json --prices /private/funds
python3 -m pytest -q research/etf-allocation-2026-12
```

The test assumes the current once-daily engine and an initial balance that can fund its orders. A decision uses a prior completed week-opening close. A 24-hour queue moves the fill to the following session close, including short days. The graph may also contain carried holiday rows. The audit counts them separately. It uses the first eligible entry and rejects late starts even if the broker reports a finished test. A valid strategy that deliberately waits for its first signal needs a different check.

Price disagreement over 5% triggers investigation. Smaller gaps can move a discrete rebalance or trend decision. Inspect the largest difference even on a pass. The test independently matches fills to midpoints, cash, shares, snapshot values, drawdown and final wealth. It reports implicit broker income and values the final shares at the last close separately from the earlier morning mark. It preserves the broker's transactions and cash accounting. It cannot certify the source's information timestamps, unreported distributions, signal history before launch or achievable execution. All return figures are fractions. Costs are basis points per dollar traded.
