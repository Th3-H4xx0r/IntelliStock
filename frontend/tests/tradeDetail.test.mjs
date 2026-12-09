import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  tradeDetailPath, tradeLoadError, tradeView, statusLine, statusWord, positionLine, pnlView, legRows,
  mathRows, reasoningRows, orderBlocks, marketRows, chartViews, chartModel, isGap, timeAtIndex,
  daysText, durationText, lineColor, fmtTradePrice, axisLabel,
} from '../src/utils/tradeDetail.js'
import {
  bars, closedPutLoss, expiredPut, assignedPut, openPut, stockFifo, unfilledOrder, incompleteTrade, unsupported,
} from './fixtures/tradeDetailFixtures.mjs'

const NOW = Date.parse('2026-12-09T18:00:00Z')
const byLabel = list => Object.fromEntries(list.map(r => [r.label, r.value]))
const noNulls = list => list.every(r => r.value != null && r.value !== '' && r.value !== '—')

test('the path encodes both ids', () => {
  assert.equal(tradeDetailPath('b 1', 'o/2'), '/brokerages/b%201/trades/o%2F2')
})

test('load errors say what the status means', () => {
  assert.equal(tradeLoadError(new Error('HTTP 404')), "This order wasn't found on the account")
  assert.equal(tradeLoadError(new Error('HTTP 502')), "Couldn't load the trade from Alpaca")
  assert.equal(tradeLoadError(new Error('HTTP 500')), "Couldn't load this trade")
  assert.equal(tradeLoadError(new TypeError('Failed to fetch')), "Couldn't load this trade")
})

test('a non-Alpaca account is unsupported; a missing trade is empty', () => {
  assert.deepEqual(tradeView(unsupported), { supported: false })
  assert.deepEqual(tradeView(null), { supported: false })
  assert.deepEqual(tradeView({ supported: true, kind: 'trade', trade: null }), { supported: true, empty: true })
})

test('a put bought back at a loss: header, P&L, legs and maths', () => {
  const v = tradeView(closedPutLoss, NOW)
  assert.equal(v.title, 'ARES $130 Put')
  assert.match(v.statusLine, /^Closed · \w{3} \d{1,2} → \w{3} \d{1,2} · 4 days$/)
  assert.equal(v.positionLine, 'Short · 1 ct')
  assert.deepEqual(v.pnl, { headline: '−$120.00', pct: '−240.00% of premium', tone: 'text-loss', caption: 'Realized' })
  assert.equal(v.color, '#e5484d')
  assert.deepEqual(v.legs.map(l => [l.label, l.qty, l.price, l.amount, l.tone, l.tapped]), [
    ['Sell to open', '1 ct', '$0.50', '+$50.00', 'text-gain', false],
    ['Buy to close', '1 ct', '$1.70', '−$170.00', 'text-loss', true],
  ])
  const m = byLabel(v.math)
  assert.equal(m.Strike, '$130.00')
  assert.equal(m['Premium collected'], '$50.00')
  assert.equal(m.Breakeven, '$129.50')
  assert.equal(m.Collateral, '$13,000.00')
  assert.equal(m['Return on collateral'], '−0.92%')
  assert.equal(m['Max profit captured'], '−240.00%')
  assert.equal(m['Days to expiry at open'], '16 days')
  assert.equal(m['Cushion to strike at open'], '5.20%')
  assert.equal(m['Cost basis'], undefined, 'null maths rows are left out')
  assert.ok(noNulls(v.math))
  assert.deepEqual(v.views, [{ key: 'underlying', label: 'Stock' }, { key: 'contract', label: 'Option' }])
  assert.equal(v.positionSize, 100)
})

