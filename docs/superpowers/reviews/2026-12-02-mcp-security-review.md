# MCP security review — 2026-12-02

Scope: the five open MCP pull requests (#189 chatbot lockdown, #191 API hardening, #193 API gate, #192 MCP server, #190 iOS approvals), their diffs against main, the Codex provider environment leak, and the CodeQL alerts on those PRs. Review and fixes were done on 2026-12-01/02; every branch has main merged in.

How to read a finding: **ID · severity · title**, where it is (file:line at the branch head), what an attacker or a glitch does with it, how it was shown, and its status. "Fixed in" names the commit on that PR's branch. Findings marked *unverified* were reasoned from code and not reproduced.

Attacker model used: (a) a valid low-privilege MCP token, or the agent itself; (b) network access to the tailnet only; (c) text planted in data the model reads (news, tickers, order notes); (d) a stolen or replayed approval.

## Summary

Counts are per entry below; some entries group several small fixes.

| Severity | Found | Fixed | Open |
|---|---|---|---|
| Critical | 0 | 0 | 0 |
| High | 1 | 1 | 0 |
| Medium | 32 | 28 | 4 |
| Low | 20 | 17 | 3 |

No way was found to place a real-money order, or to change a live instance, without a signed approval from the operator's phone. The four items PR #193 listed as "must fix before MCP_ENABLED=true" are fixed. The open Medium items are: the device-enrolment alert can be muted (G-17), the MCP sign-in lockout can be triggered by any tailnet peer (S-1), the MCP container can reach other host ports (S-12), and chatbot approvals never expire (C-10).

## PR #193 — API gate (`feat/mcp-api-gate`)

### The four pre-enable items

**G-1 · Medium · A route that acted and then raised released its idempotency key.** `backend/api/mcp_gate.py` (dispatch and release logic), `backend/mcp_idempotency.py`. A route can place an order and then raise, before or after its first response byte; the gate released the key, so the agent's retry with the same key ran the route again. Shown by failing tests in `test_mcp_idempotency.py`. **Fixed in 3a5fd2d6**: once a route has been dispatched the key is spent and replays a fixed 500; only a failure before anything ran or was held releases it. Contract §3 updated.

**G-2 · Medium · Pending approvals kept agent-supplied secrets until someone listed them.** `backend/mcp_approvals.py:343` (`sweep_expired`), `backend/api/main.py` (`_startup_mcp_approval_sweep`). A held `POST /brokerages` body with broker keys stayed in McpApprovals for good when nobody read the row. **Fixed in 09e157e8** (sweep on every new approval and in a 60 s loop, also with MCP off) **and 9b8852ed** (the startup hook that actually starts the loop; the first commit left it uncalled).

**G-3 · Medium · `POST /nexus/control` could reset the Graph Nexus bootstrap as a plain write.** `backend/api/main.py` route annotation. `force_bootstrap_rebuild` ran with no approval although `/nexus/rebuild` is irreversible. **Fixed in dd706e96**: a multi-action route takes the class of its worst action. Contract §1 updated.

**G-4 · Medium · An unlinked crypto or Kalshi instance read money state "none".** `backend/mcp_policy.py` (`_resolve_money_state`). Such an instance trades on its own stored key, which cannot be told paper from live, yet money calls on it ran unapproved. **Fixed in 2eacaa58**: it reads "unknown" and is held. Unlinked equity instances stay "none" (the broker refuses to start them).

### Other findings

**G-5 · High · An approval could run live after the human approved it as paper.** `backend/api/mcp_routes.py:232` (`_money_state_rose`), `:298`. The agent holds an order on f14-paper; the push ends "— PROTECTED PAPER". Before the decision the instance is relinked to the live account (by the human, or by a link call approved separately). The replay never looked at the money state again, so the order ran live under a paper approval. Reproduced on FakeStore and real Postgres. **Fixed in 9dc059fd** (and cec476ce, which makes the re-check use the same unlink rule): when the state has risen nothing runs and the approval ends "failed". Contract §5 updated.

**G-6 · Medium · Unlinking a paper crypto/Kalshi instance's brokerage ran without approval.** `backend/mcp_policy.py:304` (`_clears_brokerage`). `PATCH /instances/{id}` with an empty `brokerage_id`, or `link-brokerage` with an empty body, left the instance trading on its own stored key (state "unknown") with no hold. **Fixed in 210c344d.**

**G-7 · Medium · Idempotency records were shared between users.** `backend/mcp_idempotency.py`, `backend/api/mcp_gate.py`. Keys were scoped by client only, and every user reaches the API as client "jarvis": user B repeating user A's key got A's stored response body. **Fixed in 0047f6be** (API) and f7159183 (MCP server sends sha256 of user and key).

**G-8 · Medium · The order approval summary could differ from the order.** `backend/mcp_approvals.py:145`. Three ways: `payload.source = "swing_approval"` made the broker place the stored swing signal and ignore the shown symbol/side/qty; a size sent as "1e3" or "1_000" was shown as sent; one long value pushed the instance name off the push. **Fixed in c93eaa2d.**

**G-9 · Medium · A generic approval summary hid the query and the body.** `backend/mcp_approvals.py` (`_details`). `DELETE /strategies/200?force=true` read like the plain delete; a Kalshi config PATCH with `paper_mode: false` read like a rename. **Fixed in cec476ce**: the summary lists query and top-level body fields, never a secret-named value. (The iOS screen already showed the whole request.)

**G-10 · Medium · Kalshi odds-provider keys were readable by the agent.** `backend/api/main.py` Kalshi instance list/detail/PATCH answer, and the Kalshi backtest list. The agent could read The-Odds-API and OddsPapi keys, including by starting a backtest that copied a bot's keys into its config. **Fixed in 1c81e765 and af3a54e9.**

**G-11 · Medium · The Kalshi backtest route let the agent overwrite a live bot's OddsPapi key.** `backend/api/main.py` (`api_kalshi_create_backtest`). Class "write", any Kalshi instance accepted. **Fixed in af3a54e9**: only the operator's own session saves the key.

**G-12 · Medium · A route's 500 detail reached the agent as free text.** `backend/api/mcp_gate.py`. About thirty routes answer `HTTPException(500, detail=str(e))`; an exception string can quote a URL with a key in it, and the MCP server redacts by key name only. **Fixed in f12e51b4**: on the MCP listener and in a replay a 500 carries a fixed body. 4xx and 503 details built from `str(e)` still reach the agent (51 sites); mostly messages the code wrote itself. Not fixed; see G-22.

**G-13 · Medium · The verify-password limit could be outrun by parallel guesses.** `backend/api/mcp_routes.py:388`. Count checked, bcrypt run, failure recorded after: 12 parallel guesses made 12 checks against a limit of 3. **Fixed in 470af4c9** (the attempt is charged first). The same bug on the public login is H-7.

**G-14 · Medium · A call with a NUL in its path left no audit row.** `backend/mcp_audit.py`. jsonb refuses U+0000 and `write_audit` swallows store errors, so any service-token holder could make untraced calls. **Fixed in eeb96db2.** The same character in a replayed result left an executed approval reading "outcome unknown": **fixed in fd9e3625**; a lone surrogate did the same: **fixed in 45fdabbc**.

**G-15 · Medium · Redaction missed common credential spellings.** `backend/mcp_audit.py:71` (`is_secret_key`). Authorization, Cookie, APCA-API-SECRET-KEY, new_password, access_key, webhook URLs reached McpAudit (kept 365 days) and terminal approval rows. **Fixed in 1b177157.** A terminal approval's query string was never scrubbed: **fixed in 275b0eeb.**

**G-16 · Medium · Discord mentions and links in MCP security alerts.** `backend/mcp_approvals.py` (`discord_text`), `backend/api/mcp_routes.py`. A device name or a username typed at the MCP login could carry "@everyone" or a link into the alert channel. **Fixed in e30b4ffd.**

**G-17 · Medium · The device-enrolment alert can be muted. NOT FIXED.** `backend/mcp_approvals.py` (`register_device` alert), `backend/api/mcp_routes.py:210`. The alert and the relayed MCP security events use notification category "other". A stolen session can turn that category off through `PUT /notification-preferences`, then enrol an approver device silently; the 10-minute activation delay is then the only control. Shown on Postgres (no outbox row after muting). Not fixed because the fix belongs in the shared notification code (`notifications.notify` / `notification_types.py`), which carries the real-money alerts: add a security category that cannot be muted and always goes to Discord. Operator decision.

**G-18 · Low · The backtest slot leaked for 300 s.** `backend/api/mcp_gate.py`. A start that lost its idempotency claim, or was held, kept the slot. **Fixed in 312146a6.**

**G-19 · Low · `1e400` got past the NaN/Infinity refusal.** `backend/api/mcp_gate.py:321`. A running call failed after its route acted; a held call got a 500. **Fixed in 1f8d6549** (415).

**G-20 · Low · Approval storage glitches.** The 256 KB result cap counted characters, not bytes (**5e826036**). A float of 1e16 or more came back from jsonb as an integer, so the pending row no longer matched its own hash and the phone could only deny (**e35cb34d**). verify-password stored usernames of any size and crashed on a lone surrogate (**35abe4a5**). All fixed.

**G-21 · Low · No limit on approval devices per user. NOT FIXED.** `backend/mcp_approvals.py:508`. A stolen session can enrol many devices, each queuing a Discord alert. A cap adds a new error to the contract: operator decision.

**G-22 · Info · Accepted or left as designed.** High-S ECDSA signatures are accepted (harmless: replay protection is the row status). Audit writes never block a call. An MCP caller is told apart by the acting-user header, which the MCP server sets from its verified token; any holder of the service token at the pinned address can act as any existing user, and a money call still needs that user's signed approval. `MCP_API_PORT=0` is accepted (MCP then does not work). Nothing schedules `scripts/pg_retention.py` (the retention rules themselves work on Postgres). Stopping a live instance and the Kalshi kill switch wait for approval, although both reduce risk. "Protected" covers money routes only.

### Checked and sound

- Route matching uses the router's own matcher over the same route list; no mounts or websockets; HEAD, OPTIONS, 404/405, trailing or double slashes, case changes, `%2F` and the docs routes all answer 403 or are held. The CI test covers every route, included routers too; no route added to main since 19 November is unclassified.
- Money targets: never read from the query; path wins over body as in the route; duplicate JSON keys resolve the same way in gate and route; a list, number or null target reads "unknown"; spelling variants of protected or live ids read "unknown"; alpaca-main reads "live"; a strategy edit resolves to every instance using it.
- The body is read once and the route gets the same bytes; the 413 applies while reading; the query is in the hash.
- Principal: listener told by port, raw socket peer, IPv4-mapped peers refused, constant-time token compare; human-only routes are class "never" and the decision route refuses the MCP principal.
- Decision: signed message has no ambiguous separator; ±60 s window; same approve twice, approve after deny, a signature from another approval are all refused; public keys validated on curve; only the approval's own user from that user's active device can decide.
- Races, on real Postgres: approve against deny, the single execution claim, approve against expiry each have exactly one winner (row lock plus status check).
- Replay runs as the original user from the stored request; a route now class "never" is refused.
- Store field names are fixed strings and every value is bound.

## PR #192 — MCP server (`feat/mcp-server`)

**S-1 · Medium · Any tailnet peer can lock the operator out of MCP sign-in. NOT FIXED.** `backend/mcp_server/throttle.py:76`. Five wrong passwords for the operator's name lock it; repeating as each lock ends doubles it up to 24 h; twenty failures lock everyone for 10 minutes. Existing sessions keep working. This is the design's lockout as specified; the admin CLI has no unlock. Operator decision: add `unlock`, or leave password-stage limiting to the API. **Follow-up (feat/mcp-settings-ui):** an unlock now exists, password-gated in the app's MCP settings and as `admin unlock [--user]`; the lockout rules themselves are unchanged.

**S-2 · Medium · Unauthenticated `/authorize` could fill the auth store's disk.** `backend/mcp_server/oauth_provider.py:65`. One row per request with a caller-sized `state`. **Fixed in 59f05501** (state at most 1024 characters, 1000 live transactions).

**S-3 · Medium · Redaction gaps in results shown to the model.** `backend/mcp_server/results.py`. URL credentials (`postgresql://user:pass@host`), versioned Discord and Slack webhook URLs, doubly encoded JSON, this server's own TOTP key name, and 4xx details with no untrusted label; also a quadratic cost in the size cap (2.4 s on a 430 KB payload). **Fixed in 80406b8d.**

**S-4 · Medium · A crafted schema could hang or OOM the server; a remote `$dynamicRef` caused a network fetch.** `backend/mcp_server/catalog.py`. **Fixed in 8e586fe9.**

**S-5 · Medium · Idempotency keys were not bound to the user; an oversized answer was reported as "safe to retry".** `backend/mcp_server/tools.py`. **Fixed in f7159183**; a key with a trailing newline is refused (pinned by ff9d2d67).

**S-6 · Low · A stalled audit relay was silent.** `backend/mcp_server/audit.py`. Stolen-token alerts reach Discord only through the API. **Fixed in cf81a12f** (one warning per outage).

**S-7 · Low · A stale enrollment could finish after a newer one was issued; a reused username crashed enrollment.** `backend/mcp_server/admin.py:83`, `enroll.py:407`. **Fixed in afacab4c.**

**S-8 · Low · Hostile JSON made the passkey endpoints answer 500.** `login.py:348`, `enroll.py:445`, `oauth_provider.py:126`. **Fixed in 4325c2dc.**

**S-9 · Low · `MCP_LOG_LEVEL=trace` logged enrollment tokens.** `config.py:35`. **Fixed in 3cfe95af.**

**S-10 · Low · Config and store glitches.** A malformed base URL crashed startup; a default port in `MCP_PUBLIC_BASE` broke every sign-in (**bff1632b**). A nested transaction masked the real SQLite error (**41eb3cb0**). All fixed.

**S-11 · Info · Refresh-token grace.** A stolen spent refresh token presented within the 120 s grace gets the successor pair. Design decision, not changed.

**S-12 · Medium · The MCP container is not confined to the API. NOT FIXED (documented in the compose file).** `docker-compose.yml` (`mcp_net`). The network is an ordinary bridge so that 127.0.0.1:8090 can be published; through the gateway the container reaches every host port bound to 0.0.0.0, which with the file's defaults includes unauthenticated RethinkDB. Needs a host change: bind RethinkDB and Neo4j to 127.0.0.1, or add a DOCKER-USER rule admitting 172.31.250.10 only to the API's :8012. Operator decision. **Follow-up:** fix/bind-db-ports-loopback binds both to 127.0.0.1 by default (draft: it cuts the operator's tailnet access to them).

Checked and sound: PKCE S256 only; exact redirect URI; no dynamic client registration; bearer never from the query string; unknown Host answers 421; pages escaped with a CSP; the acting user is always the verified token's subject; path parameters are percent-encoded per segment and refuse "/", "\\", "." and ".."; redirects are off; the service token never reaches a log or a result; the container is non-root, read-only, all capabilities dropped, publishes 127.0.0.1:8090 only, and :8012 is not published (pinned by 7e7958df).

## PR #191 — API hardening (`fix/api-hardening-mcp-prereqs`)

**H-1 · Medium · The server's LLM key went to a host a Models row chose.** `backend/chatbot/orchestration.py`, `backend/move_analysis/explain.py`. The URL policy guarded `/llm/test` and list-models but not the runtime readers: a row saved with a custom base URL and no key made the chatbot send the environment key there. **Fixed in 53211765.**

**H-2 · Medium · `/llm/test` reused a saved key for another provider.** `backend/api/main.py` (`api_test_llm_config`). **Fixed in 3f129e9a.**

**H-3 · Medium · Link-local base URLs passed in other spellings.** `backend/llm_url_policy.py`. `2852039166`, `0xa9fea9fe`, octal, trailing dot, NAT64. **Fixed in 6ff17b42.** A DNS name resolving to link-local, or a redirect, still passes: this is a literal check, not an SSRF barrier.

**H-4 · Low · Login timing named real usernames.** `backend/auth_utils.py` (`burn_password_check`). **Fixed in ff691d82.**

**H-5 · Low · The login limiter's memory was unbounded inside one window.** `backend/auth_utils.py` (`_AttemptBuckets.record`). **Fixed in ff691d82** (the code; 8e3eeb49 holds its tests).

**H-6 · Low · The Ollama list-models failure log was caller-sized.** **Fixed in e7431238.**

**H-7 · Medium · The public login limit could be outrun by parallel guesses.** `backend/api/main.py` (`api_login`). 12 parallel guesses made 12 password checks against a limit of 3. **Fixed in 4eb5e620.**

## PR #189 — chatbot lockdown (`fix/chatbot-cli-lockdown`), and the Codex leak

**C-1 · Medium (was the known gap) · Codex CLI children inherited the whole server environment.** `backend/chatbot/codex_cli_provider.py:939` (`_codex_child_env`), five spawn sites. JWT_SECRET, POSTGRES_PASSWORD and broker keys were in a coding agent's environment. **Fixed in ef2f8788** (allowlist; an AST test fails on any spawn without `env=`). The installer's prefix match (`LANG*`, `USER*`) let `LANGFUSE_SECRET_KEY`-style names through: fixed in the same commit.

**C-2 · Medium · A list-typed `extra_args` skipped the claude flag allowlist.** `backend/llm_utils.py:1923`, `:2507`. A saved strategy could inject `--mcp-config` or `--tools Bash` into the claude command line. This is what CodeQL alert 166 (py/command-line-injection) points at: real for arguments, noise for the binary. **Fixed in 2ac45a03.**

**C-3 · Medium · The strategy claude path and the trend-research probe inherited the full environment.** `backend/llm_utils.py:2000`, `backend/trend_research/llm.py:291`. **Fixed in 2ac45a03.**

**C-4 · Medium · The "no built-in tools" guard failed open.** `backend/chatbot/claude_cli_provider.py:1997`. Any `mcp__*` tool and a missing tools list were accepted. **Fixed in 7c9be07a**: only `mcp__intellistock__*`; an unreadable init ends the session. A session that never sends an init event is still accepted.

**C-5 · Medium · An approved tool ran, then the API answered 400 and dropped its result.** `backend/chatbot/orchestration.py:662`. The operator saw a failure for an order that was placed. **Fixed in b1cd65a2.**

**C-6 · Low · A non-object JSON line crashed the session reader.** **Fixed in 7c9be07a.**

**C-7 · Low · The internal tool-call endpoint took the user from the request body.** `backend/api/main.py` (chatbot internal). **Fixed in 122b7f11.**

**C-8 · Low · `auto_confirm_safe_tools=false` is ignored on the claude-cli path. NOT FIXED.** Read-only tools only; honouring it changes the chat experience. Operator decision.

**C-9 · Info · `live_command` needs one approve click; the documented typed acknowledgement is not enforced by the backend.** Not fixed; operator decision.

**C-10 · Medium · Chatbot approvals never expire and are uncapped. NOT FIXED.** `backend/chatbot/mcp_bridge.py:139`. A pending `submit_order` can be approved days later at a different price. Needs a product decision (TTL, per-conversation cap). **Follow-up (feat/mcp-settings-ui):** an expiry in minutes is now an MCP setting in the app; unset (the default) keeps today's behaviour. No per-conversation cap.

**C-11 · Info · A crash between claim and run leaves a message "executing" forever** (the tool ran zero times). Accepted design.

## PR #190 — iOS approvals (`feat/ios-mcp-approvals`)

**I-1 · Low · One Face ID could sign any number of decisions.** `ios/IntelliStock/Features/Approvals/Signing/ApprovalSigner.swift:81`. No caller did, but a kept grant could. **Fixed in 99d55c65** (a grant signs once, then invalidates its context).

**I-2 · Low · Hidden characters and long values could mislead the reader.** Zero-width and bidi characters in parameters (**ce5946c2**); a long value wrapped so a piece looked like a field of its own (**2e33c887**). Fixed.

**I-3 · Low · An unrecognised money state looked harmless.** **Fixed in ac41d1b5** (shown as "treat as live").

**I-4 · Low · Wrong hints on errors.** The clock hint sat on the wrong status (**fee725b7**); every 404 blamed the backend version (**6aa2a39f**). Fixed.

**I-5 · Low · The approver registration is tied to the server, not the account. NOT FIXED.** `Data/ApprovalDeviceStore.swift:19`, `App/AppServices.swift:251`. A second account signing in on the same phone can replace or delete the first account's key. Nobody can approve another account's request (the server checks the device's owner). Operator decision: bind the record to the account, or clear it on sign-out.

**I-6 · Info.** Keys that differ only by Unicode normalisation, and integers past Int64, make a request deny-only (fails safe). The device record's keychain class is not device-only. Real Secure Enclave behaviour was not tested on hardware.

Checked and sound: the key is created in the Secure Enclave with `.privateKeyUsage` and `.biometryCurrentSet`, so the passcode alone cannot approve; the software signer exists only in simulator builds; the app recomputes the fingerprint from what it displays and refuses to approve on a mismatch (vectors from CPython); agent text is rendered verbatim; a double tap sends one decision; a push or link only navigates.

## CodeQL triage

- **#193, 167 alerts.** 145 are open on main already and were re-attributed because line numbers moved. 19 "new" py/stack-trace-exposure alerts are byte-identical statements from the PR's base whose decorators changed. 3 are the #191 alerts below. No new real finding; the 500-detail exposure they describe is closed for the agent by G-12.
- **#191, 3 high py/clear-text-logging-sensitive-data** (`server_config.py` two lines, `main.py` one): false positives. Each logs the parsed FORWARDED_ALLOW_IPS list and a client address, never a secret.
- **#192, 3 high** in test files (two py/bad-tag-filter, one py/incomplete-url-substring-sanitization): test-only noise, rewritten in df4e9ddd and bff1632b so the alerts should close.
- **Alert 166, py/command-line-injection** (`llm_utils.py`): real for arguments, fixed as C-2.
- **py/full-ssrf at `llm_utils.py` and `main.py`** (on main): the URL policy now covers `/llm/test`, list-models and the two runtime readers (H-1 to H-3). The policy is a literal host check; DNS rebinding and redirects are not covered.

## Not covered

- Real-device behaviour: Face ID and the Secure Enclave, WebAuthn in a real browser, `tailscale serve` and the Tailscale ACL, the live :8012 listener binding.
- Whether live logs or backtest logs returned by read routes contain secrets; prompt injection through the analysis LLM; whether chatbot safe tools return secret-bearing fields.
- The frontend's rendering of chatbot approval cards.
- CodeQL was not re-run locally; the alert counts will refresh on the pushed commits.

## Test results

| Branch | Command | Result |
|---|---|---|
| fix/chatbot-cli-lockdown (#189) | full `backend/tests`, `--timeout=120` | 28 failed, 10264 passed, 434 skipped |
| fix/api-hardening-mcp-prereqs (#191) | full `backend/tests` (before 4eb5e620) | 27 failed, 10362 passed, 433 skipped |
| | the five login/auth test files after 4eb5e620 | 246 passed |
| feat/mcp-api-gate (#193) | full `backend/tests` at the final code | 27 failed, 10985 passed, 436 skipped |
| | `backend/tests/test_mcp_*.py` | 615 passed, 3 skipped |
| | approvals, decision, devices, internal, audit, tables on a local Postgres 17 (before cec476ce) | 296 passed |
| feat/mcp-server (#192) | `backend/mcp_server/tests`, Python 3.11, hash-locked deps | 678 passed |
| feat/ios-mcp-approvals (#190) | `xcodebuild test`, full IntelliStockTests on the simulator | 1634 passed; device build compiles |

The 27 failures are the same test ids on every branch and on origin/main (c6df8df2), where the same 27 fail: `test_adv_exit_discipline_findings` (11), `test_clean_room_adapter_init` (3), `test_clean_room_scenarios` (4), `test_core_sleeve_adversarial` (7), `test_swing_alpaca_option_orders` (1), `test_zz_adversarial_sweep` (1). The 28th on #189 is `test_app_updates::test_the_manifest_and_ipa_are_served_for_a_valid_token_only`, the known flaky signature test; it passed on the other runs. This is why the "backend" check is red on every open PR.

All five branches merged into origin/main in the order #189, #191, #193, #192, #190 without a conflict (tried in a scratch worktree). On that merged tree the MCP, chatbot, Codex, login, loopback and compose test files gave 1110 passed, 4 skipped, and the MCP server suite 678 passed. The first try showed one cross-PR break: four of #189's new tests called a chatbot internal route with no client address, which #191 makes loopback-only; fixed in 100cdd07 on #189.

GitNexus: impact analysis was run before each edit. Symbols that exist only on these branches are not in the index ("not found", risk unknown); no HIGH or CRITICAL result came back for any indexed symbol. `detect_changes` reported low risk before each commit. Note that `_call_claude_cli_plain` (C-2, C-3) is on the live strategy path, and the gate middleware sees every request (its only work on a human request is one scope check).
