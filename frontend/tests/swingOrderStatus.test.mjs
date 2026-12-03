// The broker status on an approved swing / wheel card (PendingSignalsCard):
// what each order state says, the notice that agrees with it, the poll's
// schedule, and the fold that keeps today's approvals on their cards.
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  cardSections, decidedOn, foldDecided, fmtQty, fulfilledRows, mergeCards, nextOrderPollDelay,
  nyDate, orderNotice, orderOf, orderStatusView, orderWaiting, ORDER_POLL_BUDGET_MS,
  orderDismissable, dismissAllNotice,
} from '../src/utils/swing.js'

const AAPL = { id: 'a', symbol: 'AAPL' }

test('every state reads as one line, and only a taken order is green', () => {
  const cases = [
    [{ state: 'sending', waiting: true }, 'Sending to the broker…', 'pending'],
    [{ state: 'unknown', waiting: true, reason: 'The broker has not confirmed the order yet.' }, 'Waiting for the broker to confirm', 'warn'],
    [{ state: 'stalled', reason: 'x' }, 'Not picked up by the broker', 'warn'],
    [{ state: 'working', qty: 74, filled_qty: 0 }, 'Accepted · working at the broker', 'neutral'],
    [{ state: 'partially_filled', qty: 74, filled_qty: 30, avg_price: 100.55 }, 'Partially filled · 30 of 74 @ $100.55', 'gain'],
    [{ state: 'filled', qty: 74, filled_qty: 74, avg_price: 100.6 }, 'Filled · 74 @ $100.60', 'gain'],
    [{ state: 'filled', qty: 1, filled_qty: null, avg_price: null }, 'Filled · 1', 'gain'],
    [{ state: 'rejected', reason: 'Not enough buying power.' }, 'Rejected by the broker', 'loss'],
    [{ state: 'failed', reason: 'Larger than the per-order limit.' }, 'Not placed', 'loss'],
    [{ state: 'not_sent', reason: 'No live price for AAPL. Approve again after the open.' }, 'Not sent', 'warn'],
    [{ state: 'canceled', qty: 74, filled_qty: 0 }, 'Canceled', 'neutral'],
    [{ state: 'canceled', qty: 74, filled_qty: 20 }, 'Canceled · 20 of 74 filled', 'neutral'],
    [{ state: 'expired', qty: 1, filled_qty: 0 }, 'Expired unfilled', 'neutral'],
    [{ state: 'expired', qty: 3, filled_qty: 1 }, 'Expired · 1 of 3 filled', 'neutral'],
    [{ state: 'brand_new_state' }, 'Brand new state', 'neutral'],
  ]
  for (const [order, line, tone] of cases) {
    const view = orderStatusView(order)
    assert.equal(view.line, line, order.state)
    assert.equal(view.tone, tone, order.state)
    assert.equal(view.spinner, order.state === 'sending')
    assert.equal(view.reason, ['rejected', 'failed', 'not_sent', 'unknown', 'stalled'].includes(order.state) ? order.reason : null)
  }
  assert.equal(orderStatusView(null), null)
})

test('a failed send says "Not sent" with the server reason, in red', () => {
  const view = orderStatusView(null, { sendError: 'Instance swing-paper is not running, so the approval could not reach the broker; the signal stays pending' })
  assert.deepEqual([view.line, view.tone, view.refresh], ['Not sent', 'loss', false])
  assert.match(view.reason, /not running/)
})

test('a page that stopped waiting says so and offers Refresh; an answered order ignores the timeout', () => {
  const waiting = orderStatusView({ state: 'sending', waiting: true }, { timedOut: true })
  assert.deepEqual([waiting.line, waiting.tone, waiting.refresh], ['Still waiting for the broker', 'warn', true])
  assert.equal(orderStatusView({ state: 'unknown', waiting: true }, { timedOut: true }).line, 'Still waiting for the broker')
  assert.equal(orderStatusView({ state: 'filled', waiting: false, qty: 2, filled_qty: 2, avg_price: 10 }, { timedOut: true }).line, 'Filled · 2 @ $10.00')
})

