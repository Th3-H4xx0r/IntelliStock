import Foundation
import Observation

/// What the password sheet is for. Each one needs the operator's password.
nonisolated enum McpPrompt: Hashable, Sendable, Identifiable {
    /// Turning MCP on; also asks for the public address and the callback port
    /// when the server has none.
    case turnOn(needsAddress: Bool, needsPort: Bool)
    /// Saving settings that restart the MCP server.
    case save(McpSettingsChange)
    case enroll
    /// One user's lockout, or (nil) every lockout.
    case clearLockouts(username: String?)
    /// Adding a client; the form starts from the preset when there is one.
    case addClient(McpClientPreset?)
    /// Changing a client's name or redirect URIs.
    case editClient(McpClient)
    /// Approving a pending client, or turning a client back on.
    case enableClient(McpClient)
    /// Letting apps register themselves.
    case allowRegistration

    var id: Self { self }
}

/// Settings › Security › MCP (Jarvis): the on/off switch, the settings form,
/// the status the API and the MCP container report, and the actions
/// (clients, enrollment links, sessions, lockouts). The approval devices come
/// from the shared `ApprovalDevicesModel`.
///
/// After anything the MCP container has to apply (a command, a settings
/// change), the settings are read again every 2 s, up to 8 times, until the
/// container has caught up (`McpFollowUp`), so a command moves from pending
/// to done and "restarting to apply" clears.
/// The password is never stored: each call takes it and drops it.
@Observable
final class McpSettingsModel {
    static let followUpInterval: Duration = .seconds(2)
    static let followUpRounds = 8

    private(set) var settings: Loadable<McpSettings> = .loading
    /// The settings form. A read that lands while the operator edits keeps
    /// the fields they touched.
    var draft = McpSettingsDraft()
    /// The row's disclosure.
    var expanded = false
    /// A switch or settings change is in flight.
    private(set) var saving = false
    /// Session ids with a revoke in flight; `allSessionsKey` for revoke all.
    private(set) var revoking: Set<String> = []
    /// Client ids with a change in flight; `newClientKey` while one is added.
    private(set) var clientsBusy: Set<String> = []
    /// The settings form's last failure (a save that needed no password).
    var formFailure: McpFailure?
    /// Reading again after an action.
    private(set) var following = false

    let devices: ApprovalDevicesModel

    static let allSessionsKey = "*all*"
    static let newClientKey = "*new*"

    @ObservationIgnored private let repository: () -> any McpSettingsSource
    @ObservationIgnored private let sleep: PollingSleep
    /// The server values the draft was last seeded from.
    @ObservationIgnored private var seed: McpSettingsDraft?
    @ObservationIgnored private var followTask: Task<Void, Never>?

    init(repository: @escaping () -> any McpSettingsSource, devices: ApprovalDevicesModel,
         sleep: @escaping PollingSleep = realPollingSleep) {
        self.repository = repository
        self.devices = devices
        self.sleep = sleep
    }

    /// The server has no `/mcp/settings`.
    var isUnsupported: Bool {
        guard let error = settings.error else { return false }
        return mcpSettingsErrorText(error) == kMcpSettingsNotOnServer
    }

    /// The form differs from the server's values (Revert puts them back).
    var isDraftDirty: Bool {
        guard let seed else { return false }
        return draft != seed
    }

    /// The draft differs from what the server holds (unparseable counts as a change).
    var pendingChange: Result<McpSettingsChange, McpFailure>? {
        guard let current = settings.value else { return nil }
        let result = draft.change(from: current)
        if case .success(let change) = result, change.isEmpty { return nil }
        return result
    }

    // MARK: Loading

    /// The first read, and a retry: a failure shows; a cancelled read changes nothing.
    func load() async {
        let result = await settings.refreshing { try await self.repository().settings() }
        if case .loaded(let value) = result {
            adopt(value)
        } else {
            settings = result
        }
    }

    /// A read after an action: a failure keeps what is on screen.
    func refresh() async {
        guard let value = try? await repository().settings() else { return }
        adopt(value)
    }