test('order details: one block per filled order, then the attempts, tapped flagged', () => {
  const blocks = orderBlocks(closedPutLoss.trade)
  assert.deepEqual(blocks.map(b => [b.title, b.subtitle, b.tapped]), [
    ['Sell to open', 'Filled', false],
    ['Buy to close', 'Filled', true],
    ['Buy · Limit', 'Canceled', false],
  ])
  const open = byLabel(blocks[0].rows)
  assert.equal(open['Order type'], 'Limit')
  assert.equal(open['Limit price'], '$0.50')
  assert.equal(open['Time in force'], 'Day')
  assert.equal(open['Time to fill'], '42s')
  assert.equal(open['Order ID'], 'ord-open-1')
  assert.ok(blocks.every(b => noNulls(b.rows)))
})

test('reasoning keeps the bot\'s words and drops empty entries', () => {
  const r = reasoningRows(closedPutLoss.trade)
  assert.equal(r.length, 2)
  assert.deepEqual([r[0].side, r[0].strategy, r[0].score, r[0].source], ['Sell', 'wheel', '82', 'wheel scan'])
  assert.equal(r[1].score, null)
  assert.deepEqual(reasoningRows({ reasoning: [{ side: 'buy', reason: '  ' }] }), [])
  assert.deepEqual(reasoningRows(stockFifo.trade), [])
})

test('market context names the underlying and colours the moves', () => {
  const rows = marketRows(closedPutLoss.trade)
  const m = byLabel(rows)
  assert.equal(m['ARES at open'], '$137.10')
  assert.equal(m['ARES at close'], '$131.40')
  assert.equal(m['ARES change'], '−4.16%')
  assert.equal(m['SPY change'], '−0.40%')
  assert.equal(m['Touched the strike'], 'Yes')
  assert.equal(rows.find(r => r.label === 'ARES change').tone, 'text-loss')
})

test('an expired put: status, zero-priced expiry leg, no option chart', () => {
  const v = tradeView(expiredPut, NOW)
  assert.equal(statusWord(expiredPut.trade), 'Expired')
  assert.match(v.statusLine, /^Expired · .* · 16 days$/)
  assert.deepEqual(v.legs[1], { key: 'leg-1', label: 'Expired', qty: '1 ct', price: '$0.00', when: v.legs[1].when, amount: '+$0.00', tone: 'text-slate-500', tapped: false })
  assert.deepEqual(v.views, [{ key: 'underlying', label: 'Stock' }], 'contract null: no Stock | Option switch')
  assert.equal(orderBlocks(expiredPut.trade).length, 1, 'an expiry has no order to describe')
  assert.equal(byLabel(v.market)['Touched the strike'], 'No')
  assert.equal(v.pnl.pct, '+100.00% of premium')
})

test('an assigned put names the shares and has no chart', () => {
  const v = tradeView(assignedPut, NOW)
  assert.equal(statusWord(assignedPut.trade), 'Assigned')
  assert.equal(byLabel(v.math).Assigned, '100 sh at $130.00')
  assert.deepEqual(v.views, [])
  assert.equal(v.notes.length, 1)
  assert.deepEqual(v.market, [])
})

test('an open put shows unrealized P&L at the latest price', () => {
  const v = tradeView(openPut, NOW)
  assert.match(v.statusLine, /^Open · Since \w{3} \d{1,2} · 6 days$/)
  assert.deepEqual(v.pnl, { headline: '+$20.00', pct: '+40.00% of premium', tone: 'text-gain', caption: 'Unrealized, at the latest price' })
  assert.equal(byLabel(v.math)['Latest price'], '$0.30')
  assert.equal(byLabel(v.market)['ARES now'], '$136.20')
  assert.equal(v.color, '#4cc38a')
})

test('an open trade with some profit taken splits realized and unrealized', () => {
  const trade = { ...openPut.trade, pnl: { realized: 30, unrealized: -5, total: 25, pct: 10, pct_basis: 'cost', final: false } }
  assert.equal(pnlView(trade).caption, '+$30.00 realized · −$5.00 unrealized')
  assert.equal(pnlView(trade).pct, '+10.00% of cost')
})

