# VWAP cross: replaying a QQQ options scalper on the engine

Date: 2026-12-04. Branch: feat/strategy-vwap-cross. Lane: `strategy_vwap_cross`
(class `StrategyVwapCross`). Status: built and unit-tested. **It has never run
on the engine.**

**Expected result: flat to negative after costs.** The operator's own two-year
replay of this rule on QQQ minute bars showed no edge over random entries. The
engine run checks that verdict under the engine's own fills and costs. It is
not expected to find an edge the replay missed.

| File | Role |
|---|---|
| backend/strategy_vwap_cross.py | Pure rules: bars, VWAP/EMA/ATR, crosses, sizing, exits, brakes, the state machine |
| backend/strategies/strategy_vwap_cross.py | Wrapper: live refusal, emulator, cache, order payload |
| backend/tests/test_strategy_vwap_cross.py | Pure tests |
| backend/tests/test_strategy_vwap_cross_run_once.py | Wrapper tests, plus one session on the real PortfolioEmulator with next-step fills |
| backend/backtest_bar_snapshot.py | Lane added to NO_REWIND_LANES (no per-bar emulator deep copy) |

## The recovered rules

The bot was reverse-engineered from its posted trades. As far as they could be
recovered, its rules are:

1. Signal symbol QQQ, 1-minute bars (Alpaca IEX). At each minute close, if the
   close crosses ABOVE the session VWAP or the 50-period EMA of 1-minute closes
   (previous close <= line, this close > line), it goes long by buying a call.
   If the close crosses BELOW either line, it goes short by buying a put.
   Session VWAP = cumulative typical price (h+l+c)/3 x volume from 09:30 ET,
   reset daily. EMA50 runs continuously over regular-hours 1-minute closes
   across days.
2. It enters about 1 second after the minute close. It holds one position at a
   time. Entries fall between 09:31 and 15:45 ET.
3. Size: contracts = 14.5 / ATR, where ATR = mean(high - low) of the last 14
   one-minute bars. That risks roughly a fixed $1,000 per stop.
4. Exits are checked continuously. It takes profit after QQQ moves about
   0.5 x ATR(entry) in its favour and stops out after about 2 x ATR against it.
   It is flat by the close.
5. Per-day profit and loss brakes stop it for the day. The thresholds are
   unknown.

## How the lane expresses them

- Signal, ATR and exit levels are all computed on `signal_symbol` (QQQ).
- The engine is long-only and has no option pricing. A long is held as
  `long_symbol` (TQQQ) and a short as `short_symbol` (SQQQ).
- Size: notional = risk_per_trade_usd / (sl_atr_mult x ATR / price x leverage),
  capped at max_position_pct of NAV (at most 1.0, since there is no margin).
  With leverage 3, a 2 x ATR stop on QQQ loses about $1,000 on the ETF leg.
- Choices the recovered rules leave open:
  - A bar that crosses one line up and the other down is no signal.
  - The VWAP restarts each session, so the first bar (09:30-09:31) cannot cross
    the VWAP. It can cross the EMA.
  - A cross while a position is open or an order is unfilled is ignored. There
    is no reversal, and a signal bar is used once.
  - TP and stop trigger on the bar's high/low (`exit_on_bar_extremes`). A bar
    that touches both counts as a stop.
  - A brake compares NAV with the NAV at the day's first step, so it counts
    costs and any open position. A tripped brake blocks new entries for the
    rest of the day. An open position still runs to its TP, stop or 15:55
    flatten. Both brakes are off (null) by default.
  - On a 13:00 early close the last entry moves to 12:45 and the flatten to
    12:55.
  - Any TQQQ/SQQQ position the lane did not open is sold, so run this lane
    alone in its document.

## What the engine gives the lane at granularity "60"

This was read from broker.py on main 490795bf and matches "Engine facts" in
docs/superpowers/specs/2026-11-30-strategy-lab-lane.md.

- **Calls.** Granularity "60" fetches Alpaca **1Min** bars
  (`_time_increment_to_alpaca_timeframe`). The lane is called once per minute
  from 08:00 to 23:00 ET on weekdays (the legacy 05:00-20:00 PT backtest
  window), holidays included.
