import SwiftUI
import UIKit

/// Settings › MCP server: lets AI apps (Claude Code, Codex, Jarvis, …) use
/// IntelliStock through its MCP server. Top to bottom: the switch and one
/// status line (and a warning only when something is wrong), the platform
/// cards, the connected apps, sign-in and security, and Advanced (the
/// address, allowed hosts and diagnostics), closed until opened.
struct McpServerView: View {
    @Environment(AppServices.self) private var services
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var model: McpSettingsModel?
    @State private var prompt: McpPrompt?
    @State private var sheet: McpScreenSheet?
    @State private var confirm: ConfirmRequest?
    @State private var confirmRunning = false
    @State private var toast: Toast?
    /// A row to scroll to and light up (a readiness fix, a push).
    @State private var focusRequest: McpAnchor?
    @State private var lit: McpAnchor?

    static let intro = "Let AI apps like Claude Code, Codex and Jarvis use IntelliStock."

    /// `model` is for previews and snapshots; the app passes none.
    init(model: McpSettingsModel? = nil) {
        _model = State(initialValue: model)
    }

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                Color.clear
            }
        }
        .navigationTitle("MCP server")
        .navigationBarTitleDisplayMode(.inline)
        .confirmAlert($confirm, isRunning: $confirmRunning)
        .toast($toast)
        .sheet(item: $prompt) { prompt in
            if let model {
                McpPasswordSheet(prompt: prompt, model: model, username: services.session.username) { message in
                    toast = Toast(message, style: .success)
                }
            }
        }
        .sheet(item: $sheet) { sheet in
            if let model {
                switch sheet {
                case .preset(let key): McpPresetSheet(presetKey: key, model: model)
                case .client(let id): McpClientSheet(clientId: id, model: model)
                case .sessions: McpSessionsSheet(model: model)
                case .publicAccess(let step): McpPublicAccessSheet(model: model, start: step) { fix($0) }
                case .recentSignIns: McpRecentSignInsSheet(model: model)
                }
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Done") { formEndEditing() }
            }
        }
        .onAppear {
            if model == nil { model = makeModel() }
        }
        .task(id: model == nil) {
            guard let model else { return }
            if model.settings.value == nil { await model.load() } else { await model.refresh() }
            takeFocus()
            await model.devices.load()
        }
        .onChange(of: services.mcpFocus) { takeFocus() }
        .onDisappear { model?.stopFollowUp() }
    }

    private func makeModel() -> McpSettingsModel {
        let services = services
        return McpSettingsModel(
            repository: { services.mcpSettingsRepository },
            devices: ApprovalDevicesModel(
                source: { services.approvalsRepository },
                signer: services.approvalSigner,
                store: services.approvalDeviceStore,
                baseURL: { services.apiClient.baseURL }
            )
        )
    }

    /// A row another screen asked for (a tapped new-sign-in push): shown once
    /// the settings are on screen. Recent sign-ins also opens its sheet.
    private func takeFocus() {
        guard let anchor = services.mcpFocus, model?.settings.value != nil else { return }
        services.mcpFocus = nil
        focusRequest = anchor
        if anchor == .recentSignIns { sheet = .recentSignIns }
    }

    /// A readiness fix that lives on this screen: the sheet has closed, so
    /// scroll to the row (opening Advanced for Diagnostics) and light it up,
    /// or open the approval devices.
    private func fix(_ target: McpFixTarget) {
        switch target {
        case .step(let step):
            sheet = .publicAccess(step)
        case .anchor(let anchor):
            if anchor == .diagnostics { model?.advancedExpanded = true }
            Task {
                try? await Task.sleep(for: .milliseconds(450))
                focusRequest = anchor
            }
        case .approvalDevices:
            let router = services.router
            Task {
                try? await Task.sleep(for: .milliseconds(450))
                router.push(.approvalDevices)
            }
        }
    }

    private func content(_ model: McpSettingsModel) -> some View {
        ScrollViewReader { proxy in
            list(model)
                .onChange(of: focusRequest) { _, anchor in
                    guard let anchor else { return }
                    focusRequest = nil
                    withAnimation(DSMotion.standard(reduceMotion: reduceMotion)) {
                        proxy.scrollTo(anchor, anchor: .center)
                    }
                    lit = anchor
                    Task {
                        try? await Task.sleep(for: .seconds(1.6))
                        withAnimation(DSMotion.standard(reduceMotion: reduceMotion)) {
                            if lit == anchor { lit = nil }
                        }
                    }
                }
        }
    }

    /// Marks a row the fixes and pushes can scroll to, and lights it while asked.
    private func anchored(_ view: some View, _ anchor: McpAnchor) -> some View {
        view
            .modifier(McpHighlight(lit: lit == anchor))
            .id(anchor)
    }

    private func list(_ model: McpSettingsModel) -> some View {
        List {
            Section {
                Text(Self.intro)
                    .font(DS.Font.pageSub)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .dsClearRow(top: 8)
            }
            switch model.settings {
            case .loading:
                DSSection { skeleton }
            case .failed(let error):
                DSSection(style: .plain) {
                    ErrorRow(message: mcpSettingsErrorText(error), onRetry: model.isUnsupported ? nil : {
                        Task { await model.load() }
                    })
                    .dsClearRow()
                }
            case .loaded(let s):
                headerSection(model, s)
                connectSection(s)
                if s.supportsClients {
                    connectedSection(model, s)
                }
                securitySection(model, s)
                if s.exposure != nil {
                    publicAccessSection(model, s)
                }
                advancedSection(model, s)
                if model.advancedExpanded {
                    diagnosticsSection(s)
                    if !s.commands.isEmpty {
                        commandsSection(s)
                    }
                }
            }
        }
        .dsList()
        .refreshable { await model.refresh() }
    }

    private var skeleton: some View {
        VStack(alignment: .leading, spacing: 8) {
            Skeleton(width: 140, height: 14)
            Skeleton(width: 90, height: 12)
        }
        .accessibilityElement()
        .accessibilityLabel("Loading")
    }

    // MARK: Header

    private func headerSection(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        let line = mcpStatusLine(s)
        let problems = mcpProblems(s)
        return DSSection {
            Group {
                if model.saving {
                    statusLabel(s, line)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .trailing) { ProgressView().controlSize(.small) }
                } else {
                    // Shows the server's value: it flips only once the server agrees.
                    Toggle(isOn: Binding(
                        get: { model.settings.value?.enabled ?? false },
                        set: { on in on ? (prompt = model.turnOnPrompt()) : confirmTurnOff(model) }
                    )) {
                        statusLabel(s, line)
                    }
                    .accessibilityLabel("MCP server")
                    .accessibilityValue(line)
                }
            }
            ForEach(problems) { problem in
                problemRow(problem)
            }
        }
    }

    private func statusLabel(_ s: McpSettings, _ line: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("MCP server")
                .font(DS.Font.bodyMedium)
                .foregroundStyle(DS.Text.primary)
            HStack(spacing: 6) {
                DSStatusDot(mcpStatusTone(s))
                Text(line)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func problemRow(_ problem: McpProblem) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            DSStatusDot(.warn)
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
            VStack(alignment: .leading, spacing: 4) {
                Text(problem.title)
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.label)
                    .fixedSize(horizontal: false, vertical: true)
                ForEach(Array(problem.details.enumerated()), id: \.offset) { _, detail in
                    // Verbatim: the server's words, never read as Markdown.
                    Text(verbatim: detail)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
    }

    private func confirmTurnOff(_ model: McpSettingsModel) {
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Turn off the MCP server?",
            body: "Every app loses access within a few seconds. Turning it back on needs your password.",
            confirmLabel: "Turn off",
            role: .destructive,
            onConfirm: {
                try await model.turnOff()
                toast.wrappedValue = Toast("The MCP server is off", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    // MARK: Connect an app

    @ViewBuilder
    private func connectSection(_ s: McpSettings) -> some View {
        if !s.clientPresets.isEmpty {
            let columns = dynamicTypeSize.isAccessibilitySize ? 1 : 2
            let rows = stride(from: 0, to: s.clientPresets.count, by: columns).map {
                Array(s.clientPresets[$0..<min($0 + columns, s.clientPresets.count)])
            }
            DSSection("Connect an app", style: .plain) {
                Grid(alignment: .topLeading, horizontalSpacing: 12, verticalSpacing: 12) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                        GridRow {
                            ForEach(row) { preset in
                                presetCard(preset, s)
                            }
                            if row.count < columns {
                                Color.clear
                                    .gridCellUnsizedAxes([.horizontal, .vertical])
                            }
                        }
                    }
                }
                .dsClearRow()
            }
        }
    }

    private func presetCard(_ preset: McpClientPreset, _ s: McpSettings) -> some View {
        let status = mcpPresetStatus(preset, in: s)
        return Button {
            sheet = .preset(preset.key)
        } label: {
            // Logo on top, so the name and status get the card's whole width.
            VStack(alignment: .leading, spacing: 12) {
                McpAppLogo(preset)
                VStack(alignment: .leading, spacing: 4) {
                    Text(preset.name)
                        .font(DS.Font.bodyMedium)
                        .foregroundStyle(DS.Text.primary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 5) {
                        if let tone = status.tone { DSStatusDot(tone) }
                        Text(status.label)
                            .font(DS.Font.caption)
                            .foregroundStyle(status.tone == nil ? DS.Text.muted : DS.Text.secondary)
                            .lineLimit(2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .dsCardSurface()
            .contentShape(RoundedRectangle(cornerRadius: DS.Radius.card, style: .continuous))
        }
        .buttonStyle(McpCardButtonStyle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(preset.name)
        .accessibilityValue(status.label)
        .accessibilityHint(preset.connected ? "Shows its setup steps" : "Shows how to connect it")
        .accessibilityAddTraits(.isButton)
    }

    // MARK: Connected apps

    private func connectedSection(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        DSSection("Connected apps") {
            if s.clients.isEmpty {
                Text("No apps yet. Connect one above.")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                ForEach(Array(s.clients.enumerated()), id: \.element.id) { index, client in
                    if index == 0 {
                        anchored(clientRow(model, client), .connectedApps)
                    } else {
                        clientRow(model, client)
                            .modifier(McpHighlight(lit: lit == .connectedApps))
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func clientRow(_ model: McpSettingsModel, _ client: McpClient) -> some View {
        let info = clientInfo(client, tier: model.settings.value?.tier(of: client))
        let controls = clientControls(model, client)
        if dynamicTypeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                info
                HStack(spacing: 12) {
                    Spacer(minLength: 0)
                    controls
                }
            }
            .padding(.vertical, 4)
        } else {
            // The switch and menu sit beside the tappable part, not in it, so
            // VoiceOver reaches each one.
            HStack(spacing: 8) {
                info
                controls
            }
        }
    }

    private func clientInfo(_ client: McpClient, tier: McpTier?) -> some View {
        let status = mcpClientStatus(client)
        let line = mcpClientSubtitle(client, now: Date())
        return Button {
            sheet = .client(client.clientId)
        } label: {
            HStack(spacing: 12) {
                McpAppLogo(client)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(client.name)
                            .font(DS.Font.body)
                            .foregroundStyle(DS.Text.primary)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                        if let tier {
                            Text(tier.label)
                                .font(DS.Font.caption)
                                .foregroundStyle(DS.Text.muted)
                                .lineLimit(1)
                                .fixedSize()
                        }
                    }
                    HStack(spacing: 6) {
                        DSStatusDot(status.tone)
                        Text(line)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .monospacedDigit()
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)
                    }
                }
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(tier.map { "\(client.name), \($0.label)" } ?? client.name)
        .accessibilityValue(line)
        .accessibilityHint("Shows its details")
        .accessibilityAddTraits(.isButton)
    }

    @ViewBuilder
    private func clientControls(_ model: McpSettingsModel, _ client: McpClient) -> some View {
        if model.clientsBusy.contains(client.clientId) {
            ProgressView()
                .controlSize(.small)
                .frame(minWidth: 44, minHeight: 44)
        } else if client.isPending {
            Button("Approve") { prompt = .enableClient(client) }
                .buttonStyle(.dsSecondary)
                .accessibilityLabel("Approve \(client.name)")
        } else {
            Toggle(isOn: Binding(
                get: { client.enabled },
                set: { on in on ? (prompt = .enableClient(client)) : confirmTurnOffClient(model, client) }
            )) { EmptyView() }
                .fixedSize()
                .accessibilityLabel(client.name)
        }
        clientMenu(model, client)
    }

    private func clientMenu(_ model: McpSettingsModel, _ client: McpClient) -> some View {
        let ending = model.revoking.contains(McpSettingsModel.clientSessionsKey(client.clientId))
        return Menu {
            if client.isPending {
                Button("Approve", systemImage: "checkmark.circle") { prompt = .enableClient(client) }
            }
            Button("Edit", systemImage: "pencil") { prompt = .editClient(client) }
            if !client.setupSteps.isEmpty || client.addCommand != nil {
                Button("Show setup steps", systemImage: "list.number") { sheet = .client(client.clientId) }
            }
            if client.activeSessions > 0 {
                Button("End sessions", systemImage: "rectangle.portrait.and.arrow.right") { confirmEndSessions(model, client) }
                    .disabled(ending)
            }
            Divider()
            Button("Remove", systemImage: "trash", role: .destructive) { confirmRemoveClient(model, client) }
        } label: {
            Image(systemName: "ellipsis")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(DS.Text.secondary)
                .frame(width: 32, height: 44)
                .contentShape(Rectangle())
        }
        .accessibilityLabel("More for \(client.name)")
    }

    private func confirmTurnOffClient(_ model: McpSettingsModel, _ client: McpClient) {
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Turn off \(client.name)?",
            body: "It can't sign in, and its sessions end within a few seconds. Turning it back on needs your password.",
            confirmLabel: "Turn off",
            role: .destructive,
            onConfirm: {
                try await model.turnOffClient(client.clientId)
                toast.wrappedValue = Toast("\(client.name) is off", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func confirmEndSessions(_ model: McpSettingsModel, _ client: McpClient) {
        let toast = $toast
        confirm = ConfirmRequest(
            title: "End \(client.name)'s sessions?",
            body: "\(client.name) has to sign in again.",
            confirmLabel: "End sessions",
            role: .destructive,
            onConfirm: {
                try await model.endSessions(of: client.clientId)
                toast.wrappedValue = Toast(mcpCommandSentText("Ending \(client.name)'s sessions", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func confirmRemoveClient(_ model: McpSettingsModel, _ client: McpClient) {
        let toast = $toast
        confirm = ConfirmRequest(
            title: "Remove \(client.name)?",
            body: "It can't sign in, and its sessions end within a few seconds. Adding it again needs your password.",
            confirmLabel: "Remove",
            role: .destructive,
            onConfirm: {
                try await model.removeClient(client.clientId)
                toast.wrappedValue = Toast("\(client.name) removed", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    // MARK: Sign-in & security

    private func securitySection(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        let canEnroll = s.enabled && s.publicBase != nil
        let sessions = s.status.sessions.count
        let lockouts = s.status.lockouts
        let devices = model.devices.devices.value?.count
        return DSSection("Sign-in & security") {
            anchored(Button { prompt = .enroll } label: {
                SettingsRow(icon: "link", tile: "link", title: "Create enrollment link",
                            subtitle: canEnroll ? "A single-use passkey link, valid 10 minutes" : "Turn the MCP server on first") {
                    McpChevron()
                }
            }
            .buttonStyle(.plain)
            .disabled(!canEnroll)
            .opacity(canEnroll ? 1 : 0.5), .enrollLink)

            anchored(Button { sheet = .sessions } label: {
                SettingsRow(icon: "key", tile: "person.badge.key", title: "Active sessions",
                            subtitle: sessions == 0 ? "No app is signed in" : nil) {
                    McpTrailingValue(sessions == 0 ? nil : "\(sessions)")
                }
            }
            .buttonStyle(.plain), .sessions)

            if let exposure = s.exposure {
                let recent = mcpRecentSignInsLine(s, now: Date())
                anchored(McpRow(tile: "clock.arrow.circlepath", title: "Recent sign-ins", helper: recent.text, warns: recent.warns) {
                    Button("View") { sheet = .recentSignIns }
                        .buttonStyle(.dsSecondary)
                        .accessibilityLabel("View recent sign-ins")
                }, .recentSignIns)

                anchored(McpRow(tile: "hourglass", title: "Session lifetime", helper: mcpSessionLifetimeLine(exposure)) {
                    Button("Change") { prompt = .sessionLifetime }
                        .buttonStyle(.dsSecondary)
                        .disabled(model.saving)
                        .accessibilityLabel("Change session lifetime")
                }, .sessionLifetime)
            }

            anchored(SettingsRow(icon: "lock", tile: "lock", title: "Sign-in lockouts",
                                 subtitle: Self.lockoutLine(lockouts), verbatimSubtitle: true) {
                if lockouts.isEmpty {
                    McpTrailingValue("None", chevron: false)
                } else {
                    Button("Clear") { prompt = .clearLockouts(username: nil) }
                        .buttonStyle(.dsSecondary)
                        .accessibilityLabel("Clear all lockouts")
                }
            }, .lockouts)

            if let exposure = s.exposure, exposure.isPublic {
                let line = mcpTotpFallbackLine(exposure.totpFallback)
                anchored(Toggle(isOn: Binding(
                    get: { model.settings.value?.exposure?.totpFallback ?? false },
                    set: { on in prompt = .totpFallback(on: on, live: mcpPublicMode(s) == .live) }
                )) {
                    McpRow(tile: "number", title: "Authenticator code fallback", helper: line.text, warns: line.warns) {
                        EmptyView()
                    }
                }
                .disabled(model.saving), .totpFallback)
            }

            anchored(NavigationLink(value: Route.approvalDevices) {
                SettingsRow(icon: "verified_user", tile: "iphone", title: "Approval devices", subtitle: nil) {
                    McpTrailingValue(devices.map(String.init), chevron: false)
                }
            }, .approvalDevices)

            SettingsRow(icon: "schedule", tile: "timer", title: "Chatbot approval expiry", subtitle: nil) {
                expiryMenu(model, s)
            }

            anchored(Toggle(isOn: Binding(
                get: { model.settings.value?.dcrEnabled ?? false },
                set: { on in on ? (prompt = .allowRegistration) : stopRegistration(model) }
            )) {
                SettingsRow(icon: "apps", tile: "square.grid.2x2", title: "Let apps register themselves",
                            subtitle: "New apps wait for your approval") { EmptyView() }
            }
            .disabled(model.saving), .registration)
        }
    }

    /// "pranav · Address 203.0.113.7 · all sign-ins": who and what is locked
    /// out, the global lockout last.
    private static func lockoutLine(_ lockouts: [McpLockout]) -> String? {
        guard !lockouts.isEmpty else { return nil }
        let named = lockouts.compactMap { $0.isGlobal ? nil : ($0.isAddress ? mcpLockoutTitle($0) : $0.username) }
        let global = lockouts.contains(where: \.isGlobal)
        return (named + (global ? ["all sign-ins"] : [])).joined(separator: " · ")
    }

    // MARK: Public access

    private func publicAccessSection(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        let mode = mcpPublicMode(s)
        return DSSection("Public access", subtitle: "Let cloud AI apps reach this server over the internet") {
            if let banner = mcpWithdrawnBanner(s, now: Date()) {
                withdrawnBanner(banner)
            }
            anchored(McpRow(tile: "globe", title: mode.label, dot: mode.tone, helper: mcpPublicModeLine(s)) {
                switch mode {
                case .private:
                    Button("Make public") { sheet = .publicAccess(.address) }
                        .buttonStyle(.dsSecondary)
                case .pending:
                    Button("Continue") { sheet = .publicAccess(mcpPublicStartStep(s)) }
                        .buttonStyle(.dsSecondary)
                        .accessibilityHint("Shows the next step of making this server public")
                case .live:
                    Button("Stop", role: .destructive) { confirmStopPublic(model, s) }
                        .buttonStyle(.dsSecondary)
                        .disabled(model.saving)
                        .accessibilityLabel("Stop public access")
                }
            }, .publicAccess)
            if mode == .pending {
                let readiness = mcpReadinessRowLine(s.publicReadiness)
                McpRow(tile: "checklist", title: "Readiness", helper: readiness.text, warns: readiness.warns) {
                    Button("Review") { sheet = .publicAccess(.readiness) }
                        .buttonStyle(.dsSecondary)
                        .accessibilityLabel("Review readiness")
                }
            }
            if mode != .private {
                let proxy = mcpProxyLine(s.exposure)
                McpRow(tile: "server.rack", title: "Reverse proxy", helper: proxy ?? "Not set", warns: proxy == nil) {
                    Button("Change") { sheet = .publicAccess(.proxy) }
                        .buttonStyle(.dsSecondary)
                        .accessibilityLabel("Change reverse proxy")
                }
                let passkeys = mcpPasskeyLine(s)
                McpRow(tile: "key.horizontal", title: "Passkeys", helper: passkeys.text, warns: passkeys.warns) {
                    Button("Create link") { prompt = .enroll }
                        .buttonStyle(.dsSecondary)
                        .disabled(!s.enabled)
                        .accessibilityLabel("Create enrollment link")
                }
            }
        }
    }

    /// Public sign-in paused by a settings change: what changed, and Review.
    private func withdrawnBanner(_ banner: (title: String, line: String)) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            DSStatusDot(.warn)
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
            VStack(alignment: .leading, spacing: 3) {
                Text(banner.title)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(DS.Palette.amber)
                Text(verbatim: banner.line)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.label)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            Button("Review") { sheet = .publicAccess(.readiness) }
                .buttonStyle(.dsSecondary)
                .accessibilityLabel("Review readiness")
        }
        .padding(.vertical, 4)
    }

    private func confirmStopPublic(_ model: McpSettingsModel, _ s: McpSettings) {
        let toast = $toast
        let host = mcpPublicHost(s) ?? "the public address"
        confirm = ConfirmRequest(
            title: "Stop public access?",
            body: "Sign-in on \(host) stops within a few seconds. Apps already signed in keep working until you end their sessions",
            confirmLabel: "Stop",
            role: .destructive,
            onConfirm: {
                try await model.withdrawPublic()
                toast.wrappedValue = Toast("Public sign-in stopped", style: .success)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }

    private func expiryMenu(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        let current = s.chatbotApprovalTtlMin
        return Menu {
            Section("Chatbot approval requests expire after") {
                Picker("Chatbot approval expiry", selection: Binding(
                    get: { current },
                    set: { value in setExpiry(model, value) }
                )) {
                    ForEach(mcpExpiryOptions(current: current), id: \.self) { minutes in
                        Text(mcpExpiryLabel(minutes)).tag(minutes)
                    }
                }
                .pickerStyle(.inline)
            }
        } label: {
            HStack(spacing: 6) {
                Text(mcpExpiryLabel(current))
                    .monospacedDigit()
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 12))
                    .foregroundStyle(DS.Text.muted)
            }
            .font(DS.Font.body)
            .foregroundStyle(DS.Text.secondary)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .disabled(model.saving)
        .accessibilityLabel("Chatbot approval expiry, \(mcpExpiryLabel(current))")
    }

    private func setExpiry(_ model: McpSettingsModel, _ minutes: Int?) {
        let toast = $toast
        Task {
            if let failure = await model.setApprovalExpiry(minutes) {
                toast.wrappedValue = Toast(failure.text, style: .error)
            }
        }
    }

    /// Turning registration off needs no password and changes no app.
    private func stopRegistration(_ model: McpSettingsModel) {
        let toast = $toast
        Task {
            if let failure = await model.setRegistration(false, password: nil) {
                toast.wrappedValue = Toast(failure.text, style: .error)
            } else {
                toast.wrappedValue = Toast("Apps can no longer register themselves", style: .success)
            }
        }
    }

    // MARK: Advanced

    private func advancedSection(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        DSSection {
            Button {
                formEndEditing()
                withAnimation(DSMotion.standard(reduceMotion: reduceMotion)) { model.advancedExpanded.toggle() }
            } label: {
                SettingsRow(icon: "tune", tile: "slider.horizontal.3", title: "Advanced",
                            subtitle: model.advancedExpanded ? nil : "Public address, allowed hosts, diagnostics") {
                    Image(systemName: "chevron.down")
                        .font(.system(size: 13))
                        .foregroundStyle(DS.Text.faint)
                        .rotationEffect(.degrees(model.advancedExpanded ? 180 : 0))
                        .accessibilityHidden(true)
                }
            }
            .buttonStyle(.plain)
            .accessibilityValue(model.advancedExpanded ? "Expanded" : "Collapsed")
            .accessibilityHint(model.advancedExpanded ? "Hides the advanced settings" : "Shows the advanced settings")

            if model.advancedExpanded {
                addressForm(model, s)
                    .padding(.vertical, 12)
            }
        }
    }

    private func addressForm(_ model: McpSettingsModel, _ s: McpSettings) -> some View {
        @Bindable var model = model
        let pending = model.pendingChange
        return VStack(alignment: .leading, spacing: 20) {
            DSField("Public address", help: Self.addressHelp(s)) {
                useServerValue(model, .publicBase, s)
            } content: {
                FormTextField("https://host.example.ts.net:8443", text: $model.draft.publicBase, mono: true, keyboard: .URL)
            }
            DSField("Extra allowed hosts", help: Self.withEnv("Comma-separated host[:port]", s.source(McpSignInField.extraHosts.rawValue))) {
                useServerValue(model, .extraHosts, s)
            } content: {
                FormTextField("prodhost:8443", text: $model.draft.extraHosts, mono: true)
            }
            if model.draft.removesServerHosts(s) {
                FormNote("Saving removes the hosts set in the server environment.")
            }
            if let failure = model.formFailure {
                FormMessage(failure.lines.joined(separator: "\n"), tone: .error)
            }
            HStack(spacing: 8) {
                Button { save(model, s) } label: {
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
        }
    }

    /// "Private: only apps on your devices can reach it · passkeys use host"; plus the env hint.
    private static func addressHelp(_ s: McpSettings) -> String? {
        var line: String?
        switch s.publicReach {
        case .private?: line = "Private: only apps on your own devices can reach it"
        case .public?: line = "Public: cloud apps can reach it"
        case nil: line = s.publicBase == nil ? "https://host[:port], the address apps connect to" : nil
        }
        return withEnv(line, s.source(McpSignInField.publicBase.rawValue))
    }

    private static func withEnv(_ line: String?, _ source: McpValueSource?) -> String? {
        guard source == .env else { return line }
        return [line, "set in the server env"].compactMap { $0 }.joined(separator: " · ")
    }

    /// "Use server value" beside a field the app set: drops the app's value
    /// (needs the password, restarts the MCP server).
    @ViewBuilder
    private func useServerValue(_ model: McpSettingsModel, _ field: McpSignInField, _ s: McpSettings) -> some View {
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

    private func save(_ model: McpSettingsModel, _ s: McpSettings) {
        switch model.pendingChange {
        case nil:
            return
        case .failure(let failure)?:
            model.formFailure = failure
        case .success(let change)?:
            model.formFailure = nil
            formEndEditing()
            if change.requiresPassword(current: s) {
                prompt = .save(change)
            } else {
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

    // MARK: Diagnostics

    private func diagnosticsSection(_ s: McpSettings) -> some View {
        let st = s.status
        return DSSection("Diagnostics", rowMinHeight: 44) {
            anchored(McpStatusRow("MCP server") {
                StatusDot(st.mcpReachable ? "Reachable" : "Not reachable",
                          tone: st.mcpReachable ? .live : (s.enabled ? .error : .off))
            }, .diagnostics)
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
            McpStatusRow("Last report") {
                if let at = st.lastReportAt {
                    RelativeTimeText(timestamp: at)
                        .foregroundStyle(DS.Text.primary)
                } else {
                    Text("Never").foregroundStyle(DS.Text.muted)
                }
            }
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
            DSKeyValueRow("Enrolled users", st.enrolledUsers.map(String.init) ?? "—")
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

    private func commandsSection(_ s: McpSettings) -> some View {
        DSSection("Recent commands") {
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

/// The sheets the MCP server screen opens over itself.
nonisolated enum McpScreenSheet: Hashable, Sendable, Identifiable {
    /// A platform card, by key.
    case preset(String)
    /// A connected app, by client id.
    case client(String)
    case sessions
    /// "Make this server public", opened at a step.
    case publicAccess(McpPublicStep)
    case recentSignIns

    var id: String {
        switch self {
        case .preset(let key): "preset:" + key
        case .client(let id): "client:" + id
        case .sessions: "sessions"
        case .publicAccess: "public-access"
        case .recentSignIns: "recent-sign-ins"
        }
    }
}

/// A platform card's press: the card dims a little, as a row highlights.
private struct McpCardButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// A row's trailing value (a count, "None") and, for a row that opens
/// something, the chevron.
private struct McpTrailingValue: View {
    let value: String?
    var chevron = true

    init(_ value: String?, chevron: Bool = true) {
        self.value = value
        self.chevron = chevron
    }

    var body: some View {
        HStack(spacing: 8) {
            if let value {
                Text(value)
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.secondary)
                    .monospacedDigit()
            }
            if chevron { McpChevron() }
        }
    }
}

private struct McpChevron: View {
    var body: some View {
        Image(systemName: "chevron.forward")
            .font(.system(size: 13))
            .foregroundStyle(DS.Text.faint)
            .accessibilityHidden(true)
    }
}

/// A diagnostics line: the name in zinc-400, the value (a dot and a word, a
/// hash, a time) at the trailing edge.
struct McpStatusRow<Value: View>: View {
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
