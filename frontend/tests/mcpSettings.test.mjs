import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  POLL_WINDOW_MS, ago, apiFailure, clearLockoutBody, commandDot, commandStatusLabel, deviceState, disableBody,
  draftValues, enableBody, enableIssues, enableNeedsAddress, fmtWait, hasIssues, hashesMatch, isEmptyFailure,
  lockoutLabel, needsPassword, needsReenroll, parseHosts, pollFinished, restartsServer, retryAfterSeconds,
  secretLabel, settingsChanges, settingsDirty, settingsDraft, settingsIssues, shortHash, sourceLabel, statusDot,
  statusLine, withCommand, NO_MCP_SETTINGS_TEXT, failureText, isPasswordRequired, configWarning,
  canUseServerValue, draftEdited, hostsRemovalWarning, isConflict, keepsServerValue, settingsReported, useServerValueBody,
  clientActions, clientChanges, clientDot, clientDraft, clientIssues, clientList, clientMeta, clientName, clientNeedsPassword,
  clientOffBody, clientOnBody, clientOnLabel, clientOriginLabel, clientStatusLabel, dcrBody, newClientBody, parseRedirectUris,
  redirectUriIssue, redirectUrisIssue, sessionClientName,
  appsSignedIn, clientRevokeBody, presetAction, presetBadge, presetClientBody, presetForClient, presetList, setupSteps,
  statusProblem, ttlBody, ttlFieldIssue, ttlLabel,
} from '../src/utils/mcpSettings.js'

const HASH_A = 'a'.repeat(12) + 'b'.repeat(52)
const HASH_B = 'c'.repeat(64)

function payload(over = {}) {
  return {
    enabled: true,
    public_base: 'https://server7.tail1234.ts.net:8443',
    public_reach: 'private',
    rp_id: 'server7.tail1234.ts.net',
    // Deprecated: still sent for one release so older app builds keep working; ignored here.
    jarvis_client_id: 'jarvis',
    jarvis_callback_port: 8765,
    jarvis_redirect_uri: 'http://127.0.0.1:8765/callback',
    registry_migrated: true,
    extra_allowed_hosts: ['server7:8443'],
    chatbot_approval_ttl_min: null,
    sources: {},
    secrets: { service_token: 'env', totp_enc_key: 'generated' },
    status: {
      listener_running: true, mcp_reachable: true, last_report_at: null, settings_applied: true,
      kill_switch: false, enrolled_users: 1, active_sessions: 1, sessions: [], lockouts: [],
      schema_hash: HASH_A, mcp_schema_hash: HASH_A,
    },
    commands: [],
    ...over,
  }
}

function withStatus(over) {
  const p = payload()
  return { ...p, status: { ...p.status, ...over } }
}

// ── Header ───────────────────────────────────────────────────────────────────

const SIGNED_IN = [{ id: 's1', client_id: 'jarvis' }, { id: 's2', client_id: 'claude-code' }, { id: 's3', client_id: 'claude-code' }]

test('status line: on, reachable, and how many apps are signed in', () => {
  assert.equal(statusLine(withStatus({ sessions: SIGNED_IN })), 'On · reachable · 2 apps signed in')
  assert.equal(statusLine(withStatus({ sessions: SIGNED_IN.slice(0, 1) })), 'On · reachable · 1 app signed in')
  assert.equal(statusLine(withStatus({ sessions: [] })), 'On · reachable · no apps signed in')
  assert.equal(statusDot(payload()), 'ui-dot-live')
})

test('status line: off is just "Off", whatever the status says', () => {
  assert.equal(statusLine(payload({ enabled: false })), 'Off')
  assert.equal(statusDot(payload({ enabled: false })), 'ui-dot-off')
  assert.equal(statusLine(null), '')
})

test('status line: restarting and unreachable; the dot follows', () => {
  assert.equal(statusLine(withStatus({ settings_applied: false })), 'On · restarting to apply · no apps signed in')
  assert.equal(statusDot(withStatus({ settings_applied: false })), 'ui-dot-warn')
  assert.equal(statusLine(withStatus({ mcp_reachable: false })), 'On · not reachable · no apps signed in')
  assert.equal(statusDot(withStatus({ mcp_reachable: false })), 'ui-dot-error')
  assert.equal(statusDot(withStatus({ kill_switch: true })), 'ui-dot-warn')
})

test('apps signed in: distinct apps among the sessions, else the clients with sessions', () => {
  assert.equal(appsSignedIn(withStatus({ sessions: SIGNED_IN })), 2)
  const noList = { ...payload(), status: { ...payload().status, sessions: undefined }, clients: [{ client_id: 'a', active_sessions: 2 }, { client_id: 'b', active_sessions: 0 }] }
  assert.equal(appsSignedIn(noList), 1)
  assert.equal(appsSignedIn(null), 0)
})

test('the banner shows one problem, and nothing when all is well', () => {
  assert.equal(statusProblem(payload()), null)
  assert.equal(statusProblem(null), null)
  // Off is not a problem; an unreachable server only is while it is on.
  assert.equal(statusProblem(payload({ enabled: false, status: { ...payload().status, mcp_reachable: false } })), null)
  assert.equal(statusProblem(withStatus({ mcp_reachable: false })).tone, 'error')
  assert.equal(statusProblem(withStatus({ kill_switch: true })).tone, 'warn')
  assert.deepEqual(statusProblem(withStatus({ configured: false, problems: ['No public address'] })), { tone: 'error', title: 'MCP server not configured', problems: ['No public address'] })
  assert.deepEqual(statusProblem(payload({ secrets: { service_token: 'missing', totp_enc_key: 'env' } })).problems, ['service token'])
})

