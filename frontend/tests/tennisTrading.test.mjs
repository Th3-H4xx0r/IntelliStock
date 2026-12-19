import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SKIP_LABELS, betFixtures, betView, bookView, cents, configToForm, demoAccounts, demoView, dollars, equityHistory,
  formToConfig, instanceRow, matchChip, newsLine, passView, priceChange, summaryTiles,
} from '../src/utils/tennisTrading.js'

const NOW = '2026-12-18T07:00:00Z'

// Real rows from GET /tennis/instances/{id}/trades (2026-12-18), before the live-price fields.
const BET = {
  p: 0.8481586843659255, id: 'trade:2c53:forward:wta|213889|221354|739964:primary', p_a: 0.8481586843659255,
  demo: { status: 'resting', order_id: '01a287e3' }, edge: 0.10436168436592547, side: 'a', tour: 'wta',
  a_name: 'Greet Minnen', action: 'buy', b_name: 'Lisa Pigato', status: 'open',
  ticker: 'KXWTACHALLENGERMATCH-26DEC18PIGMIN-MIN', contracts: 69, fee_cents: 96, decided_at: '2026-12-18T06:33:56Z',
  tournament: 'Limoges 125', fixture_key: 'wta|213889|221354|739964', forecast_id: 'forward:wta|213889|221354|739964:primary',
  instance_id: '2c53', price_cents: 73, stake_cents: 5037, order_action: 'buy', scheduled_start: '2026-12-18T10:30:00Z',
  order_limit_cents: 73, quote_observed_at: '2026-12-18T06:32:39Z',
}
const SKIP = {
  id: 'trade:2c53:forward:wta|201533|247647|739964:primary', p_a: 0.9228833491841614, edge: 0.007150349184161343,
  side: 'a', tour: 'wta', a_name: 'Shuai Zhang', action: 'skip', b_name: 'Jenny Lim', reason: 'no_edge',
  status: 'skipped', decided_at: '2026-12-18T07:00:51Z', tournament: 'Limoges 125',
  fixture_key: 'wta|201533|247647|739964', price_cents: 91, scheduled_start: '2026-12-18T13:00:00Z',
}
const SUMMARY = { start_cents: 100000, equity_cents: 100000, pnl_cents: 0, at_risk_cents: 17040, cash_cents: 82960,
  bets: 4, settled: 0, won: 0, open: 4, skipped: 3, staked_cents: 0, roi: null }

test('dollars formats cents with a sign only when asked', () => {
  assert.equal(dollars(100404), '$1,004.04')
  assert.equal(dollars(-2776, true), '−$27.76')
  assert.equal(dollars(3180, true), '+$31.80')
  assert.equal(dollars(0, true), '$0.00')
  assert.equal(dollars(null), '—')
})

test('instanceRow summarises one instance for the list', () => {
  const row = instanceRow({
    id: 't1', name: 'Underdogs', running: true, crashed: false, preset: 'underdog-value',
    account: { id: 'd1', name: 'Tennis demo' }, config: { bankroll_dollars: 1000 },
    summary: { equity_cents: 100404, pnl_cents: 404, bets: 3, settled: 2, won: 1, open: 1, skipped: 4, roi: 0.0526 },
  }, [{ id: 'underdog-value', name: 'Underdog value' }])
  assert.deepEqual(row, {
    id: 't1', name: 'Underdogs', strategy: 'Underdog value', status: 'Running', dot: 'ui-dot-live',
    account: 'Tennis demo', equity: '$1,004.04', pnl: '+$4.04', pnlPct: '+0.4%', pnlTone: 'text-gain',
    record: '1 won, 1 lost, 1 open', roi: '5.3%', running: true,
  })
})

test('instanceRow values open bets at the live price when the server sends it', () => {
  const row = instanceRow({ id: 't3', name: 'Q', running: true, summary: { ...SUMMARY, unrealized_cents: 138, marked_equity_cents: 100138 } }, [])
  assert.equal(row.equity, '$1,001.38')
  assert.equal(row.pnl, '+$1.38')
  assert.equal(row.pnlPct, '+0.1%')
  assert.equal(row.pnlTone, 'text-gain')
})

