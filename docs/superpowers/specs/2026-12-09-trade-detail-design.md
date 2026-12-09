# Trade detail: tap an order, see the whole trade

Date: 2026-12-09. Status: awaiting operator approval.

## Intent

The dashboard's Orders section (web and iOS) lists orders as flat rows. The
operator wants to tap one and see what actually happened: a chart with the
points where the position was opened and closed, the profit, and everything
else worth knowing about that trade. Today that takes mental arithmetic across
two rows ("ARES $130 Put, Sell $50" and "ARES $130 Put, Buy $170") and no
picture at all.

Most rows on the account in question are wheel puts (sell to open, then buy to
close, expire, or get assigned), so the option case is the main case. Stock
orders must work too.

## Goals

- Tapping any order row, open or history, on iOS and on web opens a trade
  detail for the round trip that order belongs to.
- A chart with two views, switchable: the underlying's price (default) and the
  option's own premium. Entry and exit are marked and labelled on both.
- Profit in dollars and percent, realized for a finished trade, unrealized for
  one still open.
- Four information groups below the chart: trade maths, bot reasoning, order
  mechanics, market context.

## Non-goals

- The History list stays a list of orders. It is not regrouped into trades.
- Nothing on the screen cancels, places or changes an order. Read-only.
- No stored trades table, no background job, no win-rate or cross-trade stats.
- Alpaca accounts only (the order book already answers `supported: false`
  elsewhere). No Kalshi, no crypto instances.
- Multi-leg option orders (spreads) are not paired; each leg's contract is its
  own trade.

## Anti-goals

- A wrong profit figure. When the opening leg cannot be found, the screen says
  the trade is incomplete and shows no P&L rather than guessing.
- A chart that implies precision it lacks. Option contracts this thin often
  print no trades for days; gaps are shown as gaps, never interpolated.

## Constraints

- No module outside `backend/db/` opens a database connection; this feature
  reads Alpaca over HTTP and the existing stores through `db.store` only.
- The option data feed is `indicative` (OPRA agreement unsigned).
- Credentials come from `resolve_alpaca_brokerage_credentials`, as the order
  book does. No key ever reaches a client.
- Real-money account `alpaca-main` is reachable through this endpoint; every
  Alpaca call it makes is a GET.

## Approaches considered

- **A. Server builds the trade (chosen by the operator).** One endpoint takes
  an order id and returns the paired round trip, P&L, both price series,
  markers and reasoning. Clients only draw. Pairing and maths are written and
  tested once, and the server can look further back than the 25 orders a client
  holds and can see expiries and assignments.
- **B. Clients pair it.** No pairing endpoint; Swift and JS each match legs from
  the loaded orders. Rejected: duplicated logic, and a put opened 30 days ago is
  usually outside the newest 25 orders, so its P&L would be missing or wrong.
- **C. Stored trades table.** A job writes round trips to Postgres. Rejected for
  now: a job, a table and a backfill for a screen that needs one trade at a
  time. It becomes worthwhile if cross-trade stats are ever wanted.

## Design

### Endpoint

`GET /brokerages/{brokerage_id}/trades/{order_id}`, authenticated like the
order book, in a new module `backend/trade_detail.py` (pure functions) with a
thin route in `backend/api/main.py`. Non-Alpaca brokerage: `supported: false`.
Unknown order: 404. Alpaca failure: 502.

Cache per `(brokerage_id, order_id)`: 10 minutes for a closed trade, 30
seconds for an open one.

### Building the trade

1. Read the tapped order (`GET /v2/orders/{id}`).
2. Read every order on the same symbol (`GET /v2/orders?symbols=X&status=all`,
   paged backwards, at most 365 days and 500 orders), and for an option the
   contract's `OPEXP` / `OPASN` / `OPEXC` activities.
