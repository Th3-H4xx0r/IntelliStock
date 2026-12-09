// Contract-shaped responses for GET /brokerages/{id}/trades/{order_id}, used by
// tests/tradeDetail.test.mjs. Written from the response contract, not captured:
// every id is made up. Times are UTC during New York market hours.

const MIN = 60_000

/** Bars every `stepMin` minutes from `startIso`, one per value. */
export function bars(startIso, stepMin, values) {
  const t0 = Date.parse(startIso)
  return values.map((value, i) => ({ ts: new Date(t0 + i * stepMin * MIN).toISOString(), value }))
}

const nullPnl = { realized: null, unrealized: null, total: null, pct: null, pct_basis: null, final: false }
const nullMath = {
  premium_collected: null, breakeven: null, collateral: null, return_on_collateral_pct: null, annualized_pct: null,
  days_held: null, dte_at_open: null, pct_of_max_profit: null, cushion_at_open_pct: null, cushion_at_close_pct: null,
  avg_entry_price: null, avg_exit_price: null, cost_basis: null, proceeds: null, mark_price: null,
}
const nullContext = {
  underlying_at_open: null, underlying_at_close: null, underlying_change_pct: null, spy_change_pct: null,
  underlying_high: null, underlying_low: null, touched_strike: null,
}

function wrap(trade, kind = 'trade') {
  return { brokerage_id: 'brk-test', supported: true, kind, trade }
}

function leg(over) {
  return {
    order_id: null, kind: 'open', side: 'sell', label: 'Sell to open', qty: 1, price: 0, amount: 0,
    at: '2026-12-03T15:14:00Z', type: null, limit_price: null, time_in_force: null, submitted_at: null,
    seconds_to_fill: null, tapped: false, ...over,
  }
}

const putBase = {
  symbol: 'ARES261219P00130000', underlying: 'ARES', asset_class: 'us_option',
  option: { type: 'put', strike: 130, expiration: '2026-12-19' },
  title: 'ARES $130 Put', direction: 'short', incomplete: false, qty: 1, multiplier: 100,
  attempts: [], reasoning: [], assigned: null, notes: [],
}

/** Half-hour bars over whole New York sessions (09:30-16:00), one price per bar. */
export function sessionBars(days, values) {
  const out = []
  for (const day of days) {
    for (let k = 0; k < 13; k++) {
      const t = Date.parse(`${day}T14:30:00Z`) + k * 30 * MIN
      out.push({ ts: new Date(t).toISOString(), value: values[out.length % values.length] })
    }
  }
  return out
}

// ARES Tue Dec 2 to Mon Dec 7 (the weekend is not a gap): 52 bars drifting down.
const aresBars = sessionBars(['2026-12-02', '2026-12-03', '2026-12-04', '2026-12-07'],
  Array.from({ length: 52 }, (_, i) => Math.round((137.4 - i * 0.1 + (i % 3) * 0.15) * 100) / 100))
// The put printed four times on Dec 3, nothing on Dec 4, twice on Dec 7.
const putBars = [
  { ts: '2026-12-03T15:00:00Z', value: 0.5 }, { ts: '2026-12-03T15:30:00Z', value: 0.55 },
  { ts: '2026-12-03T17:00:00Z', value: 0.62 }, { ts: '2026-12-03T20:30:00Z', value: 0.8 },
  { ts: '2026-12-07T14:30:00Z', value: 1.7 }, { ts: '2026-12-07T15:00:00Z', value: 1.65 },
]

