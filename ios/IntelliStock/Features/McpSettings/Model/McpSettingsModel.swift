import Foundation
import Observation

/// What the password sheet is for. Each one needs the operator's password.
nonisolated enum McpPrompt: Hashable, Sendable, Identifiable {
    /// Turning MCP on; also asks for the public address when the server has none.
    case turnOn(needsAddress: Bool)
    /// Saving settings that restart the MCP server.
    case save(McpSettingsChange)
    case enroll
    /// One user's lockout, or (nil) every lockout.
    case clearLockouts(username: String?)
    /// Adding an app by hand ("Other app").
    case addClient
    /// Connecting a platform card's app (`POST {"preset"}`).
    case connectPreset(McpClientPreset)
    /// Changing a client's name or redirect URIs.
    case editClient(McpClient)
    /// Approving a pending client, or turning a client back on.
    case enableClient(McpClient)
    /// Letting apps register themselves.
    case allowRegistration
    /// The Proxy step's save: the address, proxies, header and exposure.
    case publicAccess(McpSettingsChange)
    /// Raising an app's access tier (and every change to Jarvis's).
    case setTier(McpClient, McpTier)
    /// The session limits: two pickers, then the password.
    case sessionLifetime
    /// Turning the authenticator code fallback on or off; `live`: public
    /// sign-in is open, so it pauses until confirmed again.
    case totpFallback(on: Bool, live: Bool)

    var id: Self { self }
}

/// How a public sign-in confirmation ended.
nonisolated enum McpConfirmOutcome: Hashable, Sendable {
    case confirmed
    /// 409: the address is private or a blocker fails; the server's words.
    /// The settings have been read again.
    case notReady(String)
    case failed(McpFailure)
}

