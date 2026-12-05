// The "reveal stored credentials" flow of the Edit brokerage dialog
// (views/BrokeragesView.vue, components/BrokerageCredentialReveal.vue):
// POST /brokerages/{id}/reveal-credentials with the operator's own password,
// once, then the key ID and secret shown read-only until they hide again.
//
// Security rules this module owns, so they are tested without a browser:
// - The revealed values live only in the state object the view hands in (its
//   own component state). Nothing here writes a store, localStorage or the
//   form the Save button submits, so a revealed secret is never sent as a new one.
// - The password is cleared from that state after every attempt.
// - hide() wipes everything and drops any answer still in flight, so a reply
//   that lands after the dialog closed (or after another account was opened)
//   shows nothing. The view calls it on close, on tab hide and on unmount; a
//   timer calls it REVEAL_HIDE_AFTER_MS after a reveal.

/** Revealed values hide again this long after they appear. */
export const REVEAL_HIDE_AFTER_MS = 30_000
/** "Copied" reads this long on a Copy button. */
export const COPIED_FOR_MS = 1500

/** The two credentials a reveal shows, in the response's names. */
export const REVEAL_FIELDS = ['keyId', 'secret']

/** A state object with nothing revealed and no prompt open. */
export function emptyRevealState() {
  return {
    prompt: '',          // '' or the field whose eye opened the password prompt ('keyId' | 'secret')
    password: '',        // the prompt's input; cleared after every attempt
    busy: false,
    error: '',
    values: null,        // { keyId, secret, encryptedAtRest } while revealed
    brokerageId: null,   // whose values these are
    copy: '',            // '' | 'keyId:copied' | 'secret:failed' ...
  }
}

/** The request: POST, the password in the JSON body (never the URL), no caching. */
export function revealRequest(apiBase, brokerageId, password, headers = {}) {
  return {
    url: `${apiBase}/brokerages/${encodeURIComponent(brokerageId)}/reveal-credentials`,
    init: {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
      cache: 'no-store',
    },
  }
}

/** One line for a refused reveal. 403 is deliberately the same words whatever was wrong. */
export function revealErrorMessage(status, detail) {
  if (status === 403) return 'Password check failed.'
  if (status === 429) return 'Too many attempts. Try again in a few minutes.'
  if (status === 401) return 'Your session has expired. Sign in again.'
  if (status === 404) return 'This brokerage account no longer exists.'
  if ((status === 400 || status === 409) && typeof detail === 'string' && detail) return detail
  return `Could not reveal the stored credentials (HTTP ${status}).`
}

/** The two values and the at-rest flag from a 200 body; nothing else is kept. */
export function parseRevealed(body) {
  return {
    keyId: typeof body?.key_id === 'string' ? body.key_id : '',
    secret: typeof body?.secret === 'string' ? body.secret : '',
    encryptedAtRest: body?.encrypted_at_rest !== false,
  }
}

/**
 * The flow over a state object (a Vue reactive() in the view, a plain object
 * in tests). fetchImpl, headers() and the timers are injected.
 */
export function createRevealController(state, {
  apiBase,
  headers = () => ({}),
  fetchImpl = (...args) => globalThis.fetch(...args),
  clipboard = () => globalThis.navigator?.clipboard,
  hideAfterMs = REVEAL_HIDE_AFTER_MS,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = id => clearTimeout(id),
} = {}) {
  let generation = 0
  let hideTimer = null
  let copyTimer = null

  function stopTimers() {
    if (hideTimer !== null) { clearTimer(hideTimer); hideTimer = null }
    if (copyTimer !== null) { clearTimer(copyTimer); copyTimer = null }
  }

  /** Wipe the values, the password and the prompt; ignore any reply still on its way. */
  function hide() {
    generation += 1
    stopTimers()
    Object.assign(state, emptyRevealState())
  }

  /** An eye button: hides what is shown, else opens (or closes) the prompt under that field. */
  function toggle(field) {
    if (state.values) { hide(); return }
    state.error = ''
    state.password = ''
    state.prompt = state.prompt === field ? '' : field
  }

  /** One POST with the typed password. Resolves true when the values are shown. */
  async function submit(brokerageId) {
    const password = state.password
    if (!password || state.busy || !brokerageId) return false
    const mine = ++generation
    state.busy = true
    state.error = ''
    try {
      const { url, init } = revealRequest(apiBase, brokerageId, password, headers())
      const res = await fetchImpl(url, init)
      const body = await res.json().catch(() => null)
      if (mine !== generation) return false
      if (!res.ok) {
        state.error = revealErrorMessage(res.status, body?.detail)
        return false
      }
      state.values = parseRevealed(body)
      state.brokerageId = brokerageId
      state.prompt = ''
      stopTimers()
      hideTimer = setTimer(hide, hideAfterMs)
      return true
    } catch {
      if (mine === generation) state.error = 'Network error. The stored credentials were not revealed.'
      return false
    } finally {
      if (mine === generation) {
        state.busy = false
        state.password = ''
      }
    }
  }

  /** Copy one revealed value; the button reads "Copied" (or "Copy failed") briefly. */
  async function copy(field) {
    const value = state.values?.[field]
    if (!value) return false
    const mine = generation
    let ok = true
    try {
      await clipboard().writeText(value)
    } catch {
      ok = false
    }
    if (mine !== generation) return false
    state.copy = `${field}:${ok ? 'copied' : 'failed'}`
    if (copyTimer !== null) clearTimer(copyTimer)
    copyTimer = setTimer(() => { copyTimer = null; state.copy = '' }, COPIED_FOR_MS)
    return ok
  }

  return { hide, toggle, submit, copy }
}

/** What a field's Copy button reads. */
export function copyLabel(state, field) {
  if (state.copy === `${field}:copied`) return 'Copied'
  if (state.copy === `${field}:failed`) return 'Copy failed'
  return 'Copy'
}
