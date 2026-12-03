import SwiftUI
import UIKit
import UniformTypeIdentifiers

// Settings › MCP server's password sheet. Turning the MCP server on, saving
// an address change, connecting, adding, editing, approving or turning on an
// app, letting apps register themselves, enrollment links and clearing
// lockouts ask for the operator's password here.

/// The toast after a command is sent: `running` while MCP is on; while it is
/// off the command waits for it to be turned on.
@MainActor
func mcpCommandSentText(_ running: String, model: McpSettingsModel) -> String {
    model.settings.value?.enabled == false ? "Queued. It runs when the MCP server is turned on." : running
}

// MARK: - Password sheet

/// Asks for the operator's password for one MCP change, with the fields that
/// change needs (the address when turning on without one, the username for
/// an enrollment link, an app's name, id and redirect URIs).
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
    /// The add or edit client form.
    @State private var clientForm: McpClientDraft
    @State private var failure: McpFailure?
    @State private var busy = false
    @State private var link: McpEnrollmentLink?
    @State private var copied = false
    /// The session lifetime pickers.
    @State private var idleDays: Int
    @State private var maxDays: Int

    init(prompt: McpPrompt, model: McpSettingsModel, username: String, onDone: @escaping (String) -> Void) {
        self.prompt = prompt
        self.model = model
        self.onDone = onDone
        _username = State(initialValue: username)
        // Prefilled from the form, so an address typed there carries over.
        _address = State(initialValue: model.draft.publicBase)
        let form: McpClientDraft = switch prompt {
        case .editClient(let client): McpClientDraft(client: client)
        default: McpClientDraft()
        }
        _clientForm = State(initialValue: form)
        let exposure = model.settings.value?.exposure
        _idleDays = State(initialValue: exposure?.idleDays ?? McpExposure.defaultIdleDays)
        _maxDays = State(initialValue: exposure?.maxDays ?? McpExposure.defaultMaxDays)
    }

    /// Public sign-in is open: a change to what it depends on pauses it.
    private var isLive: Bool {
        model.settings.value.map { mcpPublicMode($0) == .live } ?? false
    }

    /// The session lifetime pickers disagree.
    private var lifetimeInvalid: Bool {
        if case .sessionLifetime = prompt { return idleDays > maxDays }
        return false
    }

    /// On a public address the link can only be for the signed-in user.
    private var enrollsOnlySelf: Bool {
        model.settings.value?.isPublic == true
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
                    primaryDisabled: password.isEmpty || lifetimeInvalid,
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
        case .turnOn: "Turn on the MCP server"
        case .save(let change): change.restartsServer ? "Restart the MCP server?" : "Save MCP settings"
        case .enroll: link == nil ? "Create enrollment link" : "Enrollment link"
        case .clearLockouts(nil): "Clear all lockouts"
        case .clearLockouts: "Clear lockout"
        case .addClient: "Add an app"
        case .connectPreset(let preset): "Connect \(preset.name)"
        case .editClient(let client): "Edit \(client.name)"
        case .enableClient(let client): client.isPending ? "Approve \(client.name)" : "Turn on \(client.name)"
        case .allowRegistration: "Let apps register themselves"
        case .publicAccess: "Save public access settings"
        case .setTier(let client, let tier): mcpTierPromptTitle(client.name, tier)
        case .sessionLifetime: "Session lifetime"
        case .totpFallback(let on, _): on ? "Turn on authenticator code fallback" : "Turn off authenticator code fallback"
        }
    }

    private var subtitle: String {
        switch prompt {
        case .turnOn(let needsAddress):
            needsAddress
                ? "Apps reach the MCP server at its public address. It turns on within a few seconds."
                : "It turns on within a few seconds, with no redeploy."
        case .save(let change):
            change.publicBase != nil
                ? "Saving restarts the MCP server (about 10 s) and every app signs in again. Passkeys are tied to the address, so you enroll again too."
                : change.restartsServer
                    ? "Saving restarts the MCP server (about 10 s) and every app signs in again."
                    : "Saving applies within a few seconds."
        case .enroll:
            "A single-use link that enrolls a passkey for signing in. Valid for 10 minutes."
        case .clearLockouts(nil):
            "Everyone can try signing in again, including after the global lockout."
        case .clearLockouts(let user?):
            "\(user) can try signing in again."
        case .addClient:
            "Use the client ID and redirect URI the app shows. It can sign in as soon as it's added."
        case .connectPreset(let preset):
            "\(preset.name) can sign in as soon as it's connected."
        case .editClient(let client):
            "Client ID \(client.clientId) stays the same."
        case .enableClient(let client):
            client.isPending ? "\(client.name) can sign in once approved." : "\(client.name) can sign in again."
        case .allowRegistration:
            "New apps stay off until you approve them here."
        case .publicAccess(let change):
            Self.pausing(change.publicBase != nil
                ? "The MCP server restarts with the new address (about 10 s)"
                : "The MCP server takes the new settings within a few seconds", when: isLive && change.withdrawsConfirmation)
        case .setTier(_, let tier):
            tier.summary
        case .sessionLifetime:
            "How long an app stays signed in"
        case .totpFallback(let on, let live):
            Self.pausing(on ? "A 6-digit code can then stand in for a passkey on the public address" : "Only a passkey signs in",
                         when: live)
        }
    }

    /// `text`, then that public sign-in pauses when it does.
    private static func pausing(_ text: String, when pauses: Bool) -> String {
        pauses ? "\(text). Public sign-in pauses until you confirm again" : text
    }

    private var primaryLabel: String {
        switch prompt {
        case .turnOn: "Turn on"
        case .save(let change): change.restartsServer ? "Save and restart" : "Save"
        case .enroll: "Create link"
        case .clearLockouts: "Clear"
        case .addClient: "Add"
        case .connectPreset: "Connect"
        case .editClient: "Save"
        case .enableClient(let client): client.isPending ? "Approve" : "Turn on"
        case .allowRegistration: "Turn on"
        case .publicAccess, .setTier, .sessionLifetime: "Save"
        case .totpFallback(let on, _): on ? "Turn on" : "Turn off"
        }
    }

    private var busyLabel: String {
        switch prompt {
        case .turnOn: "Turning on…"
        case .save: "Saving…"
        case .enroll: "Creating…"
        case .clearLockouts: "Clearing…"
        case .addClient: "Adding…"
        case .connectPreset: "Connecting…"
        case .editClient: "Saving…"
        case .enableClient(let client): client.isPending ? "Approving…" : "Turning on…"
        case .allowRegistration: "Turning on…"
        case .publicAccess, .setTier, .sessionLifetime: "Saving…"
        case .totpFallback(let on, _): on ? "Turning on…" : "Turning off…"
        }
    }

    // MARK: Fields

    @ViewBuilder
    private var fields: some View {
        if case .turnOn(needsAddress: true) = prompt {
            DSField("Public address", help: "https://host[:port], the address apps connect to") {
                FormTextField("https://host.example.ts.net:8443", text: $address, mono: true, keyboard: .URL)
            }
        }
        if case .enroll = prompt {
            if enrollsOnlySelf {
                DSField("Username", help: "On a public address you can enrol only yourself. Enrol others with the admin CLI") {
                    Text(verbatim: username)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .dsInput()
                        .accessibilityLabel("Username, \(username)")
                }
            } else {
                DSField("Username", help: "The account the passkey signs in as") {
                    FormTextField("Username", text: $username)
                }
            }
        }
        if case .sessionLifetime = prompt {
            DSField("Ends when unused for") {
                FormSelect("Ends when unused for", display: mcpDays(idleDays), selection: $idleDays) {
                    ForEach(mcpDayOptions(kMcpIdleDayOptions, current: idleDays), id: \.self) { Text(mcpDays($0)).tag($0) }
                }
            }
            DSField("Ends after sign-in at most") {
                FormSelect("Ends after sign-in at most", display: mcpDays(maxDays), selection: $maxDays) {
                    ForEach(mcpDayOptions(kMcpMaxDayOptions, current: maxDays), id: \.self) { Text(mcpDays($0)).tag($0) }
                }
            }
            if idleDays > maxDays {
                FormNote("The unused limit can't be longer than the lifetime")
            }
        }
        switch prompt {
        case .addClient:
            clientNameField
            DSField("Client ID", help: "Letters, digits, dots, dashes and underscores") {
                FormTextField("my-app", text: $clientForm.clientId, mono: true)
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
            FormTextField("My app", text: $clientForm.name)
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
        if case .sessionLifetime = prompt, idleDays > maxDays {
            failure = McpFailure(message: "The unused limit can't be longer than the lifetime")
            return
        }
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
            case .turnOn(let needsAddress):
                failure = await model.turnOn(password: secret, publicBase: needsAddress ? address : nil)
                if failure == nil { finish("The MCP server is on") }
            case .save(let change):
                failure = await model.save(change, password: secret)
                if failure == nil { finish(change.restartsServer ? "Saved. The MCP server is restarting." : "Saved") }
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
            case .connectPreset(let preset):
                failure = await model.connectPreset(preset, password: secret)
                if failure == nil { finish("\(preset.name) connected") }
            case .editClient(let client):
                failure = await model.updateClient(client, draft: clientForm, password: secret)
                if failure == nil { finish("Saved") }
            case .enableClient(let client):
                failure = await model.enableClient(client.clientId, password: secret)
                if failure == nil { finish(client.isPending ? "\(client.name) approved" : "\(client.name) is on") }
            case .allowRegistration:
                failure = await model.setRegistration(true, password: secret)
                if failure == nil { finish("Apps can register themselves") }
            case .publicAccess(let change):
                failure = await model.savePublicAccess(change, password: secret)
                if failure == nil { finish("Saved") }
            case .setTier(let client, let tier):
                failure = await model.setTier(client, tier, password: secret)
                if failure == nil { finish("\(client.name): \(tier.label)") }
            case .sessionLifetime:
                failure = await model.saveSessionLifetime(idle: idleDays, max: maxDays, password: secret)
                if failure == nil { finish("Saved") }
            case .totpFallback(let on, _):
                failure = await model.setTotpFallback(on, password: secret)
                if failure == nil { finish(on ? "Authenticator code fallback is on" : "Authenticator code fallback is off") }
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
