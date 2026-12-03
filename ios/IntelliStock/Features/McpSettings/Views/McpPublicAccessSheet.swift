import SwiftUI

// "Make this server public": the address, the reverse proxy in front of it,
// the readiness checklist, and the password that allows public sign-in, in
// one sheet that can open at any step. Nothing is saved before Save and
// continue on the Proxy step; Allow public sign-in is the last request.

/// The four steps of making the MCP server public.
struct McpPublicAccessSheet: View {
    let model: McpSettingsModel
    /// Called after the sheet closes for a fix that lives on the screen
    /// (a row, Diagnostics, the approval devices).
    let onFix: (McpFixTarget) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(AppServices.self) private var services
    @State private var step: McpPublicStep
    @State private var address: String
    @State private var guides: GuidesState = .idle
    /// The address the loaded guides were written for.
    @State private var guidesFor: String?
    @State private var guideKey: String?
    @State private var proxiesText: String
    @State private var header: String
    @State private var proxiesEdited = false
    @State private var headerEdited = false
    @State private var proxyProblems: [String] = []
    @State private var prompt: McpPrompt?
    /// The server's words when Confirm found it not ready (409).
    @State private var serverDetail: String?
    @State private var password = ""
    @State private var confirmFailure: McpFailure?
    @State private var confirmed = false

    private enum GuidesState: Equatable {
        case idle, loading
        case loaded(McpProxyGuides)
        case failed(String)
    }

    init(model: McpSettingsModel, start: McpPublicStep, onFix: @escaping (McpFixTarget) -> Void) {
        self.model = model
        self.onFix = onFix
        let s = model.settings.value
        _step = State(initialValue: start)
        _address = State(initialValue: s.map(mcpPublicStartAddress) ?? "")
        _proxiesText = State(initialValue: s?.exposure?.trustedProxies.joined(separator: ", ") ?? "")
        let saved = s?.exposure?.clientIpHeader
        _header = State(initialValue: saved.flatMap { kMcpClientIpHeaders.contains($0) ? $0 : nil } ?? "")
    }

