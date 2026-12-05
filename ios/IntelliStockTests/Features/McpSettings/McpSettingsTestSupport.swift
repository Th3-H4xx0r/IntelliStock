import Foundation
@testable import IntelliStock

// Fixtures and a scripted source for the MCP settings suites. The bodies
// follow the HTTP contract for GET /mcp/settings and its actions;
// McpBackendFixtures.swift holds bodies the backend itself produced.

nonisolated enum McpFixtures {
    static let apiHash = String(repeating: "a1", count: 32)
    static let mcpHash = String(repeating: "b2", count: 32)

    /// The contract's example GET body, every field set. The deprecated
    /// `jarvis_*` keys are still in it (the server still sends them); the
    /// app ignores them. Jarvis is an ordinary client, moved from the old
    /// sign-in settings.
    static let fullText = #"""
    {
      "enabled": true,
      "public_base": "https://prodhost.tail1234.ts.net:8443",
      "public_reach": "private",
      "rp_id": "prodhost.tail1234.ts.net",
      "jarvis_client_id": "jarvis",
      "jarvis_callback_port": 8765,
      "jarvis_redirect_uri": "http://127.0.0.1:8765/callback",
      "registry_migrated": true,
      "extra_allowed_hosts": ["prodhost:8443"],
      "chatbot_approval_ttl_min": 30,
      "sources": {"enabled": "app", "public_base": "app", "jarvis_client_id": "default",
                  "jarvis_callback_port": "env", "extra_allowed_hosts": "app", "chatbot_approval_ttl_min": "default",
                  "dcr_enabled": "default"},
      "secrets": {"service_token": "env", "totp_enc_key": "generated"},
      "status": {
        "listener_running": true,
        "mcp_reachable": true,
        "last_report_at": "2026-12-02T17:00:00.000000Z",
        "settings_applied": true,
        "kill_switch": false,
        "enrolled_users": 1,
        "active_sessions": 1,
        "sessions": [{"id": "a1b2c3d4e5f6", "username": "pranav", "client_id": "jarvis", "client_name": "Jarvis",
                      "created_at": "2026-12-02T16:00:00.000000Z", "last_used_at": "2026-12-02T16:55:00.000000Z",
                      "expires_at": "2026-12-03T16:00:00.000000Z"}],
        "lockouts": [{"scope": "user", "username": "pranav", "until": "2026-12-02T17:15:00.000000Z"},
                     {"scope": "global", "username": null, "until": "2026-12-02T17:05:00.000000Z"}],
        "schema_hash": "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1",
        "mcp_schema_hash": "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1"
      },
      "commands": [
        {"id": "c0ffee01", "kind": "revoke_session", "summary": "Revoke session a1b2c3d4", "status": "done",
         "created_at": "2026-12-02T16:58:00.000000Z", "done_at": "2026-12-02T16:58:04.000000Z", "result": "Revoked 1 session"}
      ],
      "updated_at": "2026-12-02T16:30:00.000000Z",
      "updated_by": "pranav",
      "dcr_enabled": false,
      "mcp_url": "https://prodhost.tail1234.ts.net:8443/mcp",
      "clients": [
        {"client_id": "jarvis", "name": "Jarvis", "redirect_uris": ["http://127.0.0.1:8765/callback"], "enabled": true,
         "status": "approved", "origin": "migrated", "builtin": false, "loopback_any_port": true,
         "created_at": "2026-12-01T09:00:00.000000Z", "created_by": null, "approved_at": "2026-12-01T09:00:00.000000Z", "approved_by": null,
         "last_used_at": "2026-12-02T16:55:00.000000Z", "active_sessions": 1, "add_command": null,
         "preset": "jarvis", "logo": "jarvis", "monogram": "J",
         "setup_steps": [{"text":"In Jarvis, open Integrations › MCP servers › Add server. Name it intellistock and enter the address:","code":"https://prodhost.tail1234.ts.net:8443/mcp"},{"text":"Set Access to Sign in. Under Advanced, enter the client ID:","code":"jarvis"},{"text":"Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.","code":null}]},
        {"client_id": "claude-code", "name": "Claude Code", "redirect_uris": ["http://localhost/callback"], "enabled": true,
         "status": "approved", "origin": "operator", "builtin": false, "loopback_any_port": true,
         "created_at": "2026-12-01T10:00:00.000000Z", "created_by": "pranav",
         "approved_at": "2026-12-01T10:00:00.000000Z", "approved_by": "pranav",
         "last_used_at": null, "active_sessions": 0,
         "add_command": "claude mcp add --transport http --client-id claude-code intellistock https://prodhost.tail1234.ts.net:8443/mcp",
         "preset": "claude-code", "logo": "claudecode", "monogram": "CC",
         "setup_steps": [{"text":"In a terminal, add the server:","code":"claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://prodhost.tail1234.ts.net:8443/mcp"},{"text":"Sign in: run /mcp in Claude Code and choose intellistock, or run:","code":"claude mcp login intellistock"}]},
        {"client_id": "dcr_7f3a9c", "name": "Raycast", "redirect_uris": ["http://127.0.0.1:61234/callback"], "enabled": false,
         "status": "pending", "origin": "dcr", "builtin": false, "loopback_any_port": true,
         "created_at": "2026-12-02T16:50:00.000000Z", "created_by": null, "approved_at": null, "approved_by": null,
         "last_used_at": null, "active_sessions": 0, "add_command": null,
         "preset": null, "logo": null, "monogram": "R", "setup_steps": []}
      ],
      "client_presets": [
        {
          "key": "claude-code",
          "name": "Claude Code",
          "summary": "Anthropic's coding agent in your terminal",
          "client_id": "claude-code",
          "redirect_uris": [
            "http://localhost/callback",
            "http://127.0.0.1/callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://code.claude.com/docs/en/mcp",
          "logo": "claudecode",
          "monogram": "CC",
          "connected": true,
          "connected_client_id": "claude-code",
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "In a terminal, add the server:",
              "code": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://prodhost.tail1234.ts.net:8443/mcp"
            },
            {
              "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
              "code": "claude mcp login intellistock"
            }
          ]
        },
        {
          "key": "codex",
          "name": "Codex CLI",
          "summary": "OpenAI's coding agent in your terminal",
          "client_id": "codex",
          "redirect_uris": [
            "http://127.0.0.1/callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://learn.chatgpt.com/docs/extend/mcp?surface=cli",
          "logo": "codex",
          "monogram": "Cx",
          "connected": false,
          "connected_client_id": null,
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "In a terminal, add the server:",
              "code": "codex mcp add intellistock --url https://prodhost.tail1234.ts.net:8443/mcp --oauth-client-id codex"
            },
            {
              "text": "Or add it to ~/.codex/config.toml:",
              "code": "[mcp_servers.intellistock]\nurl = \"https://prodhost.tail1234.ts.net:8443/mcp\"\nscopes = [\"mcp\"]\noauth_resource = \"https://prodhost.tail1234.ts.net:8443/mcp\"\n\n[mcp_servers.intellistock.oauth]\nclient_id = \"codex\""
            },
            {
              "text": "Codex prints the callback address it signs in with (http://127.0.0.1:<port>/callback/…). Add it to this app's redirect URIs under Connected apps; the port doesn't matter.",
              "code": null
            },
            {
              "text": "Sign in:",
              "code": "codex mcp login intellistock"
            }
          ]
        },
        {
          "key": "claude-ai",
          "name": "Claude Desktop & claude.ai",
          "summary": "Custom connector in the Claude apps",
          "client_id": "claude-ai",
          "redirect_uris": [
            "https://claude.ai/api/mcp/auth_callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": false,
          "needs_dcr": false,
          "needs_public": true,
          "docs_url": "https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp",
          "logo": "claude",
          "monogram": "Cl",
          "connected": false,
          "connected_client_id": null,
          "available": false,
          "unavailable_reason": "Needs a public address. This app connects from the cloud, which can't reach a private address like this one.",
          "steps": [
            {
              "text": "In Claude, open Customize › Connectors, then + Add › Add custom connector, and enter:",
              "code": "https://prodhost.tail1234.ts.net:8443/mcp"
            },
            {
              "text": "Under OAuth client, choose Use your own OAuth client and enter the client ID:",
              "code": "claude-ai"
            },
            {
              "text": "Choose Connect and sign in.",
              "code": null
            }
          ]
        },
        {
          "key": "chatgpt",
          "name": "ChatGPT",
          "summary": "Custom MCP server in ChatGPT",
          "client_id": "chatgpt",
          "redirect_uris": [
            "https://chatgpt.com/connector_platform_oauth_redirect"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": false,
          "needs_dcr": false,
          "needs_public": true,
          "docs_url": "https://developers.openai.com/api/docs/guides/custom-mcp-server",
          "logo": "openai",
          "monogram": "GP",
          "connected": false,
          "connected_client_id": null,
          "available": false,
          "unavailable_reason": "Needs a public address. This app connects from the cloud, which can't reach a private address like this one.",
          "steps": [
            {
              "text": "In ChatGPT, open Plugins, then + › Add custom MCP server, and enter:",
              "code": "https://prodhost.tail1234.ts.net:8443/mcp"
            },
            {
              "text": "Choose OAuth with static credentials and enter the client ID:",
              "code": "chatgpt"
            },
            {
              "text": "ChatGPT shows the callback URL it signs in with. Add it to this app's redirect URIs under Connected apps if it isn't there.",
              "code": null
            },
            {
              "text": "ChatGPT asks you to sign in the first time it uses a tool.",
              "code": null
            }
          ]
        },
        {
          "key": "cursor",
          "name": "Cursor",
          "summary": "AI code editor",
          "client_id": "cursor",
          "redirect_uris": [
            "http://localhost/callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://cursor.com/docs/context/mcp",
          "logo": "cursor",
          "monogram": "Cu",
          "connected": false,
          "connected_client_id": null,
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "Add the server to ~/.cursor/mcp.json:",
              "code": "{\"mcpServers\": {\"intellistock\": {\"url\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"auth\": {\"CLIENT_ID\": \"cursor\", \"scopes\": [\"mcp\"]}}}}"
            },
            {
              "text": "In Cursor's MCP settings, sign in to intellistock.",
              "code": null
            }
          ]
        },
        {
          "key": "vscode",
          "name": "VS Code",
          "summary": "GitHub Copilot in VS Code",
          "client_id": "vscode",
          "redirect_uris": [
            "http://127.0.0.1/",
            "https://vscode.dev/redirect"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
          "logo": "visualstudiocode",
          "monogram": "VS",
          "connected": false,
          "connected_client_id": null,
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "Add the server to .mcp.json in your workspace (or ~/.copilot/mcp-config.json):",
              "code": "{\"mcpServers\": {\"intellistock\": {\"type\": \"http\", \"url\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"oauthClientId\": \"vscode\", \"tools\": [\"*\"]}}}"
            },
            {
              "text": "VS Code opens your browser to sign in the first time it connects, or choose Authenticate on the server.",
              "code": null
            }
          ]
        },
        {
          "key": "gemini-cli",
          "name": "Gemini CLI",
          "summary": "Google's agent in your terminal",
          "client_id": "gemini-cli",
          "redirect_uris": [
            "http://localhost/oauth/callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://geminicli.com/docs/tools/mcp-server/",
          "logo": "googlegemini",
          "monogram": "Ge",
          "connected": false,
          "connected_client_id": null,
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "Add the server to ~/.gemini/settings.json:",
              "code": "{\"mcpServers\": {\"intellistock\": {\"httpUrl\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"oauth\": {\"enabled\": true, \"clientId\": \"gemini-cli\", \"scopes\": [\"mcp\"], \"allowPrivateNetwork\": true}}}}"
            },
            {
              "text": "In Gemini CLI, sign in:",
              "code": "/mcp auth intellistock"
            }
          ]
        },
        {
          "key": "jarvis",
          "name": "Jarvis",
          "summary": "Your Jarvis assistant",
          "client_id": "jarvis",
          "redirect_uris": [
            "http://127.0.0.1/callback"
          ],
          "registration": "client_id",
          "registerable": true,
          "loopback": true,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": null,
          "logo": "jarvis",
          "monogram": "J",
          "connected": true,
          "connected_client_id": "jarvis",
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "In Jarvis, open Integrations › MCP servers › Add server. Name it intellistock and enter the address:",
              "code": "https://prodhost.tail1234.ts.net:8443/mcp"
            },
            {
              "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
              "code": "jarvis"
            },
            {
              "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
              "code": null
            }
          ]
        },
        {
          "key": "other",
          "name": "Other app",
          "summary": "Any MCP client",
          "client_id": "",
          "redirect_uris": [],
          "registration": "manual",
          "registerable": false,
          "loopback": false,
          "needs_dcr": false,
          "needs_public": false,
          "docs_url": "https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration",
          "logo": "modelcontextprotocol",
          "monogram": "+",
          "connected": false,
          "connected_client_id": null,
          "available": true,
          "unavailable_reason": null,
          "steps": [
            {
              "text": "Point the app at this server:",
              "code": "https://prodhost.tail1234.ts.net:8443/mcp"
            },
            {
              "text": "If the app asks for a client ID, add it here with Add app and the redirect URL the app shows, then enter the same client ID in the app.",
              "code": null
            },
            {
              "text": "If the app registers itself, turn on Let apps register themselves; it can't sign in until you approve it.",
              "code": null
            }
          ]
        }
      ]
    }
    """#

    static var full: JSON { try! JSON(data: Data(fullText.utf8)) }

    /// The full body with top-level keys replaced.
    static func settingsJSON(_ edits: [String: JSON] = [:]) -> JSON {
        var o = full.orderedObjectValue
        for (key, value) in edits { o[key] = value }
        return .object(o)
    }

    static func settings(_ edits: [String: JSON] = [:]) -> McpSettings {
        McpSettings(json: settingsJSON(edits))
    }

    /// The full body with keys of `status` replaced.
    static func settings(status edits: [String: JSON]) -> McpSettings {
        var status = full["status"].orderedObjectValue
        for (key, value) in edits { status[key] = value }
        return settings(["status": .object(status)])
    }

    /// MCP off, nothing configured.
    static let blank = McpSettings(json: [
        "enabled": false, "public_base": nil, "rp_id": nil, "jarvis_client_id": "jarvis",
        "jarvis_callback_port": nil, "jarvis_redirect_uri": nil, "extra_allowed_hosts": [],
        "chatbot_approval_ttl_min": nil, "status": ["listener_running": false, "mcp_reachable": false],
        "commands": [],
    ])

    static func command(_ id: String, status: String) -> JSON {
        ["id": .string(id), "kind": "revoke_session", "summary": "Revoke session a1b2c3d4",
         "status": .string(status), "created_at": "2026-12-02T17:01:00Z", "done_at": nil, "result": nil]
    }

    static func encode(_ v: JSON) -> String { (try? v.dartEncoded()) ?? "" }

    /// One of the full body's clients: `jarvis`, `claude-code` or the pending `dcr_7f3a9c`.
    static func client(_ id: String) -> McpClient {
        settings().clients.first { $0.clientId == id }!
    }

    /// The full body with only Jarvis registered (Claude Code's card not connected).
    static var jarvisOnly: McpSettings {
        var presets = full["client_presets"].arrayValue
        for i in presets.indices where presets[i]["key"].string == "claude-code" {
            var card = presets[i].orderedObjectValue
            card["connected"] = false
            card["connected_client_id"] = nil
            presets[i] = .object(card)
        }
        return settings(["clients": .array([full["clients"][0]]), "client_presets": .array(presets)])
    }

    /// One of the full body's platform cards, by key.
    static func preset(_ key: String) -> McpClientPreset {
        settings().preset(key)!
    }
}

/// Scripted `/mcp/settings` routes that record every call.
nonisolated final class FakeMcpSource: McpSettingsSource, @unchecked Sendable {
    private let lock = NSLock()

    private var _reads: [McpSettings]
    private var _readError: (any Error)?
    private var _updateResult: McpSettings?
    private var _updateError: (any Error)?
    private var _link = McpEnrollmentLink(json: ["link": "https://prodhost.tail1234.ts.net:8443/enroll?t=mcpen_x",
                                                 "username": "pranav", "expires_at": "2026-12-02T17:10:00Z"])
    private var _linkError: (any Error)?
    private var _command: McpCommand?
    private var _commandError: (any Error)?
    private var _clientResult: McpSettings?
    private var _clientError: (any Error)?
    private var _confirmResult: McpSettings?
    private var _confirmError: (any Error)?
    private var _withdrawResult: McpSettings?
    private var _guides: McpProxyGuides?
    private var _guidesError: (any Error)?
    private var _confirms: [String] = []
    private var _withdrawals = 0
    private var _guideRequests: [String?] = []

    private var _readCount = 0
    private var _updates: [(change: McpSettingsChange, password: String?)] = []
    private var _enrollments: [(username: String, password: String)] = []
    private var _revokes: [String] = []
    private var _revokeAlls: [String?] = []
    private var _clears: [(username: String?, password: String)] = []
    private var _clientAdds: [(client: McpNewClient, password: String)] = []
    private var _presetAdds: [(preset: McpPresetClient, password: String)] = []
    private var _clientRevokes: [String] = []
    private var _clientUpdates: [(clientId: String, change: McpClientChange, password: String?)] = []
    private var _clientRemoves: [String] = []

    /// Each `settings()` takes the next; the last one repeats.
    init(reads: [McpSettings] = [McpFixtures.settings()]) {
        _reads = reads
    }

    var reads: [McpSettings] { get { locked { _reads } } set { locked { _reads = newValue } } }
    var readError: (any Error)? { get { locked { _readError } } set { locked { _readError = newValue } } }
    var updateResult: McpSettings? { get { locked { _updateResult } } set { locked { _updateResult = newValue } } }
    var updateError: (any Error)? { get { locked { _updateError } } set { locked { _updateError = newValue } } }
    var link: McpEnrollmentLink { get { locked { _link } } set { locked { _link = newValue } } }
    var linkError: (any Error)? { get { locked { _linkError } } set { locked { _linkError = newValue } } }
    var command: McpCommand? { get { locked { _command } } set { locked { _command = newValue } } }
    var commandError: (any Error)? { get { locked { _commandError } } set { locked { _commandError = newValue } } }
    /// What the client routes answer with; nil repeats the current read.
    var clientResult: McpSettings? { get { locked { _clientResult } } set { locked { _clientResult = newValue } } }
    var clientError: (any Error)? { get { locked { _clientError } } set { locked { _clientError = newValue } } }
    var confirmResult: McpSettings? { get { locked { _confirmResult } } set { locked { _confirmResult = newValue } } }
    var confirmError: (any Error)? { get { locked { _confirmError } } set { locked { _confirmError = newValue } } }
    var withdrawResult: McpSettings? { get { locked { _withdrawResult } } set { locked { _withdrawResult = newValue } } }
    var guides: McpProxyGuides? { get { locked { _guides } } set { locked { _guides = newValue } } }
    var guidesError: (any Error)? { get { locked { _guidesError } } set { locked { _guidesError = newValue } } }
    var confirms: [String] { locked { _confirms } }
    var withdrawals: Int { locked { _withdrawals } }
    var guideRequests: [String?] { locked { _guideRequests } }

    var readCount: Int { locked { _readCount } }
    var updates: [(change: McpSettingsChange, password: String?)] { locked { _updates } }
    var enrollments: [(username: String, password: String)] { locked { _enrollments } }
    var revokes: [String] { locked { _revokes } }
    var revokeAlls: [String?] { locked { _revokeAlls } }
    var clears: [(username: String?, password: String)] { locked { _clears } }
    var clientAdds: [(client: McpNewClient, password: String)] { locked { _clientAdds } }
    var presetAdds: [(preset: McpPresetClient, password: String)] { locked { _presetAdds } }
    var clientRevokes: [String] { locked { _clientRevokes } }
    var clientUpdates: [(clientId: String, change: McpClientChange, password: String?)] { locked { _clientUpdates } }
    var clientRemoves: [String] { locked { _clientRemoves } }

    func settings() async throws -> McpSettings {
        try locked {
            _readCount += 1
            if let _readError { throw _readError }
            guard let next = _reads.first else { throw ApiError(message: "No settings scripted.", statusCode: 500) }
            if _reads.count > 1 { _reads.removeFirst() }
            return next
        }
    }

    func update(_ change: McpSettingsChange, password: String?) async throws -> McpSettings {
        try locked {
            _updates.append((change: change, password: password))
            if let _updateError { throw _updateError }
            return _updateResult ?? _reads.first ?? McpFixtures.settings()
        }
    }

    func createEnrollmentLink(username: String, password: String) async throws -> McpEnrollmentLink {
        try locked {
            _enrollments.append((username: username, password: password))
            if let _linkError { throw _linkError }
            return _link
        }
    }

    func revokeSession(_ sessionId: String) async throws -> McpCommand? {
        try locked {
            _revokes.append(sessionId)
            if let _commandError { throw _commandError }
            return _command
        }
    }

    func revokeAllSessions(username: String?) async throws -> McpCommand? {
        try locked {
            _revokeAlls.append(username)
            if let _commandError { throw _commandError }
            return _command
        }
    }

    func revokeClientSessions(_ clientId: String) async throws -> McpCommand? {
        try locked {
            _clientRevokes.append(clientId)
            if let _commandError { throw _commandError }
            return _command
        }
    }

    func clearLockouts(username: String?, password: String) async throws -> McpCommand? {
        try locked {
            _clears.append((username: username, password: password))
            if let _commandError { throw _commandError }
            return _command
        }
    }

    func addClient(_ client: McpNewClient, password: String) async throws -> McpSettings {
        try locked {
            _clientAdds.append((client: client, password: password))
            return try clientAnswer()
        }
    }

    func addPreset(_ preset: McpPresetClient, password: String) async throws -> McpSettings {
        try locked {
            _presetAdds.append((preset: preset, password: password))
            return try clientAnswer()
        }
    }

    func updateClient(_ clientId: String, _ change: McpClientChange, password: String?) async throws -> McpSettings {
        try locked {
            _clientUpdates.append((clientId: clientId, change: change, password: password))
            return try clientAnswer()
        }
    }

    func removeClient(_ clientId: String) async throws -> McpSettings {
        try locked {
            _clientRemoves.append(clientId)
            return try clientAnswer()
        }
    }

    func confirmPublic(password: String) async throws -> McpSettings {
        try locked {
            _confirms.append(password)
            if let _confirmError { throw _confirmError }
            return _confirmResult ?? _reads.first ?? McpFixtures.settings()
        }
    }

    func withdrawPublic() async throws -> McpSettings {
        try locked {
            _withdrawals += 1
            if let _commandError { throw _commandError }
            return _withdrawResult ?? _reads.first ?? McpFixtures.settings()
        }
    }

    func proxyGuides(publicBase: String?) async throws -> McpProxyGuides {
        try locked {
            _guideRequests.append(publicBase)
            if let _guidesError { throw _guidesError }
            guard let _guides else { throw ApiError(message: "Not Found", statusCode: 404) }
            return _guides
        }
    }

    /// Called with the lock held.
    private func clientAnswer() throws -> McpSettings {
        if let _clientError { throw _clientError }
        return _clientResult ?? _reads.first ?? McpFixtures.settings()
    }

    private func locked<T>(_ body: () throws -> T) rethrows -> T {
        try lock.withLock(body)
    }
}

/// A `PollingSleep` that returns at once and records each wait.
nonisolated final class McpSleepLog: @unchecked Sendable {
    private let lock = NSLock()
    private var _waits: [Duration] = []

    var waits: [Duration] { lock.withLock { _waits } }

    var sleep: PollingSleep {
        { [self] duration in
            lock.withLock { _waits.append(duration) }
            await Task.yield()
        }
    }
}