test('instanceRow handles a new instance with no account', () => {
  const row = instanceRow({ id: 't2', name: 'New', running: false, preset: 'custom', account: null,
    summary: { equity_cents: 100000, pnl_cents: 0, bets: 0, settled: 0, won: 0, open: 0, skipped: 0, roi: null } }, [])
  assert.equal(row.account, 'Paper only')
  assert.equal(row.record, 'No bets yet')
  assert.equal(row.strategy, 'Custom')
  assert.equal(row.status, 'Stopped')
  assert.equal(row.pnlTone, 'text-slate-400')
  assert.equal(instanceRow({ ...{ id: 'x', name: 'x', summary: {} }, crashed: true, running: true }, []).status, 'Crashed')
})

test('every reason for passing on a match reads as plain words', () => {
  for (const reason of ['no_edge', 'outside_strategy', 'no_kalshi_market', 'no_quote', 'stale_quote', 'started', 'too_small', 'no_forecast']) {
    assert.ok(SKIP_LABELS[reason], reason)
    assert.doesNotMatch(SKIP_LABELS[reason], /_/)
  }
})

test('cents shows a contract price the way Kalshi does', () => {
  assert.equal(cents(73), '73¢')
  assert.equal(cents(58.5), '58.5¢')
  assert.equal(cents(56.99999999999999), '57¢')
  assert.equal(cents(null), '—')
})

test('priceChange compares the live price with the price paid', () => {
  assert.deepEqual(priceChange(57, 58.5), { label: '+1.5¢', tone: 'text-gain' })
  assert.deepEqual(priceChange(73, 70), { label: '−3¢', tone: 'text-loss' })
  assert.deepEqual(priceChange(73, 73), { label: '0¢', tone: 'text-slate-400' })
  assert.deepEqual(priceChange(73, null), { label: '—', tone: 'text-slate-400' })
})

test('matchChip says whether the match has started', () => {
  assert.deepEqual(matchChip('live', '2026-12-18T06:00:00Z', NOW), { label: 'Live', dot: 'ui-dot-live' })
  assert.deepEqual(matchChip('closed', '2026-12-18T06:00:00Z', NOW), { label: 'Finished', dot: 'ui-dot-off' })
  assert.deepEqual(matchChip('open', '2026-12-18T10:30:00Z', NOW), { label: 'Not started', dot: '' })
  assert.deepEqual(matchChip(null, '2026-12-18T10:30:00Z', NOW), { label: 'Not started', dot: '' })
  assert.deepEqual(matchChip('open', '2026-12-18T06:30:00Z', NOW), { label: 'Start time passed', dot: 'ui-dot-warn' })
  assert.deepEqual(matchChip(null, '2026-12-18T06:30:00Z', NOW), { label: 'Started', dot: 'ui-dot-off' })
  assert.equal(matchChip(null, null, NOW), null)
})

test('betView: an open bet at the live price', () => {
  const v = betView({ ...BET, mark_cents: 75, mark_at: '2026-12-18T06:59:00Z', value_cents: 5175,
    unrealized_cents: 42, to_win_cents: 1767, state: 'open' }, NOW, 'UTC')
  assert.equal(v.player, 'Greet Minnen')
  assert.equal(v.opponent, 'Lisa Pigato')
  assert.equal(v.where, 'WTA · Limoges 125')
  assert.equal(v.start, 'Dec 18, 10:30 UTC')
  assert.deepEqual(v.match, { label: 'Not started', dot: '' })
  assert.equal(v.bought, '69 @ 73¢')
  assert.equal(v.nowLabel, 'Price now')
  assert.equal(v.now, '75¢')
  assert.deepEqual(v.change, { label: '+2¢', tone: 'text-gain' })
  assert.equal(v.model, '84.8%')
  assert.equal(v.market, '73.0%')
  assert.deepEqual(v.edge, { label: '+10.4%', tone: 'gain' })
  assert.equal(v.stake, '$50.37')
  assert.equal(v.fee, '$0.96')
  assert.equal(v.value, '$51.75')
  assert.equal(v.toWin, '$17.67')
  assert.equal(v.pnl, '+$0.42')
  assert.equal(v.pnlTone, 'text-gain')
  assert.equal(v.pnlPct, '+0.8%')                       // of the $51.33 it cost
  assert.deepEqual(v.outcome, { label: 'Open', tone: 'neutral' })
  assert.deepEqual(v.demo, { label: 'Order resting', tone: 'neutral' })
  assert.equal(v.open, true)
})