- **Data.** `data` is the price history of the instance's stocks: raw Alpaca
  bars (t, o, h, l, c, v, ...) stamped at their OPEN, extended hours
  included. A bar is present only once `t + 1 min <= now`, so the lane gets
  real intraday OHLCV, not just a price per tick. The lane re-applies that
  boundary itself (`new_closed_bars`): a decision at T uses only bars that
  printed strictly before T. It drops extended-hours bars and reads only the
  bars that are new since its last call.
- **Universe.** broker.py has no universe hook for this lane. QQQ, TQQQ and
  SQQQ get bars only if they are instance stocks.
- **Fills.** An order decided at step T is stamped
  `execute_not_before = T + 60 s` (`execution_delay = backtest_increment_td`).
  It fills at the start of the next step, before any lane runs, at the close of
  the bar that completes at T + 1 min, through the run's cost model.
- **Settlement.** The emulator holds back 5% of every sale's proceeds for 24
  hours. `get_cash()` counts that money but `get_buying_power()` does not,
  and the lane sizes buys from buying power. A buy sized from cash during the
  test session was refused: $361k wanted, $298k spendable.

### What next-step fills mean for a ~2-minute hold

The bot enters about 1 s after the signal bar closes. The lane fills about
60 s after it, at the next bar's close. Every exit is one bar late in the same
way: the TP or stop is detected on bar k and filled at the close of bar k+1,
never at the level.

With a median hold of about 2 minutes, that delay is half the trade at each
end. The TP is 0.5 x ATR, about 0.15 QQQ dollars at QQQ ~500 and ATR ~0.3,
and one ordinary 1-minute move is that big. So the fill prices decide most
trades, not the levels. Expect the engine's P&L per trade to be roughly the
next-minute drift after a cross, minus costs, not the bot's +0.5 ATR / -2 ATR
payoff.

## Fidelity gaps (engine version vs the bot)

1. **ETF proxy instead of options.** TQQQ/SQQQ give about 3x QQQ's minute
   return, linearly. There is no option convexity, theta, IV change or option
   spread.
2. **Bar-step exits instead of tick exits.** Exits are checked once per closed
   1-minute bar on its high/low. A bar that touches both levels is a stop
   (pessimistic). The fill comes one bar later at the close.
3. **Next-step fills.** Entries and exits both fill one bar late, as described
   above.
4. **VWAP source.** The VWAP uses Alpaca bar volume from the brokerage's
   `alpaca_data_feed`. IEX matches the bot; SIP volume weights differ. If a
   session's bars carry no volume, the VWAP falls back to a **time-weighted
   mean of the typical price** (`vwap_source: "time"` in the lane state). A
   bar without a usable high/low adds |close - previous close| to the ATR
   instead of high - low. Alpaca bars normally carry both volume and high/low,
   so neither fallback should fire on real data.
5. **Sizing.** The risk sizing matches the bot's fixed dollar risk only while
   the notional stays below the NAV cap. At ATR ~0.3 and QQQ ~500 a $1,000 risk
   is about $280k of TQQQ. On $100k the cap binds and every trade is the whole
   book. Use a large initial_cash, see below.
6. **Settlement drag.** The 5% / 24 h holdback shrinks buying power by about
   5% of each trade's notional until the next day. On $1M, the 50-trade
   synthetic test day cut buying power to $298k by 15:26.
7. **Costs.** The default is a flat 23.2 bps per side, about 46 bps round trip.
   A TP moves the 3x leg about 3 x 0.5 x 0.3 / 500 = 0.09%, so at the default
   cost every winning trade loses money. `equity_cost_tiers: "etf-measured"`
   charges 2.0 bps per side on TQQQ/SQQQ (measured on market orders of $5k or
   less) and is the fair read. Larger clips may cost more.
8. **Brakes are unknown** and off by default.
9. **Missing minutes.** IEX can have minutes with no QQQ prints. A cross
   compares consecutive available bars.

## Operator steps (after merge and deploy)

Check that production runs the commit first:
`python3 scripts/check_deployed_code.py`. Every call below goes through the
API, for example with `scripts/_api.py`'s `call(method, path, body)` or the
intellistock MCP tools. Post backtests **one at a time**: wait for the run to
finish before posting the next.

1. **Create the strategy document** with `POST /strategies`. This is the full
   lane config with the lane switched on:

```json
{
  "name": "Strategy VWAP Cross lab",
  "strategies": [
    {
      "strategy": "strategy_vwap_cross",
      "weight": 1.0,
      "execution_position": 10,
      "decision_phase": "pre",
      "execution_scope": "run_once",
      "conditions": {},
      "config": {
        "strategy_vwap_cross_enabled": true,
        "signal_symbol": "QQQ",
        "long_symbol": "TQQQ",
        "short_symbol": "SQQQ",
        "leverage": 3.0,
        "use_vwap": true,
        "use_ema": true,
        "ema_period": 50,
        "atr_period": 14,
        "tp_atr_mult": 0.5,
        "sl_atr_mult": 2.0,
        "exit_on_bar_extremes": true,
        "risk_per_trade_usd": 1000.0,
        "max_position_pct": 1.0,
        "entry_start_et": "09:31",
        "entry_end_et": "15:45",
        "flatten_et": "15:55",
        "daily_profit_brake_usd": null,
        "daily_loss_brake_usd": null,
        "core_band_pct": 0.01,
        "min_order_usd": 25.0,
        "cost_haircut_pct": 0.006,
        "broker_max_single_position_pct": 1.0,
        "honour_single_position_cap": true
      }
    }
  ]
}
```

2. **Create a backtest-only instance** with `POST /instances`. Do not start
   it: a live tick is refused anyway, and the lane exists for backtests only.

```json
{
  "id": "strategy-vwap-cross-lab",
  "name": "Strategy VWAP Cross lab (backtest only)",
  "strategy_id": <id returned by step 1>,
  "granularity": "60",
  "brokerage_id": "<an Alpaca brokerage you allow for market data>",
  "stocks": ["QQQ", "SQQQ", "TQQQ"]
}
```

   The brokerage only supplies data credentials and the bar feed. A backtest
   never sends orders to it. Use `granularity`, not
   `granularity_time_increment` (see scripts/hx_lab_setup.py). If the
   instance already exists, link the document with
   `POST /instances/strategy-vwap-cross-lab/link-strategy`
   (`{"strategy_id": <id>}`) and add each stock with
   `POST /instances/strategy-vwap-cross-lab/stocks` (`{"symbol": "QQQ"}`, ...).

3. **Queue one 1-minute backtest** with `POST /backtests`. Start with a
   single month to check the wiring and the runtime:

```json
{
  "instance_id": "strategy-vwap-cross-lab",
  "stocks": ["QQQ", "SQQQ", "TQQQ"],
  "start_date": "2026-10-01",
  "end_date": "2026-10-31",
  "granularity": "60",
  "initial_cash": 5000000,
  "evidence_mode": "off",
  "equity_cost_tiers": "etf-measured"
}
```

   - `granularity` must be `"60"`. This is the one lane where the usual
     "900" is wrong: at 900 the bars are 15-minute and the lane refuses to
     trade ("needs 1-minute bars").
   - `initial_cash` 5,000,000 keeps a ~$280k clip below the NAV cap and the
     settlement holdback, so the dollar-risk sizing binds as it did for the
     bot. Read the result in dollars (about $1,000 risked per trade), not
     percent.
   - `equity_cost_tiers` needs `evidence_mode: "off"`. To see the stress
     case, run the same window again without it (flat 23.2 bps).

4. **Poll** with `GET /backtests/{id}/status` until it finishes, then read
   `get_backtest_summary`. The lane writes one line per order to the
   backtest log: `StrategyVwapCross <date> <HH:MM> ET | ENTER long TQQQ ...`
   or `... | EXIT TQQQ (take_profit|stop|flatten|orphan|wrong_leg)`.

**Runtime.** This is an estimate; nothing has been timed. A run makes about
900 steps per weekday (08:00-23:00 ET). On every step the broker rebuilds each
instance symbol's history as a list, which grows to hundreds of thousands of
1-minute bars over a long window. Two years is about 450k steps plus that
growing slice, so expect many hours. Run the month first. Then cover the two
years in quarterly windows, posted sequentially. Each window carries its own
90-day warm-up and the lane is flat every night, so splitting changes almost
nothing. The EMA reseeds from the last ~4 sessions of the warm-up, which is a
negligible difference after a few hundred bars. VWAP and ATR rebuild within
minutes, and on 5M neither the NAV cap nor the settlement holdback binds.

**No control arm is built in.** The operator's replay judged the rule against
random entries. This lane has no random-entry mode, so the engine number is
the absolute result net of costs.
