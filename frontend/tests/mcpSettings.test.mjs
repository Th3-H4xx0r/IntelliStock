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
import {
  AUTH_EVENT_LABELS, MCP_ROW_IDS, PUBLIC_STEPS, READINESS_FIXES, SESSION_IDLE_DAYS, SESSION_MAX_DAYS, TIER_DESCRIPTIONS,
  addressHost, addressHostname, addressIsNew, authEventHelper, authEventLabel, authEventTone, checkState, clientTier,
  confirmRefusal, confirmSummary, enrollOwnOnly, exposureOf, failingBlockers, failingWarnings, funnelWarning, guideList,
  initialGuideKey, initialPublicAddress, isJarvisClient, isProxyAddress, isPublicDnsName, lifetimeChoices, lockoutClearsAll,
  passkeyRowLine, proxyLine, proxyRowLine, proxySaveChanges, proxySaveDialog, publicAddressIssue, publicContinueStep,
  publicMode, publicModeAction, publicModeDot, publicModeHelper, publicModeLabel, readinessFix, readinessGroups,
  readinessRowLine, readinessSummary, recentAuth, recentSignInsLine, sessionForEvent, sessionLifetime,
  sessionLifetimeChanges, sessionLifetimeIssue, sessionLifetimeLine, stepIndex, stepSubtitle, suggestedPublicBase,
  tierChange, tierDialog, tierLabel, tierRank, totpFallbackDialog, totpFallbackLine, trustedProxiesIssue, warningsToRead,
  withdrawnBanner, withdrawnFieldsText,
} from '../src/utils/mcpSettings.js'

const HASH_A = 'a'.repeat(12) + 'b'.repeat(52)
const HASH_B = 'c'.repeat(64)

