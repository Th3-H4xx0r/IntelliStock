import SwiftUI
import UIKit
import UniformTypeIdentifiers

// Settings › Security › MCP (Jarvis). The row holds the on/off switch and a
// one-line status; tapping it opens the settings, status and actions as
// sections right below the Security card. Turning MCP on, saving settings
// that restart the MCP server, adding, editing, approving or turning on a
// client, letting apps register themselves, enrollment links and clearing
// lockouts ask for the operator's password in `McpPasswordSheet`.

/// The MCP row: the switch, and the disclosure that shows `McpSettingsSections`.
struct McpSettingsRow: View {
    @Bindable var model: McpSettingsModel
    @Binding var prompt: McpPrompt?
    @Binding var confirm: ConfirmRequest?
    @Binding var toast: Toast?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        // The switch sits beside the row, not in it: the row combines its
        // children for VoiceOver, which would swallow the switch.
        HStack(spacing: 12) {
            Button {
                withAnimation(DSMotion.standard(reduceMotion: reduceMotion)) { model.expanded.toggle() }
            } label: {
                SettingsRow(icon: "hub", tile: "server.rack", title: "MCP (Jarvis)", subtitle: subtitle) {
                    Image(systemName: "chevron.down")
                        .font(.system(size: 13))
                        .foregroundStyle(DS.Text.faint)
                        .rotationEffect(.degrees(model.expanded ? 180 : 0))
                        .accessibilityHidden(true)
                }
            }
            .buttonStyle(.plain)
            .accessibilityHint(model.expanded ? "Hides the MCP settings" : "Shows the MCP settings")

            switchControl
        }
        .task(id: model.expanded) {
            guard model.expanded else { return }
            await model.refresh()
            await model.devices.load()
        }
    }

    private var subtitle: String {
        switch model.settings {
        case .loading: "Loading…"
        case .failed(let error): mcpSettingsErrorText(error)
        case .loaded(let s): mcpStatusLine(s)
        }
    }

    @ViewBuilder
    private var switchControl: some View {
        if model.saving || model.settings.isLoading {
            ProgressView()
                .controlSize(.small)
        } else {
            // Shows the server's value: it flips only once the server agrees.
            Toggle(isOn: Binding(
                get: { model.settings.value?.enabled ?? false },
                set: { on in on ? turnOn() : confirmTurnOff() }
            )) { EmptyView() }
                .fixedSize()
                .disabled(model.settings.value == nil)
                .accessibilityLabel("MCP (Jarvis)")
        }
    }

    private func turnOn() {
        prompt = model.turnOnPrompt()
    }

    private func confirmTurnOff() {
        let model = model
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Turn off MCP",
            body: "Jarvis loses access within a few seconds. Turning it back on needs your password.",
            confirmLabel: "Turn off",
            role: .destructive,
            onConfirm: {
                try await model.turnOff()
                toast.wrappedValue = Toast("MCP is off", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }
}

/// What the MCP row opens: status, settings, clients, enrollment, sessions,
/// lockouts, approval devices and recent commands, each a section.
struct McpSettingsSections: View {
    @Bindable var model: McpSettingsModel
    /// This iPhone's approver device id on this server, if registered.
    let thisDeviceId: String?
    @Binding var prompt: McpPrompt?
    @Binding var confirm: ConfirmRequest?
    @Binding var toast: Toast?

    static let settingsHelp = "On and off apply in seconds, with no redeploy. Changing the address, port, client id or hosts restarts the MCP server automatically (about 10 s). Changing the public address means enrolling again: passkeys are bound to the host name."

    var body: some View {
        switch model.settings {
        case .loading:
            DSSection("MCP status") { skeleton }
        case .failed(let error):
            DSSection("MCP status", style: .plain) {
                ErrorRow(message: mcpSettingsErrorText(error), onRetry: model.isUnsupported ? nil : {
                    Task { await model.load() }
                })
                .dsClearRow()
            }
        case .loaded(let s):
            statusSection(s)
            settingsSection(s)
            if s.supportsClients {
                clientsSection(s)
            }
            enrollmentSection(s)
            sessionsSection(s)
            lockoutsSection(s)
            devicesSection
            commandsSection(s)
        }
    }

    private var skeleton: some View {
        VStack(alignment: .leading, spacing: 8) {
            Skeleton(width: 140, height: 14)
            Skeleton(width: 90, height: 12)
        }
        .accessibilityElement()
        .accessibilityLabel("Loading")
    }

    // MARK: Status

    private func statusSection(_ s: McpSettings) -> some View {
        let st = s.status
        return DSSection("MCP status", rowMinHeight: 44) {
            if let problems = mcpConfigProblems(st) {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        DSStatusDot(.warn)
                        Text("MCP server not configured")
                            .font(DS.Font.body)
                            .foregroundStyle(DS.Text.label)
                    }
                    ForEach(Array(problems.enumerated()), id: \.offset) { _, problem in
                        // Verbatim: the server's words, never read as Markdown.
                        Text(verbatim: problem)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.leading, 18)
                    }
                }
                .padding(.vertical, 4)
                .accessibilityElement(children: .combine)
            }
            McpStatusRow("MCP server") {
                StatusDot(st.mcpReachable ? "Reachable" : "Not reachable",
                          tone: st.mcpReachable ? .live : (s.enabled ? .error : .off))
            }
            McpStatusRow("Last report") {
                if let at = st.lastReportAt {
                    RelativeTimeText(timestamp: at)
                        .foregroundStyle(DS.Text.primary)
                } else {
                    Text("Never").foregroundStyle(DS.Text.muted)
                }
            }
            McpStatusRow("Settings") {
                switch st.settingsApplied {
                case true?: StatusDot("Applied", tone: .positive)
                case false?: StatusDot("Restarting to apply", tone: .warn)
                case nil: Text("—").foregroundStyle(DS.Text.muted)
                }
            }
            McpStatusRow("Listener") {
                StatusDot(st.listenerRunning ? "Running" : "Not running", tone: st.listenerRunning ? .live : .off)
            }
            if st.killSwitch == true {
                McpStatusRow("Kill switch") { StatusDot("Set", tone: .error) }
            }
            DSKeyValueRow("Enrolled users", st.enrolledUsers.map(String.init) ?? "—")
            DSKeyValueRow("Active sessions", st.activeSessions.map(String.init) ?? "—")
            McpStatusRow("API schema") { hashText(st.schemaHash) }
            McpStatusRow("MCP schema") {
                if st.schemaMismatch {
                    HStack(spacing: 6) {
                        DSStatusDot(.warn)
                        hashText(st.mcpSchemaHash)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityValue("differs from the API's")
                } else {
                    hashText(st.mcpSchemaHash)
                }
            }
            McpStatusRow("Service token") { secretText(s.serviceToken) }
            McpStatusRow("TOTP key") { secretText(s.totpEncKey) }
            if let updated = s.updatedAt {
                DSKeyValueRow("Last change", s.updatedBy.map { "\(fmtRelative(updated)) by \($0)" } ?? fmtRelative(updated))
            }
        }
    }

    private func hashText(_ hash: String?) -> some View {
        Text(verbatim: mcpShortHash(hash))
            .font(DS.Font.mono)
            .foregroundStyle(DS.Text.primary)
    }

    @ViewBuilder
    private func secretText(_ source: McpSecretSource?) -> some View {
        switch source {
        case .missing?: StatusDot(McpSecretSource.missing.label, tone: .error)
        case let source?: Text(source.label).foregroundStyle(DS.Text.primary)
        case nil: Text("—").foregroundStyle(DS.Text.muted)
        }
    }

    // MARK: Settings

    private func settingsSection(_ s: McpSettings) -> some View {
        DSSection("MCP settings", footer: Self.settingsHelp) {
            settingsForm(s)
                .padding(.vertical, 12)
        }
    }

    private func settingsForm(_ s: McpSettings) -> some View {
        let pending = model.pendingChange
        let needsPassword: Bool = if case .success(let change)? = pending { change.requiresPassword(current: s) } else { false }
        return VStack(alignment: .leading, spacing: 16) {
            DSField("Public address", help: Self.help(s.rpId.map { "Passkey host: \($0)" }, source: s.source("public_base"))) {
                useServerValue(.publicBase, s)
            } content: {
                FormTextField("https://host.example.ts.net:8443", text: $model.draft.publicBase, mono: true, keyboard: .URL)
            }
            DSField("Jarvis callback port", help: Self.help(s.jarvisRedirectUri.map { "Redirect URI: \($0)" },
                                                          source: s.source("jarvis_callback_port"))) {
                useServerValue(.callbackPort, s)
            } content: {
                FormTextField("8765", text: $model.draft.callbackPort, mono: true, keyboard: .numberPad)
            }
            DSField("Client id", help: Self.help(nil, source: s.source("jarvis_client_id"))) {
                useServerValue(.clientId, s)
            } content: {
                FormTextField("jarvis", text: $model.draft.clientId, mono: true)
            }
            DSField("Extra allowed hosts", help: Self.help("Comma-separated host[:port]", source: s.source("extra_allowed_hosts"))) {
                useServerValue(.extraHosts, s)
            } content: {
                FormTextField("server7:8443", text: $model.draft.extraHosts, mono: true)
            }
            if model.draft.removesServerHosts(s) {
                FormNote("Saving removes the server's extra hosts.")
            }
            DSField("Chatbot approval expiry (minutes)", help: "Empty or 0: approvals never expire") {
                FormTextField("Never", text: $model.draft.approvalTtl, keyboard: .numberPad)
            }
            if let failure = model.formFailure {
                FormMessage(failure.lines.joined(separator: "\n"), tone: .error)
            }
            HStack(spacing: 8) {
                Button { save(s) } label: {
                    HStack(spacing: 6) {
                        if model.saving {
                            ProgressView()
                                .controlSize(.mini)
                                .tint(DS.Palette.onAccent)
                        }
                        Text("Save")
                    }
                }
                .buttonStyle(.dsPrimary)
                .disabled(pending == nil || model.saving)
                if pending != nil || model.isDraftDirty {
                    Button("Revert") { model.revertDraft() }
                        .buttonStyle(.dsGhost)
                        .disabled(model.saving)
                }
                Spacer(minLength: 0)
            }
            if needsPassword {
                Text("Saving asks for your password and restarts the MCP server.")
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// "Use server value" beside a field the app set: drops the app's value
    /// (needs the password, restarts the MCP server).
    @ViewBuilder
    private func useServerValue(_ field: McpSignInField, _ s: McpSettings) -> some View {
        if s.isAppValue(field) {
            Button("Use server value") {
                formEndEditing()
                prompt = .save(field.useServerValue)
            }
            .font(DS.Font.caption)
            .buttonStyle(.plain)
            .foregroundStyle(DS.Text.secondary)
            .disabled(model.saving)
        }
    }

    /// A field's help: what the server derives from it, and where its value comes from.
    private static func help(_ derived: String?, source: McpValueSource?) -> String? {
        var parts: [String] = []
        if let derived { parts.append(derived) }
        if source == .env { parts.append("From the server's environment") }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    private func save(_ s: McpSettings) {
        switch model.pendingChange {
        case nil:
            return
        case .failure(let failure)?:
            model.formFailure = failure
        case .success(let change)?:
            model.formFailure = nil
            if change.requiresPassword(current: s) {
                formEndEditing()
                prompt = .save(change)
            } else {
                let model = model
                let toast = $toast
                Task {
                    if let failure = await model.save(change, password: nil) {
                        model.formFailure = failure
                    } else {
                        toast.wrappedValue = Toast("Saved", style: .success)
                    }
                }
            }
        }
    }

    // MARK: Clients

    /// Jarvis first (read-only: its fields are the sign-in settings), then the
    /// other clients, the presets not added yet, Add client, and the
    /// registration switch.
    private func clientsSection(_ s: McpSettings) -> some View {
        let presets = s.clientPresets.filter { preset in !s.clients.contains { $0.clientId == preset.clientId } }
        let footer = s.mcpUrl.map { "Apps connect to \($0). Jarvis is built in: change it under MCP settings." }
            ?? "Jarvis is built in: change it under MCP settings."
        return DSSection("MCP clients", footer: footer) {
            ForEach(s.clients) { client in
                clientRow(client)
                    .padding(.vertical, 12)
            }
            ForEach(presets) { preset in
                InlineActionRow("Add \(preset.name)", systemImage: "plus") {
                    formEndEditing()
                    prompt = .addClient(preset)
                }
            }
            InlineActionRow("Add client", systemImage: "plus") {
                formEndEditing()
                prompt = .addClient(nil)
            }
            FormToggle("Let apps register themselves", note: "New apps stay off until you approve them here.", isOn: Binding(
                get: { model.settings.value?.dcrEnabled ?? false },
                set: { on in on ? allowRegistration() : stopRegistration() }
            ))
            .disabled(model.saving)
            .padding(.vertical, 8)
        }
    }

    private func clientRow(_ client: McpClient) -> some View {
        let status = mcpClientStatus(client)
        let line = mcpClientSubtitle(client, now: Date())
        return VStack(alignment: .leading, spacing: 12) {
            if client.isPending {
                // The long word goes under the name, so the name stays whole.
                EntityRow(client.name, subtitle: "\(status.label) · \(line)", subtitleLineLimit: 2) {
                    DSStatusDot(status.tone)
                }
            } else {
                EntityRow(client.name, subtitle: line, subtitleLineLimit: 2) {
                    StatusDot(status.label, tone: status.tone, font: DS.Font.caption)
                }
            }
            if !client.redirectUris.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(client.redirectUris, id: \.self) { uri in
                        Text(verbatim: uri)
                            .font(DS.Font.mono)
                            .foregroundStyle(DS.Text.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Redirect URIs")
                .accessibilityValue(client.redirectUris.joined(separator: ", "))
            }
            if let command = client.addCommand {
                addCommandBlock(command)
            }
            if !client.builtin {
                clientActions(client)
            }
        }
    }

    /// The `claude mcp add` command, selectable, with Copy.
    private func addCommandBlock(_ command: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Add it to Claude Code:")
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            Text(verbatim: command)
                .font(DS.Font.mono)
                .foregroundStyle(DS.Text.soft)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .dsInput(multiline: true)
            Button {
                UIPasteboard.general.string = command
                toast = Toast("Command copied", style: .success)
            } label: {
                Label("Copy", systemImage: "doc.on.doc")
            }
            .buttonStyle(.dsSecondary)
            .accessibilityLabel("Copy the command")
        }
    }

    @ViewBuilder
    private func clientActions(_ client: McpClient) -> some View {
        HStack(spacing: 8) {
            if model.clientsBusy.contains(client.clientId) {
                ProgressView()
                    .controlSize(.small)
            } else {
                if client.isPending {
                    Button("Approve") { prompt = .enableClient(client) }
                        .buttonStyle(.dsPrimary)
                } else if client.enabled {
                    Button("Turn off") { confirmTurnOffClient(client) }
                        .buttonStyle(.dsSecondary)
                } else {
                    Button("Turn on") { prompt = .enableClient(client) }
                        .buttonStyle(.dsSecondary)
                }
                Button("Edit") { prompt = .editClient(client) }
                    .buttonStyle(.dsSecondary)
                Button("Remove", role: .destructive) { confirmRemoveClient(client) }
                    .buttonStyle(.dsSecondary)
            }
            Spacer(minLength: 0)
        }
    }

    private func allowRegistration() {
        formEndEditing()
        prompt = .allowRegistration
    }

    /// Turning registration off needs no password and changes no client.
    private func stopRegistration() {
        let model = model
        let toast = $toast
        Task {
            if let failure = await model.setRegistration(false, password: nil) {
                toast.wrappedValue = Toast(failure.text, style: .error)
            } else {
                toast.wrappedValue = Toast("Apps can no longer register themselves", style: .success)
            }
        }
    }

    private func confirmTurnOffClient(_ client: McpClient) {
        let model = model
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Turn off \(client.name)",
            body: "\(client.name) can't sign in, and its sessions end within a few seconds. Turning it back on needs your password.",
            confirmLabel: "Turn off",
            role: .destructive,
            onConfirm: {
                try await model.turnOffClient(client.clientId)
                toast.wrappedValue = Toast("\(client.name) is off", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func confirmRemoveClient(_ client: McpClient) {
        let model = model
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Remove \(client.name)",
            body: "\(client.name) can't sign in, and its sessions end within a few seconds. Adding it again needs your password.",
            confirmLabel: "Remove",
            role: .destructive,
            onConfirm: {
                try await model.removeClient(client.clientId)
                toast.wrappedValue = Toast("\(client.name) removed", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    // MARK: Enrollment

    /// Links need MCP on and a public address (the server answers 409 otherwise).
    private func enrollmentSection(_ s: McpSettings) -> some View {
        let canEnroll = s.enabled && s.publicBase != nil
        return DSSection("MCP enrollment", footer: canEnroll
            ? "A single-use link that enrolls a passkey for Jarvis. Valid for 10 minutes."
            : "Turn MCP on with a public address to create enrollment links.") {
            InlineActionRow("Create enrollment link", systemImage: "link") { prompt = .enroll }
                .disabled(!canEnroll)
                .opacity(canEnroll ? 1 : 0.4)
        }
    }

    // MARK: Sessions

    private func sessionsSection(_ s: McpSettings) -> some View {
        let sessions = s.status.sessions
        let revokingAll = model.revoking.contains(McpSettingsModel.allSessionsKey)
        return DSSection(
            "MCP sessions",
            action: sessions.isEmpty ? nil : DSSectionAction("Revoke all", isDisabled: revokingAll) { confirmRevokeAll() }
        ) {
            if sessions.isEmpty {
                Text("No active sessions")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                ForEach(sessions) { session in
                    HStack(spacing: 12) {
                        EntityRow(session.username ?? "Unknown user",
                                  subtitle: mcpSessionSubtitle(session, now: Date()), subtitleLineLimit: 2)
                        if revokingAll || model.revoking.contains(session.id) {
                            ProgressView()
                                .controlSize(.small)
                        } else {
                            Button("Revoke", role: .destructive) { confirmRevoke(session) }
                                .buttonStyle(.dsSecondary)
                        }
                    }
                }
            }
        }
    }

    private func confirmRevoke(_ session: McpSession) {
        let model = model
        let toast = $toast
        let who = session.username.map { "\($0)'s" } ?? "This"
        let app = session.clientLabel ?? "Jarvis"
        confirm = ConfirmRequest(
            title: "Revoke session",
            body: "\(who) \(app) session ends within a few seconds. \(app) has to sign in again.",
            confirmLabel: "Revoke",
            role: .destructive,
            onConfirm: {
                try await model.revoke(sessionId: session.id)
                toast.wrappedValue = Toast(mcpCommandSentText("Revoking the session", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func confirmRevokeAll() {
        let model = model
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Revoke all sessions",
            body: "Every MCP session ends within a few seconds. Each app has to sign in again.",
            confirmLabel: "Revoke all",
            role: .destructive,
            onConfirm: {
                try await model.revokeAll()
                toast.wrappedValue = Toast(mcpCommandSentText("Revoking every session", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    // MARK: Lockouts

    private func lockoutsSection(_ s: McpSettings) -> some View {
        let lockouts = s.status.lockouts
        return DSSection(
            "MCP lockouts",
            action: lockouts.isEmpty ? nil : DSSectionAction("Clear all") { prompt = .clearLockouts(username: nil) }
        ) {
            if lockouts.isEmpty {
                Text("No lockouts")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                ForEach(lockouts) { lockout in
                    HStack(spacing: 12) {
                        EntityRow(mcpLockoutTitle(lockout), subtitle: lockout.until.map { "Locked until \(fmtDateTime($0))" })
                        Button("Clear") { prompt = .clearLockouts(username: lockout.clearUsername) }
                            .buttonStyle(.dsSecondary)
                    }
                }
            }
        }
    }

    // MARK: Approval devices

    @ViewBuilder
    private var devicesSection: some View {
        let devices = model.devices
        switch devices.devices {
        case .loading:
            DSSection("Approval devices") { skeleton }
        case .failed(let error):
            DSSection("Approval devices", style: .plain) {
                ErrorRow(message: approvalsErrorText(error)) { Task { await devices.load() } }
                    .dsClearRow()
            }
        case .loaded(let list):
            DSSection("Approval devices", footer: "iPhones that approve Jarvis's requests. Register this one under Jarvis approvals.") {
                if list.isEmpty {
                    Text("No approvers registered")
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.muted)
                } else {
                    ForEach(list) { device in
                        HStack(spacing: 12) {
                            EntityRow(device.name.isEmpty ? "Unnamed device" : device.name,
                                      subtitle: ApprovalDeviceSettingsView.approverSubtitle(device, isThisIPhone: device.id == thisDeviceId, now: Date()))
                            if devices.removing.contains(device.id) {
                                ProgressView()
                                    .controlSize(.small)
                            } else {
                                Button("Remove", role: .destructive) { confirmRemove(device) }
                                    .buttonStyle(.dsSecondary)
                            }
                        }
                    }
                }
            }
        }
    }

    private func confirmRemove(_ device: McpApprovalDevice) {
        let devices = model.devices
        let toast = $toast
        let isThisIPhone = device.id == thisDeviceId
        let who = device.name.isEmpty ? "This device" : device.name
        confirm = ConfirmRequest(
            title: isThisIPhone ? "Remove this iPhone" : "Remove approver",
            body: isThisIPhone
                ? "This iPhone stops approving Jarvis's requests until you register it again."
                : "\(who) stops approving Jarvis's requests.",
            confirmLabel: "Remove",
            role: .destructive,
            onConfirm: {
                if let message = await devices.remove(device.id) {
                    toast.wrappedValue = Toast(message, style: .error)
                }
            }
        )
    }

    // MARK: Recent commands

    private func commandsSection(_ s: McpSettings) -> some View {
        DSSection("Recent MCP commands") {
            if s.commands.isEmpty {
                Text("No commands yet")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                ForEach(s.commands) { command in
                    let status = mcpCommandStatus(command.status, enabled: s.enabled)
                    let title = command.summary.isEmpty ? command.kind : command.summary
                    let line = mcpCommandSubtitle(command, now: Date())
                    if command.isPending && !s.enabled {
                        // The long word goes under the title, so the title stays whole.
                        EntityRow(title, subtitle: line.isEmpty ? status.label : "\(status.label) · \(line)", subtitleLineLimit: 2) {
                            DSStatusDot(status.tone)
                        }
                    } else {
                        EntityRow(title, subtitle: line, subtitleLineLimit: 2) {
                            StatusDot(status.label, tone: status.tone, font: DS.Font.caption)
                        }
                    }
                }
            }
        }
    }
}

/// The toast after a command is sent: `running` while MCP is on; while it is
/// off the command waits for it to be turned on.
@MainActor
private func mcpCommandSentText(_ running: String, model: McpSettingsModel) -> String {
    model.settings.value?.enabled == false ? "Queued. It runs when MCP is turned on." : running
}

/// A status line: the name in zinc-400, the value (a dot and a word, a hash,
/// a time) at the trailing edge.
private struct McpStatusRow<Value: View>: View {
    let key: String
    private let value: Value

    init(_ key: String, @ViewBuilder value: () -> Value) {
        self.key = key
        self.value = value()
    }

    var body: some View {
        HStack(alignment: .center, spacing: 16) {
            Text(key)
                .foregroundStyle(DS.Text.secondary)
            Spacer(minLength: 8)
            value
        }
        .font(DS.Font.body)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Password sheet

/// Asks for the operator's password for one MCP change, with the fields that
/// change needs (the address and port when turning on without them, the
/// username for an enrollment link, a client's name, id and redirect URIs).
/// The password is cleared as each request leaves and never kept. An
/// enrollment link shows here once, with Copy; it goes when the sheet closes.
struct McpPasswordSheet: View {
    let prompt: McpPrompt
    let model: McpSettingsModel
    /// Called with the success toast's text before the sheet closes.
    let onDone: (String) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var password = ""
    @State private var username: String
    @State private var address: String
    @State private var port: String
    /// The add or edit client form.
    @State private var clientForm: McpClientDraft
    @State private var failure: McpFailure?
    @State private var busy = false
    @State private var link: McpEnrollmentLink?
    @State private var copied = false

    init(prompt: McpPrompt, model: McpSettingsModel, username: String, onDone: @escaping (String) -> Void) {
        self.prompt = prompt
        self.model = model
        self.onDone = onDone
        _username = State(initialValue: username)
        // Prefilled from the form, so an address typed there carries over.
        _address = State(initialValue: model.draft.publicBase)
        _port = State(initialValue: model.draft.callbackPort)
        let form: McpClientDraft = switch prompt {
        case .addClient(let preset?): McpClientDraft(preset: preset)
        case .editClient(let client): McpClientDraft(client: client)
        default: McpClientDraft()
        }
        _clientForm = State(initialValue: form)
    }

    var body: some View {
        FormSheet(title, subtitle: link == nil ? subtitle : nil, closeDisabled: busy, onClose: close) {
            if let link {
                linkPanel(link)
            } else {
                fields
            }
        } footer: {
            if link != nil {
                Button("Done", action: close)
                    .buttonStyle(.dsPrimary)
            } else {
                FormSheetActions(
                    primary: primaryLabel,
                    busyLabel: busyLabel,
                    busy: busy,
                    primaryDisabled: password.isEmpty,
                    cancelDisabled: busy,
                    onPrimary: submit,
                    onCancel: close
                )
            }
        }
        .interactiveDismissDisabled(busy)
        .onDisappear {
            password = ""
            link = nil
        }
    }

    // MARK: Copy

    private var title: String {
        switch prompt {
        case .turnOn: "Turn on MCP"
        case .save: "Save MCP settings"
        case .enroll: link == nil ? "Create enrollment link" : "Enrollment link"
        case .clearLockouts(nil): "Clear all lockouts"
        case .clearLockouts: "Clear lockout"
        case .addClient(let preset): preset.map { "Add \($0.name)" } ?? "Add client"
        case .editClient(let client): "Edit \(client.name)"
        case .enableClient(let client): client.isPending ? "Approve \(client.name)" : "Turn on \(client.name)"
        case .allowRegistration: "Let apps register themselves"
        }
    }

    private var subtitle: String {
        switch prompt {
        case .turnOn(let needsAddress, let needsPort):
            needsAddress || needsPort
                ? "Jarvis needs a public address and a callback port. MCP turns on within a few seconds."
                : "MCP turns on within a few seconds, with no redeploy."
        case .save(let change):
            change.publicBase != nil
                ? "The MCP server restarts to apply this (about 10 s). A new public address means enrolling again."
                : "The MCP server restarts to apply this (about 10 s)."
        case .enroll:
            "A single-use link that enrolls a passkey for Jarvis. Valid for 10 minutes."
        case .clearLockouts(nil):
            "Everyone can try signing in to Jarvis again, including after the global lockout."
        case .clearLockouts(let user?):
            "\(user) can try signing in to Jarvis again."
        case .addClient:
            "It can sign in as soon as it is added."
        case .editClient(let client):
            "Client id \(client.clientId) stays the same."
        case .enableClient(let client):
            client.isPending ? "\(client.name) can sign in once approved." : "\(client.name) can sign in again."
        case .allowRegistration:
            "New apps stay off until you approve them here."
        }
    }

    private var primaryLabel: String {
        switch prompt {
        case .turnOn: "Turn on"
        case .save: "Save"
        case .enroll: "Create link"
        case .clearLockouts: "Clear"
        case .addClient: "Add"
        case .editClient: "Save"
        case .enableClient(let client): client.isPending ? "Approve" : "Turn on"
        case .allowRegistration: "Turn on"
        }
    }

    private var busyLabel: String {
        switch prompt {
        case .turnOn: "Turning on…"
        case .save: "Saving…"
        case .enroll: "Creating…"
        case .clearLockouts: "Clearing…"
        case .addClient: "Adding…"
        case .editClient: "Saving…"
        case .enableClient(let client): client.isPending ? "Approving…" : "Turning on…"
        case .allowRegistration: "Turning on…"
        }
    }

    // MARK: Fields

    @ViewBuilder
    private var fields: some View {
        if case .turnOn(let needsAddress, let needsPort) = prompt {
            if needsAddress {
                DSField("Public address", help: "https://host[:port], the address Jarvis reaches") {
                    FormTextField("https://host.example.ts.net:8443", text: $address, mono: true, keyboard: .URL)
                }
            }
            if needsPort {
                DSField("Jarvis callback port", help: "Where Jarvis listens for the sign-in callback") {
                    FormTextField("8765", text: $port, mono: true, keyboard: .numberPad)
                }
            }
        }
        if case .enroll = prompt {
            DSField("Username", help: "The account the passkey signs in as") {
                FormTextField("Username", text: $username)
            }
        }
        switch prompt {
        case .addClient:
            clientNameField
            DSField("Client id", help: "Letters, digits, dots, dashes and underscores") {
                FormTextField("claude-code", text: $clientForm.clientId, mono: true)
            }
            redirectUrisField
        case .editClient:
            clientNameField
            redirectUrisField
        default:
            EmptyView()
        }
        VStack(alignment: .leading, spacing: 8) {
            DSField("Your password") {
                FormTextField("Password", text: $password, secure: true)
                    .submitLabel(.go)
                    .onSubmit(submit)
            }
            if let message = failure?.passwordMessage {
                Text(message)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        if let failure, !failure.lines.isEmpty {
            FormMessage(failure.lines.joined(separator: "\n"), tone: .error)
        }
    }

    private var clientNameField: some View {
        DSField("Name") {
            FormTextField("Claude Code", text: $clientForm.name)
        }
    }

    private var redirectUrisField: some View {
        DSField("Redirect URIs", help: "One per line. A localhost URI matches any port.") {
            FormTextField("http://localhost/callback", text: $clientForm.redirectUris, mono: true, keyboard: .URL, axis: .vertical)
        }
    }

    private func linkPanel(_ link: McpEnrollmentLink) -> some View {
        // Blank whenever the app isn't active: the app switcher saves a
        // snapshot of the screen to disk.
        let hidden = scenePhase != .active
        return VStack(alignment: .leading, spacing: 16) {
            DSField(link.username.isEmpty ? "Link" : "Link for \(link.username)") {
                Group {
                    if hidden {
                        Text("Hidden while IntelliStock is in the background")
                            .font(DS.Font.body)
                            .foregroundStyle(DS.Text.muted)
                    } else {
                        Text(verbatim: link.link)
                            .font(FormFont.monoInput)
                            .foregroundStyle(DS.Text.soft)
                            .textSelection(.enabled)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .dsInput(multiline: true)
            }
            HStack(spacing: 12) {
                Button { copy(link) } label: {
                    Label(copied ? "Copied" : "Copy link", systemImage: copied ? "checkmark" : "doc.on.doc")
                }
                .buttonStyle(.dsSecondary)
                .disabled(hidden)
                if let expires = link.expiresAt {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        Text(expires > context.date
                             ? "Expires in \(approvalCountdown(expires.timeIntervalSince(context.date)))"
                             : "Expired")
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .monospacedDigit()
                    }
                }
                Spacer(minLength: 0)
            }
            FormNote("Single use, and shown only this once. Anyone with the link can enroll a passkey until it is used or expires.")
        }
    }

    // MARK: Actions

    private func close() {
        password = ""
        link = nil
        dismiss()
    }

    /// This device only (no Universal Clipboard), and the copy expires with the link.
    private func copy(_ link: McpEnrollmentLink) {
        let expiry = link.expiresAt ?? Date().addingTimeInterval(600)
        UIPasteboard.general.setItems([[UTType.plainText.identifier: link.link]],
                                      options: [.localOnly: true, .expirationDate: expiry])
        copied = true
    }

    private func submit() {
        guard !busy, !password.isEmpty else { return }
        // A form problem shows before the request, so the password stays typed.
        if let problem = clientFormProblem() {
            failure = problem
            return
        }
        // The field empties as the request leaves, whatever the answer.
        let secret = password
        password = ""
        failure = nil
        busy = true
        let prompt = prompt
        Task {
            defer { busy = false }
            switch prompt {
            case .turnOn(let needsAddress, let needsPort):
                failure = await model.turnOn(password: secret, publicBase: needsAddress ? address : nil,
                                             callbackPort: needsPort ? port : nil)
                if failure == nil { finish("MCP is on") }
            case .save(let change):
                failure = await model.save(change, password: secret)
                if failure == nil { finish(change.restartsServer ? "Saved. The MCP server restarts to apply it." : "Saved") }
            case .enroll:
                switch await model.createEnrollmentLink(username: username, password: secret) {
                case .success(let created): link = created
                case .failure(let error): failure = error
                }
            case .clearLockouts(let user):
                failure = await model.clearLockouts(username: user, password: secret)
                if failure == nil {
                    finish(mcpCommandSentText(user == nil ? "Clearing every lockout" : "Clearing the lockout", model: model))
                }
            case .addClient:
                let name = clientForm.name.trimmingCharacters(in: .whitespacesAndNewlines)
                failure = await model.addClient(clientForm, password: secret)
                if failure == nil { finish("\(name) added") }
            case .editClient(let client):
                failure = await model.updateClient(client, draft: clientForm, password: secret)
                if failure == nil { finish("Saved") }
            case .enableClient(let client):
                failure = await model.enableClient(client.clientId, password: secret)
                if failure == nil { finish(client.isPending ? "\(client.name) approved" : "\(client.name) is on") }
            case .allowRegistration:
                failure = await model.setRegistration(true, password: secret)
                if failure == nil { finish("Apps can register themselves") }
            }
        }
    }

    /// The add or edit form's problems, checked before the request.
    private func clientFormProblem() -> McpFailure? {
        let current = model.settings.value
        switch prompt {
        case .addClient:
            if case .failure(let problem) = clientForm.newClient(in: current) { return problem }
        case .editClient(let client):
            switch clientForm.change(from: client, in: current) {
            case .failure(let problem): return problem
            case .success(let change) where change.isEmpty: return McpFailure(message: "Nothing changed.")
            case .success: break
            }
        default:
            break
        }
        return nil
    }

    private func finish(_ message: String) {
        onDone(message)
        dismiss()
    }
}
