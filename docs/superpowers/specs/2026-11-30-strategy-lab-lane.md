# Strategy Lab lane (backtests; live on an Alpaca paper account only)

Date: 2026-11-30. Branch: feat/strategy-lab-lane. Status: built and unit-tested;
never run on the engine. 2026-12-01: mode blend added on feat/strategy-lab-blend
(section "blend" below), also never run on the engine. 2026-12-02: live trading
on an Alpaca PAPER account, behind strategy_lab_paper_live_enabled, added on
feat/strategy-lab-paper (section "Live on an Alpaca paper account"); never run
live yet.

One run-once lane, strategy_lab (class StrategyLab), expresses by document
config the rule-based strategies hunt 3 wants the engine to judge. It is inert
unless strategy_lab_enabled is true, and it refuses any tick that is not a
backtest, unless strategy_lab_paper_live_enabled is true and the instance's
brokerage is verified as an Alpaca paper account. Real money is always refused.

| File | Role |
|---|---|
| backend/strategy_lab.py | Pure rules: session clock, NYSE rules, the four modes, the blend, the point-in-time boundary |
| backend/strategies/strategy_lab.py | Wrapper: live gate, slot dedupe, order emission (copied from strategy_ht), the live tick (_run_live) |
| backend/strategy_lab_live.py | Live only: paper verification, the live tick grid, live 15-minute bars, flat-by-close and restart safety, held buys |
| scripts/strategy_lab_setup.py | Creates doc "Strategy Lab" and instance strategy-lab (granularity 900, stopped) |
| backend/tests/test_strategy_lab*.py | Pure, blend, wrapper, setup, live and broker-wiring tests |

The lane itself edited no existing file. The "etf-measured" cost preset (fact
e) was added afterwards to simulated_execution.py and
backtest_evidence_options.py; broker.py is unchanged. broker.py needs no
registration for a backtest-only lane: the backtest engine reads the lane's
single-position cap and pending-sell credit from the document config, and the
instance's stocks supply the bars. The paper-live work (2026-12-02) added two
things to broker.py, both inert unless a document sets
strategy_lab_paper_live_enabled: the lane's registration for the live envelope
and live single-position cap, and the live tick grid hook (see "Live on an
Alpaca paper account").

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

## Live guard

A tick is live when any of these hold: a scheduler mode is passed, the
broker's _nexus_is_live_mode marker is set, or sys.modules["broker"].mode is
not "backtest" (live_refusal). Correction (2026-12-02): the live loop DOES pass
the scheduler mode (FULL, MONITOR or IDLE; broker.py:17861 `mode=_tick_mode`);
the marker is computed from that parameter, so it is always False.

A live tick is refused (logged REFUSING, nothing cached, {} returned) unless
strategy_lab_paper_live_enabled is true AND every paper check passes
(strategy_lab_live.paper_account_refusal, on fresh reads each tick): the
Instances row of the broker process's own instance_id (never one a document
stores in its config; the live adapter must agree) links a brokerage; that
BrokerageAccounts row is brokerage_type "alpaca", alpaca_paper is exactly true,
alpaca_base_url is https://paper-api.alpaca.markets, and the account number,
when stored, starts with PA; the live adapter's own `_paper` is true; the
broker process's live_broker_paper is true. A failed read refuses. Backtest
ticks never reach this code.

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

## Live on an Alpaca paper account (2026-12-02)