function payload(over = {}) {
  return {
    enabled: true,
    public_base: 'https://prodhost.tail1234.ts.net:8443',
    public_reach: 'private',
    rp_id: 'prodhost.tail1234.ts.net',
    // Deprecated: still sent for one release so older app builds keep working; ignored here.
    jarvis_client_id: 'jarvis',
    jarvis_callback_port: 8765,
    jarvis_redirect_uri: 'http://127.0.0.1:8765/callback',
    registry_migrated: true,
    extra_allowed_hosts: ['prodhost:8443'],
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
    public_base: 'https://prodhost.tail1234.ts.net:8443',
    extra_allowed_hosts: 'prodhost:8443',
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
  assert.deepEqual(settingsChanges({ ...saved, extra_allowed_hosts: ' prodhost:8443 ,' }, saved), {})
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
  assert.equal(issue('public_base', 'https://Prodhost'), 'Use lowercase')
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
  assert.deepEqual(enableBody(payload(), { public_base: 'https://prodhost.tail1234.ts.net:8443' }, 'pw'), { enabled: true, password: 'pw' })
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


// ── Public access ────────────────────────────────────────────────────────────

const NOW = Date.parse('2026-12-02T17:00:00Z')

function check(id, level, ok) {
  return { id, level, ok, text: id + ' text' }
}

const READY_CHECKS = [
  check('address', 'blocker', true), check('container', 'blocker', true), check('client_ip', 'blocker', true),
  check('container_client_ip', 'blocker', true), check('passkey', 'warning', false), check('totp_fallback', 'warning', true),
  check('dcr', 'warning', false), check('client_tiers', 'warning', true), check('approval_device', 'warning', true),
  check('egress', 'manual', null), check('edge', 'manual', null),
]

function publicPayload({ exposure = {}, readiness, status = {}, ...over } = {}) {
  const p = payload({ public_base: 'https://intellistock-mcp.example.net', public_reach: 'public', rp_id: 'intellistock-mcp.example.net', ...over })
  return {
    ...p,
    exposure: {
      in_force: 'public', declared: 'auto', trusted_proxies: ['172.31.250.1/32'], client_ip_header: 'x-forwarded-for',
      totp_fallback: false, session_idle_days: null, session_max_days: null, jarvis_tier: 'full',
      public_confirmed: false, public_confirmed_at: null, public_confirmed_by: null, container: null, withdrawn: null,
      ...exposure,
    },
    public_readiness: readiness || { exposure: 'public', confirmed: false, ready: true, checks: READY_CHECKS },
    status: { ...p.status, ...status },
  }
}

test('public mode: private, pending until confirmed, then live', () => {
  assert.equal(publicMode(payload()), 'private')
  assert.equal(publicMode(publicPayload({ exposure: { in_force: 'private' } })), 'private')
  assert.equal(publicMode(publicPayload()), 'pending')
  assert.equal(publicMode(publicPayload({ exposure: { public_confirmed: true } })), 'live')
  assert.equal(publicMode(null), 'private')
  assert.deepEqual(exposureOf(null), {})
  assert.deepEqual(['private', 'pending', 'live'].map(publicModeLabel), ['Private network', 'Public, not confirmed', 'Public, live'])
  assert.deepEqual(['private', 'pending', 'live'].map(publicModeDot), ['ui-dot-off', 'ui-dot-warn', 'ui-dot-live'])
  assert.deepEqual(publicModeAction('private'), { label: 'Make public', destructive: false })
  assert.deepEqual(publicModeAction('pending'), { label: 'Continue', destructive: false })
  assert.deepEqual(publicModeAction('live'), { label: 'Stop', destructive: true })
})

test('address host keeps the port; the passkey host drops it', () => {
  assert.equal(addressHost('https://mcp.example.com'), 'mcp.example.com')
  assert.equal(addressHost('https://prodhost.tail1234.ts.net:8443'), 'prodhost.tail1234.ts.net:8443')
  assert.equal(addressHostname('https://prodhost.tail1234.ts.net:8443'), 'prodhost.tail1234.ts.net')
  assert.equal(addressHostname('https://[::1]:8443'), '[::1]')
  assert.equal(addressHost(null), '')
  assert.equal(addressHost('not a url'), '')
})

test('mode row helper names the host and the confirmation time', () => {
  assert.equal(publicModeHelper(payload()), 'Only your private network reaches prodhost.tail1234.ts.net:8443')
  assert.equal(publicModeHelper(payload({ public_base: null })), 'Set a public address first')
  assert.equal(publicModeHelper(publicPayload()), 'Sign-in on intellistock-mcp.example.net stays closed until you confirm')
  const live = publicPayload({ exposure: { public_confirmed: true, public_confirmed_at: '2026-12-02T15:00:00Z' } })
  assert.match(publicModeHelper(live), /^Open on intellistock-mcp\.example\.net since Dec 2, /)
})

test('withdrawn banner: only while pending after a settings change', () => {
  const at = '2026-12-02T16:57:00Z'
  const s = publicPayload({ exposure: { withdrawn: { at, reason: 'settings_changed', fields: ['trusted_proxies', 'client_ip_header'] } } })
  assert.deepEqual(withdrawnBanner(s, NOW), {
    title: 'Public sign-in paused',
    line: 'You changed the trusted proxies and the client address header 3 min ago. Check readiness and confirm again',
  })
  assert.equal(withdrawnBanner(publicPayload({ exposure: { withdrawn: { at, reason: 'stopped', fields: [] } } }), NOW), null)
  assert.equal(withdrawnBanner(publicPayload(), NOW), null)
  const live = publicPayload({ exposure: { public_confirmed: true, withdrawn: { at, reason: 'settings_changed', fields: [] } } })
  assert.equal(withdrawnBanner(live, NOW), null)
  const old = publicPayload({ exposure: { withdrawn: { at: '2026-11-29T10:00:00Z', reason: 'settings_changed', fields: ['public_base'] } } })
  assert.match(withdrawnBanner(old, NOW).line, /^You changed the public address on Nov 29, /)
})

test('withdrawn fields in words, joined with commas and "and"', () => {
  assert.equal(withdrawnFieldsText(['public_base']), 'the public address')
  assert.equal(withdrawnFieldsText(['public_base', 'exposure', 'totp_fallback']), 'the public address, the exposure and the authenticator code fallback')
  assert.equal(withdrawnFieldsText(['unknown']), 'the public access settings')
  assert.equal(withdrawnFieldsText(null), 'the public access settings')
})

test('continue opens the first incomplete step', () => {
  assert.equal(publicContinueStep(publicPayload({ public_base: null })), 'address')
  const noProxy = publicPayload({ readiness: { exposure: 'public', ready: false, checks: [check('address', 'blocker', true), check('client_ip', 'blocker', false)] } })
  assert.equal(publicContinueStep(noProxy), 'proxy')
  assert.equal(publicContinueStep(publicPayload()), 'readiness')
})

test('readiness lines count failing blockers', () => {
  const failing = { checks: [check('container', 'blocker', false), check('client_ip', 'blocker', false), check('passkey', 'warning', false)] }
  assert.deepEqual(readinessRowLine(failing), { text: '2 blockers to fix before you confirm', tone: 'warn' })
  assert.deepEqual(readinessRowLine({ checks: [check('container', 'blocker', false)] }), { text: '1 blocker to fix before you confirm', tone: 'warn' })
  assert.deepEqual(readinessRowLine({ checks: READY_CHECKS }), { text: 'Ready to confirm', tone: '' })
  assert.deepEqual(readinessSummary(failing), { text: '2 blockers left', tone: 'warn' })
  assert.deepEqual(readinessSummary({ checks: READY_CHECKS }), { text: 'Every blocker is fixed', tone: '' })
  assert.equal(failingBlockers(failing).length, 2)
  assert.equal(failingWarnings({ checks: READY_CHECKS }).length, 2)
  assert.equal(warningsToRead({ checks: READY_CHECKS }), '2 warnings to read')
  assert.equal(warningsToRead({ checks: [] }), '')
  assert.deepEqual(readinessRowLine(null), { text: 'Ready to confirm', tone: '' })
})

test('readiness groups: blockers, warnings, check yourself; empty groups left out', () => {
  const groups = readinessGroups({ checks: READY_CHECKS })
  assert.deepEqual(groups.map(g => [g.level, g.title, g.checks.length]), [['blocker', 'Blockers', 4], ['warning', 'Warnings', 5], ['manual', 'Check yourself', 2]])
  assert.deepEqual(readinessGroups({ checks: [check('edge', 'manual', null)] }).map(g => g.title), ['Check yourself'])
  assert.deepEqual(readinessGroups({ checks: [] }), [])
  assert.equal(checkState(check('a', 'blocker', true)), 'ok')
  assert.equal(checkState(check('a', 'blocker', false)), 'blocker')
  assert.equal(checkState(check('a', 'warning', false)), 'warning')
  assert.equal(checkState(check('a', 'manual', null)), 'manual')
})

test('every check id has its fix line and target; passing and unknown checks have none', () => {
  const ids = ['address', 'container', 'client_ip', 'container_client_ip', 'passkey', 'totp_fallback', 'dcr', 'client_tiers', 'approval_device', 'egress', 'edge']
  assert.deepEqual(Object.keys(READINESS_FIXES).sort(), [...ids].sort())
  assert.deepEqual(readinessFix(check('address', 'blocker', false)).target, { step: 'address' })
  assert.deepEqual(readinessFix(check('client_ip', 'blocker', false)).target, { step: 'proxy' })
  assert.deepEqual(readinessFix(check('container', 'blocker', false)).target, { row: MCP_ROW_IDS.diagnostics, advanced: true })
  assert.deepEqual(readinessFix(check('container_client_ip', 'blocker', false)).target, { row: 'mcp-diagnostics', advanced: true })
  assert.deepEqual(readinessFix(check('passkey', 'warning', false)).target, { row: 'mcp-row-enroll' })
  assert.deepEqual(readinessFix(check('totp_fallback', 'warning', false)).target, { row: 'mcp-row-totp' })
  assert.deepEqual(readinessFix(check('dcr', 'warning', false)).target, { row: 'mcp-row-dcr' })
  assert.deepEqual(readinessFix(check('client_tiers', 'warning', false)).target, { row: 'mcp-apps' })
  assert.deepEqual(readinessFix(check('approval_device', 'warning', false)).target, { row: 'mcp-row-devices' })
  assert.equal(readinessFix(check('approval_device', 'warning', false)).line, 'Register your iPhone as an approval device in the iOS app')
  assert.equal(readinessFix(check('egress', 'manual', null)).line, 'On the host run scripts/mcp_egress_firewall.sh --apply, then --check')
  assert.equal(readinessFix(check('egress', 'manual', null)).target, null)
  assert.equal(readinessFix(check('edge', 'manual', null)).target, null)
  assert.equal(readinessFix(check('address', 'blocker', true)), null)
  assert.equal(readinessFix(check('something_new', 'blocker', false)), null)
  assert.equal(readinessFix(null), null)
})

test('stepper steps and subtitle', () => {
  assert.deepEqual(PUBLIC_STEPS.map(s => s.name), ['Address', 'Proxy', 'Readiness', 'Confirm'])
  assert.equal(stepSubtitle('address'), 'Step 1 of 4 · Address')
  assert.equal(stepSubtitle('readiness'), 'Step 3 of 4 · Readiness')
  assert.equal(stepIndex('confirm'), 3)
  assert.equal(stepIndex('nope'), 0)
})

test('address step: prefilled only with a public (or declared public) address', () => {
  assert.equal(initialPublicAddress(publicPayload()), 'https://intellistock-mcp.example.net')
  assert.equal(initialPublicAddress(payload()), '')
  assert.equal(initialPublicAddress({ ...payload(), exposure: { declared: 'public' } }), 'https://prodhost.tail1234.ts.net:8443')
  assert.equal(initialPublicAddress(payload({ public_base: null })), '')
  assert.equal(publicAddressIssue(''), 'Enter the public address')
  assert.equal(publicAddressIssue('http://x.example.com'), 'Start with https://')
  assert.equal(publicAddressIssue('https://x.example.com/'), 'Host and port only, with no path, query or trailing slash')
  assert.equal(publicAddressIssue('https://X.example.com'), 'Use lowercase')
  assert.equal(publicAddressIssue('https://x.example.com:443'), 'Leave out the default port :443')
  assert.equal(publicAddressIssue('https://x.example.com'), '')
  assert.equal(addressIsNew('https://new.example.com', publicPayload()), true)
  assert.equal(addressIsNew('https://intellistock-mcp.example.net', publicPayload()), false)
  assert.equal(addressIsNew('https://new.example.com', payload({ public_base: null })), false)
})

test('suggested address only for a public DNS name', () => {
  assert.equal(suggestedPublicBase('app.example.com'), 'https://intellistock-mcp.example.com')
  assert.equal(suggestedPublicBase('intellistock.dash.pranav.dev'), 'https://intellistock-mcp.pranav.dev')
  assert.equal(suggestedPublicBase('example.com'), 'https://intellistock-mcp.example.com')
  for (const h of ['localhost', 'prodhost', '192.168.1.20', '[::1]', '::1', 'prodhost.tail1234.ts.net', 'nas.local', 'pi.lan', 'db.internal', 'x.home.arpa', '']) {
    assert.equal(isPublicDnsName(h), false, h)
    assert.equal(suggestedPublicBase(h), '', h)
  }
})

const GUIDES = {
  public_base: 'https://intellistock-mcp.example.net',
  guides: [
    { key: 'cloudflare', recommended: true, exposure: 'auto', client_ip_header: 'x-forwarded-for', trusted_proxies: ['172.31.250.1/32'] },
    { key: 'caddy', recommended: false, exposure: 'auto', client_ip_header: 'x-forwarded-for', trusted_proxies: ['172.31.250.1/32'] },
    { key: 'nginx', recommended: false, exposure: 'auto', client_ip_header: 'x-real-ip', trusted_proxies: ['172.31.250.1/32'] },
    { key: 'traefik', recommended: false, exposure: 'auto', client_ip_header: 'x-forwarded-for', trusted_proxies: [] },
    { key: 'tailscale_funnel', recommended: false, exposure: 'public', client_ip_header: 'x-forwarded-for', trusted_proxies: ['172.31.250.1/32'] },
    null,
  ],
}

test('proxy guides: the initial choice', () => {
  const guides = guideList(GUIDES)
  assert.equal(guides.length, 5)
  assert.deepEqual(guideList(null), [])
  assert.equal(initialGuideKey(publicPayload({ exposure: { client_ip_header: 'x-real-ip' } }), guides, ''), 'nginx')
  const funnel = publicPayload({ public_base: 'https://prodhost.tail1234.ts.net', exposure: { declared: 'public' } })
  assert.equal(initialGuideKey(funnel, guides, 'https://prodhost.tail1234.ts.net'), 'tailscale_funnel')
  assert.equal(initialGuideKey(publicPayload({ exposure: { declared: 'public' } }), guides, 'https://intellistock-mcp.example.net'), 'cloudflare')
  assert.equal(initialGuideKey(publicPayload(), guides, ''), 'cloudflare')
  assert.equal(initialGuideKey(publicPayload(), guides.filter(g => !g.recommended), ''), 'caddy')
  assert.equal(initialGuideKey(publicPayload(), [], ''), '')
})

test('trusted proxies: addresses or CIDR ranges, at most 20', () => {
  for (const ok of ['172.31.250.1', '172.31.250.1/32', '10.0.0.0/8', '0.0.0.0/0', '::1', 'fd00::/8', '2001:db8::1/128', '::ffff:10.0.0.1', 'fe80:0:0:0:0:0:0:1']) {
    assert.equal(isProxyAddress(ok), true, ok)
  }
  for (const bad of ['172.31.250.256', '172.31.250.1/33', 'fd00::/129', 'proxy.local', '10.0.0.0/8/1', '1.2.3', ':::', '1::2::3', '']) {
    assert.equal(isProxyAddress(bad), false, bad)
  }
  assert.equal(trustedProxiesIssue('172.31.250.1/32, 10.0.0.0/8'), '')
  assert.equal(trustedProxiesIssue('  '), 'Enter the address your proxy connects from')
  assert.equal(trustedProxiesIssue('172.31.250.1/32 nope'), 'nope: an IP address or range, like 172.31.250.1/32')
  assert.equal(trustedProxiesIssue(Array.from({ length: 21 }, (_, i) => '10.0.0.' + i).join(',')), 'At most 20 addresses')
})

test('proxy save body: only the changed fields; exposure only when it differs from the declared one', () => {
  const s = publicPayload()
  const same = { public_base: 'https://intellistock-mcp.example.net', trusted_proxies: '172.31.250.1', client_ip_header: 'x-forwarded-for', exposure: 'auto' }
  assert.deepEqual(proxySaveChanges(s, same), {})
  assert.deepEqual(proxySaveChanges(s, { ...same, client_ip_header: 'x-real-ip' }), { client_ip_header: 'x-real-ip' })
  assert.deepEqual(proxySaveChanges(s, { ...same, trusted_proxies: '10.0.0.0/8\n172.31.250.1/32' }), { trusted_proxies: ['10.0.0.0/8', '172.31.250.1/32'] })
  assert.deepEqual(proxySaveChanges(s, { ...same, exposure: 'public' }), { exposure: 'public' })
  assert.deepEqual(proxySaveChanges(s, { ...same, public_base: 'https://new.example.com' }), { public_base: 'https://new.example.com' })
  assert.deepEqual(proxySaveChanges(s, { ...same, public_base: '' }), {}, 'never clears the address')
  const unset = publicPayload({ exposure: { trusted_proxies: [], client_ip_header: null, declared: 'public' } })
  assert.deepEqual(proxySaveChanges(unset, same), { trusted_proxies: ['172.31.250.1'], client_ip_header: 'x-forwarded-for', exposure: 'auto' })
  assert.deepEqual(proxySaveDialog({ public_base: 'https://x.example.com' }), { title: 'Save public access settings', description: 'The MCP server restarts with the new address (about 10 s)' })
  assert.equal(proxySaveDialog({ trusted_proxies: [] }).description, 'The MCP server takes the new settings within a few seconds')
})

test('Tailscale Funnel needs the .ts.net address', () => {
  assert.equal(funnelWarning('tailscale_funnel', 'https://mcp.example.com'), "Tailscale Funnel serves only this machine's .ts.net name. Go back and use it as the address")
  assert.equal(funnelWarning('tailscale_funnel', 'https://prodhost.tail1234.ts.net'), '')
  assert.equal(funnelWarning('cloudflare', 'https://mcp.example.com'), '')
})

test('proxy, passkey and confirm summary lines', () => {
  assert.equal(proxyLine({ client_ip_header: 'x-forwarded-for', trusted_proxies: ['172.31.250.1/32', '10.0.0.0/8'] }), 'x-forwarded-for from 172.31.250.1/32, 10.0.0.0/8')
  assert.equal(proxyLine({ client_ip_header: 'none', trusted_proxies: ['172.31.250.1/32'] }), '')
  assert.deepEqual(proxyRowLine(publicPayload()), { text: 'x-forwarded-for from 172.31.250.1/32', tone: '' })
  assert.deepEqual(proxyRowLine(publicPayload({ exposure: { trusted_proxies: [] } })), { text: 'Not set', tone: 'warn' })
  assert.deepEqual(passkeyRowLine(publicPayload({ status: { passkeys_by_rp_id: { 'intellistock-mcp.example.net': 2 } } })), { text: '2 passkeys for intellistock-mcp.example.net', tone: '' })
  assert.deepEqual(passkeyRowLine(publicPayload({ status: { passkeys_by_rp_id: { 'intellistock-mcp.example.net': 1 } } })), { text: '1 passkey for intellistock-mcp.example.net', tone: '' })
  assert.deepEqual(passkeyRowLine(publicPayload({ status: { passkeys_by_rp_id: { 'prodhost.tail1234.ts.net': 1 } } })), { text: 'None for intellistock-mcp.example.net yet. Enrol yourself on the new address', tone: 'warn' })
  assert.deepEqual(confirmSummary(publicPayload()), [
    { label: 'Address', value: 'https://intellistock-mcp.example.net', mono: true },
    { label: 'Passkey host', value: 'intellistock-mcp.example.net', mono: true },
    { label: 'Proxy', value: 'x-forwarded-for from 172.31.250.1/32', mono: false },
  ])
})

test('a confirm refused for readiness goes back to the checklist', () => {
  const r = { exposure: 'public', ready: false, checks: [] }
  assert.deepEqual(confirmRefusal({ status: 409, body: { detail: 'A blocker fails', public_readiness: r } }), { detail: 'A blocker fails', readiness: r })
  assert.equal(confirmRefusal({ status: 409, body: { detail: 'Changed elsewhere', code: 'conflict' } }), null)
  assert.equal(confirmRefusal({ status: 403, body: { code: 'password_incorrect' } }), null)
})

// ── Access tiers ─────────────────────────────────────────────────────────────

test('tier labels, ranks and descriptions', () => {
  assert.deepEqual(['read', 'paper', 'full'].map(tierLabel), ['Read only', 'Paper trading', 'Full access'])
  assert.deepEqual(['read', 'paper', 'full', 'x'].map(tierRank), [0, 1, 2, -1])
  assert.equal(tierLabel('x'), '')
  assert.equal(TIER_DESCRIPTIONS.full, 'Everything, including real money')
})

test('Jarvis is the built-in client or the registry entry with its client id', () => {
  const s = publicPayload({ exposure: { jarvis_tier: 'paper' } })
  assert.equal(isJarvisClient({ client_id: 'jarvis', builtin: true }, s), true)
  assert.equal(isJarvisClient({ client_id: 'jarvis' }, s), true)
  assert.equal(isJarvisClient({ client_id: 'claude-code' }, s), false)
  assert.equal(clientTier({ client_id: 'jarvis', tier: 'full' }, s), 'paper')
  assert.equal(clientTier({ client_id: 'claude-code', tier: 'read' }, s), 'read')
  assert.equal(clientTier({ client_id: 'old-app' }, s), '')
})

test('tier change: raising needs the password, lowering does not, Jarvis always does', () => {
  const s = publicPayload()
  const app = { client_id: 'claude-ai', name: 'Claude', tier: 'paper' }
  assert.equal(tierChange(app, s, 'paper'), null)
  assert.equal(tierChange(app, s, 'bogus'), null)
  assert.deepEqual(tierChange(app, s, 'full'), { jarvis: false, raise: true, needsPassword: true, body: { tier: 'full' } })
  assert.deepEqual(tierChange(app, s, 'read'), { jarvis: false, raise: false, needsPassword: false, body: { tier: 'read' } })
  const jarvis = { client_id: 'jarvis', name: 'Jarvis', tier: 'full' }
  assert.deepEqual(tierChange(jarvis, s, 'read'), { jarvis: true, raise: false, needsPassword: true, body: { jarvis_tier: 'read' } })
  assert.deepEqual(tierDialog(app, 'full'), { title: 'Give Claude Full access?', description: 'Everything, including real money' })
})

// ── Recent sign-ins ──────────────────────────────────────────────────────────

const EVENTS = [
  { at: '2026-12-02T16:40:00Z', event: 'login_ok', username: 'pranav', client_id: 'claude-ai', ip: '203.0.113.9', session_id: 'abcdef012345', known_device: true },
  { at: '2026-12-02T16:58:00Z', event: 'login_failed', username: 'pranav', ip: '198.51.100.7', via: 'login' },
  { at: '2026-12-02T16:59:00Z', event: 'lockout', scope: 'ip' },
  { at: 'not a time', event: 'enrolled', username: 'pranav' },
]

test('recent sign-ins: labels, tones, newest first', () => {
  assert.deepEqual(Object.keys(AUTH_EVENT_LABELS).map(k => authEventLabel({ event: k })), [
    'Signed in', 'Wrong password', 'Passkey failed', 'Wrong code', 'Locked out', 'New session', 'Enrolled',
    'Session ended: token reused', 'Session ended',
  ])
  assert.equal(authEventLabel({ event: 'brand_new_thing' }), 'Brand new thing')
  assert.deepEqual(['login_failed', 'passkey_failed', 'totp_failed', 'refresh_reuse_revoked'].map(e => authEventTone({ event: e })), ['error', 'error', 'error', 'error'])
  assert.equal(authEventTone({ event: 'lockout' }), 'warn')
  assert.equal(authEventTone({ event: 'login_ok' }), '')
  const s = publicPayload({ status: { recent_auth: EVENTS } })
  assert.deepEqual(recentAuth(s).map(e => e.event), ['lockout', 'login_failed', 'login_ok', 'enrolled'])
  assert.deepEqual(recentAuth(payload()), [])
})

test('recent sign-in helper line', () => {
  assert.equal(authEventHelper(EVENTS[0], NOW), 'claude-ai · 203.0.113.9 · 20 min ago · known device')
  assert.equal(authEventHelper(EVENTS[1], NOW), 'login · 198.51.100.7 · 2 min ago')
  assert.equal(authEventHelper(EVENTS[2], NOW), '1 min ago')
  assert.equal(authEventHelper({}, NOW), '')
})

test('recent sign-ins row: failures in the last hour, else the newest event', () => {
  assert.deepEqual(recentSignInsLine(publicPayload({ status: { failures_last_hour: 3, recent_auth: EVENTS } }), NOW), { text: '3 failed sign-ins in the last hour', tone: 'warn' })
  assert.deepEqual(recentSignInsLine(publicPayload({ status: { failures_last_hour: 1 } }), NOW), { text: '1 failed sign-in in the last hour', tone: 'warn' })
  assert.deepEqual(recentSignInsLine(publicPayload({ status: { failures_last_hour: 0, recent_auth: EVENTS } }), NOW), { text: 'Last: Locked out 1 min ago', tone: '' })
  assert.deepEqual(recentSignInsLine(publicPayload({ status: { failures_last_hour: null, recent_auth: [] } }), NOW), { text: 'None yet', tone: '' })
})

test('an event names an active session by id prefix', () => {
  const sessions = [{ id: 'abcdef0123456789abcdef', client_id: 'claude-ai' }, { id: '0000aaaa11112222' }]
  assert.equal(sessionForEvent(EVENTS[0], sessions), sessions[0])
  assert.equal(sessionForEvent({ session_id: 'ABCDEF012345' }, sessions), sessions[0])
  assert.equal(sessionForEvent({ session_id: 'abc' }, sessions), null)
  assert.equal(sessionForEvent({ session_id: 'ffffffffffff' }, sessions), null)
  assert.equal(sessionForEvent({}, sessions), null)
  assert.equal(sessionForEvent(EVENTS[0], null), null)
})

// ── Session lifetime, code fallback, lockouts, enrolment ─────────────────────

test('session lifetime: defaults, line, choices, check and body', () => {
  assert.deepEqual(sessionLifetime({}), { idle: 14, max: 30 })
  assert.deepEqual(sessionLifetime({ session_idle_days: 7, session_max_days: 90 }), { idle: 7, max: 90 })
  assert.equal(sessionLifetimeLine({}), 'Ends after 14 days unused, or 30 days after sign-in')
  assert.equal(sessionLifetimeLine({ session_idle_days: 1, session_max_days: 1 }), 'Ends after 1 day unused, or 1 day after sign-in')
  assert.deepEqual(SESSION_IDLE_DAYS, [1, 3, 7, 14, 30, 60, 90])
  assert.deepEqual(SESSION_MAX_DAYS, [1, 7, 14, 30, 60, 90])
  assert.deepEqual(lifetimeChoices(SESSION_MAX_DAYS, 21), [1, 7, 14, 21, 30, 60, 90])
  assert.deepEqual(lifetimeChoices(SESSION_MAX_DAYS, 30), SESSION_MAX_DAYS)
  assert.equal(sessionLifetimeIssue(30, 14), "The unused limit can't be longer than the lifetime")
  assert.equal(sessionLifetimeIssue(14, 14), '')
  assert.deepEqual(sessionLifetimeChanges({}, 14, 30), {})
  assert.deepEqual(sessionLifetimeChanges({}, 7, 30), { session_idle_days: 7 })
  assert.deepEqual(sessionLifetimeChanges({ session_idle_days: 7 }, 7, 60), { session_max_days: 60 })
})

test('authenticator code fallback: line and dialog', () => {
  assert.deepEqual(totpFallbackLine(false), { text: 'Off: only a passkey signs in on the public address', tone: '' })
  assert.deepEqual(totpFallbackLine(true), { text: 'On: a 6-digit code also signs in from the internet', tone: 'warn' })
  assert.deepEqual(totpFallbackDialog(true, 'pending'), { title: 'Turn on authenticator code fallback', description: 'A 6-digit code can then stand in for a passkey on the public address' })
  assert.deepEqual(totpFallbackDialog(false, 'live'), { title: 'Turn off authenticator code fallback', description: 'Only a passkey signs in. Public sign-in pauses until you confirm again' })
})

test('address and network lockouts; clearing one clears all', () => {
  assert.equal(lockoutLabel({ scope: 'ip', username: null, address: '203.0.113.9' }), 'Address 203.0.113.9')
  assert.equal(lockoutLabel({ scope: 'net', username: null, address: '203.0.113.0/24' }), 'Network 203.0.113.0/24')
  assert.deepEqual(clearLockoutBody({ scope: 'ip', username: null, address: '203.0.113.9' }, 'pw'), { username: null, password: 'pw' })
  assert.deepEqual(clearLockoutBody({ scope: 'net', username: 'pranav', address: '203.0.113.0/24' }, 'pw'), { username: null, password: 'pw' })
  assert.equal(lockoutClearsAll({ scope: 'user', username: 'pranav' }), false)
  assert.equal(lockoutClearsAll({ scope: 'ip', address: '203.0.113.9' }), true)
  assert.equal(lockoutClearsAll(null), true)
})

test('on a public address an enrolment link is only for yourself', () => {
  assert.equal(enrollOwnOnly(publicPayload()), true)
  assert.equal(enrollOwnOnly(publicPayload({ exposure: { in_force: 'private' } })), false)
  assert.equal(enrollOwnOnly(payload()), false)
})

test('a cloud app card says public sign-in is not confirmed while it waits', () => {
  const chatgpt = { key: 'chatgpt', needs_public: true, available: true, connected: false }
  assert.equal(presetBadge(chatgpt, publicPayload()), 'Public sign-in not confirmed')
  assert.equal(presetBadge(chatgpt, publicPayload({ exposure: { public_confirmed: true } })), '')
  assert.equal(presetBadge(chatgpt, publicPayload({ exposure: { in_force: 'private' } })), '')
  assert.equal(presetBadge(chatgpt), '')
  assert.equal(presetBadge({ ...chatgpt, connected: true }, publicPayload()), 'Connected')
  assert.equal(presetBadge({ ...chatgpt, available: false }, publicPayload()), 'Needs a public address')
  assert.equal(presetBadge({ key: 'claude-code', needs_public: false, available: true }, publicPayload()), '')
})

test('after saving public access, re-reading stops once it runs and is ready, or after the window', () => {
  const at = (over, ready) => publicPayload({
    updated_at: '2026-12-02T17:00:00Z',
    status: { last_report_at: '2026-12-02T17:00:03Z', ...over },
    readiness: { exposure: 'public', ready, checks: [] },
  })
  assert.equal(pollFinished(at({ settings_applied: true }, true), { readiness: true }, 2000), true)
  assert.equal(pollFinished(at({ settings_applied: true }, false), { readiness: true }, 2000), false)
  assert.equal(pollFinished(at({ settings_applied: false }, true), { readiness: true }, 2000), false)
  assert.equal(pollFinished(at({ settings_applied: true }, false), { readiness: true }, POLL_WINDOW_MS), true)
  assert.equal(pollFinished({ ...at({ settings_applied: true }, false), exposure: { in_force: 'private' } }, { readiness: true }, 2000), true)
})
