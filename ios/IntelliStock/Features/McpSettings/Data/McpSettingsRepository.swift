import Foundation

/// The `/mcp/settings` routes, as Settings › MCP server uses them.
nonisolated protocol McpSettingsSource: Sendable {
    func settings() async throws -> McpSettings
    func update(_ change: McpSettingsChange, password: String?) async throws -> McpSettings
    func createEnrollmentLink(username: String, password: String) async throws -> McpEnrollmentLink
    func revokeSession(_ sessionId: String) async throws -> McpCommand?
    /// Every session, or every session of `username`.
    func revokeAllSessions(username: String?) async throws -> McpCommand?
    /// Every session of one app.
    func revokeClientSessions(_ clientId: String) async throws -> McpCommand?
    /// One user's lockout, or (`username` nil) every lockout, the global one too.
    func clearLockouts(username: String?, password: String) async throws -> McpCommand?
    func addClient(_ client: McpNewClient, password: String) async throws -> McpSettings
    /// Adds a platform card's app; the server fills in its name, id and redirect URIs.
    func addPreset(_ preset: McpPresetClient, password: String) async throws -> McpSettings
    func updateClient(_ clientId: String, _ change: McpClientChange, password: String?) async throws -> McpSettings
    func removeClient(_ clientId: String) async throws -> McpSettings
    /// Allows public sign-in on the address in force. 409 while it is private or a blocker fails.
    func confirmPublic(password: String) async throws -> McpSettings
    /// Stops public sign-in; no password.
    func withdrawPublic() async throws -> McpSettings
    /// How to put each supported reverse proxy in front of `publicBase` (the saved address when nil).
    func proxyGuides(publicBase: String?) async throws -> McpProxyGuides
}

/// A 2xx whose body isn't the shape the contract promises.
nonisolated let kMcpUnexpectedResponse = ApiError(message: "The server sent an unexpected response.")

/// Data access for `/mcp/settings`. Non-2xx answers throw the `ApiError` the
/// client builds, with the status, the `detail`, a 400's `errors`, a 403's
/// password `code` and a 429's wait; `McpFailure` turns it into what the
/// screen shows. Bodies that carry the password are never logged.
nonisolated struct McpSettingsRepository: McpSettingsSource {
    let client: ApiClient

    /// `GET /mcp/settings`.
    func settings() async throws -> McpSettings {
        try Self.settings(from: try await client.get("/mcp/settings"))
    }

    /// `PUT /mcp/settings` with only the changed fields, and the password
    /// when the change needs it. Answers with the settings as `GET` does.
    func update(_ change: McpSettingsChange, password: String?) async throws -> McpSettings {
        try Self.settings(from: try await client.put("/mcp/settings", body: change.body(password: password)))
    }

    /// `POST /mcp/settings/enrollment-link` (201).
    func createEnrollmentLink(username: String, password: String) async throws -> McpEnrollmentLink {
        let body = JSONObject([("username", .string(username)), ("password", .string(password))])
        let link = McpEnrollmentLink(json: try await client.post("/mcp/settings/enrollment-link", body: .object(body)))
        guard !link.link.isEmpty else { throw kMcpUnexpectedResponse }
        return link
    }

    /// `POST /mcp/settings/sessions/revoke` `{"session_id"}` (202).
    func revokeSession(_ sessionId: String) async throws -> McpCommand? {
        let body = JSONObject([("session_id", .string(sessionId))])
        return Self.command(from: try await client.post("/mcp/settings/sessions/revoke", body: .object(body)))
    }

    /// `POST /mcp/settings/sessions/revoke` `{"all": true}`, with the username to limit it to one user.
    func revokeAllSessions(username: String?) async throws -> McpCommand? {
        var pairs: [(String, JSON)] = [("all", .bool(true))]
        if let username { pairs.append(("username", .string(username))) }
        return Self.command(from: try await client.post("/mcp/settings/sessions/revoke", body: .object(JSONObject(pairs))))
    }

    /// `POST /mcp/settings/sessions/revoke` `{"client_id"}` (202): every session of one app.
    func revokeClientSessions(_ clientId: String) async throws -> McpCommand? {
        let body = JSONObject([("client_id", .string(clientId))])
        return Self.command(from: try await client.post("/mcp/settings/sessions/revoke", body: .object(body)))
    }

    /// `POST /mcp/settings/lockouts/clear` `{"username", "password"}` (202).
    func clearLockouts(username: String?, password: String) async throws -> McpCommand? {
        let body = JSONObject([("username", JSON(username)), ("password", .string(password))])
        return Self.command(from: try await client.post("/mcp/settings/lockouts/clear", body: .object(body)))
    }

    /// `POST /mcp/settings/clients` (201): the client is approved and on at once.
    /// Answers with the settings as `GET` does.
    func addClient(_ newClient: McpNewClient, password: String) async throws -> McpSettings {
        try Self.settings(from: try await client.post("/mcp/settings/clients", body: newClient.body(password: password)))
    }

    /// `POST /mcp/settings/clients` `{"preset", "password"}` (201): a platform
    /// card's app, approved and on at once. Answers with the settings as `GET` does.
    func addPreset(_ preset: McpPresetClient, password: String) async throws -> McpSettings {
        try Self.settings(from: try await client.post("/mcp/settings/clients", body: preset.body(password: password)))
    }

    /// `PUT /mcp/settings/clients/{client_id}` with only the changed fields,
    /// and the password unless the change only turns the client off.
    func updateClient(_ clientId: String, _ change: McpClientChange, password: String?) async throws -> McpSettings {
        let body = change.body(password: change.requiresPassword ? password : nil)
        return try Self.settings(from: try await client.put(Self.clientPath(clientId), body: body))
    }

    /// `DELETE /mcp/settings/clients/{client_id}`: no password. Its sessions are revoked.
    func removeClient(_ clientId: String) async throws -> McpSettings {
        try Self.settings(from: try await client.delete(Self.clientPath(clientId)))
    }

    /// `POST /mcp/settings/public-exposure/confirm` `{"password"}`. Answers
    /// with the settings as `GET` does; 409 `{detail, public_readiness}`
    /// while the address is private or a blocker fails.
    func confirmPublic(password: String) async throws -> McpSettings {
        let body = JSONObject([("password", .string(password))])
        return try Self.settings(from: try await client.post("/mcp/settings/public-exposure/confirm", body: .object(body)))
    }

    /// `POST /mcp/settings/public-exposure/withdraw` `{}`: no password.
    func withdrawPublic() async throws -> McpSettings {
        try Self.settings(from: try await client.post("/mcp/settings/public-exposure/withdraw", body: .object(JSONObject())))
    }

    /// `GET /mcp/settings/proxy-guides?public_base=…`; without an address the server uses the saved one.
    func proxyGuides(publicBase: String?) async throws -> McpProxyGuides {
        var query: [String: JSON] = [:]
        if let publicBase, !publicBase.isEmpty { query["public_base"] = .string(publicBase) }
        let data = try await client.get("/mcp/settings/proxy-guides", query: query)
        guard data.isObject else { throw kMcpUnexpectedResponse }
        return McpProxyGuides(json: data)
    }

    /// The client's path, its id one percent-encoded segment.
    private static func clientPath(_ clientId: String) -> String {
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/")
        return "/mcp/settings/clients/" + (clientId.addingPercentEncoding(withAllowedCharacters: allowed) ?? clientId)
    }

    private static func settings(from data: JSON) throws -> McpSettings {
        guard data.isObject else { throw kMcpUnexpectedResponse }
        return McpSettings(json: data)
    }

    /// The `{"command": …}` a 202 carries; nil when it has none.
    private static func command(from data: JSON) -> McpCommand? {
        let command = McpCommand(json: data["command"])
        return command.id.isEmpty ? nil : command
    }
}

