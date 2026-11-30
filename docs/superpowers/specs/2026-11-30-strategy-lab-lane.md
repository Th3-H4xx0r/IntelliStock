# Strategy Lab lane (backtest only)

Date: 2026-11-30. Branch: feat/strategy-lab-lane. Status: built and unit-tested;
never run on the engine.

One run-once lane, strategy_lab (class StrategyLab), expresses by document
config the rule-based strategies hunt 3 wants the engine to judge. It is inert
unless strategy_lab_enabled is true, and it refuses any tick that is not a
backtest.

| File | Role |
|---|---|
| backend/strategy_lab.py | Pure rules: session clock, NYSE rules, the four modes, the point-in-time boundary |
| backend/strategies/strategy_lab.py | Wrapper: live refusal, slot dedupe, order emission (copied from strategy_ht) |
| scripts/strategy_lab_setup.py | Creates doc "Strategy Lab" and instance strategy-lab (granularity 900, stopped) |
| backend/tests/test_strategy_lab*.py | Pure, wrapper and setup tests |

The lane itself edited no existing file. The "etf-measured" cost preset (fact
e) was added afterwards to simulated_execution.py and
backtest_evidence_options.py; broker.py is unchanged. broker.py needs no
registration for a backtest-only lane: the backtest engine reads the lane's
single-position cap and pending-sell credit from the document config, and the
instance's stocks supply the bars.

## Engine facts (read from the code on main 747ecd3a)

**(a) Cadence and bars.** At granularity 900 the broker fetches Alpaca 15Min
bars (broker.py:12771) and calls every run-once lane on every in-session step
(run_run_once_strategies, broker.py:17925). The backtest session is the legacy
05:00-20:00 PT window (broker.py:14349, broker_session.py:44), i.e. 08:00-23:00
ET, on weekdays, with no holiday calendar. So the lane runs about 60 times a
day, holidays included, and acts only at its own decision slots.
- data is the price history, passed only when the broker's run mode is
  backtest (broker.py:17927). Live gets None.
- Each symbol maps to a list of raw Alpaca bars (t, o, h, l, c, v, n, vw),
  extended hours included, stamped at the bar OPEN. Only bars that have closed
  are present: available_at = t + interval <= now (event_time.py:132,
  backtest_price_history.py).
- Symbols: the instance stocks plus lanes that have a broker universe hook
  (EB, HT, X, ...; broker.py:12976-13059). strategy_lab has none, so every
  symbol of the active mode must be an instance stock. The setup script adds
  them.
- History: from start - max(700 steps, 90 days) (broker.py:12817), so 90
  calendar days (about 62 sessions) at 15-minute cadence; 700 days at daily.
- prices is the close of the latest closed bar of each instance symbol.
- How HT and X get daily closes: strategy_x.pit_daily_closes groups intraday
  bars by NY date and takes each day's last visible bar (after-hours prints
  included); daily bars must carry an earlier NY date. This lane builds its own
  regular-hours sessions instead (rth_sessions), so a "close" is the last
  regular-hours bar and never an after-hours print.

**(b) Fill timing.** An order decided at step T is stamped
execute_not_before = T + one step (portfolio_emulator.py:1765, broker.py:13216).
At the start of the next tick, before lanes run, pending orders fill at the
close of the latest closed bar, the one that completed at T + 15m
(broker.py:14590-14612, simulated_execution.py:858-870). Confirmed: a decision
on bar t fills at the first quote after bar t+1, which is that bar's close,
not the next open. A decision on the bar ending 15:45 therefore fills at the
close of the 15:45-16:00 bar, the last trade before 16:00. It is not the
closing-auction print. Sells are submitted first and fill on the same quote.

**(c) Settled cash.** Each equity sale credits 95% of its proceeds at once and
withholds 5% for 24 hours (portfolio_emulator.py:124-127, 508-522). Buys are
capped at spendable cash; a cash-starved order stays pending.

A same-tick sell can fund a buy, but only with two flags, both set in the
document, as the swing lab does (scripts/swing_lab_setup.py):
- backtest_credit_pending_sell_proceeds (broker.py:3647, any run-once lane
  with weight > 0) lets the emulator count a submitted-but-unfilled sell at
  0.95 in get_buying_power.
- backtest_credit_sell_proceeds_enabled (broker.py:19341-19367, _scp_bt) lets
  the broker's backtest buy gate lift its ceiling by 95% of the same-cycle
  submitted sells. Without it the gate clamps a buy to raw get_cash().

