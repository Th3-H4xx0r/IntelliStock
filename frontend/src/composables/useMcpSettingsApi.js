// Requests for the MCP (Jarvis) settings row (components/mcp/McpSettingsCard.vue)
// and its clients (components/mcp/McpClientsSection.vue).
// Every call returns { ok, status, body, retryAfter } (status 0 when the server
// can't be reached; retryAfter is the Retry-After header, for a 429) so the
// card can tell a wrong password (403) from a rate limit (429) or a rejected
// value (400). Bodies that carry the password are sent and dropped: nothing
// here logs, stores or retries a request.

import { getToken } from '../utils/auth.js'
import { API_BASE } from './useStockApi.js'

async function request(method, path, body) {
  const token = getToken()
  const headers = token ? { Authorization: `Bearer ${token}` } : {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let res
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    return { ok: false, status: 0, body: null, retryAfter: null }
  }
  let data = null
  try { data = await res.json() } catch { /* empty (204) or not JSON */ }
  const retryAfter = res.headers?.get?.('Retry-After') ?? null
  return { ok: res.ok, status: res.status, body: data, retryAfter }
}

/** GET /mcp/settings → the settings, their sources, status, sessions, lockouts and recent commands. */
export function getMcpSettings() {
  return request('GET', '/mcp/settings')
}

/**
 * PUT /mcp/settings with only the fields being changed, plus `password` when
 * it turns MCP on, turns on dcr_enabled, or changes the address, port, client
 * id or extra hosts.
 */
export function putMcpSettings(body) {
  return request('PUT', '/mcp/settings', body)
}

/** POST /mcp/settings/clients with { name, client_id, redirect_uris, password } → 201 + the settings. */
export function createMcpClient(body) {
  return request('POST', '/mcp/settings/clients', body)
}

/**
 * PUT /mcp/settings/clients/{client_id} with any of { name, redirect_uris,
 * enabled }, plus `password` unless the only change is enabled: false → the settings.
 */
export function updateMcpClient(clientId, body) {
  return request('PUT', `/mcp/settings/clients/${encodeURIComponent(clientId)}`, body)
}

/** DELETE /mcp/settings/clients/{client_id} → the settings. Its sessions end. No password. */
export function deleteMcpClient(clientId) {
  return request('DELETE', `/mcp/settings/clients/${encodeURIComponent(clientId)}`)
}

/** POST /mcp/settings/enrollment-link → 201 { link, username, expires_at }. Show the link once. */
export function createEnrollmentLink(username, password) {
  return request('POST', '/mcp/settings/enrollment-link', { username, password })
}

/** POST /mcp/settings/sessions/revoke with { session_id } or { all: true } → 202 { command }. */
export function revokeMcpSessions(body) {
  return request('POST', '/mcp/settings/sessions/revoke', body)
}

/** POST /mcp/settings/lockouts/clear with { username | null, password } → 202 { command }. */
export function clearMcpLockouts(body) {
  return request('POST', '/mcp/settings/lockouts/clear', body)
}

/** GET /mcp/approval-devices → { devices: [{ device_id, name, created_at, active_at }] } */
export function listApprovalDevices() {
  return request('GET', '/mcp/approval-devices')
}

/** DELETE /mcp/approval-devices/{device_id} → 204 */
export function removeApprovalDevice(deviceId) {
  return request('DELETE', `/mcp/approval-devices/${encodeURIComponent(deviceId)}`)
}