Read from the code on main c6df8df2 (line numbers are this branch's).

### What the live engine gives a run-once lane

- **Cadence.** Live ticks come from backend/scheduler.py, not from
  granularity_time_increment: every 20 minutes from 05:00 to 17:00 PT
  (scheduler.py:55), plus the 06:30 PT anchor, weekdays, no holiday calendar.
  That is :00/:20/:40 ET. The lane's :30 slots would act 10 minutes late on
  the bar ending :30, the :00 slots at :00:00 (before Alpaca has published the
  bar ending then), and the 15:45 slots never: 15:40 is before them and 16:00 is
  after the close. On that grid the IBS signal never fires and TQQQ/SQQQ is
  held overnight.
- **Bars.** None. The live equity path passes data=None (broker.py:17647); only
  EB and HT get bars, and those are DAILY (broker.py:17798). The lane fetches
  its own.
- **Orders.** Market orders, fractional, regular hours. Sells are sent first,
  then buys (broker.py:18901), with no wait for fills. The broker lifts a buy's
  sizing ceiling by 95% of the tick's submitted sells (broker.py:19420), but the
  adapter's pre-submit check refuses a buy above the account's cash
  (broker_adapters/_preflight.py:64): a same-tick swap's buy is refused until
  the sell has filled.
- **One order per side per symbol per NY day**, in two layers. The restart
  guard skips a buy (or sell) of a symbol that already has a non-rejected buy
  (or sell) today (broker.py, `portfolio_emulator.ordered_today`); filled
  orders count. And a BUY's order identity is keyed on the session date
  (live_orders/types.py, the "KNOWN LIMITATION"), so a same-day re-entry
  collides with the morning's filled buy and the order service denies it.
- **PDT (stale).** The adapter still blocks every buy when equity is under $25k
  and daytrade_count is 3 or more (broker_adapters/_preflight.py:68). FINRA
  retired the pattern-day-trader rule on 2026-06-04 and Alpaca implemented
  its intraday-margin framework that day: no $25k minimum, no day-trade
  counting, 4x intraday buying power from $2,000 of equity, and pre-trade
  checks that reject orders creating a margin deficit (alpaca.markets blog
  "FINRA Retires the PDT Rule: Introducing Alpaca's New Intraday Margin
  Framework"). Alpaca removed daytrade_count and daytrading_buying_power from
  GET /v2/account on 2026-07-06 (docs.alpaca.markets changelog 2026-06-03),
  so the adapter reads 0 and the block is in practice inert for every lane;
  it is left unchanged outside this lane. The paper account itself
  (PA3IBY5S84PG, read 2026-12-02 through GET /instances/strategy-ht-paper/
  live-state) shows equity $9,576 and buying_power $26,882, which is 4x
  (equity minus maintenance margin on its BIL): the new intraday framework,
  not the old 2x for a sub-$25k account. The app exposes no PDT field.
- **Envelope and cap.** An unregistered lane gets the module risk defaults
  (live_risk_state.py:26: 10% per order, 10% leveraged, rungs 5/9/12% that stop
  new buys) and the 15% single-position failsafe (broker.py:20765).
- **State.** The lane's cache is restored from Postgres on the first live tick
  (broker.py:17346) and saved after every run_once (broker.py:18095).
- **Launch.** A paper brokerage needs no readiness report or waiver
  (live_readiness.py:290) and no watchdog preflight (instance.py:673). Clean-room
  mode needs initial_value (instance.py:232).

### What the lane does live

- **Tick grid.** With the flag on, on an Alpaca paper account, the broker asks
  strategy_lab_live.scheduler_config for its grid (broker.py:16406,
  `_strategy_lab_live_schedule`): every live_tick_minutes (5) minutes,
  live_tick_offset_minutes (1) after each 15-minute bar close, from 09:26 ET
  (05:00 PT open moved to 06:26 PT; close and anchor unchanged). Ticks land at
  :01, :06, :11 ... 15:46, 15:51, 15:56. Every other instance keeps the default
  grid. The lane refuses new decisions on any tick off its grid, so a broker
  without the hook cannot run it on the 20-minute grid.
- **Bars.** Each regular-session tick fetches 15-minute bars for the universe
  over live_bar_lookback_days (45 calendar days, about 30 sessions; the noise
  band needs 16) through the broker's fetch_alpaca_historical_bars with the
  tick's data credentials and feed, db_conn=None (the bar cache would freeze
  today's chunk). The rules read only closed bars (rth_sessions), so the
  forming bar is harmless. If the bar a due slot decides on (the one ending at
  the slot minute) is not published yet, the slot waits for the next tick, up
  to the last tick inside the slot.
- **Decisions.** The same code as a backtest (_decide: blend_step or the single
  mode) on a cash-only view of the adapter (no margin buying power). Only on a
  tick that is on the grid, not IDLE (the broker skipped its account refresh),
  with bars, and with equity at or above live_min_equity_usd ($2,000).
- **Funding.** A buy whose funding sell is in the same tick, and that the cash
  on hand covers by less than live_min_buy_fill_fraction (0.9), is held in the
  live state and re-sent on later ticks once the sell has settled, until the
  account holds it, the broker shows a buy for it today, or its deadline
  (2 minutes before the close; the flatten time for TQQQ/SQQQ). The 15:45 IBS
  swap therefore sells SPY at 15:46 and buys UPRO at 15:51 when the cash on
  hand does not cover it.
- **Same-day re-entries (TQQQ/SQQQ only, this lane on paper only).** For
  these two symbols the restart guard is replaced
  (broker.py `_same_day_order_guard` -> `_strategy_lab_same_day_gate` ->
  strategy_lab_live.same_day_order_gate). A SELL is never refused: an exit
  that could not be retried would hold the leg overnight, and a sell cannot
  exceed what is held. A BUY is allowed while the orders Alpaca ACCEPTED
  today in the symbol, plus two (the buy and its exit), fit in
  live_max_orders_per_symbol_day (16). The adapter counts each accepted
  submit as it happens (AlpacaAdapter._note_order_accepted) and resets the
  counts to Alpaca truth whenever refresh_orders_today runs (boot, the NY
  date change); refused or skipped orders never count. A re-entry buy
  carries entry_sequence = the sells accepted today in the symbol
  (OrderIntent.entry_sequence, which joins the identity and the stored row
  only when non-zero): a replay with no exit in between keeps the earlier
  identity and dedupes, a re-entry after an exit gets its own. An end-to-end
  test drives buy, sell, buy (and a second round trip) through the real
  adapter and LiveOrderService. SPY and UPRO keep the one-order-per-side
  guard: the IBS sleeve trades each at most once per side per session. The
  lane mirrors the buy ceiling (it does not emit a buy the broker would
  refuse).
- **PDT.** The adapter's PDT block is skipped for this lane on paper only
  (`_pdt_preflight_exempt`, set each tick by
  `_strategy_lab_paper_exemptions`); its cash check stays. The lane refuses
  decisions below live_min_equity_usd, now $2,000 (the Reg T margin minimum).
- **Flat by the close, restarts.** On every regular-session tick, whatever else
  is blocked, TQQQ/SQQQ is sold in full when held at or after the flatten time
  (15:45; 12:45 on an early close), before the first decision of a session
  (left over from yesterday), or when no noise sleeve's state books it (the
  cache was lost). After a cold cache the IBS core (SPY/UPRO) is not sold as
  "held but wanted by no sleeve" until a sleeve has booked it once; the live
  state remembers every booked symbol.
- **Envelope.** The lane is registered in `_LANE_ENABLE_FLAGS` under
  strategy_lab_paper_live_enabled, with a defaults_by_lane row: 100% per order,
  per symbol and leveraged, drawdown rungs 25/35/45% (each stops new buys; kill
  also cancels open buys), and its 1.0 single-position cap honoured live. The
  entry counts only when `_strategy_lab_paper_live_verified` (live, Alpaca,
  the broker on a PAPER account, the lane enabled with its flag): a
  real-money document carrying the flag, a disabled lane, or a backtest keeps
  its limits exactly.
- **Live refused with a leg open.** If the flag is switched off or the paper
  check fails while TQQQ/SQQQ is open (and this lane has traded live on the
  instance), the lane does NOT trade, not even a sell: on a refused tick it
  cannot prove the account is paper. It logs red on every tick and sends one
  notification per NY session (live_alerts, tag strategy-lab-open-leg). The
  operator closes the leg, or restores the check or the flag, after which the
  next allowed tick flattens it (past 15:45, before the first decision, or
  unknown to the sleeve's state). A lane that never ran live on the instance
  raises nothing.

### Gaps against the backtest

- **Fill timing.** A backtest decision fills at the close of the next 15-minute
  bar (fact b), so the 15:45 decisions fill at the 16:00 bar close. Live sends a
  market order about 1-2 minutes after the bar close (15:46-15:47) and fills
  within seconds. A held buy goes 5 minutes later (15:51). Neither is MOC.
- **Re-entries.** Allowed live up to 16 orders per leg per day, which the noise
  grid (13 decisions a session) cannot reach; a held buy retried after the
  ceiling is dropped.
- **Funding.** The backtest spends 95% of a same-tick sale at once; live waits a
  tick when cash does not cover the buy.
- **Bars.** Same Alpaca 15-minute bars and feed as the backtest (iex on this
  brokerage). With sip on a free data plan the last 15 minutes are refused, so
  the lane would decide on stale bars: keep iex.
- **Late bars.** If Alpaca has not published the bar a slot decides on, the
  decision waits up to two more ticks (to :11 or :41); the backtest never waits.
- **Costs.** Real paper fills, not the engine's cost model ("etf-measured" or
  23.2 bps). Paper fills ignore market impact.
- **Restarts and outages.** The backtest never loses its state. Live flattens
  TQQQ/SQQQ whenever its state does not know about them, and sells any leg
  held into the next session at the first tick after 09:30; a decision on an
  IDLE or off-grid tick, or with no bars, is skipped, not deferred.
- **No ledger per sleeve** and the other blend limits are unchanged.

### Setting up strategy-lab-paper (doc 210, after merge and redeploy)

1. Account: any equity above live_min_equity_usd ($2,000). At about $9.6k a
   blend entry is about $1,000-3,000 per leg. Make sure the old BIL position
   is gone (the lane never touches BIL, and clean-room mode treats it as
   external).
2. Doc 210: set strategy_lab_paper_live_enabled to true. Every other new key
   defaults from the lane (the lane, the envelope reader and the grid all merge
   DEFAULTS under the document).
3. Instance strategy-lab-paper: set initial_value to the account equity and
   clean_room_mode to true (as strategy-ht-paper). No readiness waiver is
   needed: the brokerage is paper.
4. Verify the deploy covers strategy_lab_live.py and strategies/strategy_lab.py
   (probe GET /strategies/available; check_deployed_code.py does not
   fingerprint them), then start the instance. Expect "strategy-tick ...
   next_wake=06:31 PT" style 5-minute wakes and one StrategyLab[live] line per
   acting tick.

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

### blend (several modes as sleeves of one account)

Added 2026-12-01 on feat/strategy-lab-blend. Code: blend_config, blend_weights
and blend_step in backend/strategy_lab.py; StrategyLab._run_blend in the
wrapper; tests in backend/tests/test_strategy_lab_blend.py and the blend
section of test_strategy_lab_run_once.py.

Config:
- blend_sleeves: a list of {"mode", "weight", "overrides"}. The default is
  ibs_overlay 0.5 + noise_momentum 0.5 with empty overrides, so each runs on
  its own mode's DEFAULTS. A sleeve's config is the lane config (DEFAULTS +
  the document's keys), then its overrides, then its mode.
- Weights must be finite, >= 0 and sum to <= 1; the rest is cash. A weight
  sum above 1, a blend inside a blend, an unknown mode, or overrides that set
  mode or a blend_* key refuse the whole blend: the lane logs REFUSING once
  and sends no orders.
- Order keys (min_order_usd, cost_haircut_pct, the two credit flags, the
  single-position cap) are read once, for the whole account, from the lane
  config. core_band_pct is per sleeve (see the band below).
- blend_regime: {"enabled": false, "symbol": "SPY", "sma_sessions": 50,
  "above": [0.5, 0.5], "below": [0.5, 0.5]}. Disabled by default, and above
  and below equal the static weights, so enabling it changes nothing until
  they are set.

Each engine step (blend_step):
1. Every sleeve's decision_slot and decide run on the sleeve's config, exactly
   as the standalone mode. No rule logic is duplicated.
2. Slots are deduped per sleeve. The cache entry _strategy_lab_blend holds,
   per sleeve (key "index:mode"), its last slot key, its last book and the
   weight that book was traded at. Two sleeves due on one step both act; one
   sleeve acting never consumes another's slot, including two sleeves of the
   same mode. A sleeve with no slot keeps its last book.
3. The noise sleeve's "keep the entry units while the direction holds"
   (hold_overlay_units) runs on that sleeve alone, against its own last book.
   It never freezes another sleeve's leg, even on the same symbol.
4. When at least one sleeve produced a book, the account book is the sum over
   sleeves of weight x book. The legs traded are: every symbol whose weighted
   contribution from some sleeve changed (entry, exit, flip, swap, or a new
   regime weight); a book leg the account holds none of (a buy that never
   filled); and a lane symbol the account holds that no sleeve wants.
   Nothing else is traded.
5. On a traded symbol, the sleeves that changed it get weight x their new
   book. The sleeves that did not change it keep their share of what the
   account actually holds, split by their previous contributions. So two
   sleeves on one symbol net into one target and one order: on 2026-10-30 the
   calendar sleeve buying back its SPY (+50%) and the IBS sleeve swapping a
   quarter of its SPY into UPRO (-12.5%) send one SPY buy of 37.5% of NAV.
6. The traded legs go through strategy_x.targets_to_orders with owned = those
   legs and core_band_pct 0, then the same two-pass same-tick funding as every
   mode. One sleeve's buy can spend 95% of another sleeve's same-tick sale (a
   test pins an IBS unswap funded by the noise sleeve's 15:45 flatten).
7. The universe is the union of the sleeves' universes (plus the regime
   symbol). scripts/strategy_lab_setup.py --mode blend adds QQQ, SPY, SQQQ,
   TQQQ and UPRO for the default pair.

No daily rebalance. Sleeves drift between their own trades. A sleeve is
re-weighted to weight x the account NAV only on the legs it changes, when it
changes them. This is not a daily-rebalanced 50/50:
- The IBS sleeve trades a few times a month, and its SPY drifts with SPY in
  between. The noise sleeve re-enters almost every session, so it is sized
  off 50% of the current NAV every day. It behaves like a rebalanced sleeve;
  the IBS sleeve does not. In a rally the SPY share climbs above 50%.
- Cash is pooled. If drifting sleeves sit above their weights, an entry of
  another sleeve is clipped to the cash on hand (targets_to_orders spends at
  most cash x (1 - 0.6%)). With SPY drifted to 80% of NAV, a 33% TQQQ entry
  gets about 20%.
- A daily-rebalanced mix would sell the winner back to its weight every day.
  It is not offered: that is churn the rules do not make.

The drift band and the $50 minimum:
- The band applies per sleeve leg, in the sleeve's own units: a re-size of a
  leg the sleeve already holds by no more than its core_band_pct (5%) keeps
  the last traded weight and is not traded. It is measured from the last
  traded weight, so small steps cannot creep past it. Entries and exits are
  never banded, and the weight-scaled account order is never banded. So a
  sleeve weight below 1 cannot push an entry under the band. The standalone
  modes' idle-cash top-up is not used.
- Only min_order_usd ($50) can skip a changed leg, on the net order per
  symbol. At sleeve weight 0.5, a leg is skipped below these account sizes:

| Leg | Order at weight 0.5 | Skipped below |
|---|---|---|
| Noise entry at exposure L = min(3, 2% / 14-session daily vol) | NAV x 0.5 x L/3 | $300 / L: $100 at 3x, $150 at 2x, $300 at 1x, $600 at 0.5x, $900 at 0.33x (a 6% daily vol, near the March 2020 peak) |
| IBS swap (25% of the sleeve) | NAV x 0.125 | $400 |
| Calendar month-end BIL leg (17%) | NAV x 0.085 | $590 |
| Trend sleeve leg (5%) | NAV x 0.025 | $2,000 |

  At $6,000 a noise entry is about $1,000 at 1x and $2,000 at 2x. It would be
  skipped only at an exposure under 0.05x, i.e. a 14-session daily vol above
  40%, which has not happened. The cash on hand can clip an entry (above);
  the band cannot.

Regime weights (blend_weights):
- **SMA200 cannot be computed from the warm-up.** At granularity 900 the
  engine hands history from 90 calendar days (about 62 sessions) before the
  backtest start, growing as the backtest runs (fact a). A 200-session SMA
  therefore arms only about 138 sessions (6.5 months) into a window, and
  never in a shorter window. Daily bars would carry 700 days, but the lane
  needs 15-minute bars. The default is SMA50, which fits in the warm-up.
- The regime compares the PRIOR session's regular-hours close of the symbol
  with its SMA over the last sma_sessions prior closes (that close
  included). Today's bars are never read, so the weights are fixed for the
  whole session; they are computed once per session and cached.
- With too little history the lane uses the static weights, and each
  decision's log line says so ("blend_regime unarmed: SPY has 62 prior
  sessions, SMA200 needs 200; static weights").
- A switch changes every sleeve's contribution, so every sleeve is re-weighted
  at the first sleeve decision of the session after the switch. With the
  default pair that is the noise sleeve's 10:00 slot, which also trades the
  IBS sleeve's SPY outside its own 15:45 slot.

Limits (what blend cannot express faithfully):
- **No sub-accounts.** Sleeve P&L is not ledgered. A sleeve's trade re-sizes
  its changed legs to weight x the whole account's NAV, so a losing sleeve is
  topped up and a winning one trimmed on its own trades, not on a schedule.
  Neither two separate accounts nor a rebalanced mix is reproduced.
- **Shared symbols are split by estimate.** What the account holds of a
  symbol two sleeves hold is split by their contributions when each last
  traded it. That equals their real units only if both traded it at the same
  NAV.
- **Partial fills are not repaired.** A fully missing leg or a fully stray
  holding is traded at the next sleeve decision. A leg that filled only in
  part stays that way until its sleeve changes it. A standalone mode
  re-targets every slot and would repair a shortfall above its band.
- **Regime timing.** A switch trades at the first sleeve slot (10:00), not at
  the open, and SMA200 is unarmed for the first 6.5 months of every window.
- **Setup.** --mode blend writes the default pair. A custom blend_sleeves
  edited into the doc is overwritten by re-running the setup script, and its
  extra symbols must be added to the instance by hand.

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
- **Blend.** Sleeves share one account with no sub-ledger, drift between
  their own trades, and the regime cannot use SMA200 for the first 6.5 months
  of a window. See "Limits" in the blend section.

## Running it (the operator's lead, not this branch)

1. python3 scripts/strategy_lab_setup.py --mode ibs_overlay (or another mode,
   or blend for the default 50/50 IBS + noise pair).
   This creates or updates the doc and adds the mode's symbols to the stopped
   instance strategy-lab at granularity 900. Docs 200 and 201 are refused.
2. POST one backtest at a time with granularity "900" and equity_cost_tiers
   "etf-measured" ("etf-liquid" only to compare with older runs). Keep the
   window inside the 15-minute bar history; a7 found the engine's 15-minute
   bar cache starts in 2021-08.
3. To switch modes, re-run the setup script with --mode. Never edit doc 200.
4. Paper live: see "Setting up strategy-lab-paper" above. The setup script
   still writes strategy_lab_paper_live_enabled false.