Neither credit exists while the lane is sizing, because its own sells are
submitted only after run_once returns. So the lane sizes each buy off cash +
0.95 x the proceeds of the sells in the same payload, as strategy_pairs does.
Without that, a 25% SPY-to-UPRO swap sold $24k and bought $766 against the
real PortfolioEmulator (a test now pins it).

strategy_ht sets only the first flag and sizes off buying power before its
sells exist, so its flips likely spend a bar in cash. That was not changed
here.

**(d) No margin, no shorting.** Confirmed. A buy above buying power is clamped
or refused (portfolio_emulator.py:1207, 728). A sell is limited to the shares
held (portfolio_emulator.py:1713-1724). Margin sizing exists only live.
Inverse ETFs stand in for shorts.

**(e) Cost.** The default is 23.2 bps one-way (45.6/2 spread + 0.1 slippage +
0.3 fee; simulated_execution.py:107-121). POST /backtests accepts
equity_total_cost_bps only as **25 or 50** (backtest_evidence_options.py:52,
192-200): it is a stress knob, not a discount. equity_cost_tiers accepts two
presets (backtest_evidence_options.py:60), both only with evidence_mode off:
- "etf-liquid": 4.4 bps one-way on SPY, QQQ, TQQQ, QLD, SQQQ, BIL, GLD and IWM
  (simulated_execution.py:136-149). Its 8 bps spread is an assumption. It is
  kept unchanged because its version and hash are in existing receipts.
- "etf-measured" (added on this branch, simulated_execution.py:152-204):
  **0.6 bps** one-way on SPY, QQQ and IWM (0.6/2 spread + 0.1 slippage + 0.2
  fee) and **2.0 bps** on TQQQ, SQQQ, UPRO, SSO, QLD, TMF, TLT, GLD, BIL and
  IBIT (3.4/2 + 0.1 + 0.2). Everything else, PSQ and ETHA included, pays 23.2.

The etf-measured numbers are **measured, and only for market orders of $5k or
less**. The sources are Alpaca's SEC Rule 605 execution-quality files for
Aug-Oct 2026 (market orders <= $5k, every Alpaca customer: effective
half-spread 0.04-0.12 bps on SPY/QQQ/IWM, 0.22-0.58 on the leveraged ETFs) and
17 real ETF fills on alpaca-main priced against the SIP NBBO (median 0.27 bps
paid vs mid), plus the 0.19 bps of fees those fills paid
(hunt3 report b1_realcost, 2026-11-30; files at
https://alpaca.markets/disclosures/605-reports). The preset uses the report's
PESSIMISTIC column: the full quoted half-spread with no price improvement, at
the 09:30 open, 2022 included. The central numbers (about 0.2 bps SPY/QQQ,
0.5 TQQQ) cannot be requested. SQQQ, TMF and IBIT have no Rule 605 row, so
their 2.0 is a judgement.

**(f) Time of day.** current_time is a naive datetime meaning UTC, the instant
the latest bar closed (broker.py:14330). The lane converts it with zoneinfo
America/New_York (DST-aware, tested across 2026-03-08 and 2026-11-01) to get
the session date and the minute of day. Every bar's t is available, so each
bar's NY open time is too.

Other things that can still bite:
- The split guard blocks buys for a tick after a one-bar move of 35% or more
  that looks like a split ratio (split_detect.py:33). A 3x ETF on a crash day
  can trip it.
- The engine's default single-position cap is 15%. The lane opts out with
  broker_max_single_position_pct 1.0 plus honour_single_position_cap, which
  must be in the DOCUMENT config. The setup script writes the full defaults.

## Backtest-only guard

The wrapper refuses a tick when any of these hold: a scheduler mode is passed,
the broker's _nexus_is_live_mode marker is set, or sys.modules["broker"].mode
is not "backtest".

In today's broker only the last check can fire. No caller passes a scheduler
mode to run_run_once_strategies, and the marker is computed from that same
parameter (broker.py:7695), so it is always False. The other two checks stay
as cheap redundancy.

A live tick would also get data=None (broker.py:17927), so the lane would
have no bars to trade on.

## Decision clock

decision_slot() maps a step to at most one slot per mode, with key
mode|date|HH:MM. A slot is due from its minute until one bar later. The
wrapper acts once per key, so between slots it returns {}. The key is stored
only after the orders have been built, so an exception does not mark the
slot as done. Within a slot's one bar there is no second step to retry on,
though, so a failed 15:45 flatten would hold the intraday leg overnight until
the next 10:00 slot.

A NY date counts as a session only when the bars have a regular-hours bar for
it. Weekends and holidays are refused. The bars cannot say whether tomorrow
trades or whether today closes at 13:00, so pure NYSE rules in the module
cover that: holidays plus the 13:00 early closes. They match nyse.com's
published 2024-2028 dates. Unscheduled closures such as 2025-01-09 cannot be
projected. On an early-close day every slot is clamped to 12:45, so it fills
at 13:00.

## Modes

Every key is in DEFAULTS, which is also the header schema; a test pins the two
equal. Books are target weights. They pass through strategy_x.targets_to_orders
with the 5% drift band and the $50 minimum order.

### noise_momentum (a1 A3 on QQQ, b2_redteam.md section 8 FROZEN-LS)
- Slots: noise_first_decision 10:00 to noise_last_decision 15:30, every 30
  minutes; noise_flatten_time 15:45. The flatten fills at the 16:00 bar
  close, which approximates b2's primary MOC exit. Setting 15:30 roughly
  matches b2's "flat at the 15:45 bar open" variant (21.1% vs 22.1% gross in
  b2), though it also drops the 15:30 decision, which b2 keeps.