test('a stock FIFO trade: matched shares, cost basis, one chart view', () => {
  const chart = chartModel(stockFifo.trade.series.underlying)
  assert.equal(chart.data.length, 10, 'Thanksgiving does not break a daily line')
  assert.deepEqual(chart.markers.map(x => [x.x, x.below]), [[1, true], [3, true], [8, false]])
  const v = tradeView(stockFifo, NOW)
  assert.equal(v.positionLine, 'Long · 25 sh')
  assert.deepEqual(v.legs.map(l => [l.label, l.qty, l.amount]), [
    ['Buy', '20 sh', '−$1,000.00'], ['Buy more', '5 sh', '−$260.00'], ['Sell', '25 sh', '+$1,375.00'],
  ])
  assert.deepEqual(v.pnl, { headline: '+$115.00', pct: '+9.13% of cost', tone: 'text-gain', caption: 'Realized' })
  const m = byLabel(v.math)
  assert.equal(m['Cost basis'], '$1,260.00')
  assert.equal(m.Proceeds, '$1,375.00')
  assert.equal(m['Average entry'], '$50.40')
  assert.equal(m.Strike, undefined)
  assert.deepEqual(v.views, [{ key: 'underlying', label: 'Price' }])
  assert.deepEqual(v.reasoning, [])
  assert.equal(v.positionSize, 25)
})

test('an unfilled order: no P&L, the order itself, its limit kept off a price axis it cannot share', () => {
  const v = tradeView(unfilledOrder, NOW)
  assert.equal(v.unfilled, true)
  assert.match(v.statusLine, /^Not filled · Canceled · Placed \w{3} \d{1,2}$/)
  assert.equal(v.positionLine, 'Sell · Limit · 1 ct at $1.20')
  assert.deepEqual(v.pnl, { headline: 'No fill', pct: null, tone: 'text-slate-300', caption: 'Nothing traded, so there is no profit or loss' })
  assert.deepEqual(v.legs, [])
  assert.deepEqual(v.legs.length, 0)
  assert.deepEqual(v.math.map(r => r.label), ['Strike', 'Expiration'], 'only the contract terms; no maths without a fill')
  assert.deepEqual(v.orders.map(b => [b.title, b.subtitle, b.tapped]), [['Sell · Limit', 'Canceled', true]])
  assert.equal(v.color, '#a1a1aa')
  assert.deepEqual(chartModel(unfilledOrder.trade.series.underlying).levels, [])
  const stockLimit = { ...unfilledOrder.trade.series.underlying, levels: [{ value: 135.5, label: 'Limit $135.50', kind: 'limit' }] }
  assert.deepEqual(chartModel(stockLimit).levels, [{ y: 135.5, label: 'Limit $135.50', kind: 'limit' }])
})

test('a working unfilled order says it is still working', () => {
  const trade = { ...unfilledOrder.trade, attempts: [{ ...unfilledOrder.trade.attempts[0], status: 'new', ended_at: null }] }
  assert.equal(pnlView(trade).caption, 'Still working at the broker')
  assert.match(statusLine(trade, NOW), /^Not filled · Open · Placed/)
})

test('an incomplete trade shows no profit, never a guess', () => {
  const v = tradeView(incompleteTrade, NOW)
  assert.equal(v.incomplete, true)
  assert.equal(v.pnl.headline, 'Incomplete history')
  assert.equal(v.pnl.pct, null)
  assert.match(v.pnl.caption, /older than the history/)
  assert.equal(v.color, '#a1a1aa')
  assert.equal(v.notes[0].startsWith('The opening order'), true)
  assert.match(v.statusLine, /^Closed · \w{3} \d{1,2}$/)
})

test('days and durations', () => {
  assert.equal(daysText(null), null)
  assert.equal(daysText(0.2), 'Under a day')
  assert.equal(daysText(1), '1 day')
  assert.equal(daysText(4.4), '4 days')
  assert.equal(durationText(0.3), 'Instant')
  assert.equal(durationText(42), '42s')
  assert.equal(durationText(185), '3m 5s')
  assert.equal(durationText(7800), '2h 10m')
  assert.equal(durationText(3 * 86_400 + 4 * 3600), '3d 4h')
  assert.equal(durationText(null), null)
})