// ── Hashes and labels ────────────────────────────────────────────────────────

test('short hash is the first 12 characters, empty for none', () => {
  assert.equal(shortHash(HASH_A), 'aaaaaaaaaaaa')
  assert.equal(shortHash(null), '')
  assert.equal(shortHash(''), '')
  assert.equal(shortHash('abc'), 'abc')
})

test('hashes match only when both are known', () => {
  assert.equal(hashesMatch({ schema_hash: HASH_A, mcp_schema_hash: HASH_A }), true)
  assert.equal(hashesMatch({ schema_hash: HASH_A, mcp_schema_hash: HASH_B }), false)
  assert.equal(hashesMatch({ schema_hash: HASH_A, mcp_schema_hash: null }), null)
  assert.equal(hashesMatch(null), null)
})

test('secrets show where they come from, never a value', () => {
  assert.equal(secretLabel('env'), 'Set from environment')
  assert.equal(secretLabel('generated'), 'Generated by the server')
  assert.equal(secretLabel('missing'), 'Missing')
  assert.equal(secretLabel(undefined), 'Missing')
  // The environment hint is the only source shown, and only in Advanced.
  assert.equal(sourceLabel('env'), 'Set in the server environment')
  assert.equal(sourceLabel('default'), '')
  assert.equal(sourceLabel('app'), '')
})

test('command status words and dots', () => {
  assert.equal(commandStatusLabel('pending'), 'Pending')
  assert.equal(commandStatusLabel('done'), 'Done')
  assert.equal(commandStatusLabel('failed'), 'Failed')
  assert.equal(commandStatusLabel('expired'), 'Expired')
  assert.equal(commandDot('pending'), 'ui-dot-warn')
  assert.equal(commandDot('failed'), 'ui-dot-error')
  assert.equal(commandDot('done'), 'ui-dot-off')
})

test('ago and waits', () => {
  const now = Date.parse('2026-12-02T17:00:00Z')
  assert.equal(ago('2026-12-02T16:59:58Z', now), 'just now')
  assert.equal(ago('2026-12-02T16:59:48Z', now), '12 s ago')
  assert.equal(ago('2026-12-02T16:57:00Z', now), '3 min ago')
  assert.equal(ago('2026-12-02T15:00:00Z', now), '2 h ago')
  assert.equal(ago(null, now), '')
  assert.equal(fmtWait(45), '45 s')
  assert.equal(fmtWait(120), '2 min')
  assert.equal(fmtWait(61), '2 min')
})

// ── Draft, changes, password ────────────────────────────────────────────────

test('draft from the payload: the address and comma-joined hosts only (the deprecated jarvis_* keys are ignored)', () => {
  assert.deepEqual(settingsDraft(payload()), {
    public_base: 'https://server7.tail1234.ts.net:8443',
    extra_allowed_hosts: 'server7:8443',
  })
  const empty = settingsDraft(payload({ public_base: null, extra_allowed_hosts: [] }))
  assert.deepEqual(empty, { public_base: '', extra_allowed_hosts: '' })
  assert.deepEqual(settingsDraft(null), { public_base: '', extra_allowed_hosts: '' })
})

test('hosts split on commas, spaces and newlines, without blanks or repeats', () => {
  assert.deepEqual(parseHosts(' a:1, b ,\nc  a:1,,'), ['a:1', 'b', 'c'])
  assert.deepEqual(parseHosts(''), [])
  assert.deepEqual(parseHosts(null), [])
})

test('draft values: an empty address is null, empty hosts []', () => {
  assert.deepEqual(draftValues({ public_base: ' ', extra_allowed_hosts: '' }), { public_base: null, extra_allowed_hosts: [] })
  assert.deepEqual(draftValues({ public_base: ' https://h ', extra_allowed_hosts: 'x, y' }), { public_base: 'https://h', extra_allowed_hosts: ['x', 'y'] })
})

test('changes hold only what changed, as the PUT spells it', () => {
  const saved = settingsDraft(payload())
  assert.deepEqual(settingsChanges({ ...saved }, saved), {})
  assert.equal(settingsDirty({ ...saved }, saved), false)
  assert.equal(settingsDirty({ ...saved }, null), false)
  // Re-spelling the same hosts is no change.
  assert.deepEqual(settingsChanges({ ...saved, extra_allowed_hosts: ' server7:8443 ,' }, saved), {})
  assert.deepEqual(settingsChanges({ ...saved, extra_allowed_hosts: '' }, saved), { extra_allowed_hosts: [] })
  assert.deepEqual(settingsChanges({ ...saved, extra_allowed_hosts: 'a, b' }, saved), { extra_allowed_hosts: ['a', 'b'] })
  assert.deepEqual(settingsChanges({ ...saved, public_base: '' }, saved, { public_base: 'app' }), { public_base: null })
  // Keys the form no longer has are never sent.
  assert.deepEqual(settingsChanges({ ...saved, jarvis_callback_port: '9000', chatbot_approval_ttl_min: '30' }, saved), {})
})

test('password: needed for turning on and for any restart field, not for the expiry or turning off', () => {
  assert.equal(needsPassword({ chatbot_approval_ttl_min: 30 }), false)
  assert.equal(needsPassword({ chatbot_approval_ttl_min: null }), false)
  assert.equal(needsPassword({ enabled: false }), false)
  assert.equal(needsPassword({}), false)
  assert.equal(needsPassword(null), false)
  assert.equal(needsPassword({ enabled: true }), true)
  for (const k of ['public_base', 'extra_allowed_hosts']) {
    assert.equal(needsPassword({ [k]: null }), true, k)
    assert.equal(needsPassword({ [k]: null, chatbot_approval_ttl_min: 5 }), true, k)
    assert.equal(restartsServer({ [k]: null }), true, k)
  }
  assert.equal(restartsServer({ chatbot_approval_ttl_min: 5 }), false)
  assert.equal(needsReenroll({ public_base: 'https://x' }), true)
  assert.equal(needsReenroll({ extra_allowed_hosts: [] }), false)
})