// 1. A short put sold for $0.50 and bought back for $1.70.
export const closedPutLoss = wrap({
  ...putBase,
  status: 'closed', close_reason: 'closed',
  tapped_order_id: 'ord-close-1',
  opened_at: '2026-12-03T15:14:00Z', closed_at: '2026-12-07T14:31:00Z',
  legs: [
    leg({ order_id: 'ord-open-1', kind: 'open', side: 'sell', label: 'Sell to open', price: 0.5, amount: 50,
      at: '2026-12-03T15:14:00Z', type: 'limit', limit_price: 0.5, time_in_force: 'day',
      submitted_at: '2026-12-03T15:13:18Z', seconds_to_fill: 42 }),
    leg({ order_id: 'ord-close-1', kind: 'close', side: 'buy', label: 'Buy to close', price: 1.7, amount: -170,
      at: '2026-12-07T14:31:00Z', type: 'market', time_in_force: 'day',
      submitted_at: '2026-12-07T14:30:55Z', seconds_to_fill: 5, tapped: true }),
  ],
  attempts: [
    { order_id: 'ord-att-1', side: 'buy', type: 'limit', status: 'canceled', qty: 1, limit_price: 1.2, stop_price: null,
      time_in_force: 'day', submitted_at: '2026-12-05T15:00:00Z', ended_at: '2026-12-05T21:00:00Z', tapped: false },
  ],
  pnl: { realized: -120, unrealized: null, total: -120, pct: -240, pct_basis: 'premium', final: true },
  math: { ...nullMath, premium_collected: 50, breakeven: 129.5, collateral: 13000, return_on_collateral_pct: -0.92,
    annualized_pct: -84.2, days_held: 4, dte_at_open: 16, pct_of_max_profit: -240, cushion_at_open_pct: 5.2,
    cushion_at_close_pct: 1.1, avg_entry_price: 0.5, avg_exit_price: 1.7 },
  context: { underlying_at_open: 137.1, underlying_at_close: 131.4, underlying_change_pct: -4.16, spy_change_pct: -0.4,
    underlying_high: 137.4, underlying_low: 129.8, touched_strike: true },
  reasoning: [
    { at: '2026-12-03T15:13:00Z', side: 'sell', strategy: 'wheel', reason: 'Premium 0.38% of strike, 16 DTE, above support.', score: 82, source: 'wheel scan' },
    { at: '2026-12-07T14:30:00Z', side: 'buy', strategy: 'wheel', reason: 'Stop: the put doubled.', score: null, source: null },
  ],
  series: {
    underlying: {
      symbol: 'ARES', timeframe: '30Min', points: aresBars,
      markers: [
        { ts: '2026-12-03T15:14:00Z', value: 136.9, kind: 'open', side: 'sell', label: 'Sold put $0.50' },
        { ts: '2026-12-07T14:31:00Z', value: 132.9, kind: 'close', side: 'buy', label: 'Bought back $1.70' },
      ],
      levels: [{ value: 130, label: 'Strike $130', kind: 'strike' }, { value: 129.5, label: 'Breakeven $129.50', kind: 'breakeven' }],
      bands: [{ low: null, high: 130, kind: 'risk' }],
    },
    contract: {
      symbol: 'ARES261219P00130000', timeframe: '30Min', points: putBars,
      markers: [
        { ts: '2026-12-03T15:14:00Z', value: 0.5, kind: 'open', side: 'sell', label: 'Sold $0.50' },
        { ts: '2026-12-07T14:31:00Z', value: 1.7, kind: 'close', side: 'buy', label: 'Bought $1.70' },
      ],
      levels: [{ value: 0.5, label: 'Entry $0.50', kind: 'entry' }],
      bands: [],
    },
  },
})

