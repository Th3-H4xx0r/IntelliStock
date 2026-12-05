# IntelliStock MCP — interface contract

Companion to 2026-11-19-intellistock-mcp-server-design.md. This file pins the wire
contract between the three builds so they can be implemented in parallel:
(C) API gate in backend/api, (D) MCP server in backend/mcp_server, (E) iOS approvals.
If a build needs to change anything here, change this file in the same PR.

## 1. Route policy annotation (C defines, D reads from the schema)

Every route decorator in backend/api/main.py (and every APIRouter route) carries:

    operation_id="<snake_case, <= 64 chars, unique>"
    openapi_extra={"x-mcp": {...}}

x-mcp object:

| key    | type                                                | required |
|--------|-----------------------------------------------------|----------|
| class  | "read" \| "write" \| "money" \| "irreversible" \| "never" | yes |
| tool   | string, snake_case, <= 64 chars — direct MCP tool name | no   |
| target | {"instance": "<path-param-or-body-field>"} or {"brokerage": "<...>"} or {"strategy": "<...>"} | money routes: yes |
| cost   | true                                                | no       |

Python helper (C, backend/mcp_policy.py): mcp_policy(cls, *, tool=None, target=None,
cost=False) -> dict returns {"x-mcp": {...}} for openapi_extra, validating values.

The class of every route is in C's plan (docs/superpowers/plans/2026-11-19-mcp-api-gate.md,
Appendix A). One ruling there changes what D sees: POST /learning/control is
"irreversible" with cost: true, not "write". It can switch self-learning to autonomous
live trading and start LLM spend, so every MCP call to it waits for approval.
POST /nexus/control is "irreversible" with cost: true for the same reason POST
/nexus/rebuild is: its force_bootstrap_rebuild and historical_start_date fields
reset the Graph Nexus bootstrap state. A route that takes several actions has the
class of its worst one.

## 2. MCP listener and principal (C provides, D uses)

- The api process serves the same FastAPI app on two listeners:
  - :8011 (API_PORT) — public, behind Traefik, unchanged.
  - :8012 (MCP_API_PORT) — MCP only. proxy_headers=False.