- Band at slot m: sigma = mean |close of the bar ending m / session open - 1|
  over the last 14 sessions. UB = max(open, previous close) x (1 + k sigma) and
  LB = min(open, previous close) x (1 - k sigma), with noise_gap_adjust and
  noise_band_mult k = 1.
- VWAP: from the session's 15-minute bars, using the typical price
  (h+l+c)/3 x volume, or the Alpaca vw with noise_vwap_price = "bar_vwap".
- Rule: long if the price is above max(UB, VWAP); short if below min(LB,
  VWAP) and noise_short_symbol is set; otherwise flat. Because the VWAP sits in
  the threshold, this is the paper's trailing stop evaluated on the grid.
- Exposure: min(noise_max_leverage 3, noise_vol_target 0.02 / stdev of the
  last 14 session-close returns). The cap is b2's frozen 3; the paper's is 4.
  It is held as exposure / 3 of noise_long_symbol TQQQ, or of
  noise_short_symbol SQQQ, capped at the overlay budget
  min(noise_overlay_weight, 1 - noise_core_weight). This is b2's no-margin
  "long TQQQ / buy SQQQ (lev/3 notional)" route: 21.2% gross against 22.8%
  for a QQQ short sale.
- A static core (noise_core_symbol, noise_core_weight) is held through the
  night.
- While the direction holds, the units bought at entry are kept (no intraday
  re-targeting), as in the red-team loop.
- A random-path test matches decide() against an independent array version of
  b2's nb.run().

### ibs_overlay (a7 section 7, engine rule)
- Signal at ibs_signal_time 15:45: IBS = (P - L) / (H - L) over the session's
  regular-hours bars ending by 15:45, with P = the close of the bar ending
  15:45 (0.5 if H = L).
- If IBS < ibs_threshold 0.2, the target is ibs_core_symbol SPY at
  ibs_core_weight - ibs_swap_fraction (0.75), plus ibs_swap_symbol UPRO at
  0.25. Set the fraction to 0.5 for the +1.0x secondary. Otherwise SPY is 1.0.
- ibs_unswap_at "signal" re-checks at the next session's signal bar, so a
  repeat signal keeps the swap. "first_bar" swaps back at ibs_unswap_time
  09:45, which fills at 10:00.

### calendar_overlay (a8 tests B and C)
- cal_base_book defaults to {"SPY": 1.0}. cal_windows are evaluated in order;
  the first match wins. At the decision bar (cal_decision_time 15:45) of
  session s, the book is the one for the next projected session: the overlay
  book if that session is in a window, else the base. So the overlay is held
  from the close before the window to the close of its last session.
- {"type": "month_end", "last_n_sessions": 3, "book": ...}: the Treasury
  month-end window. The default book is {"SSO": 0.5, "TMF": 0.33, "BIL": 0.17},
  about 1x SPY plus 1x long Treasuries without margin. {"SPY": 0.34, "SSO":
  0.33, "TMF": 0.33} has the same exposure and trades a third less SPY at each
  switch.