test('the notice agrees with the card: success only for a taken order', () => {
  assert.deepEqual(orderNotice(AAPL, { state: 'filled', qty: 74, filled_qty: 74, avg_price: 100.6 }), { tone: 'ok', text: 'AAPL filled · 74 @ $100.60' })
  assert.deepEqual(orderNotice(AAPL, { state: 'partially_filled', qty: 74, filled_qty: 30, avg_price: 100.55 }), { tone: 'ok', text: 'AAPL partially filled · 30 of 74 @ $100.55' })
  assert.deepEqual(orderNotice(AAPL, { state: 'working' }), { tone: 'ok', text: 'AAPL accepted by the broker · working' })
  assert.deepEqual(orderNotice(AAPL, { state: 'rejected', reason: 'Not enough buying power.' }), { tone: 'error', text: 'AAPL rejected by the broker: Not enough buying power.' })
  assert.deepEqual(orderNotice(AAPL, { state: 'failed', reason: 'Larger than the per-order limit.' }), { tone: 'error', text: 'AAPL not placed: Larger than the per-order limit.' })
  assert.deepEqual(orderNotice(AAPL, { state: 'not_sent', reason: 'The market is closed.' }), { tone: 'warn', text: 'AAPL not sent: The market is closed.' })
  assert.deepEqual(orderNotice(AAPL, { state: 'canceled' }), { tone: 'warn', text: 'AAPL canceled at the broker' })
  assert.deepEqual(orderNotice(AAPL, { state: 'expired' }), { tone: 'warn', text: 'AAPL expired unfilled' })
  assert.deepEqual(orderNotice(AAPL, { state: 'stalled' }), { tone: 'warn', text: 'AAPL not picked up by the broker' })
  assert.deepEqual(orderNotice(AAPL, { state: 'sending', waiting: true }, { timedOut: true }), { tone: 'warn', text: 'AAPL: still waiting for the broker' })
  assert.equal(orderNotice(AAPL, { state: 'sending', waiting: true }), null)
  for (const state of ['rejected', 'failed', 'not_sent', 'canceled', 'expired', 'stalled', 'unknown', 'sending']) {
    assert.notEqual(orderNotice(AAPL, { state, waiting: state === 'sending' || state === 'unknown' }, { timedOut: true })?.tone, 'ok', state)
  }
})

test('quantities drop needless decimals', () => {
  assert.deepEqual([fmtQty(74), fmtQty('74.0'), fmtQty(0.5), fmtQty(1.23456), fmtQty(null), fmtQty('x')], ['74', '74', '0.5', '1.2346', '', ''])
})

test('the poll backs off and stops inside its budget', () => {
  let elapsed = 0
  const delays = []
  for (let attempt = 0; ; attempt += 1) {
    const d = nextOrderPollDelay(attempt, elapsed)
    if (d == null) break
    delays.push(d)
    elapsed += d
  }
  assert.deepEqual(delays.slice(0, 5), [1000, 1000, 2000, 2000, 3000])
  assert.ok(elapsed <= ORDER_POLL_BUDGET_MS && elapsed >= 50000)
  assert.equal(nextOrderPollDelay(0, ORDER_POLL_BUDGET_MS), null)
})

test('waiting reads the server flag, else the state', () => {
  assert.equal(orderWaiting({ state: 'working', waiting: true }), true)
  assert.equal(orderWaiting({ state: 'sending' }), true)
  assert.equal(orderWaiting({ state: 'filled' }), false)
  assert.equal(orderWaiting(null), false)
  assert.equal(orderOf({ order: { state: '' } }), null)
  assert.equal(orderOf({}), null)
})

const NOW = Date.parse('2026-12-03T16:00:00Z')
const TODAY = nyDate(NOW)
const row = (id, status, decidedAt, extra = {}) => ({ id, status, decided_at: decidedAt, created_at: '2026-12-03T13:00:00Z', ...extra })

test("today's approvals (New York) join; older ones only if approved on this page", () => {
  const rows = [
    row('today', 'submitted', '2026-12-03T15:00:00Z', { order: { state: 'filled' } }),
    row('lastnight', 'failed', '2026-12-03T03:30:00Z'),          // 22:30 ET on the 2nd
    row('session', 'failed', '2026-12-01T15:00:00Z'),
    row('pending', 'pending', null),
    row('rejected', 'rejected', '2026-12-03T15:00:00Z'),
  ]
  const next = foldDecided({}, rows, 5, { today: TODAY, sessionIds: new Set(['session']) })
  assert.deepEqual(Object.keys(next).sort(), ['session', 'today'])
  assert.equal(next.today.stamp, 5)
  assert.ok(decidedOn(rows[0], TODAY) && !decidedOn(rows[1], TODAY))
})