- A request is the MCP principal only if ALL hold:
  - it arrived on the :8012 listener (scope["server"][1] == MCP_API_PORT);
  - its raw socket peer IP is inside MCP_ALLOWED_CIDR (default 172.31.250.10/32, the
    mcp container's pinned address on the compose network mcp_net, subnet
    172.31.250.0/24; mcp_net's host gateway 172.31.250.1 is outside it);
  - Authorization: Bearer <MCP_SERVICE_TOKEN> (hmac.compare_digest; token >= 32 bytes);
  - X-MCP-Acting-User names an existing user id;
  - MCP is on: the switch saved in the app's MCP settings (McpSettings, §8), or
    MCP_ENABLED until one is saved (default false). Settings that cannot be read
    count as off.
- Any request on :8012 that fails these → 401. The service token on :8011 → 401.
  On :8012 the body is {"detail": "mcp: unauthenticated"}; on :8011 the service token
  gets the same 401 as a bad JWT.
- The :8012 listener binds IPv4 only (0.0.0.0). The peer check reads the raw socket
  peer and refuses an IPv4-mapped IPv6 address (::ffff:172.31.250.10), which a
  dual-stack bind would hand it. The listener runs only while MCP is on (above; a
  supervisor starts and stops it within about a second of a change, no restart),
  MCP_SERVICE_TOKEN is at least 32 bytes and MCP_ALLOWED_CIDR parses with a prefix
  length above 0 (0.0.0.0/0 and ::/0 leave the listener off). MCP_API_PORT
  must differ from API_PORT: when they are equal, the API logs one ERROR naming both
  ports and starts the public listener alone, and the gate treats every request on
  that port as public (the service token there gets the bad-JWT 401). :8012 runs with lifespan off (startup hooks run once, on
  :8011), sends no Server header, serves no websockets (ws "none"), and stops when the
  public listener stops.
- Principal dict returned by get_current_user for MCP requests:
  {"id": <user id>, "username": <username>, "via": "mcp", "client": <X-MCP-Client or "jarvis">}
  Human principals are unchanged ({"id", "username"}; no "via" key).
- Request headers D sends on every call:
  Authorization, X-MCP-Acting-User, X-MCP-Client: <the signed-in client's id, 1-64 of
  A-Z a-z 0-9 . _ - ("jarvis" for a call made outside a signed-in request)>, X-MCP-Correlation-Id: <uuid4>,
  and Idempotency-Key: <1..128 chars [A-Za-z0-9._:-]> on every non-read call.

## 3. Gate responses (C produces, D consumes)

For the MCP principal only:

| condition | status | body |
|---|---|---|
| route class never, or no x-mcp | 403 | {"detail": "mcp: operation not available"} |
| needs approval | 202 | {"pending_approval": {"id": str, "summary": str, "money_state": "live"\|"unknown"\|"protected"\|"irreversible", "expires_at": ISO-8601 UTC}} |
| non-read call without Idempotency-Key | 428 | {"detail": "mcp: Idempotency-Key required"} |
| same Idempotency-Key, different request | 409 | {"detail": "mcp: Idempotency-Key reused with a different request"} |
| cap exceeded | 429 | {"detail": str, "retry_after_s": int} (also Retry-After header) |
| body over MCP_MAX_BODY_BYTES | 413 | {"detail": "mcp: request body too large"} |
| non-empty body not sent as application/json, or not JSON | 415 | {"detail": "mcp: JSON body required"} |
| JSON the gate cannot hash (a lone surrogate), nested deeper than 64, or with a number too large for a float (1e400) | 415 | {"detail": "mcp: request body must be JSON the gate can process"} |
| same Idempotency-Key while the first call still runs | 409 | {"detail": "mcp: Idempotency-Key request still in progress"} |
| otherwise | route's own response | |

A repeated Idempotency-Key with the identical request returns the stored status and
body, with header X-MCP-Idempotent-Replay: true. A key is scoped to the client and
the acting user: the same key from another user is another key.

Additions from build C:
- Order of checks: service auth (401), route class (403), body (413, 415), then for
  non-read calls the Idempotency-Key (428, a replay, 409), then caps (429), then the
  approval hold (202). The route runs last.
- The 415 is stricter than FastAPI. On :8012 a missing Content-Type, or
  application/*+json, is refused even where FastAPI would parse the body, and so are
  NaN and Infinity. D always sends application/json.
- Every response the route completes is stored under its key, 4xx and 5xx included,
  and so is a held call's 202. The gate's own refusals (401, 403, 413, 415, 428, 409
  and 429) are not stored, so a retry after one is checked again. A call whose route
  raises keeps its key, whether or not a response byte went out: the route may have
  acted (an order placed) before it raised, so the gate stores a 500
  {"detail": "mcp: the call failed after it started; its effect is unknown. Check the
  state before retrying with a new Idempotency-Key"} and a retry of the key replays
  that instead of running the route again. D must read the state before it retries
  such a call under a new key. Only a call that fails before the route ran and before
  an approval was stored releases the key, so a retry runs. A stored body over
  1048576 bytes is not kept; its replay is the stored status with
  {"detail": "mcp: original response too large to replay"} and the replay header.
- A route's response of status 500 goes to the MCP principal (and into its
  idempotency record, and out of an approved replay) with the body
  {"detail": "mcp: internal error"}: the route's own detail is usually an exception
  string, free text that D's redaction by key name cannot clean. Other statuses,
  4xx and 503 included, keep the route's body.
- 429 details: "mcp: call rate cap reached", "mcp: write rate cap reached",
  "mcp: a backtest is already running (one at a time)", "mcp: daily cost-route cap
  reached" and "mcp: daily approval-request cap reached" (retry_after_s runs to the
  next UTC midnight). When the day's count cannot be read, the call is refused with
  "mcp: daily cost-route count unavailable" or "mcp: daily approval-request count
  unavailable" and retry_after_s 60.
- The backtest slot (MCP_CAP_CONCURRENT_BACKTESTS, create_backtest only) counts every
  backtest queued or running: BacktestProgress rows with status running, queued,
  pending or paused*, and BacktestInstances rows with status pending, starting or
  running. A granted start also holds the slot in memory until its call returns, for
  at most BACKTEST_HOLD_S = 300 s. A count that cannot be read is a 429.

## 4. Internal endpoints (C provides on :8012 only; MCP principal NOT required —
service token + CIDR + listener are; acting user header optional)

- GET /internal/mcp/openapi.json → 200 OpenAPI 3 JSON containing only operations whose
  x-mcp class != "never", each keeping its x-mcp object. Top-level
  "x-mcp-schema-hash": sha256 hex of json.dumps({"paths": paths, "components":
  components or {}}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
  .encode("utf-8") — paths AND components, so a body/response model change is seen.
  An operation whose route sets no summary carries its docstring's first sentence as
  "summary" (not FastAPI's title-cased function name); its "description" is the
  docstring up to a form feed (\f), so developer notes after one stay out. A direct
  tool's description is that description, led by the summary when the description
  does not open with it. Every argument of a direct tool carries a "description"
  (Path/Query/Field), enforced by backend/tests/test_mcp_tool_descriptions.py.
- POST /internal/mcp/verify-password {"username": str, "password": str}
  → 200 {"user_id": str, "username": str} | 401 {"detail": "invalid credentials"} |
  429 {"detail": str, "retry_after_s": int}. Uses verify_password + the login limiter
  keyed (username, "mcp"). An optional "trusted_device": true (the MCP server saw its
  known-device cookie for that username, §10) keys it (username, "mcp-device") instead.
- POST /internal/mcp/audit-event {"kind": "auth", "event": str, "detail": object}
  → 204. event in: login_ok, login_failed, passkey_failed, totp_failed, lockout,
  refresh_reuse_revoked, session_revoked, enrolled, disabled, enabled, session_started.
  The API relays refresh_reuse_revoked, lockout, disabled, enrolled and session_started to
  Discord through its notification path, in the locked categories mcp_security and
  mcp_session (§10); the MCP container has no webhook of its own. session_started also
  pushes to the user's iPhones (category "MCP_SESSION", data {"session_id": <12 hex>}).
- GET /health (public, existing) gains "mcp_schema_hash": <same hash> — D polls it every
  60 s and refetches the schema when it changes. On :8012, /health and /internal/mcp/*
  need only the service token + CIDR + listener (no X-MCP-Acting-User); every other
  route on :8012 needs the full MCP principal.
- With MCP off the :8012 listener is not running, so nothing answers there;
  a request that reaches the gate on that port anyway, /health and /internal/mcp/*
  included, answers 401 {"detail": "mcp: unauthenticated"}. The /internal/mcp/* routes
  answer the same 401 on :8011.
- verify-password: the limiter is keyed (username, "mcp") only, with no per-IP
  bucket. Every MCP login arrives from the one MCP server, so a shared bucket would
  let a spray of made-up names lock the operator out. The 429 detail is
  "mcp: too many attempts", with a Retry-After header. A body without string username
  and password fields is FastAPI's 422.
- audit-event: 400 when kind is not "auth", the event is not in the list, or detail is
  not an object. session_revoked may carry {"count": int} and no session id. The
  Discord relay's summary is cut to 1900 characters (Discord refuses a message over
  2000); the McpAudit row keeps up to 2000.

## 5. Approvals (C provides; E is the human client; D reads status)

Public listener, human JWT (get_current_user, "via" absent):
- GET /mcp/approvals?status=pending|all&limit=50 → {"approvals": [Approval]}
- GET /mcp/approvals/{id} → Approval
- POST /mcp/approvals/{id}/decision
  body {"decision": "approve"|"deny", "body_sha256": str, "ts": int (unix seconds),
        "device_id": str, "signature": base64(DER ECDSA P-256 SHA-256)}
  → 200 Approval (after execution when approved) | 400 bad input | 403 bad signature /
  unknown or not-yet-active device / MCP principal | 409 not pending (already decided,
  expired, executed) | 410 expired.
  Signed message bytes: UTF-8 of f"{id}|{body_sha256}|{decision}|{ts}". |now - ts| <= 60.
  404 {"detail": "approval not found"} for an unknown, malformed or foreign id, on GET
  /mcp/approvals/{id} and on the decision alike: only the user an approval was created
  for can see or decide it. The 400 includes a body_sha256 that is not the approval's.
  409 {"detail": "mcp: disabled"} when MCP is off: an approve runs nothing, and
  the approval ends "failed" with result {"error": "mcp disabled"} and result_status
  null. A deny still works.
  Outcome of an approve: "executed" when the replayed route answers 2xx (swing's 202
  "uncertain" counts, and its body says so); "failed" for any other answer or a route
  that raises, with result_status recorded. Either is terminal; the call never runs
  again. An approval claimed for execution that has no result after
  MCP_APPROVAL_EXEC_STALE_S reads "failed", with result {"detail": "mcp: execution
  outcome unknown (the API restarted mid-execution); check orders"}.
  Before an approved money call is replayed, the money state of its target is
  resolved again. When it is now above the one the summary showed (protected <
  unknown < live: an instance relinked to a live account after the hold), nothing
  runs: the approval ends "failed" with result_status null and a result detail
  naming both states. The agent asks again and the human sees the true state.
  The summary of a call with no summary of its own lists its query and top-level
  body fields ("op: METHOD path [k=v, …]"), never a secret-named value.
  GET /mcp/approvals answers 400 for a status other than pending or all, and clamps
  limit to 1..200. DELETE /mcp/approval-devices/{device_id} answers 404
  {"detail": "device not found"} for an unknown, foreign or already revoked device.
- POST /mcp/approval-devices {"name": str, "public_key": base64(X9.62 uncompressed
  P-256 point, 65 bytes)} → 201 {"device_id": str, "active_at": ISO-8601 UTC (now+10 min)}
  Sends a Discord alert. GET /mcp/approval-devices → {"devices": [...]};
  DELETE /mcp/approval-devices/{device_id} → 204.
- Ids: approval ids and device ids match ^[A-Za-z0-9_-]{1,128}$ (uuid4().hex). Device
  object: {"device_id", "name", "created_at", "active_at"} (ISO-8601 UTC); GET returns
  {"devices": [Device]}.
- All /mcp/approvals/* and /mcp/approval-devices* routes are x-mcp class "never" except
  GET /mcp/approvals and GET /mcp/approvals/{id}, which are class "read" with tools
  list_pending_approvals and get_approval (MCP principal sees only approvals it created).

Approval object:
    {"id", "created_at", "expires_at", "status": "pending"|"approved"|"denied"|"expired"|
     "executed"|"failed", "summary", "money_state", "client", "method", "path",
     "query": object, "body": object|null, "body_sha256", "result_status": int|null,
     "result": object|null, "decided_at": str|null, "device_id": str|null}
"result" is stored raw (capped at 256 KB, with "truncated": true when cut); the API does
no redaction. D redacts every result — including approval results — before Jarvis sees
it. The human (E) sees results unredacted, as they would in the app.

body_sha256 = sha256 hex of canonical JSON of {"method", "path", "query", "body"}
(sort_keys, separators (",", ":"), ensure_ascii False).

Secrets at rest: when an approval reaches a terminal status (denied, expired, executed,
failed), its secret-named body fields become "[redacted]" in the stored row, and
body_sha256 is kept. A terminal Approval object therefore need not re-hash to its
body_sha256. A pending row is never altered, so while a decision is possible it always
re-hashes.

Push (C → APNs via apns_sender.send_to_user): category "MCP_APPROVAL",
title "An AI agent wants to act" (was "Jarvis wants to act" until 2026-12-02), body = summary,
data {"approval_id": id}.

Expiry: 15 minutes (MCP_APPROVAL_TTL_S=900). A background sweep or lazy check marks
pending → expired.

## 6. Tables (C, backend/db/schema.py registry)

McpApprovals, McpApprovalDevices, McpIdempotency (TTL 24 h), McpAudit (retention 365 d).
Field lists live in C's plan (docs/superpowers/plans/2026-11-19-mcp-api-gate.md,
Task 3); D and E only see them through the endpoints above. The API's startup hook
creates all four (registering a table does not create it). Additions to those lists:
- McpApprovals carries two internal fields, exec_claimed_at and exec_started_at.
  Approving sets exec_claimed_at in the same write as status "approved", and the
  replay's one execution is a compare-and-swap on exec_started_at being null. Neither
  field is in the Approval object.
- McpAudit.status 499 records a client that hung up before its body was complete; no
  response is sent. McpAudit.outcome "rejected" marks the second 415 (JSON the gate
  cannot process).

## 7. Environment

api service: MCP_ENABLED (until the app saves a switch), MCP_SERVICE_TOKEN, MCP_API_PORT=8012,
MCP_ALLOWED_CIDR=172.31.250.10/32, MCP_PROTECTED_INSTANCES=f14-paper,swing-paper,
MCP_PROTECTED_ACCOUNTS=PA3SWINGPAP0, MCP_APPROVAL_TTL_S=900, cap knobs
(MCP_CAP_COST_PER_DAY=20, MCP_CAP_APPROVALS_PER_DAY=50, MCP_CAP_CALLS_PER_MIN=60,
MCP_CAP_WRITES_PER_MIN=10, MCP_CAP_CONCURRENT_BACKTESTS=1), MCP_MAX_BODY_BYTES=1048576 (the
413 limit), MCP_APPROVAL_EXEC_STALE_S=600 (when a claimed execution with no result reads
"failed"), RETAIN_MCP_AUDIT_DAYS=365 and RETAIN_MCP_IDEMPOTENCY_DAYS=1 (retention of
McpAudit and McpIdempotency). MCP_API_PORT must differ from API_PORT (§2).

mcp service: MCP_API_BASE=http://api:8012, MCP_SERVICE_TOKEN (same value),
MCP_PUBLIC_BASE=https://<prodhost tailnet name>:8443, MCP_RP_ID=<prodhost tailnet name>,
MCP_DATA_DIR=/data, MCP_JARVIS_CLIENT_ID, MCP_JARVIS_REDIRECT_URI
(http://127.0.0.1:<port>/callback), MCP_TOTP_ENC_KEY (32-byte base64). No Discord
variables: alerts go through POST /internal/mcp/audit-event and the API relays them.

Both services: MCP_SECRETS_DIR (api /app/mcp_secrets read-write, mcp /secrets read-only,
volume mcp_secrets). When MCP_SERVICE_TOKEN or MCP_TOTP_ENC_KEY is unset the api generates
it there the first time MCP is turned on in the app, and the mcp service reads it from there.
The sign-in variables above are the starting point: a value saved in the app wins (§8).

compose: network mcp_net (ipam subnet 172.31.250.0/24); api joins it in addition to its
current networks; mcp joins ONLY mcp_net, pinned to ipv4_address 172.31.250.10 (the
MCP_ALLOWED_CIDR default); mcp publishes "127.0.0.1:8090:8090".

## 8. Settings from the app (added 2026-12-02)

Human-only routes on :8011, each class "never", and refused on :8012 by the gate's
DENIED_PATH_PREFIXES ("/mcp/settings") whatever their annotation says:

- GET /mcp/settings: the settings in force, where each came from (app, env, default),
  where each secret comes from (env, generated, missing; never a value), the MCP
  container's last report and the recent commands.
- PUT /mcp/settings {enabled, public_base, extra_allowed_hosts, chatbot_approval_ttl_min,
  password} (jarvis_client_id and jarvis_callback_port are legacy: refused with a 400 once
  the registry holds every client, §10): only the fields sent change;
  null falls back to the environment. The password is required (403 code
  password_required / password_incorrect) to turn MCP on or change a sign-in field.
  Validation is backend/mcp_server/config.py's own code.
- POST /mcp/settings/enrollment-link {username, password}: 201 {link, username,
  expires_at}; the api keeps only the token's sha256, as a command for the container.
- POST /mcp/settings/sessions/revoke {session_id} | {client_id} | {all, username?}: 202, no
  password. {client_id} (a registry client; 404 otherwise) queues revoke_client.
- POST /mcp/settings/lockouts/clear {username|null, password}: 202.

Password attempts go through the login limiter keyed (username, "mcp-settings"), charged
before bcrypt; every password-gated request also counts against 20 per 10 minutes per
operator. Each is an McpAudit row and an "MCP security" notification.

POST /internal/mcp/sync (service-level on :8012): the container posts its status and the
acknowledgements of commands it ran; the answer is {enabled, settings (with sources),
commands, poll_s}. The container syncs every 5 s; it serves 503 on its sign-in and /mcp
paths until a sync says on, at once on a 401/403, and when the last good sync is 15 s old.
A field the operator saved in the app overrides the container's environment; when the
result differs from what it runs, the container exits (code 75) and Docker restarts it.

## 9. OAuth clients besides Jarvis (added 2026-12-02)

Standards: the MCP authorization spec (2025-11-25) names three ways a client gets a
client_id. Pre-registration and RFC 7591 dynamic registration are supported; Client ID
Metadata Documents are not (the SDK pinned here, mcp 2.1.1, has no server-side CIMD, and a
safe fetcher needs DNS-pinned SSRF guards; the AS metadata does not advertise it).

- Jarvis was unchanged here: built from MCP_JARVIS_CLIENT_ID / MCP_JARVIS_REDIRECT_URI (or
  the app's values, §8), one exact redirect URI, tokens with client_id "jarvis". Since §10 it
  is moved into the registry once and served as an ordinary client.
- The registry is the McpSettings row "clients" (own revision). An entry: client_id (1-64 of
  A-Z a-z 0-9 . _ -, starting alphanumeric, never Jarvis's), name (1-80), redirect_uris
  (1-5), enabled, status approved|pending, origin operator|dcr, created/approved by and at.
  It reaches the container on every sync (`clients`, `dcr_enabled`) and applies there at
  once: no restart.
- Redirects (RFC 8252 §7.3/§8.4): a loopback URI (http on 127.0.0.1, [::1] or localhost,
  plain path) matches the same scheme, host and path on any port; an https URI matches only
  itself. No query, fragment or credentials. The code keeps the exact URI used, and /token
  must repeat it.
- Only an approved, enabled client exists to /authorize, /token and the token verifier.
  Codes, refresh families and access tokens carry their client and are refused to any other.
  A known pending or turned-off client gets a 400 page at /authorize, never a redirect.
- The sign-in pages name the client and the host:port its sign-in returns to (with a warning
  for loopback), and their CSP form-action names only that transaction's callback origin.
- Human-only routes (password as in §8, all audited and notified):
  POST /mcp/settings/clients {name, client_id, redirect_uris, password} -> 201 + view;
  PUT /mcp/settings/clients/{id} {name?, redirect_uris?, enabled?, password?} -> view
  (password for everything but turning a client off; enabled true on a pending client
  approves it); DELETE /mcp/settings/clients/{id} -> view, no password. Turning a client
  off or removing it queues revoke_client, which revokes that client's sessions.
  PUT /mcp/settings {dcr_enabled} (password to turn it on). GET /mcp/settings adds
  dcr_enabled, mcp_url, clients (Jarvis first, with last_used_at, active_sessions and, for
  an http://localhost[:port]/callback client, add_command: `claude mcp add --transport http
  --client-id <id> [--callback-port <port>] intellistock <public base>/mcp`), client_presets
  (Claude Code: claude-code, http://localhost/callback) and status.sessions[].client_name.
- Dynamic registration: off by default; while off /register is 404 and the AS metadata has
  no registration_endpoint. While on, POST /register (the SDK's RegistrationHandler) takes a
  public client only (token_endpoint_auth_method "none", scope mcp, code + refresh grants,
  1-5 loopback or https redirects), at most 10 waiting and 10 per hour (429 beyond). The
  container keeps it pending and reports it on the next sync (`registrations`); the api adds
  it to the registry as pending (`registrations_received`), audits client_registered and
  notifies. It cannot sign in until the operator approves it. A name that matches a known
  client's gets " (self-registered)" appended.
- No MCP caller can reach any of this: /mcp/settings* is denied on :8012 (§8) and the
  sync route is service-level and never in the tool schema.


## 10. Platform-neutral clients (added 2026-12-02)

The MCP server is no longer built around Jarvis. Every app, Jarvis included, is an ordinary
registry client (§9), added from the app's "Connect an app" presets or by hand.

- Migration, once (backend/mcp_settings.py read_registry): when the effective legacy
  settings (MCP_JARVIS_CLIENT_ID / MCP_JARVIS_REDIRECT_URI, or the stored jarvis_* fields)
  name a client and the registry has not been seeded, the api adds an entry with the same
  client_id and the same canonical redirect URI, name "Jarvis", origin "migrated", preset
  "jarvis", approved and enabled, and stores builtin_migrated: true with it (CAS on the
  registry rev, 3 tries). It never seeds again, so removing that entry is final. An id or
  redirect the registry cannot hold (e.g. an id starting with "_") stays a built-in client.
- The sync answer adds registry_only: true once migrated. The container then treats the
  built-in id as an ordinary registry client (ClientRegistry.is_builtin false), so its
  existing sessions, refresh families and access tokens carry on: same client_id, same
  redirect, no restart (the sign-in fingerprint is unchanged). An older api sends no flag
  and an older container ignores it, so either order of deploy is safe.
- Turning MCP on needs only a public address. MCP_JARVIS_REDIRECT_URI is optional.
- GET /mcp/settings adds public_reach ("private" for a tailnet, .local, dotless or
  non-global-IP host; "public" otherwise; null without an address), registry_migrated,
  client_presets[] and, per client, preset, logo, monogram and setup_steps[{text, code}].
  It still returns jarvis_client_id, jarvis_callback_port and jarvis_redirect_uri for one
  release, DEPRECATED, for app builds that decode them (iOS 263362234); remove them after.
- client_presets (backend/mcp_client_presets.py, which cites each platform's docs): claude-code,
  codex, claude-ai, chatgpt, cursor, vscode, gemini-cli, jarvis, other. Each: key, name,
  summary, client_id, redirect_uris, registration (client_id | manual), registerable,
  loopback, needs_dcr, needs_public, docs_url, logo (a bundled logo key or null),
  monogram, connected, connected_client_id, available, unavailable_reason and steps rendered
  with this server's MCP URL and client id. A preset that connects from the cloud
  (claude-ai, chatgpt) is unavailable while public_reach is "private".
- GET /mcp/settings/client-presets -> {presets, public_reach, mcp_url} (class "never").
- POST /mcp/settings/clients {preset, password} adds a preset's client (name, client_id and
  redirect_uris from the preset; 400 for an unknown preset, a manual one, or one already
  connected). Rules are unchanged: public PKCE clients only, exact https matching, loopback
  matching on any port, and self-registered clients wait for the operator's approval.
## 11. Public exposure (added 2026-12-02)

Runbook and threat model: docs/runbooks/mcp-public-exposure.md.

- Exposure: `public` unless the public address is a private host (loopback, RFC 1918, CGNAT
  100.64/10, ULA, or a name under .ts.net .local .internal .lan .home.arpa .localhost .test
  .example .invalid). The operator may declare a private host public (Tailscale Funnel); a
  public host can never be declared private. A request carrying Tailscale-Funnel-Request is
  public whatever the setting.
- PUT /mcp/settings takes, with the password: exposure (auto|public|private), trusted_proxies
  (<= 20 IPs/CIDRs, never /0), client_ip_header (x-forwarded-for|cf-connecting-ip|x-real-ip|
  none), totp_fallback (bool), session_idle_days, session_max_days (1-90), jarvis_tier
  (read|paper|full). null clears a field (the container's MCP_* environment applies again).
  Changing public_base, exposure, trusted_proxies, client_ip_header or totp_fallback
  withdraws the public confirmation.
- POST /mcp/settings/public-exposure/confirm {password}: 409 {detail, public_readiness} while
  the address is private or a readiness blocker fails; else records public_confirmed_for =
  the address in force (with at and by) -> view. POST .../withdraw: clears it, no password.
  Neither can be set through PUT /mcp/settings.
- GET /mcp/settings adds `exposure` (in_force, declared, the saved values, public_confirmed,
  the container's own block, and `withdrawn`: null while confirmed, else why public sign-in
  last stopped, {at, reason settings_changed|stopped, fields} — fields name the changed
  settings that withdrew the confirmation), `public_readiness` {exposure, confirmed, ready, checks:
  [{id, level blocker|warning|manual, ok, text}]}, each client's `tier`, and in status:
  rp_id, passkeys_by_rp_id, failures_last_hour, recent_auth (the sign-in feed), lockouts
  with scope user|global|ip|net (`address` for ip and net).
- GET /mcp/settings/proxy-guides?public_base=<https address> (class "never"; the saved address
  when left out, 400 for an address that is not https://host[:port]) -> {public_base, host,
  guides: [{key cloudflare|caddy|nginx|traefik|tailscale_funnel, name, summary, recommended,
  exposure auto|public, client_ip_header, trusted_proxies, trusted_proxies_hint, steps [{text,
  code}], notes}]}: deploy/mcp-public/ with the host filled in, for the apps' "Make this server
  public" steps. No secret.
- public_reach (and so a cloud preset's availability) is "public" for an address declared
  public, as a Tailscale Funnel .ts.net name is.
- The sync answer adds `policy`: only the app-saved values above plus public_confirmed_for.
  The container clears every app value and the confirmation when the object is missing.
  On a public address the container answers 503 {"error": "temporarily_unavailable"} on
  /authorize, /login* and /enroll* until public_confirmed_for equals its public base.
- Readiness on a public address needs trusted proxies and a client IP header ("none" is a
  blocker there), and warns when the container's own MCP_TOTP_FALLBACK is on.
- Client tiers, enforced by the gate after the route policy and before the body is read:
  read (class read only), paper (no irreversible; a money call that would need an approval
  is refused 403 and its Idempotency-Key released), full (as before: live money and
  irreversible calls are held for the phone). Jarvis: jarvis_tier, default full. A registry
  client: its tier; one saved before tiers existed reads read on a public address and full
  on a private one. Pending, off or unknown clients, and any client when the cached settings
  cannot be read: read. New clients: read on a public address, full on a private one; a
  self-registered client always starts at read. Raising a tier needs the password; lowering
  it does not. Audit outcome "tier".
- Re-enrolment (a link for a user already enrolled) needs a step-up on the enrolment page:
  the user's current passkey (for the RP ID in force), a TOTP code where TOTP is allowed, or a
  phone approval. With an approval device registered at least 24 h earlier, POST
  /mcp/settings/enrollment-link holds an McpApprovals row (operation_id approve_mcp_enrollment,
  client "@operator", money_state irreversible, pushed as "Allow a new MCP sign-in?") and
  answers approval_id; the enroll command carries approval: true. Only a device registered at
  least 24 h before the row was created can approve it (403 otherwise). Approving it never
  replays a request: the decision route queues approve_enrollment {token_hash} and records the
  row executed. On a public address the route refuses (403) a username other than the caller's
  own. Links from the admin CLI are preapproved.
- The decision route checks the client's tier again before replaying: a client that is not
  "full" by then gets its row failed with {"detail": "mcp: client <id> is at tier <tier> now,
  not full; nothing ran"}. An approval push names the asking client: "An AI agent (<client id>) wants to act".
- Notifications (finding G-17): mcp_security (Discord + push) and mcp_session (Discord) are
  locked types: resolve_routing ignores a stored preference for them and a preferences save
  cannot change them. Sent with an explicit key only.