    /// Shows `value`. The draft takes the new server values in every field
    /// the operator hasn't edited, and in every field `saved` just sent.
    private func adopt(_ value: McpSettings, saved: McpSettingsChange? = nil) {
        settings = .loaded(value)
        let fresh = McpSettingsDraft(value)
        var next = seed.map { draft.rebased(from: $0, to: fresh) } ?? fresh
        if let saved { next = next.resetting(saved, to: fresh) }
        draft = next
        seed = fresh
    }

    // MARK: On and off

    /// The sheet the switch opens when turned on.
    func turnOnPrompt() -> McpPrompt? {
        guard let s = settings.value else { return nil }
        return .turnOn(needsAddress: s.publicBase == nil, needsPort: s.jarvisCallbackPort == nil)
    }

    /// Turns MCP on with the password; `publicBase` and `callbackPort` are the
    /// sheet's fields when it asked for them. Nil when it worked.
    func turnOn(password: String, publicBase: String?, callbackPort: String?) async -> McpFailure? {
        var change = McpSettingsChange(enabled: true)
        if let publicBase {
            let base = publicBase.trimmingCharacters(in: .whitespacesAndNewlines)
            if base.isEmpty { return McpFailure(message: "Enter the public address.") }
            change.publicBase = .some(base)
        }
        if let callbackPort {
            switch McpSettingsDraft.port(callbackPort) {
            case .failure(let failure): return failure
            case .success(nil): return McpFailure(message: "Enter the Jarvis callback port.")
            case .success(let port?): change.jarvisCallbackPort = .some(port)
            }
        }
        return await send(change, password: password)
    }

    /// Turns MCP off; no password. Throws the failure.
    func turnOff() async throws {
        if let failure = await send(McpSettingsChange(enabled: false), password: nil) {
            throw failure
        }
    }

    // MARK: Settings

    /// Puts the form back to the server's values.
    func revertDraft() {
        draft = seed ?? settings.value.map(McpSettingsDraft.init) ?? McpSettingsDraft()
        formFailure = nil
    }

    /// Saves `change`, with the password when it needs one. Nil when it
    /// worked. The fields it sent take the server's values; other unsaved
    /// edits stay.
    func save(_ change: McpSettingsChange, password: String?) async -> McpFailure? {
        await send(change, password: change.requiresPassword(current: settings.value) ? password : nil)
    }

    /// A 409 means the settings changed elsewhere since they were read: the
    /// failure shows the server's detail and the settings are read again.
    private func send(_ change: McpSettingsChange, password: String?) async -> McpFailure? {
        guard !saving else { return McpFailure(message: "Another change is still saving. Try again in a moment.") }
        saving = true
        defer { saving = false }
        do {
            let value = try await repository().update(change, password: password)
            adopt(value, saved: change)
            formFailure = nil
            startFollowUp(.settings)
            return nil
        } catch {
            if (error as? ApiError)?.statusCode == 409 { await refresh() }
            return McpFailure(error)
        }
    }

    // MARK: Actions

    /// A single-use enrollment link for `username`. The caller shows it once
    /// and keeps it nowhere.
    func createEnrollmentLink(username: String, password: String) async -> Result<McpEnrollmentLink, McpFailure> {
        let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { return .failure(McpFailure(message: "Enter a username.")) }
        do {
            let link = try await repository().createEnrollmentLink(username: name, password: password)
            startFollowUp(.commands)
            return .success(link)
        } catch {
            return .failure(McpFailure(error))
        }
    }

    /// Revokes one session; no password. Throws the failure.
    func revoke(sessionId: String) async throws {
        try await runCommand(key: sessionId) { try await $0.revokeSession(sessionId) }
    }

    /// Revokes every session; no password. Throws the failure.
    func revokeAll() async throws {
        try await runCommand(key: Self.allSessionsKey) { try await $0.revokeAllSessions(username: nil) }
    }

    /// Clears one user's lockout, or every lockout. Nil when it worked.
    func clearLockouts(username: String?, password: String) async -> McpFailure? {
        do {
            let command = try await repository().clearLockouts(username: username, password: password)
            record(command)
            return nil
        } catch {
            return McpFailure(error)
        }
    }