/// Settings › MCP server: the on/off switch, the platform cards, the
/// connected apps, sign-in and security, the Advanced form, and the status
/// the API and the MCP container report. The approval devices come from the
/// shared `ApprovalDevicesModel`.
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
    /// The Advanced form. A read that lands while the operator edits keeps
    /// the fields they touched.
    var draft = McpSettingsDraft()
    /// Advanced is open (it starts closed).
    var advancedExpanded = false
    /// A switch or settings change is in flight.
    private(set) var saving = false
    /// Session ids with a revoke in flight; `allSessionsKey` for revoke all,
    /// `clientSessionsKey(id)` for one app's sessions.
    private(set) var revoking: Set<String> = []
    /// Client ids with a change in flight; `newClientKey` while one is added.
    private(set) var clientsBusy: Set<String> = []
    /// The settings form's last failure (a save that needed no password).
    var formFailure: McpFailure?
    /// Reading again after an action.
    private(set) var following = false
    /// Re-check is reading the settings.
    private(set) var checking = false

    let devices: ApprovalDevicesModel

    static let allSessionsKey = "*all*"
    static let newClientKey = "*new*"

    static func clientSessionsKey(_ clientId: String) -> String { "*client*:" + clientId }
    static func presetKey(_ key: String) -> String { "*preset*:" + key }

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
        return .turnOn(needsAddress: s.publicBase == nil)
    }

    /// Turns MCP on with the password; `publicBase` is the sheet's field when
    /// it asked for one. Nil when it worked.
    func turnOn(password: String, publicBase: String?) async -> McpFailure? {
        var change = McpSettingsChange(enabled: true)
        if let publicBase {
            let base = publicBase.trimmingCharacters(in: .whitespacesAndNewlines)
            if base.isEmpty { return McpFailure(message: "Enter the public address.") }
            change.publicBase = .some(base)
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
    private func send(_ change: McpSettingsChange, password: String?, followUp: McpFollowUp = .settings) async -> McpFailure? {
        guard !saving else { return McpFailure(message: "Another change is still saving. Try again in a moment.") }
        saving = true
        defer { saving = false }
        do {
            let value = try await repository().update(change, password: password)
            adopt(value, saved: change)
            formFailure = nil
            startFollowUp(followUp, rounds: followUp == .readiness ? Self.readinessRounds : Self.followUpRounds)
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

    /// Ends every session of one app; no password. Throws the failure.
    func endSessions(of clientId: String) async throws {
        try await runCommand(key: Self.clientSessionsKey(clientId)) { try await $0.revokeClientSessions(clientId) }
    }

    /// Sets how long chatbot approvals wait (nil: never expire); no password. Nil when it worked.
    func setApprovalExpiry(_ minutes: Int?) async -> McpFailure? {
        let ttl = minutes == 0 ? nil : minutes
        guard ttl != settings.value?.chatbotApprovalTtlMin else { return nil }
        return await save(McpSettingsChange(chatbotApprovalTtlMin: .some(ttl)), password: nil)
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

    /// Connects a platform card's app with the password: the server fills in
    /// its name, id and redirect URIs. Nil when it worked.
    func connectPreset(_ preset: McpClientPreset, password: String) async -> McpFailure? {
        if preset.isOther { return McpFailure(message: "Add this app with its own client ID.") }
        if preset.connected { return McpFailure(message: "\(preset.name) is already connected.") }
        return await changeClient(Self.presetKey(preset.key)) {
            try await $0.addPreset(McpPresetClient(key: preset.key), password: password)
        }
    }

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

    // MARK: Public access

    /// Re-reads every 2 s for up to 14 s after the Proxy step saves.
    static let readinessRounds = 7

    /// Saves the Proxy step with the password, then reads again until the
    /// readiness blockers pass (or 14 s). Nil when it worked.
    func savePublicAccess(_ change: McpSettingsChange, password: String) async -> McpFailure? {
        if change.isEmpty { return nil }
        return await send(change, password: password, followUp: .readiness)
    }

    /// The proxy guides for `publicBase` (the saved address when nil).
    func proxyGuides(for publicBase: String?) async -> Result<McpProxyGuides, McpFailure> {
        do {
            return .success(try await repository().proxyGuides(publicBase: publicBase))
        } catch {
            return .failure(McpFailure(error))
        }
    }

    /// Re-check: one read, with `checking` set meanwhile.
    func recheck() async {
        guard !checking else { return }
        checking = true
        defer { checking = false }
        await refresh()
    }

    /// Allows public sign-in with the password. A 409 reads the settings
    /// again, so the readiness list shows what the server found.
    func confirmPublic(password: String) async -> McpConfirmOutcome {
        guard !saving else { return .failed(McpFailure(message: "Another change is still saving. Try again in a moment.")) }
        saving = true
        defer { saving = false }
        do {
            adopt(try await repository().confirmPublic(password: password))
            startFollowUp(.settings)
            return .confirmed
        } catch {
            if let api = error as? ApiError, api.statusCode == 409 {
                await refresh()
                return .notReady(api.message)
            }
            return .failed(McpFailure(error))
        }
    }

    /// Stops public sign-in; no password. Throws the failure.
    func withdrawPublic() async throws {
        guard !saving else { throw McpFailure(message: "Another change is still saving. Try again in a moment.") }
        saving = true
        defer { saving = false }
        do {
            adopt(try await repository().withdrawPublic())
            startFollowUp(.settings)
        } catch {
            throw McpFailure(error)
        }
    }

    /// Moving `client` to `tier` needs the password: raising a registry
    /// app's, and any change to Jarvis's.
    func tierNeedsPassword(_ client: McpClient, _ tier: McpTier) -> Bool {
        guard let s = settings.value else { return true }
        if s.isJarvis(client) { return true }
        return tier.raises(from: s.tier(of: client))
    }

    /// Sets an app's access tier. Jarvis's goes through the settings
    /// (`jarvis_tier`, always with the password); lowering another app's
    /// sends no password. Nil when it worked.
    func setTier(_ client: McpClient, _ tier: McpTier, password: String?) async -> McpFailure? {
        guard let s = settings.value else { return McpFailure(message: "The settings haven't loaded yet.") }
        if s.tier(of: client) == tier { return nil }
        let needsPassword = tierNeedsPassword(client, tier)
        if needsPassword, password?.isEmpty ?? true { return McpFailure(passwordMessage: "Enter your password.") }
        if s.isJarvis(client) {
            return await send(McpSettingsChange(jarvisTier: tier), password: password)
        }
        let secret = needsPassword ? password : nil
        return await changeClient(client.clientId) {
            try await $0.updateClient(client.clientId, McpClientChange(tier: tier), password: secret)
        }
    }

    /// Saves the session limits with the password. Nil when it worked.
    func saveSessionLifetime(idle: Int, max: Int, password: String) async -> McpFailure? {
        guard let exposure = settings.value?.exposure else { return McpFailure(message: "This server can't change session limits.") }
        switch mcpSessionLifetimeChange(exposure, idle: idle, max: max) {
        case .failure(let failure): return failure
        case .success(let change) where change.isEmpty: return nil
        case .success(let change): return await send(change, password: password)
        }
    }

    /// Turns the authenticator code fallback on or off, with the password. Nil when it worked.
    func setTotpFallback(_ on: Bool, password: String) async -> McpFailure? {
        await send(McpSettingsChange(totpFallback: on), password: password)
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
    func startFollowUp(_ target: McpFollowUp, rounds: Int = McpSettingsModel.followUpRounds) {
        followTask?.cancel()
        following = true
        let sleep = sleep
        followTask = Task { [weak self] in
            for _ in 1...max(rounds, 1) {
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

/// The one status line under the switch, and the Settings row's subtitle:
/// "Off", or "On · reachable · 2 apps signed in".
nonisolated func mcpStatusLine(_ s: McpSettings) -> String {
    guard s.enabled else { return "Off" }
    var parts = ["On"]
    if !s.status.mcpReachable {
        parts.append("not reachable")
    } else if s.status.settingsApplied == false {
        parts.append("restarting")
    } else {
        parts.append("reachable")
    }
    if s.clients.isEmpty {
        if let n = s.status.activeSessions, n > 0 { parts.append(n == 1 ? "1 session" : "\(n) sessions") }
    } else {
        let signedIn = s.clients.filter { $0.activeSessions > 0 }.count
        if signedIn > 0 { parts.append(signedIn == 1 ? "1 app signed in" : "\(signedIn) apps signed in") }
    }
    return parts.joined(separator: " · ")
}

/// The status line's dot.
nonisolated func mcpStatusTone(_ s: McpSettings) -> DSStatusTone {
    guard s.enabled else { return .off }
    if !s.status.mcpReachable { return .error }
    if s.status.settingsApplied == false || !mcpProblems(s).isEmpty { return .warn }
    return .live
}

/// Something wrong enough to show above everything else.
nonisolated struct McpProblem: Hashable, Sendable, Identifiable {
    let title: String
    /// The server's own words, at most 10 lines.
    var details: [String] = []

    var id: String { title }
}

/// What the header warns about. Empty when all is well, and while MCP is
/// off except for apps waiting for approval.
nonisolated func mcpProblems(_ s: McpSettings) -> [McpProblem] {
    var out: [McpProblem] = []
    let st = s.status
    if s.enabled {
        if !st.mcpReachable {
            out.append(McpProblem(title: "The MCP server isn't reachable. It hasn't reported in for over 30 seconds."))
        } else if st.settingsApplied == false {
            out.append(McpProblem(title: "Restarting to apply your changes."))
        }
        if let problems = mcpConfigProblems(st) {
            out.append(McpProblem(title: "The MCP server isn't fully configured.", details: problems))
        }
        if st.killSwitch == true {
            out.append(McpProblem(title: "The kill switch is on. Apps can't use IntelliStock."))
        }
        if st.schemaMismatch {
            out.append(McpProblem(title: "The MCP server runs a different API schema. Redeploy it to match."))
        }
    }
    let pending = s.pendingClients
    if pending.count == 1 {
        out.append(McpProblem(title: "\(pending[0].name) is waiting for your approval."))
    } else if pending.count > 1 {
        out.append(McpProblem(title: "\(pending.count) apps are waiting for your approval."))
    }
    return out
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

/// A lockout's title: the user, "Address 203.0.113.7", "Network 203.0.113.0/24",
/// or "Every user" for the global one.
nonisolated func mcpLockoutTitle(_ lockout: McpLockout) -> String {
    switch lockout.scope {
    case "global": "Every user"
    case "ip": "Address \(lockout.address ?? "unknown")"
    case "net": "Network \(lockout.address ?? "unknown")"
    default: lockout.username ?? "Unknown user"
    }
}

/// A connected app's state word and dot: "Waiting for approval", "On" or "Off".
nonisolated func mcpClientStatus(_ client: McpClient) -> (label: String, tone: DSStatusTone) {
    if client.isPending { return ("Waiting for approval", .warn) }
    return client.enabled ? ("On", .positive) : ("Off", .off)
}

/// A connected app's line: "Last used 2h ago · 1 session", "Never used",
/// "Off · Last used 3d ago" or "Waiting for approval".
nonisolated func mcpClientSubtitle(_ client: McpClient, now: Date) -> String {
    if client.isPending { return "Waiting for approval" }
    var parts: [String] = []
    if !client.enabled { parts.append("Off") }
    if let used = client.lastUsedAt {
        parts.append("Last used \(fmtRelative(used, now: now).lowercased())")
    } else if client.enabled {
        parts.append("Never used")
    }
    if client.enabled, client.activeSessions > 0 {
        parts.append(client.activeSessions == 1 ? "1 session" : "\(client.activeSessions) sessions")
    }
    return parts.joined(separator: " · ")
}

/// Where an app came from, for its detail sheet.
nonisolated func mcpClientOriginLabel(_ client: McpClient) -> String? {
    switch client.origin {
    case .dcr?: "Registered itself"
    case .migrated?: "Moved from the old sign-in settings"
    case .operator?: client.createdBy.map { "Added by \($0)" } ?? "Added in the app"
    case .builtin?, nil: nil
    }
}

/// A platform card's short status: "Connected", "Set up", or why it can't work here.
nonisolated func mcpPresetStatus(_ preset: McpClientPreset) -> (label: String, tone: DSStatusTone?) {
    if preset.connected { return ("Connected", .positive) }
    if !preset.available { return (preset.needsPublic ? "Needs a public address" : "Needs an address", nil) }
    return ("Set up", nil)
}

/// The same, on this server: a cloud app on a public address whose sign-in
/// the operator hasn't confirmed reads "Public sign-in not confirmed".
nonisolated func mcpPresetStatus(_ preset: McpClientPreset, in s: McpSettings) -> (label: String, tone: DSStatusTone?) {
    if preset.needsPublic, preset.available, !preset.connected,
       let exposure = s.exposure, exposure.isPublic, !exposure.publicConfirmed {
        return ("Public sign-in not confirmed", .warn)
    }
    return mcpPresetStatus(preset)
}

/// The chatbot approval expiry in words: "Never", "15 min", "1 h", "1 day".
nonisolated func mcpExpiryLabel(_ minutes: Int?) -> String {
    guard let minutes, minutes > 0 else { return "Never" }
    if minutes % 1440 == 0 { return minutes == 1440 ? "1 day" : "\(minutes / 1440) days" }
    if minutes % 60 == 0 { return "\(minutes / 60) h" }
    return "\(minutes) min"
}

/// The expiry menu's choices, with the current value when it is not one of them.
nonisolated func mcpExpiryOptions(current: Int?) -> [Int?] {
    var minutes = [5, 15, 30, 60, 240, 1440]
    if let current, current > 0, !minutes.contains(current) { minutes.append(current) }
    return [nil] + minutes.sorted().map(Optional.some)
}