test('prices keep cents and only the precision they have', () => {
  assert.equal(fmtTradePrice(0.5), '$0.50')
  assert.equal(fmtTradePrice(0.475), '$0.475')
  assert.equal(fmtTradePrice(0.4567), '$0.4567')
  assert.equal(fmtTradePrice(0), '$0.00')
  assert.equal(fmtTradePrice(130), '$130.00')
  assert.equal(fmtTradePrice(1234.5), '$1,234.50')
  assert.equal(fmtTradePrice(null), '—')
})

test('axis ticks name a day once', () => {
  const m = chartModel(closedPutLoss.trade.series.underlying)
  const step = (m.data.length - 1) / 4
  const labels = [0, 1, 2, 3, 4].map(k => axisLabel(m, k * step, step))
  assert.equal(labels.filter(Boolean).length, new Set(labels.filter(Boolean)).size, labels.join('|'))
  assert.equal(labels[0], timeAtIndex(m, 0))
})

test('line colour follows the result', () => {
  assert.equal(lineColor({ pnl: { total: 1 } }), '#4cc38a')
  assert.equal(lineColor({ pnl: { total: -1 } }), '#e5484d')
  assert.equal(lineColor({ pnl: { total: null } }), '#a1a1aa')
})

test('chart views need two points each', () => {
  const s = closedPutLoss.trade.series
  assert.deepEqual(chartViews({ asset_class: 'us_option', series: { underlying: s.underlying, contract: { ...s.contract, points: s.contract.points.slice(0, 1) } } }),
    [{ key: 'underlying', label: 'Stock' }])
  assert.deepEqual(chartViews({ series: { underlying: null, contract: s.contract } }), [{ key: 'contract', label: 'Option' }])
  assert.deepEqual(chartViews({}), [])
})

test('gaps: overnight and weekends are not gaps; a missing weekday or a hole in the day is', () => {
  const t = iso => Date.parse(iso)
  // Thu 20:55 UTC (15:55 New York) to Fri 14:30 UTC (09:30): overnight.
  assert.equal(isGap(t('2026-12-03T20:55:00Z'), t('2026-12-04T14:30:00Z'), '5Min'), false)
  // Fri close to Mon open: a weekend.
  assert.equal(isGap(t('2026-12-04T20:55:00Z'), t('2026-12-07T14:30:00Z'), '5Min'), false)
  // Thu to Mon: Friday printed nothing.
  assert.equal(isGap(t('2026-12-03T20:55:00Z'), t('2026-12-07T14:30:00Z'), '30Min'), true)
  // Two hours with no 5-minute bar inside one day.
  assert.equal(isGap(t('2026-12-03T15:00:00Z'), t('2026-12-03T17:00:00Z'), '5Min'), true)
  assert.equal(isGap(t('2026-12-03T15:00:00Z'), t('2026-12-03T15:10:00Z'), '5Min'), false)
  // Daily bars: a weekend or one missing weekday (a holiday) is not a gap; two are.
  assert.equal(isGap(t('2026-12-04T05:00:00Z'), t('2026-12-07T05:00:00Z'), '1Day'), false)
  assert.equal(isGap(t('2026-11-25T05:00:00Z'), t('2026-11-27T05:00:00Z'), '1Day'), false)
  assert.equal(isGap(t('2026-12-02T05:00:00Z'), t('2026-12-07T05:00:00Z'), '1Day'), true)
})

test('the chart model breaks the line at a gap and never bridges it', () => {
  const series = {
    timeframe: '5Min',
    points: [...bars('2026-12-03T15:00:00Z', 5, [1, 1.1]), ...bars('2026-12-03T17:00:00Z', 5, [1.3, 1.2])],
    markers: [], levels: [], bands: [],
  }
  const m = chartModel(series)
  assert.deepEqual(m.data, [[0, 1], [1, 1.1], [2, null], [3, 1.3], [4, 1.2]])
  assert.equal(m.ts[2], null)
  assert.equal(timeAtIndex(m, 2, { long: true }), timeAtIndex(m, 1, { long: true }), 'the empty slot reads as its neighbour')
})