    private func runCommand(key: String, _ body: (any McpSettingsSource) async throws -> McpCommand?) async throws {
        guard !revoking.contains(key) else { return }
        revoking.insert(key)
        defer { revoking.remove(key) }
        do {
            record(try await body(repository()))
        } catch {
            throw McpFailure(error)
        }
    }

    /// Shows a command the server accepted at the top of the list, then
    /// follows it until the container has run it.
    private func record(_ command: McpCommand?) {
        if let command, var value = settings.value {
            value.commands.removeAll { $0.id == command.id }
            value.commands.insert(command, at: 0)
            settings = .loaded(value)
        }
        startFollowUp(command.map { .command($0.id) } ?? .commands)
    }

    // MARK: Clients

    /// Adds the client in `draft` with the password. Nil when it worked.
    func addClient(_ draft: McpClientDraft, password: String) async -> McpFailure? {
        switch draft.newClient(in: settings.value) {
        case .failure(let failure): return failure
        case .success(let client):
            return await changeClient(Self.newClientKey) { try await $0.addClient(client, password: password) }
        }
    }

    /// Saves the name and redirect URIs in `draft` to `client`, with the password. Nil when it worked.
    func updateClient(_ client: McpClient, draft: McpClientDraft, password: String) async -> McpFailure? {
        switch draft.change(from: client, in: settings.value) {
        case .failure(let failure): return failure
        case .success(let change) where change.isEmpty: return McpFailure(message: "Nothing changed.")
        case .success(let change):
            return await changeClient(client.clientId) { try await $0.updateClient(client.clientId, change, password: password) }
        }
    }

    /// Approves a pending client, or turns one back on; needs the password. Nil when it worked.
    func enableClient(_ clientId: String, password: String) async -> McpFailure? {
        await changeClient(clientId) { try await $0.updateClient(clientId, McpClientChange(enabled: true), password: password) }
    }

    /// Turns a client off and ends its sessions; no password. Throws the failure.
    func turnOffClient(_ clientId: String) async throws {
        if let failure = await changeClient(clientId, { try await $0.updateClient(clientId, McpClientChange(enabled: false), password: nil) }) {
            throw failure
        }
    }

    /// Removes a client and ends its sessions; no password. Throws the failure.
    func removeClient(_ clientId: String) async throws {
        if let failure = await changeClient(clientId, { try await $0.removeClient(clientId) }) {
            throw failure
        }
    }

    /// Lets apps register themselves (needs the password), or stops it (needs none). Nil when it worked.
    func setRegistration(_ on: Bool, password: String?) async -> McpFailure? {
        await save(McpSettingsChange(dcrEnabled: on), password: password)
    }

    /// Runs one client request and shows the settings it answers with. A 409
    /// means the clients changed elsewhere: the settings are read again.
    private func changeClient(_ key: String, _ body: (any McpSettingsSource) async throws -> McpSettings) async -> McpFailure? {
        guard !clientsBusy.contains(key) else {
            return McpFailure(message: "Another change is still saving. Try again in a moment.")
        }
        clientsBusy.insert(key)
        defer { clientsBusy.remove(key) }
        do {
            adopt(try await body(repository()))
            startFollowUp(.settings)
            return nil
        } catch {
            if (error as? ApiError)?.statusCode == 409 { await refresh() }
            return McpFailure(error)
        }
    }

    // MARK: Following up

    /// Reads the settings every `followUpInterval`, up to `followUpRounds`
    /// times, until `target` is settled.
    func startFollowUp(_ target: McpFollowUp) {
        followTask?.cancel()
        following = true
        let sleep = sleep
        followTask = Task { [weak self] in
            for _ in 1...Self.followUpRounds {
                do { try await sleep(Self.followUpInterval) } catch { return }
                guard let self, !Task.isCancelled else { return }
                await self.refresh()
                if let value = self.settings.value, target.isSettled(value) { break }
            }
            guard !Task.isCancelled else { return }
            self?.following = false
        }
    }

    /// The screen went away: stop reading.
    func stopFollowUp() {
        followTask?.cancel()
        followTask = nil
        following = false
    }