// 2. A put that expired worthless. Its contract printed too little to chart.
export const expiredPut = wrap({
  ...putBase,
  status: 'closed', close_reason: 'expired',
  tapped_order_id: 'ord-open-2',
  opened_at: '2026-12-03T15:14:00Z', closed_at: '2026-12-19T21:00:00Z',
  legs: [
    leg({ order_id: 'ord-open-2', price: 0.45, amount: 45, type: 'limit', limit_price: 0.45, time_in_force: 'day',
      submitted_at: '2026-12-03T15:14:00Z', seconds_to_fill: 0, tapped: true }),
    leg({ kind: 'expiry', side: 'buy', label: 'Expired', price: 0, amount: 0, at: '2026-12-19T21:00:00Z' }),
  ],
  pnl: { realized: 45, unrealized: null, total: 45, pct: 100, pct_basis: 'premium', final: true },
  math: { ...nullMath, premium_collected: 45, breakeven: 129.55, collateral: 13000, return_on_collateral_pct: 0.35,
    annualized_pct: 7.9, days_held: 16, dte_at_open: 16, pct_of_max_profit: 100 },
  context: { ...nullContext, underlying_at_open: 137.1, underlying_at_close: 139.2, touched_strike: false },
  series: {
    underlying: { symbol: 'ARES', timeframe: '1Hour', points: bars('2026-12-03T15:00:00Z', 60, [137, 138, 139]),
      markers: [], levels: [{ value: 130, label: 'Strike $130', kind: 'strike' }], bands: [] },
    contract: null,
  },
})

// 3. A put that was assigned: 100 shares at the strike.
export const assignedPut = wrap({
  ...putBase,
  status: 'closed', close_reason: 'assigned',
  tapped_order_id: 'ord-open-3',
  opened_at: '2026-12-03T15:14:00Z', closed_at: '2026-12-19T21:00:00Z',
  legs: [
    leg({ order_id: 'ord-open-3', amount: 50, price: 0.5, tapped: true }),
    leg({ kind: 'assignment', side: 'buy', label: 'Assigned', price: 0, amount: 0, at: '2026-12-19T21:00:00Z' }),
  ],
  assigned: { shares: 100, price: 130 },
  pnl: { realized: 50, unrealized: null, total: 50, pct: 100, pct_basis: 'premium', final: true },
  math: { ...nullMath, premium_collected: 50, breakeven: 129.5, collateral: 13000, days_held: 16 },
  context: { ...nullContext },
  notes: ['Assigned 100 shares at $130.00. The premium is not netted into their cost.'],
  series: { underlying: null, contract: null },
})

// 4. A put still open, marked at $0.30.
export const openPut = wrap({
  ...putBase,
  status: 'open', close_reason: null,
  tapped_order_id: 'ord-open-4',
  opened_at: '2026-12-03T15:14:00Z', closed_at: null,
  legs: [leg({ order_id: 'ord-open-4', amount: 50, price: 0.5, tapped: true })],
  pnl: { realized: 0, unrealized: 20, total: 20, pct: 40, pct_basis: 'premium', final: false },
  math: { ...nullMath, premium_collected: 50, mark_price: 0.3, days_held: 6 },
  context: { ...nullContext, underlying_at_open: 137.1, underlying_at_close: 136.2 },
  series: {
    underlying: { ...closedPutLoss.trade.series.underlying, markers: closedPutLoss.trade.series.underlying.markers.slice(0, 1) },
    contract: { ...closedPutLoss.trade.series.contract, markers: closedPutLoss.trade.series.contract.markers.slice(0, 1) },
  },
})