test('field checks mirror the contract', () => {
  const ok = settingsIssues(settingsDraft(payload()))
  assert.equal(hasIssues(ok), false)
  assert.deepEqual(Object.keys(ok), ['public_base', 'extra_allowed_hosts'])
  const issue = (field, value) => settingsIssues({ ...settingsDraft(payload()), [field]: value })[field]
  assert.equal(issue('public_base', 'http://h'), 'Start with https://')
  assert.equal(issue('public_base', 'https://h/'), 'Host and port only, with no path, query or trailing slash')
  assert.equal(issue('public_base', 'https://h/mcp'), 'Host and port only, with no path, query or trailing slash')
  assert.equal(issue('public_base', 'https://h?x=1'), 'Host and port only, with no path, query or trailing slash')
  assert.equal(issue('public_base', 'https://Server7'), 'Use lowercase')
  assert.equal(issue('public_base', 'https://h:443'), 'Leave out the default port :443')
  assert.equal(issue('public_base', 'https://'), 'Add the host name')
  assert.equal(issue('public_base', ''), '')
  assert.equal(issue('extra_allowed_hosts', 'https://a'), 'https://a: host or host:port only, with no https:// or path')
  assert.equal(issue('extra_allowed_hosts', 'ok:1, Bad'), 'Bad: use lowercase')
})

test('approval expiry: words, field check and body (no password)', () => {
  assert.equal(ttlLabel(null), 'Never')
  assert.equal(ttlLabel(0), 'Never')
  assert.equal(ttlLabel(45), '45 min')
  assert.equal(ttlLabel(60), '1 h')
  assert.equal(ttlLabel(90), '1 h 30 min')
  assert.equal(ttlFieldIssue('10081'), 'Whole minutes from 1 to 10080, or empty for never')
  assert.equal(ttlFieldIssue('-1'), 'Whole minutes from 1 to 10080, or empty for never')
  assert.equal(ttlFieldIssue('1.5'), 'Whole minutes from 1 to 10080, or empty for never')
  assert.equal(ttlFieldIssue('0'), '')
  assert.equal(ttlFieldIssue(''), '')
  assert.equal(ttlFieldIssue('10080'), '')
  assert.deepEqual(ttlBody(' 30 '), { chatbot_approval_ttl_min: 30 })
  assert.deepEqual(ttlBody('0'), { chatbot_approval_ttl_min: null })
  assert.deepEqual(ttlBody(''), { chatbot_approval_ttl_min: null })
  assert.equal(needsPassword(ttlBody('30')), false)
})

// ── Turning on and off ───────────────────────────────────────────────────────

test('turning on asks for the address only when none is set; no callback port any more', () => {
  assert.equal(enableNeedsAddress(payload()), false)
  assert.equal(enableNeedsAddress(payload({ public_base: null })), true)
  assert.equal(enableNeedsAddress(payload({ jarvis_callback_port: null })), false)
  assert.deepEqual(enableIssues({ public_base: '' }), { public_base: 'Enter the public address' })
  assert.deepEqual(enableIssues({ public_base: 'http://h' }), { public_base: 'Start with https://' })
  assert.deepEqual(enableIssues({ public_base: 'https://h' }), { public_base: '' })
})

test('the turn-on body carries the password, and the address only when it changed', () => {
  assert.deepEqual(enableBody(payload(), null, 'pw'), { enabled: true, password: 'pw' })
  assert.deepEqual(enableBody(payload({ public_base: null }), { public_base: 'https://h' }, 'pw'), { enabled: true, public_base: 'https://h', password: 'pw' })
  assert.deepEqual(enableBody(payload(), { public_base: 'https://server7.tail1234.ts.net:8443' }, 'pw'), { enabled: true, password: 'pw' })
  // A stray port from an old form is never sent.
  assert.equal('jarvis_callback_port' in enableBody(payload({ public_base: null }), { public_base: 'https://h', jarvis_callback_port: '9000' }, 'pw'), false)
  assert.deepEqual(disableBody(), { enabled: false })
  assert.equal(needsPassword(disableBody()), false)
})

// ── Lockouts and devices ─────────────────────────────────────────────────────

test('lockouts: a user lockout clears that user, a global one clears every lockout', () => {
  assert.equal(lockoutLabel({ scope: 'user', username: 'pranav' }), 'pranav')
  assert.equal(lockoutLabel({ scope: 'global', username: null }), 'Everyone (global)')
  assert.deepEqual(clearLockoutBody({ scope: 'user', username: 'pranav' }, 'pw'), { username: 'pranav', password: 'pw' })
  assert.deepEqual(clearLockoutBody({ scope: 'global', username: null }, 'pw'), { username: null, password: 'pw' })
  assert.deepEqual(clearLockoutBody(null, 'pw'), { username: null, password: 'pw' })
})

test('approval devices are active once active_at has passed', () => {
  const now = Date.parse('2026-12-02T17:00:00Z')
  assert.equal(deviceState({ active_at: '2026-12-02T16:00:00Z' }, now), 'Active')
  assert.match(deviceState({ active_at: '2026-12-02T17:10:00Z' }, now), /^Active from /)
  assert.equal(deviceState({ active_at: null }, now), 'Not active')
})