    /// Waits for the current follow-up to finish (tests).
    func followUpFinished() async {
        await followTask?.value
    }
}

// MARK: - Presentation

/// The collapsed row's one line: "Off", or "On · 1 session · MCP server reachable".
nonisolated func mcpStatusLine(_ s: McpSettings) -> String {
    guard s.enabled else { return "Off" }
    var parts = ["On"]
    if s.status.killSwitch == true { parts.append("kill switch set") }
    if let n = s.status.activeSessions { parts.append(n == 1 ? "1 session" : "\(n) sessions") }
    if !s.status.mcpReachable {
        parts.append("MCP server not reachable")
    } else if s.status.settingsApplied == false {
        parts.append("restarting to apply")
    } else {
        parts.append("MCP server reachable")
    }
    return parts.joined(separator: " · ")
}

/// The status block's warning when the MCP server reports incomplete or
/// invalid settings: its problems, at most 10. Nil unless `configured` is false.
nonisolated func mcpConfigProblems(_ status: McpServerStatus) -> [String]? {
    guard status.configured == false else { return nil }
    return Array(status.problems.prefix(10))
}

/// A schema hash's short form: its first 12 characters.
nonisolated func mcpShortHash(_ hash: String?) -> String {
    guard let hash, !hash.isEmpty else { return "—" }
    return String(hash.prefix(12))
}

/// "pending" → "Pending", and its dot. A command sent while MCP is off waits
/// for it to be turned on.
nonisolated func mcpCommandStatus(_ status: String, enabled: Bool = true) -> (label: String, tone: DSStatusTone) {
    switch status {
    case "pending": (enabled ? "Pending" : "Runs when MCP is turned on", .warn)
    case "done": ("Done", .neutral)
    case "failed": ("Failed", .error)
    case "expired": ("Expired", .off)
    default: (status.isEmpty ? "Unknown" : status.capitalized, .off)
    }
}

/// A command's line: its result when it has one, then when it was sent.
nonisolated func mcpCommandSubtitle(_ command: McpCommand, now: Date) -> String {
    var parts: [String] = []
    if let result = command.result { parts.append(result) }
    if let created = command.createdAt { parts.append(fmtRelative(created, now: now)) }
    return parts.joined(separator: " · ")
}

/// A session's line: "Claude Code · used 5m ago · expires Dec 3, 2026, 4:00 PM".
/// The client's name, else its id.
nonisolated func mcpSessionSubtitle(_ session: McpSession, now: Date) -> String {
    var parts: [String] = []
    if let client = session.clientLabel { parts.append(client) }
    if let used = session.lastUsedAt {
        parts.append("used \(fmtRelative(used, now: now).lowercased())")
    } else {
        parts.append("never used")
    }
    if let expires = session.expiresAt { parts.append("expires \(fmtDateTime(expires))") }
    return parts.joined(separator: " · ")
}

/// A lockout's title: the user, or "Every user" for the global one.
nonisolated func mcpLockoutTitle(_ lockout: McpLockout) -> String {
    lockout.isGlobal ? "Every user" : (lockout.username ?? "Unknown user")
}

/// A client's state word and dot: "Waiting for approval", "On" or "Off".
nonisolated func mcpClientStatus(_ client: McpClient) -> (label: String, tone: DSStatusTone) {
    if client.isPending { return ("Waiting for approval", .warn) }
    return client.enabled ? ("On", .positive) : ("Off", .off)
}

/// A client's line: "Built in · jarvis · 1 session · used 5m ago". A
/// self-registered client says so; a new one just shows its id.
nonisolated func mcpClientSubtitle(_ client: McpClient, now: Date) -> String {
    var parts: [String] = []
    if client.builtin {
        parts.append("Built in")
    } else if client.origin == .dcr {
        parts.append("Registered itself")
    }
    parts.append(client.clientId)
    if client.activeSessions > 0 {
        parts.append(client.activeSessions == 1 ? "1 session" : "\(client.activeSessions) sessions")
    }
    if let used = client.lastUsedAt { parts.append("used \(fmtRelative(used, now: now).lowercased())") }
    return parts.joined(separator: " · ")
}
