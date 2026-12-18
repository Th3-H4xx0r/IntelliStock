# ETF allocation paper lane (Slow 2x)

Instance `slow2x-etf-paper` runs the frozen `slow_2x` rule of
`backend/strategy_etf_allocation.py` on the Alpaca **paper** account
PA3IBY5S84PG. It is a paper observation. Nothing here funds or starts a
real-money account.

## What it does

- **Rule:** 35% SSO, 35% QLD, 30% GLD. An equity leg moves to BIL when its
  index (SPY for SSO, QQQ for QLD) closes below both its 200-session average
  and its close 252 sessions earlier.
- **When:** once a week, on the session after the week's first session
  (normally Tuesday), from completed daily closes. The first scheduler tick in
  the window is 10:00 New York. It trades only when a weight is 3 points or
  more from target.
- **Capital:** it seeds once with min($6,000, account cash). After that it
  sizes off its own holdings only, so buys never exceed its own sales and
  account cash is never added.
- **Order of work:** sells go first. Buys follow on a later tick once the
  account's cash covers 98% of them, and at 15:40 whatever the cash covers.

## Safety

- The lane returns `{}` on every live tick unless
  `strategy_etf_allocation_paper_live_enabled` is true, the profile is
  `slow_2x`, and the brokerage is verified as Alpaca paper on fresh reads
  (`strategy_lab_live.verify_paper_account`). Real money is always refused.
- `broker.py` registers the lane's order limits only for a live broker on an
  Alpaca paper account whose document carries that flag.
- Backtest document 212 does not carry the flag and is unchanged.

## Operate

1. Stop `lab-blend-paper`. Cash, the drawdown stop and open orders are
   account-wide, so two running instances on this account interfere.
2. After the code is deployed: `python3 scripts/etf_allocation_paper_setup.py`.
   It creates the document and the instance, stopped.
3. Start the instance from the Instances tab. Lines tagged
   `StrategyEtfAllocation[paper]` in the live log say what each day decided.
4. To stop: stop the instance. Positions stay until sold by hand.

## Known limits

- The instance's stock list starts with two unused funds (UPRO, TQQQ). The
  live launcher's first two stocks are read by `broker.py` as an unused key
  and secret and never reach the lane. Keep them first if the list is edited.

- The engine backtest decides in the morning and fills at the next close. This
  lane fills intraday on the decision day, about a session earlier.
- A restart between the sells and the buys loses the stored buy plan. The lane
  then re-sizes from what it still holds, which can leave sale proceeds as
  account cash. It never adds cash.
- The drawdown stop reads whole-account equity, which includes positions other
  instances left in this account.
- This account's Alpaca login is shared with `f14-paper`, and Alpaca allows
  one market-data websocket per login. Keep `market_data_stream: false` on the
  `f14-paper` Instances row so this instance always gets it. Without the
  stream its buys rely on one REST quote per tick, and the order gate refuses a
  buy whose quote is over 30 s old. A refused buy is not retried until the next
  weekly rebalance, so its sale proceeds stay as account cash.