// ── Polling ──────────────────────────────────────────────────────────────────

test('polling stops when the watched command leaves pending, or after the window', () => {
  const cmd = { id: 'c1', status: 'pending' }
  const s = payload({ commands: [cmd] })
  assert.equal(pollFinished(s, { commandId: 'c1' }, 2000), false)
  assert.equal(pollFinished(payload({ commands: [{ id: 'c1', status: 'done' }] }), { commandId: 'c1' }, 2000), true)
  assert.equal(pollFinished(payload({ commands: [{ id: 'c1', status: 'failed' }] }), { commandId: 'c1' }, 2000), true)
  // Not in the list yet: keep reading.
  assert.equal(pollFinished(payload({ commands: [] }), { commandId: 'c1' }, 2000), false)
  assert.equal(pollFinished(s, { commandId: 'c1' }, POLL_WINDOW_MS), true)
  assert.equal(pollFinished(null, { commandId: 'c1' }, 2000), false)
})

test('polling after a settings change stops once the MCP server has reported on them', () => {
  const saved = '2026-12-02T17:00:00.000000Z'
  const at = (over) => ({ ...withStatus(over), updated_at: saved })
  assert.equal(pollFinished(at({ settings_applied: false }), { applied: true }, 2000), false)
  assert.equal(pollFinished(at({ settings_applied: true }), { applied: true }, 2000), true)
  // null until the MCP server reports after the save: keep reading.
  assert.equal(pollFinished(at({ settings_applied: null, last_report_at: null }), { applied: true }, 2000), false)
  assert.equal(pollFinished(at({ settings_applied: null, last_report_at: '2026-12-02T16:59:59Z' }), { applied: true }, 2000), false)
  // A report after the change ends it, unless that report says not applied.
  assert.equal(pollFinished(at({ settings_applied: null, last_report_at: '2026-12-02T17:00:03Z' }), { applied: true }, 2000), true)
  assert.equal(pollFinished(at({ settings_applied: false, last_report_at: '2026-12-02T17:00:03Z' }), { applied: true }, 2000), false)
  assert.equal(settingsReported({ status: { settings_applied: null, last_report_at: '2026-12-02T17:00:03Z' }, updated_at: null }), false)
  // Still bounded by the window.
  assert.equal(pollFinished(at({ settings_applied: null }), { applied: true }, POLL_WINDOW_MS), true)
})

test('a command sent while MCP is off waits for the next turn-on, and says so', () => {
  const off = payload({ enabled: false, commands: [{ id: 'c1', status: 'pending' }] })
  assert.equal(pollFinished(off, { commandId: 'c1' }, 2000), true)
  assert.equal(commandStatusLabel('pending', false), 'Runs when MCP is turned on')
  assert.equal(commandStatusLabel('pending', true), 'Pending')
  assert.equal(commandStatusLabel('done', false), 'Done')
})

test('emptying a server-sourced address is no change; an app value is cleared to null', () => {
  const saved = settingsDraft(payload())
  const env = { public_base: 'env', extra_allowed_hosts: 'env' }
  const draft = { ...saved, public_base: '' }
  assert.deepEqual(settingsChanges(draft, saved, env), {})
  assert.equal(needsPassword(settingsChanges(draft, saved, env)), false)
  assert.equal(settingsDirty(draft, saved, env), false)
  assert.equal(draftEdited(draft, saved), true)
  assert.equal(keepsServerValue('public_base', draft, saved, env), true)
  assert.deepEqual(settingsChanges(draft, saved, { public_base: 'app' }), { public_base: null })
  assert.equal(keepsServerValue('public_base', draft, saved, { public_base: 'app' }), false)
  // An emptied hosts field is [] (explicitly none) whatever its source.
  assert.deepEqual(settingsChanges({ ...saved, extra_allowed_hosts: '' }, saved, env), { extra_allowed_hosts: [] })
  assert.equal(keepsServerValue('extra_allowed_hosts', { ...saved, extra_allowed_hosts: '' }, saved, env), false)
  assert.equal(draftEdited({ ...saved }, saved), false)
})

test('emptying hosts that come from the server environment warns first', () => {
  const saved = settingsDraft(payload())
  const emptied = { ...saved, extra_allowed_hosts: ' , ' }
  assert.equal(hostsRemovalWarning(emptied, saved, { extra_allowed_hosts: 'env' }), "Saving this empty removes the server's extra hosts")
  assert.equal(hostsRemovalWarning(emptied, saved, { extra_allowed_hosts: 'app' }), '')
  assert.equal(hostsRemovalWarning(saved, saved, { extra_allowed_hosts: 'env' }), '')
  const none = settingsDraft(payload({ extra_allowed_hosts: [] }))
  assert.equal(hostsRemovalWarning(none, none, { extra_allowed_hosts: 'env' }), '')
})

test('"Use server value" is offered only for app-set address fields, and sends null with the password', () => {
  for (const k of ['public_base', 'extra_allowed_hosts']) {
    assert.equal(canUseServerValue(k, { [k]: 'app' }), true, k)
    assert.equal(canUseServerValue(k, { [k]: 'env' }), false, k)
    assert.equal(canUseServerValue(k, { [k]: 'default' }), false, k)
    assert.deepEqual(useServerValueBody(k, 'pw'), { [k]: null, password: 'pw' })
    assert.equal(needsPassword({ [k]: null }), true, k)
  }
  // The old per-Jarvis settings are no longer edited here.
  for (const k of ['jarvis_callback_port', 'jarvis_client_id', 'chatbot_approval_ttl_min']) {
    assert.equal(canUseServerValue(k, { [k]: 'app' }), false, k)
  }
  assert.equal(canUseServerValue('public_base', undefined), false)
})