test('betView works the open P/L out from the live price when the server has not', () => {
  const v = betView({ ...BET, mark_cents: 70 }, NOW, 'UTC')
  assert.equal(v.pnl, '−$3.03')                         // 69 x 70¢ − $50.37 − $0.96
  assert.equal(v.pnlTone, 'text-loss')
  assert.equal(v.value, '$48.30')
  assert.equal(v.toWin, '$17.67')                       // 69 x $1 − $50.37 − $0.96
})

test('betView shows dashes, never a made-up zero, with no live price', () => {
  const v = betView(BET, NOW, 'UTC')
  assert.equal(v.now, '—')
  assert.equal(v.value, '—')
  assert.equal(v.pnl, '—')
  assert.equal(v.pnlTone, 'text-slate-400')
  assert.equal(v.pnlPct, '')
  assert.deepEqual(v.change, { label: '—', tone: 'text-slate-400' })
})

test('betView: a settled bet shows how it ended', () => {
  const won = betView({ ...BET, status: 'settled', won: true, pnl_cents: 1767, settled_at: '2026-12-18T12:40:00Z', state: 'closed' }, NOW, 'UTC')
  assert.deepEqual(won.outcome, { label: 'Won', tone: 'gain' })
  assert.equal(won.pnl, '+$17.67')
  assert.equal(won.pnlTone, 'text-gain')
  assert.equal(won.nowLabel, 'Settled at')
  assert.equal(won.now, '100¢')
  assert.deepEqual(won.change, { label: '+27¢', tone: 'text-gain' })
  assert.deepEqual(won.match, { label: 'Finished', dot: 'ui-dot-off' })
  assert.equal(won.open, false)
  const lost = betView({ ...BET, status: 'settled', won: false, pnl_cents: -5133 }, NOW, 'UTC')
  assert.deepEqual(lost.outcome, { label: 'Lost', tone: 'loss' })
  assert.equal(lost.pnl, '−$51.33')
  assert.equal(lost.pnlTone, 'text-loss')
  assert.equal(lost.now, '0¢')
  assert.deepEqual(lost.match, { label: 'Finished', dot: 'ui-dot-off' })
  const voided = betView({ ...BET, status: 'void' }, NOW, 'UTC')
  assert.deepEqual(voided.outcome, { label: 'Void, stake returned', tone: 'neutral' })
  assert.equal(voided.pnl, '$0.00')
})

test('the demo order status reads as a short label', () => {
  assert.equal(betView({ ...BET, demo: { status: 'resting', closed: true, filled: 30 } }, NOW).demo.label, 'Filled 30 of 69')
  assert.equal(betView({ ...BET, demo: { status: 'rejected', error: 'x' } }, NOW).demo.label, 'Order refused')
  assert.equal(betView({ ...BET, demo: { status: 'no_account' } }, NOW).demo.label, 'Paper only')
  assert.equal(betView({ ...BET, demo: { status: 'unsent' } }, NOW).demo.label, 'Sending')
  assert.equal(betView({ ...BET, demo: { status: 'executed' } }, NOW).demo.label, 'Order filled')
  assert.equal(betView({ ...BET, demo: undefined }, NOW).demo, null)
})