// 5. Stock FIFO lots: 25 shares out of two buys, sold in one order.
export const stockFifo = wrap({
  symbol: 'TQQQ', underlying: 'TQQQ', asset_class: 'us_equity', option: null, title: 'TQQQ',
  direction: 'long', status: 'closed', close_reason: 'closed', incomplete: false, qty: 25, multiplier: 1,
  tapped_order_id: 'ord-sell-5', opened_at: '2026-11-20T15:00:00Z', closed_at: '2026-12-02T15:30:00Z',
  legs: [
    leg({ order_id: 'ord-buy-5a', kind: 'open', side: 'buy', label: 'Buy', qty: 20, price: 50, amount: -1000, at: '2026-11-20T15:00:00Z', type: 'market' }),
    leg({ order_id: 'ord-buy-5b', kind: 'add', side: 'buy', label: 'Buy more', qty: 5, price: 52, amount: -260, at: '2026-11-24T15:00:00Z', type: 'market' }),
    leg({ order_id: 'ord-sell-5', kind: 'close', side: 'sell', label: 'Sell', qty: 25, price: 55, amount: 1375, at: '2026-12-02T15:30:00Z', type: 'limit', limit_price: 55, tapped: true }),
  ],
  attempts: [],
  pnl: { realized: 115, unrealized: null, total: 115, pct: 9.126984, pct_basis: 'cost', final: true },
  math: { ...nullMath, avg_entry_price: 50.4, avg_exit_price: 55, cost_basis: 1260, proceeds: 1375, days_held: 12 },
  context: { ...nullContext, spy_change_pct: 1.2 },
  reasoning: [],
  assigned: null,
  series: {
    underlying: { symbol: 'TQQQ', timeframe: '1Day',
      // Thanksgiving (Thu Nov 26) has no bar.
      points: ['2026-11-19', '2026-11-20', '2026-11-23', '2026-11-24', '2026-11-25', '2026-11-27', '2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03']
        .map((d, i) => ({ ts: `${d}T05:00:00Z`, value: [49, 50, 50.6, 52, 52.8, 53.5, 53.1, 54.2, 55, 54.6][i] })),
      markers: [
        { ts: '2026-11-20T15:00:00Z', value: 50, kind: 'open', side: 'buy', label: 'Bought 20 sh $50.00' },
        { ts: '2026-11-24T15:00:00Z', value: 52, kind: 'add', side: 'buy', label: 'Bought 5 sh $52.00' },
        { ts: '2026-12-02T15:30:00Z', value: 55, kind: 'close', side: 'sell', label: 'Sold 25 sh $55.00' },
      ],
      levels: [{ value: 50.4, label: 'Avg entry $50.40', kind: 'entry' }], bands: [] },
    contract: null,
  },
  notes: [],
})

// 6. A sell-to-open limit canceled without filling, with no trade open. The
//    server puts the option's limit on the stock chart, where it cannot fit.
export const unfilledOrder = wrap({
  ...putBase,
  status: 'unfilled', close_reason: null, direction: 'short',
  tapped_order_id: 'ord-unfilled-6', opened_at: null, closed_at: null,
  legs: [],
  attempts: [{ order_id: 'ord-unfilled-6', side: 'sell', type: 'limit', status: 'canceled', qty: 1, limit_price: 1.2,
    stop_price: null, time_in_force: 'day', submitted_at: '2026-12-04T15:00:00Z', ended_at: '2026-12-04T21:00:00Z', tapped: true }],
  pnl: { ...nullPnl },
  math: { ...nullMath },
  context: { ...nullContext },
  series: {
    underlying: { symbol: 'ARES', timeframe: '5Min', points: bars('2026-12-04T15:00:00Z', 5, [136, 136.2, 136.1, 135.8]),
      markers: [], levels: [{ value: 1.2, label: 'Limit $1.20', kind: 'limit' }], bands: [] },
    contract: null,
  },
}, 'unfilled_order')

// 7. A close whose opening order is past the lookback: no profit is shown.
export const incompleteTrade = wrap({
  ...putBase,
  status: 'closed', close_reason: 'closed', incomplete: true,
  tapped_order_id: 'ord-close-7', opened_at: null, closed_at: '2026-12-07T14:31:00Z',
  legs: [leg({ order_id: 'ord-close-7', kind: 'close', side: 'buy', label: 'Buy to close', price: 1.7, amount: -170, at: '2026-12-07T14:31:00Z', tapped: true })],
  pnl: { ...nullPnl },
  math: { ...nullMath, avg_exit_price: 1.7 },
  context: { ...nullContext },
  notes: ['The opening order is older than 365 days or 500 orders, so the profit is not shown.'],
  series: { underlying: null, contract: null },
})

export const unsupported = { brokerage_id: 'brk-kalshi', supported: false, kind: null, trade: null }
