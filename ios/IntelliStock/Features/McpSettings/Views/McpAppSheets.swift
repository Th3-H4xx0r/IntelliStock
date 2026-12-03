import SwiftUI

// The sheets Settings › MCP server opens: a platform card (connect it, or
// how to set it up), a connected app's details, and the active sessions.
// Each reads its data live from the model, so a change made inside it
// (connecting, approving) shows at once. Changes that need the password open
// `McpPasswordSheet` on top.

/// A platform card: logo, name and summary; then Connect (password), its
/// setup steps once connected, or why it can't work with this server.
struct McpPresetSheet: View {
    let presetKey: String
    let model: McpSettingsModel

    @Environment(\.dismiss) private var dismiss
    @Environment(AppServices.self) private var services
    @State private var prompt: McpPrompt?

    var body: some View {
        if let preset = model.settings.value?.preset(presetKey) {
            content(preset)
        } else {
            Color.clear.onAppear { dismiss() }
        }
    }

    private func content(_ preset: McpClientPreset) -> some View {
        McpAppSheetFrame(preset.name, subtitle: preset.summary.isEmpty ? nil : preset.summary,
                         logo: McpAppLogo(preset, size: 40), onClose: { dismiss() }) {
            if preset.connected {
                connectedNote(preset)
                steps(preset)
            } else if !preset.available {
                FormNote(preset.unavailableReason ?? "This app can't connect to this server as it is set up now.")
            } else if preset.isOther {
                steps(preset)
            } else if preset.canConnect {
                Text("Connect adds \(preset.name) to your apps. Then follow the steps here to finish in \(preset.name).")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                steps(preset)
            }
            if let url = preset.docsUrl {
                McpDocsLink(url: url, title: preset.isOther ? "MCP docs" : "\(preset.name) docs")
            }
        } footer: {
            footer(preset)
        }
        .sheet(item: $prompt) { prompt in
            McpPasswordSheet(prompt: prompt, model: model, username: services.session.username) { _ in }
        }
    }

    private func connectedNote(_ preset: McpClientPreset) -> some View {
        StatusDot("Connected", tone: .positive)
    }

    @ViewBuilder
    private func steps(_ preset: McpClientPreset) -> some View {
        if preset.steps.isEmpty {
            Text("No setup steps for this app yet.")
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.muted)
        } else {
            McpSetupStepsView(steps: preset.steps)
        }
    }

    @ViewBuilder
    private func footer(_ preset: McpClientPreset) -> some View {
        let busy = model.clientsBusy.contains(McpSettingsModel.presetKey(preset.key))
        if preset.canConnect {
            FormSheetActions(primary: "Connect", busyLabel: "Connecting…", busy: busy,
                             onPrimary: { prompt = .connectPreset(preset) }, onCancel: { dismiss() })
        } else if preset.isOther && preset.available {
            FormSheetActions(primary: "Add app manually", cancelLabel: "Close",
                             onPrimary: { prompt = .addClient }, onCancel: { dismiss() })
        } else {
            Button("Done") { dismiss() }
                .buttonStyle(.dsPrimary)
        }
    }
}

/// A connected app: its setup steps, its client ID and redirect URIs, and
/// where it came from. Approve or Edit from the footer.
struct McpClientSheet: View {
    let clientId: String
    let model: McpSettingsModel

    @Environment(\.dismiss) private var dismiss
    @Environment(AppServices.self) private var services
    @State private var prompt: McpPrompt?
    /// A tier change that failed without a password sheet (lowering).
    @State private var tierFailure: String?

    var body: some View {
        if let s = model.settings.value, let client = s.client(clientId) {
            content(client, in: s)
        } else {
            Color.clear.onAppear { dismiss() }
        }
    }