test('passView explains a skip and the edge it saw', () => {
  const v = passView(SKIP, 'UTC')
  assert.equal(v.title, 'Shuai Zhang v Jenny Lim')
  assert.equal(v.where, 'WTA · Limoges 125')
  assert.equal(v.reason, 'The price was too close to the model')
  assert.equal(v.backing, 'Shuai Zhang at 91¢')
  assert.deepEqual(v.edge, { label: '+0.7%', tone: 'gain' })
  assert.equal(v.edgeTone, 'text-gain')
  assert.equal(passView({ ...SKIP, edge: -0.02 }).edgeTone, 'text-loss')
  assert.equal(passView({ ...SKIP, edge: null }).edgeTone, 'text-slate-400')
  assert.equal(v.start, 'Dec 18, 13:00 UTC')
  assert.equal(passView({ ...SKIP, reason: 'no_kalshi_market', price_cents: undefined }).backing, 'Shuai Zhang')
  assert.equal(passView({ ...SKIP, reason: 'brand_new' }).reason, 'Brand new')
})

test('bookView lists open bets by start time, then settled bets newest first, and keeps passes apart', () => {
  const open1 = { ...BET, id: 'o1', scheduled_start: '2026-12-18T13:00:00Z' }
  const open2 = { ...BET, id: 'o2', scheduled_start: '2026-12-18T10:30:00Z' }
  const old = { ...BET, id: 's1', status: 'settled', won: true, pnl_cents: 10, settled_at: '2026-12-17T20:00:00Z' }
  const recent = { ...BET, id: 's2', status: 'settled', won: false, pnl_cents: -10, settled_at: '2026-12-18T05:00:00Z' }
  const book = bookView([SKIP, open1, old, open2, recent], NOW, 'UTC')
  assert.deepEqual(book.open.map((b) => b.id), ['o2', 'o1'])
  assert.deepEqual(book.settled.map((b) => b.id), ['s2', 's1'])
  assert.deepEqual(book.passed.map((b) => b.id), [SKIP.id])
  assert.deepEqual(bookView(undefined, NOW), { open: [], settled: [], passed: [] })
})

test('betFixtures marks the matches this instance has bet on', () => {
  const bets = betFixtures([BET, SKIP, { ...BET, fixture_key: 'atp|9', side: 'b' }])
  assert.equal(bets.get(BET.fixture_key), 'Greet Minnen')
  assert.equal(bets.get('atp|9'), 'Lisa Pigato')
  assert.equal(bets.has(SKIP.fixture_key), false)
  assert.equal(betFixtures(null).size, 0)
})

test('summaryTiles lay the account out at a glance', () => {
  const tiles = summaryTiles({ ...SUMMARY, unrealized_cents: 138, marked_equity_cents: 100138, win_rate: 0.75,
    avg_edge: 0.061, expected_cents: 420, settled: 4, won: 3, pnl_cents: 2210, roi: 0.12 })
  const by = Object.fromEntries(tiles.map((t) => [t.key, t]))
  assert.deepEqual(tiles.map((t) => t.label),
    ['Cash', 'At risk', 'Open bets P/L', 'Settled P/L', 'Record', 'Return on stakes', 'Average edge', 'Model expects'])
  assert.deepEqual([by.cash.value, by.cash.tone], ['$829.60', 'text-slate-100'])
  assert.deepEqual([by.risk.value, by.risk.sub, by.risk.tone], ['$170.40', '4 open bets', 'text-slate-100'])
  assert.deepEqual([by.open.value, by.open.tone], ['+$1.38', 'text-gain'])
  assert.deepEqual([by.settled.value, by.settled.tone, by.settled.sub], ['+$22.10', 'text-gain', '4 settled'])
  assert.deepEqual([by.record.value, by.record.sub, by.record.tone], ['3–1', '75.0% won', 'text-slate-100'])
  assert.deepEqual([by.roi.value, by.roi.tone], ['+12.0%', 'text-gain'])
  assert.deepEqual([by.edge.value, by.edge.tone], ['+6.1%', 'text-gain'])
  assert.deepEqual([by.expected.value, by.expected.tone], ['+$4.20', 'text-gain'])
  const losing = Object.fromEntries(summaryTiles({ ...SUMMARY, unrealized_cents: -500, pnl_cents: -900, roi: -0.2 }).map((t) => [t.key, t]))
  assert.deepEqual([losing.open.value, losing.open.tone], ['−$5.00', 'text-loss'])
  assert.deepEqual([losing.settled.value, losing.settled.tone], ['−$9.00', 'text-loss'])
  assert.deepEqual([losing.roi.value, losing.roi.tone], ['−20.0%', 'text-loss'])
})