    private var settings: McpSettings? { model.settings.value }
    private var readiness: McpReadiness? { settings?.publicReadiness }
    private var trimmedAddress: String { address.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var loadedGuides: McpProxyGuides? {
        if case .loaded(let g) = guides { return g }
        return nil
    }

    private var chosenGuide: McpProxyGuide? {
        guideKey.flatMap { loadedGuides?.guide($0) }
    }

    var body: some View {
        FormSheet("Make this server public", subtitle: step.subtitle, closeDisabled: model.saving, onClose: { dismiss() }) {
            switch step {
            case .address: addressStep
            case .proxy: proxyStep
            case .readiness: readinessStep
            case .confirm: confirmStep
            }
        } footer: {
            footer
        }
        .interactiveDismissDisabled(model.saving)
        .task(id: step == .proxy ? trimmedAddress : nil) {
            guard step == .proxy else { return }
            await loadGuides()
        }
        .sheet(item: $prompt) { shown in
            McpPasswordSheet(prompt: shown, model: model, username: services.session.username) { _ in
                if case .publicAccess = shown {
                    serverDetail = nil
                    step = .readiness
                }
            }
        }
        .onDisappear { password = "" }
    }

    // MARK: Footer

    @ViewBuilder
    private var footer: some View {
        if confirmed {
            Button("Create enrolment link") { prompt = .enroll }
                .buttonStyle(.dsSecondary(size: .medium))
            Button("Done") { dismiss() }
                .buttonStyle(.dsPrimary)
        } else {
            FormSheetActions(
                primary: primaryLabel,
                busyLabel: step == .confirm ? "Allowing…" : "Saving…",
                busy: model.saving,
                primaryDisabled: !primaryEnabled,
                cancelLabel: step == .address ? "Cancel" : "Back",
                cancelDisabled: model.saving,
                onPrimary: primary,
                onCancel: back
            )
        }
    }

    private var primaryLabel: String {
        switch step {
        case .address, .readiness: "Next"
        case .proxy: "Save and continue"
        case .confirm: "Allow public sign-in"
        }
    }

    private var primaryEnabled: Bool {
        switch step {
        case .address: McpPublicAddress.isValid(address)
        case .proxy: McpPublicAddress.isValid(address) && !header.isEmpty
        case .readiness: readiness.map { $0.isPublic && $0.ready } ?? false
        case .confirm: !password.isEmpty && readiness?.ready == true
        }
    }

    private func back() {
        if let previous = step.previous {
            step = previous
        } else {
            dismiss()
        }
    }

    private func primary() {
        formEndEditing()
        switch step {
        case .address:
            guard McpPublicAddress.isValid(address) else { return }
            step = .proxy
        case .proxy:
            saveProxy()
        case .readiness:
            guard readiness?.ready == true else { return }
            step = .confirm
        case .confirm:
            confirm()
        }
    }

    // MARK: Step 1: Address

    private var suggestion: String? {
        McpPublicAddress.suggestion(apiHost: URL(string: services.apiClient.baseURL)?.host())
    }

    @ViewBuilder
    private var addressStep: some View {
        let suggestion = suggestion
        let problem = McpPublicAddress.problem(address)
        VStack(alignment: .leading, spacing: 8) {
            DSField("Public address", help: suggestion == nil ? "A subdomain of your own domain, like intellistock-mcp.<your domain>" : nil) {
                FormTextField("https://intellistock-mcp.example.com", text: $address, mono: true, keyboard: .URL)
                    .submitLabel(.next)
                    .onSubmit(primary)
            }
            if let suggestion, suggestion != trimmedAddress {
                Button { address = suggestion } label: {
                    Text(verbatim: "Use \(suggestion)")
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.secondary)
                        .frame(minHeight: 32)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            if let problem {
                Text(problem)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let host = McpPublicAddress.hostname(trimmedAddress) {
                HStack(spacing: 4) {
                    Text("Passkey host:")
                    Text(verbatim: host)
                        .font(DS.Font.mono)
                }
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
                .accessibilityElement(children: .combine)
            }
        }
        if let saved = settings?.publicBase, problem == nil, !trimmedAddress.isEmpty, trimmedAddress != saved {
            FormNote("This is a new address. Passkeys belong to their address, so you enrol a passkey on it after confirming, and every connected app signs in again with the new URL")
        }
    }

    // MARK: Step 2: Proxy

    @ViewBuilder
    private var proxyStep: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("How does the internet reach this server?")
                .font(DS.Font.bodyMedium)
                .foregroundStyle(DS.Text.soft)
                .accessibilityAddTraits(.isHeader)
            switch guides {
            case .idle, .loading:
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Loading the guides…")
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.muted)
                }
                .frame(minHeight: 44)
            case .failed(let message):
                FormMessage(message, tone: .error)
                Button("Try again") { Task { await loadGuides(force: true) } }
                    .buttonStyle(.dsSecondary)
            case .loaded(let loaded):
                McpChoiceGroup {
                    ForEach(loaded.guides) { guide in
                        McpRadioRow(guide.name, badge: guide.recommended ? "Recommended" : nil, detail: guide.summary,
                                    selected: guide.key == guideKey) {
                            apply(guide, initial: false)
                        }
                    }
                }
            }
        }
        if let guide = chosenGuide {
            McpSetupStepsView(steps: guide.steps)
            if !guide.notes.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(guide.notes, id: \.self) { note in
                        Text(verbatim: note)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        VStack(alignment: .leading, spacing: 8) {
            DSField("Trusted proxies", help: chosenGuide?.trustedProxiesHint) {
                FormTextField("172.31.250.1/32", text: Binding(
                    get: { proxiesText },
                    set: { proxiesText = $0; proxiesEdited = true; proxyProblems = [] }
                ), mono: true, axis: .vertical)
            }
            ForEach(proxyProblems, id: \.self) { problem in
                Text(verbatim: problem)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        DSField("Client address header") {
            FormSelect("Client address header", display: header.isEmpty ? "Choose a header" : header, selection: Binding(
                get: { header },
                set: { header = $0; headerEdited = true }
            )) {
                ForEach(kMcpClientIpHeaders, id: \.self) { Text(verbatim: $0).tag($0) }
            }
        }
        if let warning = mcpFunnelAddressWarning(chosenGuide, address: trimmedAddress) {
            FormNote(warning)
        }
    }

    private func loadGuides(force: Bool = false) async {
        let target = trimmedAddress
        if !force, guidesFor == target, loadedGuides != nil { return }
        guides = .loading
        let query = McpPublicAddress.isValid(target) ? target : nil
        switch await model.proxyGuides(for: query) {
        case .success(let loaded):
            guides = .loaded(loaded)
            guidesFor = target
            if let key = guideKey, let same = loaded.guide(key) {
                apply(same, initial: true)
            } else if let first = mcpInitialGuide(loaded, exposure: settings?.exposure, address: target) {
                apply(first, initial: true)
            }
        case .failure(let failure):
            guides = .failed(failure.text)
        }
    }

    /// Chooses `guide` and fills the two fields from it, unless the operator
    /// edited them. The first choice keeps values the server already holds.
    private func apply(_ guide: McpProxyGuide, initial: Bool) {
        guideKey = guide.key
        let saved = settings?.exposure
        if !proxiesEdited {
            if initial, let saved, !saved.trustedProxies.isEmpty {
                proxiesText = saved.trustedProxies.joined(separator: ", ")
            } else {
                proxiesText = guide.trustedProxies.joined(separator: ", ")
            }
        }
        if !headerEdited {
            if initial, let savedHeader = saved?.clientIpHeader, kMcpClientIpHeaders.contains(savedHeader) {
                header = savedHeader
            } else {
                header = guide.clientIpHeader
            }
        }
        proxyProblems = []
    }

    private func saveProxy() {
        guard let s = settings else { return }
        let problems = McpTrustedProxies.problems(proxiesText)
        guard problems.isEmpty else {
            proxyProblems = problems
            return
        }
        let change = mcpPublicAccessChange(s, address: trimmedAddress, proxies: McpTrustedProxies.list(proxiesText),
                                           header: header, guide: chosenGuide)
        if change.isEmpty {
            serverDetail = nil
            step = .readiness
        } else {
            prompt = .publicAccess(change)
        }
    }

    // MARK: Step 3: Readiness

    @ViewBuilder
    private var readinessStep: some View {
        if let serverDetail {
            FormMessage(serverDetail, tone: .error)
        }
        if let readiness {
            if !readiness.isPublic {
                Text("This address is private: there is nothing to confirm. Go back and use a public address, or Tailscale Funnel")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                readinessSummary(readiness)
                checkGroup("Blockers", readiness.blockers)
                checkGroup("Warnings", readiness.warnings)
                checkGroup("Check yourself", readiness.manual)
            }
        } else {
            Text("This server doesn't report readiness yet. Update the backend, then try again.")
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func readinessSummary(_ readiness: McpReadiness) -> some View {
        let summary = mcpReadinessSummary(readiness)
        let checking = model.checking || model.following
        return HStack(spacing: 12) {
            HStack(spacing: 8) {
                DSStatusDot(summary.warns ? .warn : .positive)
                Text(summary.text)
                    .font(DS.Font.bodyMedium)
                    .foregroundStyle(summary.warns ? DS.Palette.amber : DS.Text.soft)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            Button {
                Task { await model.recheck() }
            } label: {
                HStack(spacing: 6) {
                    if checking { ProgressView().controlSize(.mini) }
                    Text(checking ? "Checking…" : "Re-check")
                }
            }
            .buttonStyle(.dsSecondary)
            .disabled(checking)
        }
    }

    @ViewBuilder
    private func checkGroup(_ title: String, _ checks: [McpReadinessCheck]) -> some View {
        if !checks.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text(title)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Text.muted)
                    .accessibilityAddTraits(.isHeader)
                McpChoiceGroup {
                    ForEach(checks) { check in
                        checkRow(check)
                    }
                }
            }
        }
    }

    private func checkRow(_ check: McpReadinessCheck) -> some View {
        let fix = (check.isFailing || check.isManual) ? mcpFix(for: check.id) : nil
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            checkIcon(check)
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 5 }
            VStack(alignment: .leading, spacing: 6) {
                // Verbatim: the server's words.
                Text(verbatim: check.text)
                    .font(DS.Font.body)
                    .foregroundStyle(check.isFailing ? DS.Text.primary : DS.Text.label)
                    .fixedSize(horizontal: false, vertical: true)
                if let fix {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(verbatim: fix.line)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let target = fix.target {
                            Button("Fix") { go(target) }
                                .font(DS.Font.captionMedium)
                                .foregroundStyle(DS.Text.primary)
                                .buttonStyle(.plain)
                                .frame(minHeight: 32)
                                .contentShape(Rectangle())
                                .accessibilityHint(fix.line)
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 12)
    }

    private func checkIcon(_ check: McpReadinessCheck) -> some View {
        let (symbol, color, label): (String, Color, String) =
            if check.isManual { ("circle.dashed", DS.Text.muted, "Check yourself") }
            else if check.ok == true { ("checkmark.circle.fill", DS.Palette.gain, "Passes") }
            else if check.isBlocker { ("xmark.circle.fill", DS.Palette.loss, "Fails") }
            else { ("exclamationmark.triangle.fill", DS.Palette.amber, "Warning") }
        return Image(systemName: symbol)
            .font(.system(size: 15))
            .foregroundStyle(color)
            .frame(width: 18)
            .accessibilityLabel(label)
    }

    /// A fix: another step here, or a place on the screen (the sheet closes first).
    private func go(_ target: McpFixTarget) {
        if case .step(let next) = target {
            step = next
            return
        }
        dismiss()
        onFix(target)
    }

    // MARK: Step 4: Confirm

    @ViewBuilder
    private var confirmStep: some View {
        if confirmed {
            confirmedPanel
        } else if let s = settings {
            VStack(alignment: .leading, spacing: 16) {
                McpDetailItem("Address") {
                    Text(verbatim: s.publicBase ?? "Not set").font(FormFont.monoInput)
                }
                McpDetailItem("Passkey host") {
                    Text(verbatim: s.rpId ?? McpPublicAddress.hostname(s.publicBase) ?? "Not set").font(FormFont.monoInput)
                }
                McpDetailItem("Proxy") {
                    Text(verbatim: mcpConfirmProxyText(s.exposure))
                }
                if let warnings = mcpWarningsToRead(readiness) {
                    Button { step = .readiness } label: {
                        HStack(spacing: 8) {
                            DSStatusDot(.warn)
                            Text(warnings)
                                .font(DS.Font.body)
                                .foregroundStyle(DS.Text.label)
                            Image(systemName: "chevron.forward")
                                .font(.system(size: 12))
                                .foregroundStyle(DS.Text.faint)
                                .accessibilityHidden(true)
                        }
                        .frame(minHeight: 32)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Shows the readiness list")
                }
            }
            Text("Anyone on the internet can then reach the sign-in page. Signing in still needs your password and a passkey, and real-money trades still need your iPhone")
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.secondary)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 8) {
                DSField("Your password") {
                    FormTextField("Password", text: $password, secure: true)
                        .submitLabel(.go)
                        .onSubmit(confirm)
                }
                if let message = confirmFailure?.passwordMessage {
                    Text(message)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Palette.loss)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let confirmFailure, !confirmFailure.lines.isEmpty {
                FormMessage(confirmFailure.lines.joined(separator: "\n"), tone: .error)
            }
        }
    }

    private var confirmedPanel: some View {
        let host = settings.flatMap(mcpPublicHost) ?? "the public address"
        return VStack(alignment: .leading, spacing: 10) {
            StatusDot("Public sign-in is live", tone: .live, font: DS.Font.bodyMedium)
            Text("Next, enrol a passkey on \(host): create an enrolment link for yourself and open it there")
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func confirm() {
        guard !model.saving, !password.isEmpty else { return }
        let secret = password
        password = ""
        confirmFailure = nil
        Task {
            switch await model.confirmPublic(password: secret) {
            case .confirmed:
                confirmed = true
            case .notReady(let detail):
                serverDetail = detail
                step = .readiness
            case .failed(let failure):
                confirmFailure = failure
            }
        }
    }
}
