import Foundation
@testable import IntelliStock

// Fixtures and a scripted source for the MCP settings suites. The bodies
// follow the HTTP contract for GET /mcp/settings and its actions.

nonisolated enum McpFixtures {
    static let apiHash = String(repeating: "a1", count: 32)
    static let mcpHash = String(repeating: "b2", count: 32)

    /// The contract's example GET body, every field set.
    static let fullText = #"""
    {
      "enabled": true,
      "public_base": "https://server7.tail1234.ts.net:8443",
      "rp_id": "server7.tail1234.ts.net",
      "jarvis_client_id": "jarvis",
      "jarvis_callback_port": 8765,
      "jarvis_redirect_uri": "http://127.0.0.1:8765/callback",
      "extra_allowed_hosts": ["server7:8443"],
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
      "mcp_url": "https://server7.tail1234.ts.net:8443/mcp",
      "clients": [
        {"client_id": "jarvis", "name": "Jarvis", "redirect_uris": ["http://127.0.0.1:8765/callback"], "enabled": true,
         "status": "approved", "origin": "builtin", "builtin": true, "loopback_any_port": false,
         "created_at": null, "created_by": null, "approved_at": null, "approved_by": null,
         "last_used_at": "2026-12-02T16:55:00.000000Z", "active_sessions": 1, "add_command": null},
        {"client_id": "claude-code", "name": "Claude Code", "redirect_uris": ["http://localhost/callback"], "enabled": true,
         "status": "approved", "origin": "operator", "builtin": false, "loopback_any_port": true,
         "created_at": "2026-12-01T10:00:00.000000Z", "created_by": "pranav",
         "approved_at": "2026-12-01T10:00:00.000000Z", "approved_by": "pranav",
         "last_used_at": null, "active_sessions": 0,
         "add_command": "claude mcp add --transport http --client-id claude-code intellistock https://server7.tail1234.ts.net:8443/mcp"},
        {"client_id": "dcr_7f3a9c", "name": "Cursor", "redirect_uris": ["http://127.0.0.1:61234/callback"], "enabled": false,
         "status": "pending", "origin": "dcr", "builtin": false, "loopback_any_port": true,
         "created_at": "2026-12-02T16:50:00.000000Z", "created_by": null, "approved_at": null, "approved_by": null,
         "last_used_at": null, "active_sessions": 0, "add_command": null}
      ],
      "client_presets": [
        {"key": "claude-code", "name": "Claude Code", "client_id": "claude-code", "redirect_uris": ["http://localhost/callback"]}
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

    /// The full body with only Jarvis registered.
    static var jarvisOnly: McpSettings {
        settings(["clients": .array([full["clients"][0]])])
    }
}

/// Scripted `/mcp/settings` routes that record every call.
nonisolated final class FakeMcpSource: McpSettingsSource, @unchecked Sendable {
    private let lock = NSLock()

    private var _reads: [McpSettings]
    private var _readError: (any Error)?
    private var _updateResult: McpSettings?
    private var _updateError: (any Error)?
    private var _link = McpEnrollmentLink(json: ["link": "https://server7.tail1234.ts.net:8443/enroll?t=mcpen_x",
                                                 "username": "pranav", "expires_at": "2026-12-02T17:10:00Z"])
    private var _linkError: (any Error)?
    private var _command: McpCommand?
    private var _commandError: (any Error)?
    private var _clientResult: McpSettings?
    private var _clientError: (any Error)?

    private var _readCount = 0
    private var _updates: [(change: McpSettingsChange, password: String?)] = []
    private var _enrollments: [(username: String, password: String)] = []
    private var _revokes: [String] = []
    private var _revokeAlls: [String?] = []
    private var _clears: [(username: String?, password: String)] = []
    private var _clientAdds: [(client: McpNewClient, password: String)] = []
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

    var readCount: Int { locked { _readCount } }
    var updates: [(change: McpSettingsChange, password: String?)] { locked { _updates } }
    var enrollments: [(username: String, password: String)] { locked { _enrollments } }
    var revokes: [String] { locked { _revokes } }
    var revokeAlls: [String?] { locked { _revokeAlls } }
    var clears: [(username: String?, password: String)] { locked { _clears } }
    var clientAdds: [(client: McpNewClient, password: String)] { locked { _clientAdds } }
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