test('summaryTiles show a dash for anything the server has not sent', () => {
  const by = Object.fromEntries(summaryTiles(SUMMARY).map((t) => [t.key, t]))
  assert.deepEqual([by.open.value, by.open.tone], ['—', 'text-slate-100'])
  assert.deepEqual([by.record.value, by.record.sub], ['—', 'No results yet'])
  assert.equal(by.roi.value, '—')
  assert.equal(by.edge.value, '—')
  assert.equal(by.expected.value, '—')
  assert.equal(by.settled.value, '$0.00')
  assert.equal(by.risk.sub, '4 open bets')
  assert.equal(summaryTiles({ ...SUMMARY, open: 1 })[1].sub, '1 open bet')
  assert.equal(summaryTiles({ ...SUMMARY, settled: 2, won: 1 })[4].sub, '50.0% won')   // no win_rate yet: worked out
  assert.ok(summaryTiles(null).every((t) => t.value === '—'))
})

test('equityHistory feeds the portfolio chart, ending at the live value', () => {
  const h = equityHistory({ start_cents: 100000, points: [
    { t: '2026-12-18T06:33:56Z', equity_cents: 99904 }, { t: '2026-12-18T06:45:00Z', equity_cents: 100020 }] },
  { ...SUMMARY, marked_equity_cents: 100138 }, NOW)
  assert.deepEqual(h.timestamps, [Date.parse('2026-12-18T06:33:56Z'), Date.parse('2026-12-18T06:45:00Z'), Date.parse(NOW)])
  assert.deepEqual(h.values, [999.04, 1000.2, 1001.38])
  assert.equal(h.current_value, 1001.38)
  assert.equal(h.open_value, 1000)
  assert.equal(h.change_abs.toFixed(2), '1.38')
  assert.equal(h.change_pct.toFixed(3), '0.138')
})

test('equityHistory draws one point as a flat line and no points as empty', () => {
  const one = equityHistory({ start_cents: 100000, points: [{ t: '2026-12-18T06:33:56Z', equity_cents: 99904 }] },
    { ...SUMMARY, equity_cents: 99904 }, NOW)
  assert.deepEqual(one.values, [999.04, 999.04])
  assert.equal(one.timestamps[1], Date.parse(NOW))
  const none = equityHistory({ start_cents: 100000, points: [] }, SUMMARY, NOW)
  assert.deepEqual([none.timestamps, none.values, none.current_value, none.change_abs], [[], [], 1000, 0])
  const nothing = equityHistory(null, null, NOW)
  assert.deepEqual([nothing.timestamps, nothing.current_value, nothing.change_abs, nothing.change_pct], [[], null, null, null])
})

test('demoView reads the linked Kalshi demo account, in either response shape', () => {
  assert.deepEqual(demoView({ id: 'd', name: 'Kalshi Tennis' },
    [200, { value: 1001.4, cash: 1000.83, day_change: 0, series: [] }], [200, { positions: [{}], count: 1 }]),
  { name: 'Kalshi Tennis', value: '$1,001.40', cash: '$1,000.83', positions: '1' })
  assert.equal(demoView({ name: 'X' }, { value: 5, cash: 5 }, { positions: [] }).positions, '0')
  assert.deepEqual(demoView({ name: 'X' }, null, null), { name: 'X', value: '—', cash: '—', positions: '—' })
  assert.equal(demoView(null, null, null), null)
})

