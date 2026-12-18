import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dollars, instanceRow, tradeRow, formToConfig, configToForm, demoAccounts, SKIP_LABELS } from '../src/utils/tennisTrading.js'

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
    account: 'Tennis demo', equity: '$1,004.04', pnl: '+$4.04', pnlTone: 'text-gain',
    record: '1 won, 1 lost, 1 open', roi: '5.3%', running: true,
  })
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

test('tradeRow describes a bet and its result', () => {
  const base = { id: 'trade:t1:f1', a_name: 'Alan Able', b_name: 'Bob Baker', tournament: 'Doha', decided_at: '2026-12-20T04:10:00Z',
    action: 'buy', side: 'b', price_cents: 42, contracts: 71, stake_cents: 2982, fee_cents: 122, edge: 0.0629, p: 0.5,
    demo: { status: 'resting', order_id: 'o1' } }
  const open = tradeRow({ ...base, status: 'open' })
  assert.equal(open.match, 'Alan Able v Bob Baker')
  assert.equal(open.what, 'Bought Bob Baker: 71 at 42¢')
  assert.equal(open.edge, '6.3%')
  assert.equal(open.stake, '$29.82')
  assert.equal(open.demo, 'Order resting')
  assert.deepEqual([open.result, open.tone], ['Open', 'text-slate-400'])
  const won = tradeRow({ ...base, status: 'settled', won: true, pnl_cents: 3996, demo: { status: 'resting', closed: true, filled: 30 } })
  assert.deepEqual([won.result, won.tone, won.demo], ['Won +$39.96', 'text-gain', 'Filled 30 of 71'])
  const lost = tradeRow({ ...base, status: 'settled', won: false, pnl_cents: -3104, demo: { status: 'rejected', error: 'x' } })
  assert.deepEqual([lost.result, lost.tone, lost.demo], ['Lost −$31.04', 'text-loss', 'Order refused'])
  assert.equal(tradeRow({ ...base, status: 'void', demo: { status: 'no_account' } }).result, 'Void, stake returned')
  assert.equal(tradeRow({ ...base, status: 'open', demo: { status: 'no_account' } }).demo, 'Paper only')
  assert.equal(tradeRow({ ...base, status: 'open', demo: { status: 'unsent' } }).demo, 'Sending')
})

test('tradeRow explains a skip in plain words', () => {
  const skip = tradeRow({ id: 's', a_name: 'A', b_name: 'B', action: 'skip', status: 'skipped', reason: 'no_edge', edge: 0.0332,
    decided_at: '2026-12-20T04:10:00Z' })
  assert.equal(skip.what, 'No bet: ' + SKIP_LABELS.no_edge)
  assert.equal(skip.edge, '3.3%')
  assert.deepEqual([skip.stake, skip.demo, skip.result], ['—', '—', '—'])
  assert.equal(tradeRow({ action: 'skip', reason: 'mystery' }).what, 'No bet: mystery')
})

test('the form and the stored settings convert both ways', () => {
  const config = { bankroll_dollars: 1000, min_edge: 0.04, kelly_fraction: 0.25, max_stake_frac: 0.05,
    min_price_cents: 1, max_price_cents: 99, side: 'any', min_confidence: 0.5, tours: ['atp', 'wta'] }
  const form = configToForm(config)
  assert.deepEqual(form, { bankroll: 1000, minEdge: 4, kelly: 25, maxStake: 5, minPrice: 1, maxPrice: 99,
    side: 'any', minConfidence: 50, atp: true, wta: true })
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
