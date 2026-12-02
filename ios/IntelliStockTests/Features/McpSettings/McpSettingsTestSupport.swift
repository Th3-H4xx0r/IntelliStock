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
                  "jarvis_callback_port": "env", "extra_allowed_hosts": "app", "chatbot_approval_ttl_min": "default"},
      "secrets": {"service_token": "env", "totp_enc_key": "generated"},
      "status": {
        "listener_running": true,
        "mcp_reachable": true,
        "last_report_at": "2026-12-02T17:00:00.000000Z",
        "settings_applied": true,
        "kill_switch": false,
        "enrolled_users": 1,
        "active_sessions": 1,
        "sessions": [{"id": "a1b2c3d4e5f6", "username": "pranav", "client_id": "jarvis",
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
      "updated_by": "pranav"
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

    private var _readCount = 0
    private var _updates: [(change: McpSettingsChange, password: String?)] = []
    private var _enrollments: [(username: String, password: String)] = []
    private var _revokes: [String] = []
    private var _revokeAlls: [String?] = []
    private var _clears: [(username: String?, password: String)] = []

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

    var readCount: Int { locked { _readCount } }
    var updates: [(change: McpSettingsChange, password: String?)] { locked { _updates } }
    var enrollments: [(username: String, password: String)] { locked { _enrollments } }
    var revokes: [String] { locked { _revokes } }
    var revokeAlls: [String?] { locked { _revokeAlls } }
    var clears: [(username: String?, password: String)] { locked { _clears } }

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
