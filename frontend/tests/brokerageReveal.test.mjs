import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  COPIED_FOR_MS, REVEAL_HIDE_AFTER_MS, copyLabel, createRevealController, emptyRevealState, parseRevealed,
  revealErrorMessage, revealRequest,
} from '../src/utils/brokerageReveal.js'

const KEY = 'PK2CREVEALCANARY0FLQY'
const SECRET = 'CanaryAlpacaSecret0000000000000000000000x'

function fakeTimers() {
  const pending = new Map()
  let next = 1
  return {
    setTimer: (fn, ms) => { const id = next++; pending.set(id, { fn, ms }); return id },
    clearTimer: id => { pending.delete(id) },
    fire(ms) { for (const [id, t] of [...pending]) if (t.ms === ms) { pending.delete(id); t.fn() } },
    pending,
  }
}

function reply(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

function setup({ status = 200, body = { key_id: KEY, secret: SECRET, encrypted_at_rest: true } } = {}) {
  const state = emptyRevealState()
  const timers = fakeTimers()
  const calls = []
  const copied = []
  const ctl = createRevealController(state, {
    apiBase: '/api',
    headers: () => ({ Authorization: 'Bearer t' }),
    fetchImpl: async (url, init) => { calls.push({ url, init }); return reply(status, body) },
    clipboard: () => ({ writeText: async v => { copied.push(v) } }),
    setTimer: timers.setTimer,
    clearTimer: timers.clearTimer,
  })
  return { state, timers, calls, copied, ctl }
}

test('the request is a no-store POST with the password in the body, never the URL', () => {
  const { url, init } = revealRequest('/api', 'b 1/x', 'hunter2-password', { Authorization: 'Bearer t' })
  assert.equal(url, '/api/brokerages/b%201%2Fx/reveal-credentials')
  assert.equal(init.method, 'POST')
  assert.equal(init.cache, 'no-store')
  assert.deepEqual(JSON.parse(init.body), { password: 'hunter2-password' })
  assert.equal(init.headers.Authorization, 'Bearer t')
  assert.equal(init.headers['Content-Type'], 'application/json')
  assert.ok(!url.includes('hunter2'))
})

test('a reveal calls the endpoint once and shows both values', async () => {
  const { state, calls, ctl } = setup()
  ctl.toggle('keyId')
  assert.equal(state.prompt, 'keyId')
  state.password = 'my-password'
  assert.equal(await ctl.submit('b-1'), true)
  assert.equal(calls.length, 1)
  assert.deepEqual(state.values, { keyId: KEY, secret: SECRET, encryptedAtRest: true })
  assert.equal(state.brokerageId, 'b-1')
  assert.equal(state.prompt, '')
  assert.equal(state.password, '', 'the password is cleared after the attempt')
  // The other field's eye does not call again: it hides.
  ctl.toggle('secret')
  assert.equal(calls.length, 1)
  assert.equal(state.values, null)
})

test('the values hide again after 30 seconds', async () => {
  const { state, timers, ctl } = setup()
  state.password = 'pw'
  await ctl.submit('b-1')
  assert.equal(REVEAL_HIDE_AFTER_MS, 30_000)
  assert.ok([...timers.pending.values()].some(t => t.ms === REVEAL_HIDE_AFTER_MS))
  timers.fire(REVEAL_HIDE_AFTER_MS)
  assert.deepEqual(state, emptyRevealState())
})

test('hide() wipes everything and a reply still in flight shows nothing', async () => {
  const state = emptyRevealState()
  let release
  const ctl = createRevealController(state, {
    apiBase: '/api',
    fetchImpl: () => new Promise(resolve => { release = () => resolve(reply(200, { key_id: KEY, secret: SECRET })) }),
    setTimer: () => 1, clearTimer: () => {},
  })
  state.password = 'pw'
  const pending = ctl.submit('b-1')
  assert.equal(state.busy, true)
  ctl.hide()                     // the dialog closed, or the tab was hidden
  release()
  assert.equal(await pending, false)
  assert.deepEqual(state, emptyRevealState())
})

test('a refused reveal keeps nothing and clears the password', async () => {
  const { state, ctl } = setup({ status: 403, body: { detail: 'Password check failed.' } })
  state.password = 'wrong'
  assert.equal(await ctl.submit('b-1'), false)
  assert.equal(state.values, null)
  assert.equal(state.password, '')
  assert.equal(state.error, 'Password check failed.')
})

test('error lines', () => {
  assert.equal(revealErrorMessage(403, 'anything'), 'Password check failed.')
  assert.equal(revealErrorMessage(429), 'Too many attempts. Try again in a few minutes.')
  assert.equal(revealErrorMessage(401), 'Your session has expired. Sign in again.')
  assert.equal(revealErrorMessage(404), 'This brokerage account no longer exists.')
  assert.equal(revealErrorMessage(400, 'not supported for this brokerage type (kalshi).'),
    'not supported for this brokerage type (kalshi).')
  assert.equal(revealErrorMessage(500), 'Could not reveal the stored credentials (HTTP 500).')
})

test('parseRevealed keeps only the two values and the flag', () => {
  assert.deepEqual(parseRevealed({ key_id: 'k', secret: 's', encrypted_at_rest: false, extra: 'x' }),
    { keyId: 'k', secret: 's', encryptedAtRest: false })
  assert.deepEqual(parseRevealed(null), { keyId: '', secret: '', encryptedAtRest: true })
})

test('copy writes one value and the button says so briefly', async () => {
  const { state, timers, copied, ctl } = setup()
  state.password = 'pw'
  await ctl.submit('b-1')
  assert.equal(await ctl.copy('secret'), true)
  assert.deepEqual(copied, [SECRET])
  assert.equal(copyLabel(state, 'secret'), 'Copied')
  assert.equal(copyLabel(state, 'keyId'), 'Copy')
  timers.fire(COPIED_FOR_MS)
  assert.equal(copyLabel(state, 'secret'), 'Copy')
})

test('nothing is revealed without a password or an account', async () => {
  const { state, calls, ctl } = setup()
  assert.equal(await ctl.submit('b-1'), false)
  state.password = 'pw'
  assert.equal(await ctl.submit(''), false)
  assert.equal(calls.length, 0)
})

test('the view never binds a revealed value to the form Save submits, nor persists it', () => {
  const view = readFileSync(new URL('../src/views/BrokeragesView.vue', import.meta.url), 'utf8')
  const save = view.slice(view.indexOf('async function submitLink'), view.indexOf('async function runAlpacaTestSuite'))
  assert.ok(save.length > 100, 'found submitLink')
  assert.ok(!/reveal/i.test(save), 'submitLink must not read the reveal state')
  assert.ok(!/(alpacaForm|binanceusForm)\.value\.(key|secret)\s*=\s*[^=]*reveal/i.test(view))
  assert.ok(!/v-model="[^"]*reveal\.values/.test(view))
  const util = readFileSync(new URL('../src/utils/brokerageReveal.js', import.meta.url), 'utf8')
  for (const sink of [view, util]) {
    assert.ok(!/localStorage|sessionStorage|indexedDB/.test(sink.replace(/^\s*\/\/.*$/gm, '')), 'no persistence')
  }
})