test('a 409 conflict shows its detail', () => {
  const res = { status: 409, body: { detail: 'Settings changed elsewhere. Review and save again', code: 'conflict' } }
  assert.equal(isConflict(res), true)
  assert.equal(apiFailure(res).message, 'Settings changed elsewhere. Review and save again')
  assert.equal(isConflict({ status: 400 }), false)
})

test('a returned command shows first, replacing an older copy', () => {
  const s = payload({ commands: [{ id: 'old', status: 'done' }, { id: 'c1', status: 'pending' }] })
  const next = withCommand(s, { id: 'c1', status: 'done' })
  assert.deepEqual(next.commands.map(c => [c.id, c.status]), [['c1', 'done'], ['old', 'done']])
  assert.equal(withCommand(s, null), s)
})

// ── Errors ───────────────────────────────────────────────────────────────────

test('400 lists every problem', () => {
  const f = apiFailure({ status: 400, body: { detail: 'public_base must be https', errors: ['public_base must be https', 'callback port out of range'] } })
  assert.equal(f.message, 'public_base must be https')
  assert.deepEqual(f.errors, ['public_base must be https', 'callback port out of range'])
  assert.equal(f.password, '')
})

test('403 password problems go beside the password field, not the general line', () => {
  const wrong = apiFailure({ status: 403, body: { detail: 'Wrong password', code: 'password_incorrect' } })
  assert.equal(wrong.password, 'Wrong password')
  assert.equal(wrong.message, '')
  const missing = apiFailure({ status: 403, body: { code: 'password_required' } })
  assert.equal(missing.password, 'Enter your password')
  // A 403 without a password code (an MCP caller) is a general message.
  const other = apiFailure({ status: 403, body: { detail: 'Not available to MCP callers' } })
  assert.equal(other.password, '')
  assert.equal(other.message, 'Not available to MCP callers')
})

test('401 means the session expired, never a password problem', () => {
  const f = apiFailure({ status: 401, body: { detail: 'Not authenticated' } })
  assert.equal(f.message, 'Your session has expired. Sign in again')
  assert.equal(f.password, '')
})

test('429 gives the wait from the body, else the Retry-After header', () => {
  const f = apiFailure({ status: 429, body: { detail: 'slow down', retry_after_s: 42 } })
  assert.equal(f.retryAfterS, 42)
  assert.equal(f.message, 'Too many attempts. Try again in 42 s')
  const h = apiFailure({ status: 429, body: null, retryAfter: '300' })
  assert.equal(h.retryAfterS, 300)
  assert.equal(h.message, 'Too many attempts. Try again in 5 min')
  assert.equal(apiFailure({ status: 429, body: {} }).message, 'Too many attempts. Try again later')
  assert.equal(retryAfterSeconds({ retry_after_s: 0 }, null), 0)
  assert.equal(retryAfterSeconds(null, 'soon'), null)
})