- {"type": "dates", "dates": "fomc" or a list of ISO dates, "lead_sessions":
  1, "book": ..., "exit_time": optional}. FOMC_STATEMENT_DATES lists the 55
  scheduled statement days 2020-2026 from federalreserve.gov, read 2026-11-30.
  Unscheduled March 2020 actions are excluded. The pre_fomc window ships
  disabled. With exit_time "13:45" the overlay is left at the 14:00 bar close,
  before the statement, which is a8's C2 shape (prior close to 13:55). Without
  it, the window is close to close (C3).

### trend_sleeve (a6 CANDIDATE shape, ETF route)
- trend_base_book defaults to {"SPY": 0.9}. trend_sleeves defaults to IBIT
  0.05 and ETHA 0.05, each on SMA 50 sessions. Each sleeve is held while its
  close is above its SMA, otherwise its weight goes to trend_off_symbol ("" =
  cash).
- At the 15:45 decision, today's price counts as today's close
  (trend_use_intraday_price).
- With too little history the sleeve stays off, and the lane logs it.

## What the lane cannot express faithfully

- **Cost.** Use "etf-measured" (fact e). Noise momentum breaks even at about
  2.3-2.4 bps per fill (a1, b2). Under etf-measured its TQQQ and SQQQ fills pay
  2.0 bps, just under that break-even, so a pass there is a pass at the
  pessimistic cost. Under "etf-liquid" (4.4 bps) the engine will show it
  losing. Under etf-measured the IBS swap's UPRO and the month-end book's SSO
  and TMF pay 2.0 bps instead of 23.2, the trend sleeve's IBIT pays 2.0, and
  ETHA still pays 23.2. The central cost (about 0.5 bps on TQQQ) cannot be
  requested.
- **No margin.**
  - Noise exposure tops out at 3x via TQQQ; the paper allows 4x.
  - "100% SPY core + overlay" (a1 A6, the stacked A3 illustration) is
    impossible: core + overlay <= 1.
  - Treasury month-end is the leveraged-ETF stand-in. SSO and TMF reset daily
    and decay, so it is not the margin overlay a8 tested.
  - IBS runs only in the UPRO swap form (a7 O5), not margin O1.
- **No shorting.** SQQQ stands in for a QQQ short. It resets daily, so the
  intraday return is only about -3x QQQ.
- **Fills.**
  - Each decision fills at the close of the next 15-minute bar. b2's frozen
    engine rule assumes the next bar's OPEN, so this is about 15 minutes
    later. a1 measured gross 19.9% vs 22.9% at a 15-minute delay, and b2
    measured -6.5 points for a next-15-minute-VWAP fill. Expect the engine
    to come in below b2's "faithful" estimate of 21-22% gross, 2.2-2.4 bp
    break-even and about 215 round trips a year.
  - b2 asks for equity_total_cost_bps at 0.5, 1 and 1.5. The API refuses
    anything except 25 and 50 (fact e).
  - There is no MOC or LOC. The "close" is the last trade of the 15:45-16:00
    bar.
- **Data.**
  - Unless the instance sets sip, the engine's Alpaca feed falls back to IEX
    (broker.py:7670), and a7 read IEX bars from the engine's cache. In that
    case VWAP volume and IBS highs/lows come from IEX prints, not the
    consolidated tape.
  - IBIT has bars from 2024-01-11 and ETHA from 2024-07-23, so the trend
    sleeve can only be judged from 2024.
  - a6's rule reads BTC/ETH spot closes at 00:00 UTC, 7 days a week. The ETF
    route reads regular-hours closes and cannot act on weekends.
- **Warm-up.** Only 90 calendar days of history at granularity 900. An SMA
  longer than about 60 sessions is unarmed until the backtest has accumulated
  enough bars. The lane needs intraday bars and returns {} at daily
  granularity.
- **Settlement.** The 5% of every sale that is withheld for 24 hours caps the
  next morning's buy near 95% of NAV for a lane that round-trips daily.
- **Calendar.** Holidays are projected by rule. A surprise closure inside a
  month-end or FOMC window shifts that window by a day.

## Running it (the operator's lead, not this branch)

1. python3 scripts/strategy_lab_setup.py --mode ibs_overlay (or another mode).
   This creates or updates the doc and adds the mode's symbols to the stopped
   instance strategy-lab at granularity 900. Docs 200 and 201 are refused.
2. POST one backtest at a time with granularity "900" and equity_cost_tiers
   "etf-measured" ("etf-liquid" only to compare with older runs). Keep the
   window inside the 15-minute bar history; a7 found the engine's 15-minute
   bar cache starts in 2021-08.
3. To switch modes, re-run the setup script with --mode. Never edit doc 200.
