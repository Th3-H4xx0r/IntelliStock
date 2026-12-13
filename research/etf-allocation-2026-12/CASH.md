# Cash-funded allocation and option replay

These are research tools. The weekly ETF adapter still requires the backtest process flag, an enabled strategy, daily data and an emulator. The option studies are offline only. There is no order or account interface in them. No account records or quote data are distributed here.

## Additional weekly profiles

The signal for each stock sleeve uses its own unleveraged index ETF. Define the daily boundary as the lesser of its 200-session simple moving average and its close 252 sessions ago. An ordinary Slow sleeve is active at or above this boundary. Missing history prevents a trade. The new profiles use the same prior-close and three percentage point rebalance convention as the [existing catalog](README.md).

| Adapter profile | Independent panel key | Days required | Rule |
|---|---|---:|---|
| `smooth_1x`, `smooth_2x`, `smooth_3x` | same | 272 | Multiply each 35% stock weight by the fraction of the last 20 days that Slow was on. Keep 30% GLD. |
| `band_2x` | same | 315 | Move each 35% sleeve off below 99% of its boundary and back on above 101%. Retain the previous state in between. |
| `reserve_2x` | `reserve_slow` | 253 | Apply Slow to 30% SSO and 30% QLD. Retain 20% GLD and at least 20% BIL. |
| `barbell_2x` | `barbell_smooth` | 272 | Apply the 20-session fraction separately to 35% SPY and 45% QLD. No gold. |

Unallocated weights go to BIL. The band adapter replays 63 sessions of decisions, initialized on. The independent panel carries its state throughout the dataset. They can differ if an inactive sleeve stays inside the band for at least 63 days. This never occurred on the comparison dates in the research input. No performance guarantee follows from that parity check.

The suffix describes the daily objective of the leveraged funds, not portfolio leverage. The fully active Slow 3x mix has about 210% stock-index exposure plus 30% gold before drift. Daily resets and volatility matter. See the [SEC investor bulletin](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-alerts/sec).

## Self-funded replay

`cash_study.allocation_panel` expects a sorted daily close DataFrame with SPY, QQQ, SSO, QLD, UPRO, TQQQ, IEF, GLD and BIL. Provide history for the signals before slicing the study. Split-normalize fills, marks and per-share distributions to the same share basis. Use unadjusted-for-distributions prices. Never credit distributions twice.

```python
from cash_study import allocation_panel, cash_period, settled_path

# Inputs supplied by the researcher. The first date is the base close.
target = allocation_panel(closes)["band_2x"].loc[dates]
positions = target.columns
orders = []
ledger = settled_path(
    target, opens.loc[dates, positions], closes.loc[dates, positions],
    sale_release_offsets, dividend_events, starting_cash,
    bps=5, audit=orders, cap_targets=False,
)
print(cash_period(ledger))
```

Use the first close of each week to submit budgets. Execute at the next session's open using fractional shares rounded down. The default minimum buy is ten dollars. For a passive control use a constant weight frame and `passive=True`. To apply a comparable weekly target ceiling to a benchmark, use its constant weights with `passive=False, cap_targets=True`. Market appreciation can take holdings above this sizing ceiling. No outside funds or proceeds from an unsettled sale finance a purchase.

`sale_release_offsets[i]` is the integer session index of a sale's settlement. It can exceed the test end. Dividend events are tuples of ex-session offset, first payable session offset, zero-based position column, and cash per share. Receivables contribute to NAV. Trade budgets can use the proceeds after settlement close. Use a jurisdiction-appropriate calendar, including changes in the [US settlement cycle](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/new-t1-settlement-cycle-what-investo). The simulation omits taxes and interest on uninvested cash. Some brokers do not allow fractional orders on every fund.

## Long-premium experiment

`chain_replay.monthly_contracts` takes a price series with complete sessions and at least 200 observations of history, a snapshot table, the right (`c` or `p`), and early closes. Snapshot columns are `dt, expiry, strike, cp`. Use ordinary 100-share deliverables and actual historical strikes on a nonsplitting underlier. Deduplicate contracts, check dates and remove invalid markets before creating the lookup.

1. After the first regular close of each month, select the expiry nearest 42 days in the 35–49 day interval. Target a call 3% above spot or put 5% below. Resolve ties by earlier expiry and lower strike. Never substitute a liquid strike for a rejected selection.
2. Supply `replay_premiums` with the complete session index including base close, choices, a quote dictionary keyed by (date, expiry, strike, right) with values (bid, ask, bid size, ask size), and a self-contained reserve. Pass the same early-close list. The reserve can be combined with a separately funded passive core.
3. Require positive size and at most a 20% relative spread at decision and entry. Buy one at the next session's ask within both the ticket and annual gross debit limits. The optional trend gate requires a close above the 200-day mean for calls or below it for puts.
4. Exit at a sized bid with at most 14 days remaining. Retry missing markets. Zero invalid marks and separate terminal marks from settled exits. Default costs are one dollar per contract on each side. Quote snapshots do not demonstrate real fills or synchronized quotes.
5. If an exit fails entirely, model loss of the premium under a confirmed nonexercise instruction. Verify the actual account's exercise rules and ability to submit such instructions separately. Auto-liquidation can fail. Physical delivery can exceed the entire account even for a fully paid option. See [Alpaca's Broker API expiration FAQ](https://docs.alpaca.markets/us/docs/options-expiration-0-dte-faq).

## Fully collateralized experiment

`collateral.replay_collateral` takes a daily Open/Close frame for one instrument, a map of scheduled entry dates to expiry sessions, a map of dates to one-expiration quote frames, a mapping of sale dates to settlement dates, a dividend mapping of ex date to (payment date, amount per share), and initial principal. Quote fields are `date, expiration, call_put, strike, bid, ask`, with `Put` or `Call` as the side. Use timestamps throughout.

Only sell a put if 100 times the strike plus the assignment fee fits settled cash and the specified concentration cap. Require an existing lot for each written call. Mark remaining shares at the end. In the put-only variant, sell assigned stock next open and wait for settlement. The wheel variant keeps the lot until called. A decline through the strike can overwhelm years of premiums. Short contracts can be assigned early. See [FINRA on assignment](https://syndication.finra.org/content/trading-options-understanding-assignment).

Between sparse snapshots, NAV is deliberately missing while a contract is open. Any drawdown from the remaining checkpoints is a lower bound on the magnitude of loss. Expiry assignment inferred from the underlying close is a scenario. The early stress accelerates assignment and removes premium income. Neither model can reconstruct individual exercise decisions, trading halts, or after-hours price changes.

## Replication and limits

The [historical ETF options mirror](https://github.com/anahatsingh-ui/options-dataset-hist/tree/37f6c456fe1a4775c875673fb8ef907d5cd2fd66), [SPY supplementary archive](https://www.kaggle.com/datasets/dudesurfin/spy-options-eod-volatility-surface-2010-2023), [QQQ supplementary archive](https://www.kaggle.com/datasets/kylegraupe/qqq-daily-option-chains-q1-2020-to-q4-2022) and [DoltHub snapshots](https://www.dolthub.com/repositories/post-no-preference/options) have different coverage. Inspect the actual rows and exchange calendar, including shortened days, quotes with no size, and missing maturities. Verify deliverables and licenses before use. ETF quotes cannot validate fills for a cash-settled index.

Run the focused offline checks from this directory with `python -m pytest -q test_cash_research.py` and NumPy, pandas and pytest installed. Broker-adapter checks run separately under the backend test suite.
