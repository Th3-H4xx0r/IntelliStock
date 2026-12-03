# MCP server on a public address

How to serve the IntelliStock MCP server on a public https hostname (for example
`mcp.example.com`, a subdomain of your own domain) behind a self-hosted reverse proxy,
and what protects it there. Tailscale (serve, or Funnel) remains a supported option.

Code: `backend/mcp_server/` (the container), `backend/api/mcp_gate.py`,
`backend/mcp_settings.py`, `backend/api/mcp_settings_routes.py`, `backend/api/mcp_routes.py`.
Contract: `docs/superpowers/specs/2026-11-19-intellistock-mcp-contract.md` §11.
Proxy examples: `deploy/mcp-public/`. Egress firewall: `scripts/mcp_egress_firewall.sh`.

## Threat model

**Assets.** The operator's brokerage accounts (real money through `alpaca-main`; paper accounts);
the MCP sign-in itself (passkeys, the TOTP secret, refresh families, signing keys in
`mcp_auth.sqlite3`); the MCP service token (`mcp_secrets` volume) that lets the container act as
any user at the API's :8012; the operator's IntelliStock password; strategy and position data;
the approval device (the iPhone's P-256 key) that signs real-money approvals.

| Attacker | What stops it | Residual risk |
|---|---|---|
| Anonymous internet | Sign-in refused (503) on a public address until the operator confirms it; per-address limits on every sign-in path and on /authorize, at most 20 sign-ins in progress per address, at most 8 request bodies arriving per address; every `/authorize` needs a registered client and exact redirect; password, then a passkey with user verification (no TOTP on a public address unless the operator turns the fallback on); Cloudflare Access (optional) in front of `/login*` and `/enroll*`; DCR off by default; HSTS, CSP, `noindex`, Host allowlist (421), body 1 MiB / 15 s, uvicorn concurrency and header limits; `/mcp` needs a bearer token | A bug in the MCP SDK, Starlette or uvicorn parsing hostile input; the egress firewall limits what a compromised container reaches |
| Credential stuffing, brute force | Per-address (5 / 15 min, 60 s doubling to 1 h), per-/24 or /64 (20 / 15 min, 5 min to 1 h), per-user (10 / 15 min, soft: 60 s doubling, capped at 15 min) and global (50 / 10 min, 10 min) lockouts, with backoff; the API's own limiter on the password check; a passkey is still required after the password; generic errors, a dummy bcrypt for unknown users, the same page for wrong password and not enrolled; lockout alerts | A distributed attack can hold the user lockout at 15 min; the operator's known device skips it (own API bucket), a new device waits |
| Stolen access token | 15-minute life; audience = this server's resource URL (RFC 8707, checked at `/token` and by the verifier); bound to its client; revocation and the kill switch apply at once; per-session (120/min), per-client (600/min) and per-address (300/min) `/mcp` limits; the client's tier at the gate; real money and irreversible calls need a Face ID approval on the phone | Up to 15 minutes of the client's tier until revoked. No DPoP: the SDK and the clients do not support it yet |
| Stolen refresh token | Rotation on every use; a spent token presented after 120 s revokes the whole family and alerts; idle (default 14 days) and absolute (default 30 days) lifetimes, set in the app; bound to its client | Inside the 120 s grace the thief and the client can both refresh once (S-11) |
| Malicious or compromised MCP client | Registered clients only; DCR off by default, capped at 10 pending, pending until approved, never told whether an id exists (generic unknown-client answer on a public address); tiers: a new client on a public address starts at `read`; `paper` cannot ask for an approval or reach irreversible routes; `full` still needs the phone for real money; gate caps (60 calls/min, 10 writes/min, 20 cost/day, 50 approvals/day, 1 backtest at a time) | A `full` client can queue approval requests up to the daily cap; the human must read each one |
| Prompt-injected agent | The same tiers and caps; class "never" routes (settings, approvals decisions, users) unreachable from :8012; approvals summarise the real target and money state; idempotency keys | The agent can misuse whatever its tier allows within the caps |
| Stolen web session (the app's login) | Every setting that widens exposure (address, proxies, header, TOTP fallback, lifetimes, tiers up, DCR on, enrolment links, public confirmation) needs the password in the same request; re-enrolment needs the current passkey, a TOTP code where allowed, or a phone approval from a device registered at least 24 h before the link (a device the attacker registers alerts at once and cannot approve for a day); on a public address the app makes enrolment links only for the signed-in user (others: the admin CLI); security notifications are locked (G-17) and cannot be routed away; every change is alerted | With the password and 24 h of the operator ignoring a "new approval device" alert, the attacker can take over MCP sign-in. Without the password: denial of service only (turn MCP off, revoke sessions, delete push tokens) |
| Compromised MCP container | Service token scoped to :8012 from one address; the egress firewall admits only the API's MCP port; every call still names an acting user and passes the gate (tiers, caps, approvals) | The container can act as any user up to Jarvis's tier (G-22) |

## Controls

| Control | Where |
|---|---|
| Exposure (public unless the host is private); sign-in refused until confirmed | `mcp_server/exposure.py`, `mcp_server/edge.py` (EdgeMiddleware), `mcp_settings.public_readiness`, `confirm_public` |
| Client address only from a trusted proxy's header (XFF right to left) | `exposure.client_ip` |
| Layered lockouts with backoff, known devices | `mcp_server/throttle.py`, `login.py`, `api/mcp_routes.py` (`mcp-device` bucket) |
| Passkey with user verification required on public; TOTP only as fallback | `login.py` (`_totp_allowed`), `pages.py`, `enroll.py` |
| Re-enrolment step-up (passkey, TOTP, phone approval) | `enroll.py`, `admin.add_enrollment`, `settings_sync` (`approve_enrollment`), `mcp_approvals.create_enrollment_approval`, the decision route |
| Passkeys scoped to their RP ID | `passkeys.py` (`backfill_rp_id`, `(rp_id = ? OR rp_id IS NULL)`) |
| Idle and absolute session lifetimes | `sessions.py` (`_family_live`), `ExposurePolicy.lifetimes` |
| RFC 8707 resource check at `/token`; generic unknown client on public | `oauth_provider.build_auth_routes` |
| New-session alert and push with revoke | `oauth_provider` (`SessionStarted`), `app.on_session`, `api/mcp_routes._push_new_session` |
| Client tiers at the gate | `api/mcp_gate.py`, `mcp_settings.client_tier` |
| HSTS, CSP, noindex, robots.txt, Origin refused on /mcp, body limits (15 s, 5 s on sign-in paths, 8 bodies in flight per address), per-address limits on /mcp, the sign-in paths and /authorize (an IPv6 client by its /64) | `mcp_server/edge.py`, `__main__.py` |
| A public Host on a private base reads as public | `exposure.ExposurePolicy.is_public` |
| At most 20 sign-in transactions in progress per address | `oauth_provider.OAuthProvider.authorize` (`MAX_LIVE_TXNS_PER_ADDRESS`) |
| Enrolment checks only its address and user lockouts | `throttle.ENROLL_SCOPES`, `enroll.py` |
| A sign-in spends failures for the user count only | `throttle.LoginThrottle.record_success` |
| Re-enrolment approvals only from a device at least 24 h old; links only for yourself on a public address | `mcp_approvals` (`ENROLLMENT_DEVICE_MIN_AGE_S`), `api/mcp_settings_routes.py` |
| The decision rechecks the client's tier before running a held call; the push names the client | `api/mcp_routes.py`, `mcp_approvals.push_title` |
| Locked security notifications (G-17) | `notification_types.py` (`LOCKED_ROUTES`), `notifications.resolve_routing`, `interactive_utils` |
| Sign-in feed, failures in the last hour, lockouts by address | `settings_sync.report`, `mcp_settings.sanitize_report`, GET /mcp/settings |
| Kill switch without restart | `python -m mcp_server.admin disable` in the container, or turning MCP off in the app (503 within one 5 s sync) |
| Egress confinement | `scripts/mcp_egress_firewall.sh` |

## Passkeys when the address changes (rp_id migration)

A passkey belongs to the RP ID it was made for. `s7.tail.ts.net` and `mcp.example.com` are
different registrable domains, so no browser will use a tailnet passkey on the public host.

What the server does:

1. Every passkey row records its RP ID. On the first start after this change, rows from before
   it get the RP ID the server last ran with (`server_state.rp_id`), else the current one.
2. Sign-in offers and verifies only passkeys of the RP ID in force. Enrolment replaces only the
   passkeys of that RP ID; the old ones stay, so moving back to the old address works again.
3. GET /mcp/settings shows `status.passkeys_by_rp_id` and the readiness check warns when the
   RP ID in force has none.
4. Re-enrolling on the new host needs a step-up. The old passkey cannot answer there (other RP
   ID) and TOTP is off on a public address, so use the **phone approval** (an approval device
   registered in the iOS app) or a link from the admin CLI (`docker exec -it intellistock-mcp
   python -m mcp_server.admin enroll --user <name>`, preapproved).
5. Access and refresh tokens name the old resource URL; Jarvis and other clients sign in again
   against the new `/mcp` URL.

Not done: WebAuthn related-origin requests (`/.well-known/webauthn` on the old host listing the
new origin) would let the old passkeys work on the new host in browsers that support it. It
needs the old host to keep serving, so re-enrolment is the supported path.

## Going public, step by step

Do every step in order. Nothing here changes until step 6.

1. **Deploy this change** (it auto-deploys from main) and check the running commit:
   `python3 scripts/check_deployed_code.py`. Let the mcp container start once on the **old**
   address before you change it: that first start labels the existing passkeys with the old RP ID.
   Changing the address in the same deploy would label them with the new one (review finding A-6).
2. **Approval device.** In the iOS app, register this iPhone as an MCP approval device. It can
   approve money 10 minutes later, and a sign-in enrolment only **24 hours** later: register it a
   day before step 9.
3. **Egress firewall** on the Docker host, as root:
   ```
   scripts/mcp_egress_firewall.sh            # prints the rules
   scripts/mcp_egress_firewall.sh --apply
   scripts/mcp_egress_firewall.sh --check
   ```
   Install `deploy/mcp-public/mcp-egress-firewall.service` so it survives Docker restarts.
   Verify: `docker exec intellistock-mcp python -c "import urllib.request;urllib.request.urlopen('https://example.com',timeout=5)"` must fail.
4. **The reverse proxy.** Pick one; each file explains its settings.
   - **Cloudflare Tunnel** (recommended): `deploy/mcp-public/cloudflared.yml`.
     ```
     cloudflared tunnel login
     cloudflared tunnel create intellistock-mcp
     cloudflared tunnel route dns intellistock-mcp mcp.example.com
     sudo cloudflared --config /etc/cloudflared/mcp.yml service install
     ```
     In the Cloudflare dashboard for the zone:
     - SSL/TLS: Full (strict) is not needed for a tunnel; set **Always Use HTTPS** on, **Min TLS 1.2**.
     - **WAF custom rules**: block `http.host eq "mcp.example.com" and not http.request.uri.path in
       {"/mcp" "/token" "/authorize" "/register" "/robots.txt"} and not starts_with(http.request.uri.path, "/login")
       and not starts_with(http.request.uri.path, "/enroll") and not starts_with(http.request.uri.path, "/static")
       and not starts_with(http.request.uri.path, "/.well-known/")`; challenge requests whose
       `cf.threat_score` is high on `/login*` and `/enroll*`. Turn on the Cloudflare Managed Ruleset.
     - **Rate limiting rules**: `/login*`, `/enroll*`, `/token`, `/authorize`: 20 requests per minute
       per IP, block 10 min. `/mcp`: 300 per minute per IP.
     - **Access** (Zero Trust → Access → Applications → Self-hosted): one application for
       `mcp.example.com/login*` and one for `mcp.example.com/enroll*`, policy "Allow, emails = you"
       (one-time PIN or your IdP). Do **not** put Access on `/mcp`, `/token`, `/authorize`,
       `/register` or `/.well-known/*`: agents call those without a browser. Access then adds an
       identity check before the MCP password and passkey.
     - App settings (step 6): trusted proxies `172.31.250.1/32`, client IP header `x-forwarded-for`
       (Cloudflare appends the visitor; not `cf-connecting-ip`, which `tailscale serve` on the same port
       would pass through from any tailnet or Funnel client).
   - **Caddy** on the host: `deploy/mcp-public/Caddyfile`; header `x-forwarded-for`.
   - **nginx** on the host: `deploy/mcp-public/nginx.conf`; header `x-real-ip`.
   - **Traefik** (Dokploy): `deploy/mcp-public/docker-compose.traefik.yml`; read its caveats first.
   - **Tailscale**: `tailscale serve --bg --https=443 http://127.0.0.1:8090` keeps it on the
     tailnet (no confirmation needed: a `.ts.net` host is private). `tailscale funnel --bg 443 on`
     puts it on the internet: declare exposure `public` in the app, and the server also treats
     every request with `Tailscale-Funnel-Request` as public.
5. **Check the proxy reaches the server**: `curl -sI https://mcp.example.com/.well-known/oauth-authorization-server`
   answers 200 or 421 (the Host is not allowed yet), never a proxy error.
6. **The app's MCP settings.** In the web or iOS app: MCP server, Public access, **Make public**.
   Its Address and Proxy steps save these (the proxy you pick fills in the trusted proxies and the
   header, and shows its config from `deploy/mcp-public/` with your host filled in). The same call by
   hand, with your app session (`Authorization: Bearer <session JWT>` from the web app):
   ```
   curl -X PUT https://<api>/mcp/settings -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{
     "public_base": "https://mcp.example.com",
     "trusted_proxies": ["172.31.250.1/32"],
     "client_ip_header": "x-forwarded-for",
     "session_idle_days": 14, "session_max_days": 30,
     "password": "<your password>"}'
   ```
   The container restarts on its own with the new address (exit 75) and takes the rest within 5 s.
7. **Readiness.** The stepper's Readiness step (each failing check says how to fix it and links to
   the setting), or `GET /mcp/settings` → `public_readiness`. Every `blocker` must be `ok: true`;
   read each `warning`; do the two `manual` items (egress firewall, proxy limits and Access).
8. **Confirm** public sign-in: the stepper's Confirm step (your password), or
   `curl -X POST https://<api>/mcp/settings/public-exposure/confirm -H "Authorization: Bearer $TOKEN" -d '{"password": "<your password>"}'`.
   Changing the address, exposure, proxies, header or the TOTP fallback later withdraws it.
9. **Enrol on the new host.** Public access, Passkeys, **Create link** in the app, or
   `POST /mcp/settings/enrollment-link {"username", "password"}`, for
   your own username (on a public address the app refuses anyone else's). The
   phone gets an approval ("Allow a new MCP sign-in…"): approve it with Face ID. Open the link
   on the new host, enter your password, press **I approved it on my iPhone**, then register the
   passkey and confirm the authenticator code.
10. **Repoint the clients** to `https://mcp.example.com/mcp` and sign in. You get a "New MCP
    sign-in" push: check it names your client and **your** address. If every sign-in shows
    `172.31.250.1`, the proxy is not sending the header you chose: fix step 4 or 6.
11. **Client tiers.** Jarvis is `full`; give each other client the lowest tier it needs
    (in the app: Connected apps, the app, Access; or `PUT /mcp/settings/clients/<id> {"tier": "read"|"paper"|"full"}`;
    raising needs the password).
12. **Smoke tests from outside**:
    - `curl -s -o /dev/null -w '%{http_code}' -X POST https://mcp.example.com/mcp -H 'Origin: https://evil.example'` → 403
    - `curl -s https://mcp.example.com/robots.txt` → `Disallow: /`
    - `curl -sI https://mcp.example.com/login` → Cloudflare Access login (when configured)
    - six wrong passwords from one address → "Too many attempts"

**Going back**: `POST /mcp/settings/public-exposure/withdraw` (no password) stops public sign-in
at the next sync; existing sessions keep working until revoked. **Kill switch**: turn MCP off in
the app, or `docker exec intellistock-mcp python -m mcp_server.admin disable` (503 everywhere, no
restart).

## Do not expose publicly until

- [ ] This change is deployed and `check_deployed_code.py` shows it.
- [ ] `scripts/mcp_egress_firewall.sh --check` says `applied`, and the service unit is enabled.
- [ ] An approval device is registered and active on your iPhone.
- [ ] The proxy terminates TLS, sends exactly one client-address header, and rate-limits
      `/login*`, `/enroll*`, `/token`, `/authorize`.
- [ ] Trusted proxies and the client IP header are set, and the sign-in feed shows real addresses.
- [ ] `public_readiness.ready` is true and every warning is read.
- [ ] TOTP fallback is off (or you accept a 6-digit code as the second factor on the internet).
- [ ] DCR is off, or every pending client is one you expect.
- [ ] Every non-Jarvis client has the lowest tier it needs.
- [ ] Optional but recommended: Cloudflare Access on `/login*` and `/enroll*`.

## Residual risks

- No DPoP or mTLS: a stolen access token works from anywhere for up to 15 minutes.
- Refresh reuse grace of 120 s (S-11).
- A distributed password spray can keep a new device behind a 15-minute user lockout.
- Passkey-first (usernameless) sign-in is not implemented: the password step comes first.
- Slow headers are the proxy's to cut; uvicorn has no timeout before a connection's first request, so
  anything that can reach port 8090 directly (127.0.0.1, mcp_net, and under the Traefik override every
  container on dokploy-network) can hold its 64 slots.
- The service token is not scoped per user (G-22).
- A stolen access token of a `full` client can request approvals up to the daily cap; the API's caps are
  shared by all clients, so a low-tier client can spend Jarvis's per-minute window.
- With Traefik on `dokploy-network`, every container on that network is a trusted proxy.
- The sign-in cookies have no `__Host-` prefix: a sibling subdomain you do not control could shadow them.
- The API's known-device password bucket is shared by all of a user's devices.
- A client saved before tiers existed: the gate reads its tier from the API's reading of the address
  only, the app's view from either reading; on a tailnet address with only the container's
  `MCP_EXPOSURE=public` they can disagree. Set every client's tier explicitly.