    private func content(_ client: McpClient, in s: McpSettings) -> some View {
        let status = mcpClientStatus(client)
        let card = s.preset(for: client)
        let steps = client.setupSteps.isEmpty
            ? (client.addCommand.map { [McpSetupStep(text: "In a terminal, add the server:", code: $0)] } ?? [])
            : client.setupSteps
        return McpAppSheetFrame(client.name, subtitle: status.label, logo: McpAppLogo(client, size: 40), onClose: { dismiss() }) {
            if client.isPending {
                FormNote("It registered itself and can't sign in until you approve it.")
            }
            if let tier = s.tier(of: client) {
                accessGroup(client, tier)
            }
            if !steps.isEmpty {
                VStack(alignment: .leading, spacing: 16) {
                    FormGroupTitle("Setup")
                    McpSetupStepsView(steps: steps)
                }
            }
            VStack(alignment: .leading, spacing: 16) {
                FormGroupTitle("Details")
                McpDetailItem("Client ID") {
                    Text(verbatim: client.clientId)
                        .font(FormFont.monoInput)
                        .textSelection(.enabled)
                }
                McpDetailItem(client.redirectUris.count == 1 ? "Redirect URI" : "Redirect URIs") {
                    if client.redirectUris.isEmpty {
                        Text("None").foregroundStyle(DS.Text.muted)
                    } else {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(client.redirectUris, id: \.self) { uri in
                                Text(verbatim: uri)
                                    .font(FormFont.monoInput)
                                    .textSelection(.enabled)
                            }
                        }
                    }
                }
                McpDetailItem("Activity") {
                    Text(Self.activityLine(client))
                        .monospacedDigit()
                }
                if let origin = mcpClientOriginLabel(client) {
                    McpDetailItem("Origin") {
                        Text(client.createdAt.map { "\(origin) · \(fmtDate($0))" } ?? origin)
                    }
                }
                if client.loopbackAnyPort && client.redirectUris.contains(where: { $0.lowercased().hasPrefix("http://") }) {
                    Text("A localhost redirect matches any port.")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                }
            }
            if let url = card?.docsUrl {
                McpDocsLink(url: url, title: "\(card?.name ?? client.name) docs")
            }
        } footer: {
            footer(client)
        }
        .sheet(item: $prompt) { prompt in
            McpPasswordSheet(prompt: prompt, model: model, username: services.session.username) { _ in }
        }
    }

    /// The three access tiers as choices, then the one footnote. Raising
    /// asks for the password; lowering a registry app's saves at once.
    private func accessGroup(_ client: McpClient, _ current: McpTier) -> some View {
        let busy = model.clientsBusy.contains(client.clientId) || model.saving
        return VStack(alignment: .leading, spacing: 12) {
            FormGroupTitle("Access")
            McpChoiceGroup {
                ForEach(McpTier.allCases) { tier in
                    McpRadioRow(tier.label, detail: tier.summary, selected: tier == current, disabled: busy) {
                        choose(client, tier, current: current)
                    }
                }
            }
            if let tierFailure {
                Text(verbatim: tierFailure)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(kMcpTierFootnote)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func choose(_ client: McpClient, _ tier: McpTier, current: McpTier) {
        guard tier != current else { return }
        tierFailure = nil
        if model.tierNeedsPassword(client, tier) {
            prompt = .setTier(client, tier)
            return
        }
        let model = model
        Task {
            if let failure = await model.setTier(client, tier, password: nil) {
                tierFailure = failure.text
            }
        }
    }

    /// "Last used 2h ago · 1 session", "Never used · no sessions".
    static func activityLine(_ client: McpClient) -> String {
        let used = client.lastUsedAt.map { "Last used \(fmtRelative($0).lowercased())" } ?? "Never used"
        let sessions = switch client.activeSessions {
        case 0: "no sessions"
        case 1: "1 session"
        case let n: "\(n) sessions"
        }
        return "\(used) · \(sessions)"
    }

    @ViewBuilder
    private func footer(_ client: McpClient) -> some View {
        let busy = model.clientsBusy.contains(client.clientId)
        if client.isPending {
            FormSheetActions(primary: "Approve", busyLabel: "Approving…", busy: busy, cancelLabel: "Close",
                             onPrimary: { prompt = .enableClient(client) }, onCancel: { dismiss() })
        } else {
            Button("Edit") { prompt = .editClient(client) }
                .buttonStyle(.dsSecondary(size: .medium))
                .disabled(busy)
            Button("Done") { dismiss() }
                .buttonStyle(.dsPrimary)
        }
    }
}

/// Every active session, newest use first, each with End; End all at the foot.
struct McpSessionsSheet: View {
    let model: McpSettingsModel

    @Environment(\.dismiss) private var dismiss
    @State private var confirm: ConfirmRequest?
    @State private var confirmRunning = false
    @State private var toast: Toast?

    var body: some View {
        let sessions = (model.settings.value?.status.sessions ?? [])
            .sorted { ($0.lastUsedAt ?? .distantPast) > ($1.lastUsedAt ?? .distantPast) }
        let revokingAll = model.revoking.contains(McpSettingsModel.allSessionsKey)
        McpAppSheetFrame("Active sessions", subtitle: "An ended session's app has to sign in again.", onClose: { dismiss() }) {
            if sessions.isEmpty {
                Text("No active sessions")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(sessions.enumerated()), id: \.element.id) { index, session in
                        if index > 0 { DSDivider(row: true) }
                        HStack(spacing: 12) {
                            EntityRow(session.clientLabel ?? "Unknown app",
                                      subtitle: sessionLine(session), subtitleLineLimit: 2)
                            if revokingAll || model.revoking.contains(session.id) {
                                ProgressView()
                                    .controlSize(.small)
                            } else {
                                Button("End", role: .destructive) { confirmEnd(session) }
                                    .buttonStyle(.dsSecondary)
                                    .accessibilityLabel("End \(session.clientLabel ?? "this") session")
                            }
                        }
                        .padding(.vertical, 12)
                    }
                }
            }
        } footer: {
            if !sessions.isEmpty {
                Button("End all", role: .destructive) { confirmEndAll() }
                    .buttonStyle(.dsSecondary(size: .medium))
                    .disabled(revokingAll)
            }
            Button("Done") { dismiss() }
                .buttonStyle(.dsPrimary)
        }
        .confirmAlert($confirm, isRunning: $confirmRunning)
        .toast($toast)
    }

    /// "pranav · used 5m ago · expires Dec 3, 2026, 4:00 PM"
    private func sessionLine(_ session: McpSession) -> String {
        var parts: [String] = []
        if let user = session.username { parts.append(user) }
        if let used = session.lastUsedAt {
            parts.append("used \(fmtRelative(used).lowercased())")
        } else {
            parts.append("never used")
        }
        if let expires = session.expiresAt { parts.append("expires \(fmtDateTime(expires))") }
        return parts.joined(separator: " · ")
    }

    private func confirmEnd(_ session: McpSession) {
        let model = model
        let toast = $toast
        let app = session.clientLabel ?? "The app"
        confirm = ConfirmRequest(
            title: "End session",
            body: "\(app) has to sign in again.",
            confirmLabel: "End session",
            role: .destructive,
            onConfirm: {
                try await model.revoke(sessionId: session.id)
                toast.wrappedValue = Toast(mcpCommandSentText("Ending the session", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func confirmEndAll() {
        let model = model
        let toast = $toast
        confirm = ConfirmRequest(
            title: "End all sessions",
            body: "Every app has to sign in again.",
            confirmLabel: "End all",
            role: .destructive,
            onConfirm: {
                try await model.revokeAll()
                toast.wrappedValue = Toast(mcpCommandSentText("Ending every session", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }
}