test('the form and the stored settings convert both ways', () => {
  const config = { bankroll_dollars: 1000, min_edge: 0.04, kelly_fraction: 0.25, max_stake_frac: 0.05,
    min_price_cents: 1, max_price_cents: 99, side: 'any', min_confidence: 0.5, tours: ['atp', 'wta'],
    news_mode: 'adjust', news_model: 'Haiku 4.5 Low' }
  const form = configToForm(config)
  assert.deepEqual(form, { bankroll: 1000, minEdge: 4, kelly: 25, maxStake: 5, minPrice: 1, maxPrice: 99,
    side: 'any', minConfidence: 50, atp: true, wta: true, newsMode: 'adjust', newsModel: 'Haiku 4.5 Low' })
  assert.deepEqual(formToConfig(form), config)
  assert.deepEqual(formToConfig({ ...form, wta: false, minEdge: '6.5' }).tours, ['atp'])
  assert.equal(formToConfig({ ...form, minEdge: '6.5' }).min_edge, 0.065)
})

test('only Kalshi demo accounts can be linked', () => {
  const accounts = [
    { id: 'a', brokerage_type: 'kalshi', kalshi_environment: 'demo', account_name: 'Tennis demo' },
    { id: 'b', brokerage_type: 'kalshi', kalshi_environment: 'live', account_name: 'Real' },
    { id: 'c', brokerage_type: 'alpaca', account_name: 'Paper Test' },
    { id: 'd', brokerage_type: 'kalshi', environment: 'demo', name: 'Other demo' },
  ]
  assert.deepEqual(demoAccounts(accounts), [{ id: 'a', name: 'Tennis demo' }, { id: 'd', name: 'Other demo' }])
})


test('the news check is off with the server default model when the stored settings predate it', () => {
  const form = configToForm({ bankroll_dollars: 1000, min_edge: 0.04, kelly_fraction: 0.25, max_stake_frac: 0.05,
    min_price_cents: 1, max_price_cents: 99, side: 'any', min_confidence: 0.5, tours: ['atp'] })
  assert.equal(form.newsMode, 'off')
  assert.equal(form.newsModel, '')
  const sent = formToConfig({ ...form, newsMode: 'adjust', newsModel: '  openai/gpt-5.4-nano ' })
  assert.equal(sent.news_mode, 'adjust')
  assert.equal(sent.news_model, 'openai/gpt-5.4-nano')
})

const NEWS = {
  assessment: { a: { concern: 'none', kind: '', evidence: '' }, b: { concern: 'major', kind: 'injury', evidence: 'x' },
    summary: 'Pigato retired hurt in her last match.', model: 'openai/gpt-5.4-nano' },
  shift: 0.08, headlines: { a: [], b: [] },
}

test('newsLine says what the news check read, and how far it moved the model for the player backed', () => {
  assert.equal(newsLine({ ...BET, news: NEWS }), 'News: Pigato retired hurt in her last match. Model moved +8 pts for Greet Minnen')
  assert.equal(newsLine({ ...BET, side: 'b', news: NEWS }), 'News: Pigato retired hurt in her last match. Model moved −8 pts for Lisa Pigato')
  assert.equal(newsLine({ ...BET, news: { ...NEWS, shift: 0 } }), 'News: Pigato retired hurt in her last match.')
  assert.equal(newsLine({ ...BET, news: { error: 'RuntimeError: 401 unauthorized' } }), 'News check failed: RuntimeError: 401 unauthorized')
  assert.equal(newsLine({ ...BET, news: { ...NEWS, assessment: { ...NEWS.assessment, summary: '' }, shift: 0 } }), '')
  assert.equal(newsLine(BET), '')
})

test('a bet card and a passed-on row both carry the news line', () => {
  assert.equal(betView({ ...BET, news: NEWS }, NOW).news, 'News: Pigato retired hurt in her last match. Model moved +8 pts for Greet Minnen')
  assert.equal(betView(BET, NOW).news, '')
  assert.equal(passView({ ...SKIP, news: { error: 'TimeoutError: read timed out' } }).news, 'News check failed: TimeoutError: read timed out')
  assert.equal(passView(SKIP).news, '')
})