/// Shown when the route itself is missing: the server predates MCP settings.
nonisolated let kMcpSettingsNotOnServer = "This server doesn't have MCP settings yet. Update the backend, then try again."

/// A failed MCP settings request, as the screen shows it: a 403 password
/// problem goes next to the password field, a 400's problems are listed, a
/// 429 says when to try again, anything else is one line.
nonisolated struct McpFailure: Error, LocalizedError, Hashable, Sendable {
    /// The line to show; nil when the failure is only a password problem.
    var message: String?
    /// A 400's problems, in the server's order.
    var problems: [String] = []
    /// A 403 `password_required` / `password_incorrect`, shown at the password field.
    var passwordMessage: String?
    /// A 429's wait.
    var retryAfterSeconds: Int?

    init(message: String? = nil, problems: [String] = [], passwordMessage: String? = nil, retryAfterSeconds: Int? = nil) {
        self.message = message
        self.problems = problems
        self.passwordMessage = passwordMessage
        self.retryAfterSeconds = retryAfterSeconds
    }

    init(_ error: any Error) {
        if let failure = error as? McpFailure {
            self = failure
            return
        }
        guard let api = error as? ApiError else {
            self.init(message: error.localizedDescription)
            return
        }
        switch api.statusCode {
        case 403 where api.code == "password_required":
            self.init(passwordMessage: Self.passwordText(api, fallback: "Enter your password."))
        case 403 where api.code == "password_incorrect":
            self.init(passwordMessage: Self.passwordText(api, fallback: "That password is incorrect."))
        case 400:
            self.init(message: api.message, problems: api.errors)
        case 429:
            if let wait = api.retryAfterSeconds {
                self.init(message: "Too many attempts. Try again in \(mcpWaitText(wait)).", retryAfterSeconds: wait)
            } else {
                self.init(message: api.message)
            }
        case 404 where Self.isRouteMiss(api):
            self.init(message: kMcpSettingsNotOnServer)
        default:
            self.init(message: api.message)
        }
    }

    /// The lines above the actions: a 400's problems, else the message.
    var lines: [String] {
        if !problems.isEmpty { return problems }
        return message.map { [$0] } ?? []
    }

    /// One line for a toast or a row.
    var text: String {
        let all = lines
        if !all.isEmpty { return all.joined(separator: " ") }
        return passwordMessage ?? "Something went wrong."
    }

    var errorDescription: String? { text }

    private static func passwordText(_ api: ApiError, fallback: String) -> String {
        api.message.isEmpty || api.message == ApiError.from(status: 403, body: nil, transport: nil).message
            ? fallback : api.message
    }

    /// FastAPI's "Not Found", or a 404 with no detail at all.
    private static func isRouteMiss(_ api: ApiError) -> Bool {
        api.message == "Not Found" || api.message == ApiError.from(status: 404, body: nil, transport: nil).message
    }
}

/// The message for a failed load: `McpFailure`'s line.
nonisolated func mcpSettingsErrorText(_ error: any Error) -> String {
    McpFailure(error).text
}

/// A wait in words: "30 s", "2 min" (rounded up).
nonisolated func mcpWaitText(_ seconds: Int) -> String {
    if seconds < 60 { return "\(max(seconds, 1)) s" }
    return "\((seconds + 59) / 60) min"
}