test('409, a missing route, an unreachable server and anything else', () => {
  assert.equal(apiFailure({ status: 409, body: { detail: 'MCP is off' } }).message, 'MCP is off')
  assert.equal(apiFailure({ status: 404, body: { detail: 'Not Found' } }).message, NO_MCP_SETTINGS_TEXT)
  assert.equal(apiFailure({ status: 404, body: { detail: 'device not found' } }).message, 'device not found')
  assert.match(apiFailure({ status: 0, body: null }).message, /^Couldn't reach the server/)
  assert.equal(apiFailure({ status: 500, body: null }, "Couldn't save").message, "Couldn't save (HTTP 500)")
  assert.equal(apiFailure({ status: 422, body: { detail: [{ msg: 'bad port' }] } }).message, 'bad port')
  assert.equal(isEmptyFailure(null), true)
  assert.equal(isEmptyFailure({ message: '', errors: [], password: '' }), true)
  assert.equal(isEmptyFailure({ message: '', errors: [], password: 'Wrong password' }), false)
})

test('failure text falls back from message to password to the error list', () => {
  assert.equal(failureText(null), '')
  assert.equal(failureText({ message: 'MCP is off', errors: [], password: '' }), 'MCP is off')
  assert.equal(failureText({ message: '', errors: [], password: 'Wrong password' }), 'Wrong password')
  assert.equal(failureText({ message: '', errors: ['a', 'b'], password: '' }), 'a; b')
  assert.equal(failureText({ message: '', errors: [], password: '' }), "Couldn't complete the request")
})

test('a 403 password_required is told apart from a wrong password and a 401', () => {
  assert.equal(isPasswordRequired({ status: 403, body: { code: 'password_required' } }), true)
  assert.equal(isPasswordRequired({ status: 403, body: { code: 'password_incorrect' } }), false)
  assert.equal(isPasswordRequired({ status: 401, body: { code: 'password_required' } }), false)
  assert.equal(isPasswordRequired(null), false)
})

test('not configured: a warning with at most 10 problems, only when configured is false', () => {
  assert.equal(configWarning({ configured: true, problems: ['x'] }), null)
  assert.equal(configWarning({ configured: null, problems: ['x'] }), null)
  assert.equal(configWarning({}), null)
  assert.equal(configWarning(null), null)
  assert.deepEqual(configWarning({ configured: false, problems: ['MCP_PUBLIC_BASE is required', '', null, ' <b>port</b> '] }), {
    title: 'MCP server not configured', problems: ['MCP_PUBLIC_BASE is required', '<b>port</b>'],
  })
  const many = Array.from({ length: 14 }, (_, i) => 'problem ' + i)
  assert.equal(configWarning({ configured: false, problems: many }).problems.length, 10)
  assert.deepEqual(configWarning({ configured: false }), { title: 'MCP server not configured', problems: [] })
})

// ── Clients ──────────────────────────────────────────────────────────────────

// A client set by the server environment (MCP_JARVIS_*), as an api that has
// not moved it into the registry yet lists it.
const JARVIS = {
  client_id: 'jarvis', name: 'Jarvis', redirect_uris: ['http://127.0.0.1:33418/callback'], enabled: true,
  status: 'approved', origin: 'builtin', builtin: true, loopback_any_port: false, created_by: null,
  last_used_at: null, active_sessions: 1, add_command: null,
}
const CLAUDE = {
  client_id: 'claude-code', name: 'Claude Code', redirect_uris: ['http://localhost/callback'], enabled: true,
  status: 'approved', origin: 'operator', builtin: false, loopback_any_port: true, created_by: 'pranav',
  last_used_at: null, active_sessions: 0,
  add_command: 'claude mcp add --transport http --client-id claude-code intellistock https://h:8443/mcp',
}
const PENDING = {
  client_id: 'some-app', name: 'Some App', redirect_uris: ['https://app.example/cb'], enabled: false,
  status: 'pending', origin: 'dcr', builtin: false, created_by: null, last_used_at: null, active_sessions: 0,
}
const PRESET = { key: 'claude-code', name: 'Claude Code', client_id: 'claude-code', redirect_uris: ['http://localhost/callback'] }

test('client list keeps the server order and drops non-objects', () => {
  assert.deepEqual(clientList({ clients: [JARVIS, null, CLAUDE, 'x'] }).map(c => c.client_id), ['jarvis', 'claude-code'])
  assert.deepEqual(clientList({}), [])
  assert.deepEqual(clientList(null), [])
})

test('client status: waiting for approval, on, off', () => {
  assert.equal(clientStatusLabel(PENDING), 'Waiting for approval')
  assert.equal(clientDot(PENDING), 'ui-dot-warn')
  assert.equal(clientStatusLabel(CLAUDE), 'On')
  assert.equal(clientDot(CLAUDE), 'ui-dot-live')
  assert.equal(clientStatusLabel({ ...CLAUDE, enabled: false }), 'Off')
  assert.equal(clientDot({ ...CLAUDE, enabled: false }), 'ui-dot-off')
  assert.equal(clientOnLabel(PENDING), 'Approve')
  assert.equal(clientOnLabel({ ...CLAUDE, enabled: false }), 'Turn on')
})

test('client origin, name and the line under it', () => {
  const now = Date.parse('2026-12-02T17:00:00Z')
  assert.equal(clientOriginLabel(JARVIS), 'Built in')
  assert.equal(clientOriginLabel(CLAUDE), 'Added by pranav')
  assert.equal(clientOriginLabel({ ...CLAUDE, created_by: null }), 'Added in the app')
  assert.equal(clientOriginLabel(PENDING), 'Registered itself')
  // The row's line is last use, then sessions; where it came from lives in its sheet.
  assert.equal(clientMeta(JARVIS, now), 'Not used yet · 1 session')
  assert.equal(clientMeta({ ...CLAUDE, active_sessions: 2, last_used_at: '2026-12-02T16:57:00Z' }, now), 'Used 3 min ago · 2 sessions')
  assert.equal(clientMeta({ ...CLAUDE, active_sessions: 0 }, now), 'Not used yet')
  assert.equal(clientMeta({ ...PENDING, active_sessions: null }, now), 'Not used yet')
  assert.equal(clientName(CLAUDE), 'Claude Code')
  assert.equal(clientName({ client_id: 'x' }), 'x')
  assert.equal(clientName(null), 'Unnamed app')
})

test('a client set by the server environment is read-only here; a waiting client is approved; others turn on or off', () => {
  assert.deepEqual(clientActions(JARVIS), [])
  assert.deepEqual(clientActions(PENDING), ['approve', 'edit', 'remove'])
  assert.deepEqual(clientActions(CLAUDE), ['off', 'edit', 'remove'])
  assert.deepEqual(clientActions({ ...CLAUDE, enabled: false }), ['on', 'edit', 'remove'])
  assert.deepEqual(clientActions(null), [])
})

test('sessions show the client name, else the client id', () => {
  assert.equal(sessionClientName({ client_id: 'claude-code', client_name: 'Claude Code' }), 'Claude Code')
  assert.equal(sessionClientName({ client_id: 'claude-code', client_name: null }), 'claude-code')
  assert.equal(sessionClientName({ client_id: 'claude-code', client_name: '  ' }), 'claude-code')
  assert.equal(sessionClientName({}), 'Unknown app')
})

test('a preset fills the form: name, client id and one redirect URI per line', () => {
  assert.deepEqual(clientDraft(PRESET), { name: 'Claude Code', client_id: 'claude-code', redirect_uris: 'http://localhost/callback' })
  assert.deepEqual(clientDraft({ ...CLAUDE, redirect_uris: ['http://localhost/a', 'https://h/b'] }).redirect_uris, 'http://localhost/a\nhttps://h/b')
  assert.deepEqual(clientDraft(null), { name: '', client_id: '', redirect_uris: '' })
  assert.deepEqual(parseRedirectUris(' http://localhost/a\n\nhttps://h/b, http://localhost/a '), ['http://localhost/a', 'https://h/b'])
})

test('redirect URIs: loopback http with any port, or https, then a plain path', () => {
  for (const ok of [
    'http://localhost/callback', 'http://localhost:33418/callback', 'http://127.0.0.1/cb', 'http://[::1]:8080/cb',
    'http://localhost/', 'https://app.example/cb', 'https://app.example:8443/a/b.c_d~e-f',
  ]) assert.equal(redirectUriIssue(ok), '', ok)
  assert.equal(redirectUriIssue('http://example.com/cb'), 'http:// works only with localhost, 127.0.0.1 or [::1]. Use https://')
  assert.equal(redirectUriIssue('http://LOCALHOST/cb'), 'http:// works only with localhost, 127.0.0.1 or [::1]. Use https://')
  assert.equal(redirectUriIssue('ftp://h/cb'), 'Start with https://, or http://localhost')
  assert.equal(redirectUriIssue('localhost/cb'), 'Start with https://, or http://localhost')
  assert.equal(redirectUriIssue('https://h/cb?x=1'), 'No query (?) or fragment (#)')
  assert.equal(redirectUriIssue('https://h/cb#x'), 'No query (?) or fragment (#)')
  assert.equal(redirectUriIssue('https://h?x=1'), 'No query (?) or fragment (#)')
  assert.equal(redirectUriIssue('https://u:p@h/cb'), 'No user:pass@ part')
  assert.equal(redirectUriIssue('http://localhost:0/cb'), 'Port from 1 to 65535')
  assert.equal(redirectUriIssue('http://localhost:65536/cb'), 'Port from 1 to 65535')
  assert.equal(redirectUriIssue('http://localhost:/cb'), 'Port from 1 to 65535')
  assert.equal(redirectUriIssue('https:///cb'), 'Add a valid host name')
  assert.equal(redirectUriIssue('https://h_x/cb'), 'Add a valid host name')
  assert.equal(redirectUriIssue('http://localhost'), 'Add a path, like /callback')
  assert.equal(redirectUriIssue('https://h'), 'Add a path, like /callback')
  assert.equal(redirectUriIssue('https://h/a%20b'), 'The path can use only letters, digits and . _ ~ / -')
  assert.equal(redirectUriIssue('https://h/' + 'a'.repeat(512)), 'At most 512 characters')
  assert.equal(redirectUriIssue('https://h/' + 'a'.repeat(512 - 'https://h/'.length)), '')
})

test('the redirect URIs field holds 1 to 5, and names the bad one when there are several', () => {
  assert.equal(redirectUrisIssue(''), 'Enter a redirect URI')
  assert.equal(redirectUrisIssue('http://localhost/cb'), '')
  assert.equal(redirectUrisIssue('http://example.com/cb'), 'http:// works only with localhost, 127.0.0.1 or [::1]. Use https://')
  assert.equal(redirectUrisIssue('http://localhost/cb\nhttps://h'), 'https://h: Add a path, like /callback')
  const six = Array.from({ length: 6 }, (_, i) => 'http://localhost/cb' + i).join('\n')
  assert.equal(redirectUrisIssue(six), 'At most 5 redirect URIs')
  assert.equal(redirectUrisIssue(six.split('\n').slice(0, 5).join('\n')), '')
})

test('client form: name 1-80, a new unique client id that starts with a letter or digit', () => {
  const clients = [JARVIS, CLAUDE]
  const form = (over) => ({ name: 'My App', client_id: 'my-app', redirect_uris: 'http://localhost/callback', ...over })
  assert.deepEqual(clientIssues(form(), clients), { name: '', client_id: '', redirect_uris: '' })
  assert.equal(clientIssues(form({ name: ' ' }), clients).name, 'Enter a name')
  assert.equal(clientIssues(form({ name: 'x'.repeat(81) }), clients).name, 'At most 80 characters')
  assert.equal(clientIssues(form({ name: 'x'.repeat(80) }), clients).name, '')
  const idRule = '1 to 64 letters, digits, dots, dashes or underscores, starting with a letter or digit'
  assert.equal(clientIssues(form({ client_id: '' }), clients).client_id, 'Enter a client id')
  assert.equal(clientIssues(form({ client_id: '-app' }), clients).client_id, idRule)
  assert.equal(clientIssues(form({ client_id: '.app' }), clients).client_id, idRule)
  assert.equal(clientIssues(form({ client_id: 'my app' }), clients).client_id, idRule)
  assert.equal(clientIssues(form({ client_id: 'a'.repeat(65) }), clients).client_id, idRule)
  assert.equal(clientIssues(form({ client_id: 'a'.repeat(64) }), clients).client_id, '')
  assert.equal(clientIssues(form({ client_id: '9_App.v2-x' }), clients).client_id, '')
  assert.equal(clientIssues(form({ client_id: 'jarvis' }), clients).client_id, "The server's built-in client uses this client id")
  assert.equal(clientIssues(form({ client_id: 'jarvis' }), [{ ...JARVIS, builtin: false, origin: 'migrated' }]).client_id, 'Another app uses this client id')
  assert.equal(clientIssues(form({ client_id: 'claude-code' }), clients).client_id, 'Another app uses this client id')
  // An edit can't change the client id, so it isn't checked.
  assert.equal(clientIssues(form({ client_id: 'claude-code' }), clients, { isNew: false }).client_id, '')
  assert.equal(clientIssues(form({ redirect_uris: '' }), clients).redirect_uris, 'Enter a redirect URI')
})

test('the add body is the trimmed form with the password, and no preset key', () => {
  const body = newClientBody({ ...clientDraft(PRESET), name: ' Claude Code ', redirect_uris: 'http://localhost/callback\n' }, 'pw')
  assert.deepEqual(body, { name: 'Claude Code', client_id: 'claude-code', redirect_uris: ['http://localhost/callback'], password: 'pw' })
  assert.equal('preset' in body, false)
})

test('an edit sends only the name and redirect URIs that changed', () => {
  const draft = clientDraft(CLAUDE)
  assert.deepEqual(clientChanges(draft, CLAUDE), {})
  assert.deepEqual(clientChanges({ ...draft, name: ' Claude Code ' }, CLAUDE), {})
  assert.deepEqual(clientChanges({ ...draft, name: 'Claude' }, CLAUDE), { name: 'Claude' })
  assert.deepEqual(
    clientChanges({ ...draft, redirect_uris: 'http://localhost/callback\nhttp://localhost:9000/cb' }, CLAUDE),
    { redirect_uris: ['http://localhost/callback', 'http://localhost:9000/cb'] },
  )
  assert.deepEqual(clientChanges({ ...draft, redirect_uris: '' }, CLAUDE), { redirect_uris: [] })
})

test('every client change needs the password except turning it off', () => {
  assert.equal(clientNeedsPassword(clientOffBody()), false)
  assert.equal(clientNeedsPassword({ enabled: false, password: 'pw' }), false)
  assert.equal(clientNeedsPassword({}), false)
  assert.equal(clientNeedsPassword(null), false)
  assert.equal(clientNeedsPassword({ enabled: true }), true)
  assert.equal(clientNeedsPassword({ name: 'x' }), true)
  assert.equal(clientNeedsPassword({ redirect_uris: [] }), true)
  assert.equal(clientNeedsPassword({ enabled: false, name: 'x' }), true)
  assert.deepEqual(clientOnBody('pw'), { enabled: true, password: 'pw' })
  assert.deepEqual(clientOffBody(), { enabled: false })
})

test('turning on "Let apps register themselves" needs the password; turning it off does not', () => {
  assert.deepEqual(dcrBody(true, 'pw'), { dcr_enabled: true, password: 'pw' })
  assert.deepEqual(dcrBody(false, 'pw'), { dcr_enabled: false })
  assert.equal(needsPassword({ dcr_enabled: true }), true)
  assert.equal(needsPassword({ dcr_enabled: false }), false)
  assert.equal(needsPassword(dcrBody(false)), false)
})

// ── Connect an app ───────────────────────────────────────────────────────────

const PRESETS = [
  { key: 'claude-code', name: 'Claude Code', client_id: 'claude-code', registration: 'client_id', registerable: true, available: true, connected: true, connected_client_id: 'claude-code', steps: [{ text: 'Add it:', code: 'claude mcp add …' }, { text: 'Sign in', code: null }] },
  { key: 'codex', name: 'Codex CLI', client_id: 'codex', registration: 'client_id', registerable: true, available: true, connected: false, steps: [] },
  { key: 'chatgpt', name: 'ChatGPT', client_id: 'chatgpt', registration: 'client_id', registerable: true, available: false, needs_public: true, unavailable_reason: 'Needs a public address.', connected: false },
  { key: 'other', name: 'Other app', client_id: '', registration: 'manual', registerable: false, available: true, connected: false },
  null, 'x', { name: 'no key' },
]

test('presets keep the server order and drop anything without a key', () => {
  assert.deepEqual(presetList({ client_presets: PRESETS }).map(p => p.key), ['claude-code', 'codex', 'chatgpt', 'other'])
  assert.deepEqual(presetList({}), [])
})

test('a preset card leads to its steps, a password step, or why it is not available', () => {
  const [claude, codex, chatgpt, other] = presetList({ client_presets: PRESETS })
  assert.equal(presetAction(claude), 'steps')
  assert.equal(presetAction(codex), 'connect')
  assert.equal(presetAction(chatgpt), 'unavailable')
  assert.equal(presetAction(other), 'steps')
  assert.equal(presetAction(null), 'unavailable')
  assert.equal(presetBadge(claude), 'Connected')
  assert.equal(presetBadge(codex), '')
  assert.equal(presetBadge(chatgpt), 'Needs a public address')
  assert.equal(presetBadge({ available: false }), 'Not available yet')
})

test('connecting a preset sends only its key and the password', () => {
  assert.deepEqual(presetClientBody(PRESETS[1], 'pw'), { preset: 'codex', password: 'pw' })
  assert.deepEqual(presetClientBody('jarvis', 'pw'), { preset: 'jarvis', password: 'pw' })
  assert.equal(needsPassword(presetClientBody('codex', 'pw')), false) // the clients route asks for it itself
})

test('ending one app\'s sessions names the client only, with no password', () => {
  assert.deepEqual(clientRevokeBody(CLAUDE), { client_id: 'claude-code' })
})

test('setup steps: text kept, empty code null, blank steps dropped; a client falls back to its preset', () => {
  assert.deepEqual(setupSteps(PRESETS[0]), [{ text: 'Add it:', code: 'claude mcp add …' }, { text: 'Sign in', code: null }])
  assert.deepEqual(setupSteps({ setup_steps: [{ text: ' Go ', code: '' }, { text: ' ' }, null] }), [{ text: 'Go', code: null }])
  assert.deepEqual(setupSteps(null), [])
  const presets = presetList({ client_presets: PRESETS })
  assert.equal(presetForClient({ client_id: 'x', preset: 'codex' }, presets).key, 'codex')
  assert.equal(presetForClient({ client_id: 'claude-code' }, presets).key, 'claude-code')
  assert.equal(presetForClient({ client_id: 'nobody' }, presets), null)
})