test('an older read never overwrites a newer copy; a newer one does', () => {
  const sending = row('a', 'approved', '2026-12-03T15:00:00Z', { order: { state: 'sending' } })
  const filled = row('a', 'submitted', '2026-12-03T15:00:00Z', { order: { state: 'filled' } })
  let decided = foldDecided({}, [filled], 7, { today: TODAY })
  decided = foldDecided(decided, [sending], 6, { today: TODAY })
  assert.equal(decided.a.row.order.state, 'filled')
  decided = foldDecided(decided, [row('a', 'submitted', '2026-12-03T15:00:00Z', { order: { state: 'canceled' } })], 8, { today: TODAY })
  assert.equal(decided.a.row.order.state, 'canceled')
})

test('a card back on the pending list leaves the decided cards', () => {
  const decided = { a: { row: row('a', 'approved', '2026-12-03T15:00:00Z'), stamp: 1 } }
  assert.deepEqual(foldDecided(decided, [], 2, { today: TODAY, pendingIds: new Set(['a']) }), {})
})

test('cards keep their place, the pending copy wins, and stuck or waiting ids are shown there instead', () => {
  const pending = [{ id: 'p', created_at: '2026-12-03T14:00:00Z' }, { id: 'both', created_at: '2026-12-03T12:00:00Z' }]
  const decided = {
    d: { row: { id: 'd', created_at: '2026-12-03T13:00:00Z' }, stamp: 1 },
    both: { row: { id: 'both', created_at: '2026-12-03T12:00:00Z' }, stamp: 1 },
    stuck: { row: { id: 'stuck', created_at: '2026-12-03T15:00:00Z' }, stamp: 1 },
  }
  const cards = mergeCards(pending, decided, new Set(['stuck']))
  assert.deepEqual(cards.map(c => [c.kind, c.signal.id]), [['pending', 'p'], ['decided', 'd'], ['pending', 'both']])
})

test('fulfilledRows reads only the lists that answered', () => {
  const results = {
    submitted: { status: 'fulfilled', value: { signals: [{ id: 's' }] } },
    failed: { status: 'rejected', reason: new Error('x') },
    approved: { status: 'fulfilled', value: [{ id: 'a' }] },
  }
  assert.deepEqual(fulfilledRows(results).map(r => r.id), ['a', 's'])
})

test('decided cards alone keep the list from reading empty', () => {
  const base = { loaded: true, loading: false, signals: [], stuck: [], uncertain: {} }
  assert.equal(cardSections(base).empty, true)
  assert.deepEqual([cardSections({ ...base, decided: 1 }).empty, cardSections({ ...base, decided: 1 }).pending], [false, true])
})

test('Dismiss shows only for an order that never reached a fill', () => {
  const now = Date.parse('2026-12-03T16:00:00Z')
  const yes = [
    { state: 'rejected', reason: 'x' }, { state: 'failed' }, { state: 'stalled' },
    { state: 'canceled', filled_qty: 0 }, { state: 'expired', filled_qty: null },
  ]
  for (const order of yes) assert.equal(orderDismissable(order, { nowMs: now }), true, order.state)
  const no = [
    { state: 'working' }, { state: 'partially_filled', filled_qty: 30 }, { state: 'filled', filled_qty: 74 },
    { state: 'canceled', filled_qty: 20 }, { state: 'expired', filled_qty: 1 }, { state: 'not_sent' }, null,
  ]
  for (const order of no) assert.equal(orderDismissable(order, { nowMs: now }), false, order?.state)
  // Waiting: only once the page stopped waiting, or the approval is over a minute old.
  const sending = { state: 'sending', waiting: true }
  assert.equal(orderDismissable(sending, { nowMs: now, decidedAt: '2026-12-03T15:59:30Z' }), false)
  assert.equal(orderDismissable(sending, { nowMs: now, decidedAt: '2026-12-03T15:58:30Z' }), true)
  assert.equal(orderDismissable({ state: 'unknown', waiting: true }, { timedOut: true, nowMs: now }), true)
})

test('Dismiss all says how many went and why any stayed', () => {
  assert.deepEqual(dismissAllNotice(3), { tone: 'ok', text: 'Dismissed 3 cards' })
  assert.deepEqual(dismissAllNotice(1), { tone: 'ok', text: 'Dismissed 1 card' })
  assert.deepEqual(dismissAllNotice(1, ['This order is working at the broker, so its card cannot be dismissed.']),
    { tone: 'error', text: 'Dismissed 1; 1 could not be dismissed: This order is working at the broker, so its card cannot be dismissed.' })
})