3. Walk filled orders and activities oldest first, keeping a running signed
   position.
   **Options:** a trade is the span from the position leaving zero to its
   return to zero, and the trade returned is the span containing the tapped
   order.
   **Stocks (operator's decision):** positions on the main account are trimmed
   and topped up and rarely go flat, so shares are matched oldest first
   (FIFO lots). Tapping a sell returns the buys those shares came from and the
   profit on those shares only. Tapping a buy returns what has happened to
   those shares since: the sells that consumed them, and unrealized P&L on
   whatever is still held. Legs carry the matched quantity, not the whole
   order's, when only part of an order belongs to the trade.
   Legs inside a span are labelled `open`, `add`, `reduce`, `close`,
   `expiry`, `assignment`, `exercise`.
4. An expiry leg closes at price 0. An assignment leg closes the option at 0
   and the response names the resulting stock position (shares, strike) so the
   client can say "Assigned 100 sh at $130".
5. If the walk hits the lookback cap before finding a zero position, the trade
   is `incomplete: true`: legs and chart are returned, P&L fields are null.
6. A tapped order with no fill (working, cancelled, rejected, an expired day
   order) is placed by its submit time. If a span on that symbol was open at
   that moment (a working buy-to-close on an open put, a cancelled close
   attempt), the response is that trade, with the order listed under
   `attempts` and `tapped_order_id` pointing at it so the client highlights
   it. If no span was open (an opening order that never filled), the response
   is `kind: "unfilled_order"`: the order's mechanics, plus the price series
   over the order's life with its limit price as a level. No P&L. A partly
   filled order is a leg like any other.
7. Shares that arrive or leave through assignment or exercise have no order.
   When the tapped symbol is a stock, the walk also reads `OPASN` / `OPEXC`
   activities for options on that underlying and turns each into a stock leg
   (`kind: "assignment"` or `"exercise"`) at the strike, which is how Alpaca
   books it. The premium collected on the option is not folded into the share
   cost; a note states it ("These shares came from an assigned put that
   collected $50").

P&L uses each order's `filled_qty` and `filled_avg_price` times the multiplier
(100 for an option). Realized is the sum of signed cash flows over a flat span.
Unrealized, for an open span, marks the remainder at the latest price: option
snapshot mid (existing `get_option_snapshots`), or the latest stock bar.

### Price series

- Window: from before the first leg to after the last (or now), padded by a
  quarter of the holding period on each side, at least two trading days.
- Bar size by window length: up to 2 days 5-minute, up to 10 days 30-minute,
  up to 60 days hourly, longer daily.
- Underlying: Alpaca stock bars with the account's credentials and its
  configured feed; `yfinance` if that call fails.
- Contract: Alpaca option bars (`/v1beta1/options/bars`). Sparse bars are
  returned as they are. With fewer than two bars the contract series is null
  and the client hides the toggle, keeping the fill markers in the leg list.
- SPY over the same window, for market context only (two numbers, no series).

The first implementation task confirms the option-bars call against a real
paper contract before anything is built on it. If the endpoint is unusable on
this feed, the feature ships with the stock view only and the operator is told.

### Markers and levels (server-computed, so both clients agree)

- Underlying view: one marker per leg at the underlying's price at fill time
  (nearest bar), labelled e.g. "Sold put $0.50", "Bought back $1.70",
  "Expired", "Assigned". Levels: strike, breakeven. For a short put, a danger
  band below the strike.
- Contract view: one marker per leg at the actual fill price. Level: average
  entry price.
- Stock trade: one view only; markers at fill prices, level at average entry.

### Response shape

```
{ supported, kind: "trade" | "unfilled_order",
  trade: {
    symbol, underlying, asset_class,
    option: { type, strike, expiration } | null,
    direction: "long" | "short", status: "open" | "closed",
    close_reason: "closed" | "expired" | "assigned" | "exercised" | null,
    incomplete, qty, multiplier, tapped_order_id,
    legs: [{ order_id, kind, side, qty, price, amount, at, type, limit_price,
             time_in_force, submitted_at, seconds_to_fill }],
    attempts: [ unfilled orders on the symbol inside the span ],
    pnl: { realized, unrealized, total, pct, final },
    math: { premium_collected, breakeven, collateral, return_on_collateral_pct,
            annualized_pct, days_held, dte_at_open, pct_of_max_profit,
            cushion_at_open_pct, cushion_at_close_pct },
    context: { underlying_at_open, underlying_at_close, underlying_change_pct,
               spy_change_pct, underlying_high, underlying_low, touched_strike },
    reasoning: [{ at, side, strategy, reason, score, source }],
    assigned: { shares, price } | null,
    series: { underlying: { points, markers, levels, bands },
              contract:   { points, markers, levels } | null },
    notes: [ plain sentences about anything missing or approximate ] } }
```

`math` fields that do not apply (a stock trade has no strike) are null. Bot
reasoning reuses `action_list_bot_trade_decisions` filtered to the symbol and
matched to legs by time; a manual order has none and the section is hidden.

### iOS

- New `Route.trade(TradeRoute)` carrying brokerage id and order id; order rows
  become `NavigationLink`s with a chevron.
- New `Features/Trade/` (Data, Model, Views), following the Stock feature.
- `ScrubbableChartMarker` gains an optional label (additive; existing callers
  unchanged). The existing levels and bands are used as they are.

```
‹ Dashboard        ARES $130 Put
Closed · Dec 3 → Dec 7 · 4 days
−$120.00   −240% of premium
[ Stock | Option ]
  ~~~~~~╲___●Sold $0.50______         - - Strike $130
            ╲______●Bought $1.70      - - Breakeven $129.50
Legs
  Sell to open   1 ct  $0.50   Dec 3 10:14   +$50.00
  Buy to close   1 ct  $1.70   Dec 7 09:31   −$170.00
The maths      premium, breakeven, collateral, return, annualized, …
Why the bot traded   reasoning text per leg, score
Order details  limit vs fill, time to fill, attempts, ids
Market         ARES −3.1% · SPY −0.4% · low $126.80 (below strike)
```

Scrubbing the chart shows the price and time at the finger; on the option view
it also shows what the position was worth at that point.

### Web

- Order rows in `DashboardOrders.vue` become clickable and open a
  `TradeDetailModal.vue` (the dashboard has no detail route to push to).
- ApexCharts line with point annotations for markers and y-axis annotations
  for levels. Same sections as iOS.
- Formatting and view-model logic in `frontend/src/utils/tradeDetail.js`.

## Testing

- Backend (pytest): pairing and P&L over fixtures captured, with account
  numbers and ids scrubbed, from the swing-paper account's Alpaca payloads
  (PA37JPXGU196; the operator allowed read-only GETs on it for this on
  2026-12-09, nothing else) (sell then buy-back, expiry, assignment, partial
  fills, scale-in, unfilled order, lookback cap, stock round trip); endpoint
  tests with Alpaca stubbed, as `test_brokerage_order_book.py` does.
- iOS: decode and model tests beside `DashboardOrdersTests`; build and run on
  the simulator.
- Web: node tests for `tradeDetail.js`; the modal checked in a browser.
- End to end: the deployed endpoint against the paper account, figures checked
  by hand against the Alpaca rows for three trades (bought back, expired,
  still open).

## Delivery

One PR to `main` (backend, web, iOS); the operator merges. Backend and web
deploy from `main`; iOS ships through `release.sh`.

## Left to the builder

File layout inside the new feature folders, exact wording of labels and notes,
cache implementation, and how the web modal is styled within the existing
dashboard look.

## Calls made by the author (not decided by the operator)

- An unfilled order inside an open trade opens that trade, highlighted, rather
  than the reduced screen.
- Assigned shares cost the strike; the put's premium is shown as a note, not
  netted into the cost.
- Every order row opens the detail: the dashboard's Orders section and the
  order lists on the stock pages (web `StockView.vue`, iOS `StockView`). The
  web modal and the iOS route are therefore built to be reused.

- Unfilled orders get a reduced screen rather than being untappable.
- The underlying view is the default.
- Web uses a modal, not a new page.
- Orders' average fill price is used, not per-execution fills.
- Lookback cap of 365 days / 500 orders.
- One PR rather than three.