test('markers sit on the nearest bar; sells label above, buys below; levels and the risk band fit the axis', () => {
  const m = chartModel(closedPutLoss.trade.series.underlying)
  assert.equal(m.data.length, 52, 'four sessions of half-hour bars; nights and the weekend are not gaps')
  assert.ok(m.data.every(([, y]) => y != null))
  assert.deepEqual(m.markers.map(x => [x.x, x.y, x.side, x.below, x.label]), [
    [14, 136.9, 'sell', false, 'Sold put $0.50'],
    [39, 132.9, 'buy', true, 'Bought back $1.70'],
  ])
  assert.deepEqual(m.levels.map(l => l.y), [130, 129.5])
  assert.ok(m.bounds.min < 129.5 && m.bounds.max > 137.4, 'the bounds hold the prices and the levels')
  assert.equal(m.bands.length, 1)
  assert.equal(m.bands[0].y, m.bounds.min, 'an open-ended band runs to the bottom of the chart')
  assert.equal(m.bands[0].y2, 130)
  assert.equal(m.levelSide, 'left', 'no fill sits on the strike line')
})

test('a thin contract: holes in the day and a weekday without prints break the line', () => {
  const m = chartModel(closedPutLoss.trade.series.contract)
  // A 3½-hour hole on Dec 3, then nothing at all on Dec 4.
  assert.deepEqual(m.data.map(([, y]) => y), [0.5, 0.55, 0.62, null, 0.8, null, 1.7, 1.65])
  assert.deepEqual(m.markers.map(x => [x.x, x.y]), [[0, 0.5], [6, 1.7]])
  assert.deepEqual(m.levels, [{ y: 0.5, label: 'Entry $0.50', kind: 'entry' }])
  assert.equal(m.bounds.min, 0.5 - 1.2 * 0.08)
  assert.deepEqual(m.markers.map(x => x.anchor), ['start', 'middle'], 'the first fill sits on the left edge')
  assert.equal(m.levelSide, 'right', 'the entry label moves away from the fill on the left')
})

test('labels that would collide step out', () => {
  const series = {
    timeframe: '30Min',
    points: bars('2026-12-03T15:00:00Z', 30, [10, 11, 12, 13, 14, 15, 16, 17, 18, 19]),
    markers: [
      { ts: '2026-12-03T15:00:00Z', value: 10, side: 'buy', kind: 'open', label: 'Bought' },
      { ts: '2026-12-03T15:30:00Z', value: 11, side: 'buy', kind: 'add', label: 'Bought more' },
      { ts: '2026-12-03T19:30:00Z', value: 19, side: 'sell', kind: 'close', label: 'Sold' },
    ],
    levels: [], bands: [],
  }
  assert.deepEqual(chartModel(series).markers.map(x => x.stack), [0, 1, 0])
})

test('an empty or missing series gives an empty model', () => {
  const m = chartModel(null)
  assert.deepEqual([m.data, m.markers, m.levels, m.bands, m.bounds], [[], [], [], [], null])
})

test('every fixture renders without a null row', () => {
  for (const f of [closedPutLoss, expiredPut, assignedPut, openPut, stockFifo, unfilledOrder, incompleteTrade]) {
    const v = tradeView(f, NOW)
    for (const list of [v.math, v.market]) assert.ok(noNulls(list), f.trade.title)
    for (const b of v.orders) assert.ok(noNulls(b.rows), f.trade.title)
    assert.ok(legRows(f.trade).every(l => l.label && l.when), f.trade.title)
    assert.equal(typeof positionLine(f.trade), 'string')
    assert.ok(mathRows(f.trade).every(r => typeof r.value === 'string'))
  }
})
