import Foundation
import Observation
import UIKit
import UniformTypeIdentifiers

/// One brokerage's stored key ID and secret, as
/// `POST /brokerages/{id}/reveal-credentials` returns them. Its descriptions
/// are redacted, so a stray print or a debugger summary never shows a value.
nonisolated struct RevealedBrokerageCredentials: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let keyId: String
    let secret: String
    /// False for a legacy row stored as plaintext.
    let encryptedAtRest: Bool

    init(keyId: String, secret: String, encryptedAtRest: Bool) {
        self.keyId = keyId
        self.secret = secret
        self.encryptedAtRest = encryptedAtRest
    }

    init(json: JSON) {
        self.init(
            keyId: json["key_id"].string ?? "",
            secret: json["secret"].string ?? "",
            encryptedAtRest: json["encrypted_at_rest"].boolValue ?? true
        )
    }

    var description: String { "RevealedBrokerageCredentials(<redacted>)" }
    var debugDescription: String { description }
}

/// The Edit brokerage sheet's "reveal stored credentials" flow, as on the web:
/// an eye beside the key ID and the secret, then (after Face ID / Touch ID when
/// the device has it) the operator's own password in an inline prompt, one
/// POST, and both values shown read-only with Copy until they hide again.
///
/// The values live only here, in the sheet's state: never in the form the Save
/// button submits (so a revealed secret is never sent as a new one), never on
/// disk. `hide()` wipes them and drops any reply still in flight; the sheet
/// calls it when it closes and when the app leaves the foreground, and a task
/// calls it `hideAfter` after a reveal. The typed password is cleared after
/// every attempt.
@Observable
final class BrokerageCredentialRevealModel {
    nonisolated enum Field: Hashable, Sendable { case keyId, secret }

    static let hideAfter: Duration = .seconds(30)
    static let copiedFor: Duration = .milliseconds(1500)
    /// A copied value stays on the pasteboard this long, on this device only.
    static let pasteboardLifetime: TimeInterval = 60
    static let biometricReason = "Reveal the stored brokerage credentials"
    static let biometricRefused = "Face ID, Touch ID or the passcode is needed to reveal the stored credentials."

    let brokerageId: String

    /// The field whose eye opened the password prompt.
    private(set) var prompt: Field?
    /// The prompt's input; cleared after every attempt.
    var password = ""
    private(set) var busy = false
    private(set) var authenticating = false
    private(set) var error: String?
    /// Where `error` shows when no prompt is open (a refused biometric check).
    private(set) var errorField: Field?
    private(set) var values: RevealedBrokerageCredentials?
    private(set) var copied: Field?

    @ObservationIgnored private let repository: () -> BrokerageRepository
    @ObservationIgnored private let biometrics: (any BiometricAuthenticating)?
    @ObservationIgnored private let sleep: (Duration) async throws -> Void
    @ObservationIgnored private let pasteboard: @MainActor (String) -> Void
    @ObservationIgnored private var generation = 0
    /// The pending auto-hide; tests await it.
    @ObservationIgnored private(set) var hideTask: Task<Void, Never>?
    @ObservationIgnored private var copiedTask: Task<Void, Never>?

    init(
        brokerageId: String,
        repository: @escaping () -> BrokerageRepository,
        biometrics: (any BiometricAuthenticating)?,
        sleep: @escaping (Duration) async throws -> Void = { try await Task.sleep(for: $0) },
        pasteboard: @escaping @MainActor (String) -> Void = BrokerageCredentialRevealModel.copyToPasteboard
    ) {
        self.brokerageId = brokerageId
        self.repository = repository
        self.biometrics = biometrics
        self.sleep = sleep
        self.pasteboard = pasteboard
    }

    /// Only these types store a key ID and a secret the server will reveal.
    nonisolated static func supports(_ brokerageType: String) -> Bool {
        ["alpaca", "binanceus"].contains(brokerageType.lowercased())
    }

    /// An eye button: hides what is shown; otherwise opens the password prompt
    /// under `field` (after biometrics, when the device has them) or closes it.
    func toggle(_ field: Field) async {
        if values != nil {
            hide()
            return
        }
        if prompt == field {
            prompt = nil
            password = ""
            return
        }
        if prompt == nil {
            guard await passBiometricGate(field) else { return }
        }
        error = nil
        errorField = nil
        password = ""
        prompt = field
    }

    /// One POST with the typed password. The password is cleared whatever happens.
    func submit() async {
        let typed = password
        guard !typed.isEmpty, !busy, let field = prompt else { return }
        generation += 1
        let mine = generation
        busy = true
        error = nil
        errorField = nil
        defer {
            if mine == generation {
                busy = false
                password = ""
            }
        }
        do {
            let revealed = try await repository().revealCredentials(brokerageId, password: typed)
            guard mine == generation else { return }
            values = revealed
            prompt = nil
            scheduleHide()
        } catch is CancellationError {
            return
        } catch {
            guard mine == generation else { return }
            self.error = brokerageErrorText(error)
            errorField = field
        }
    }

    /// Wipe the values, the password, the prompt and any error; ignore any reply still on its way.
    func hide() {
        generation += 1
        hideTask?.cancel()
        hideTask = nil
        copiedTask?.cancel()
        copiedTask = nil
        prompt = nil
        password = ""
        busy = false
        authenticating = false
        error = nil
        errorField = nil
        values = nil
        copied = nil
    }

    /// The scene went inactive (the app switcher, Control Center): revealed
    /// values hide. A biometric prompt makes the scene inactive too, and runs
    /// before anything is revealed, so it does not cancel its own flow.
    func sceneBecameInactive() {
        if values != nil { hide() }
    }

    /// The app went to the background: everything is wiped.
    func sceneEnteredBackground() {
        hide()
    }

    /// Copy one revealed value; its button reads "Copied" briefly.
    func copy(_ field: Field) {
        guard let values else { return }
        let value = field == .keyId ? values.keyId : values.secret
        guard !value.isEmpty else { return }
        pasteboard(value)
        copied = field
        copiedTask?.cancel()
        let mine = generation
        let sleep = self.sleep
        copiedTask = Task { [weak self] in
            try? await sleep(Self.copiedFor)
            guard !Task.isCancelled, let self, self.generation == mine, self.copied == field else { return }
            self.copied = nil
        }
    }

    /// Local to this device (no Universal Clipboard) and gone after `pasteboardLifetime`.
    static func copyToPasteboard(_ value: String) {
        UIPasteboard.general.setItems(
            [[UTType.plainText.identifier: value]],
            options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(pasteboardLifetime)]
        )
    }

    private func scheduleHide() {
        hideTask?.cancel()
        let mine = generation
        let sleep = self.sleep
        hideTask = Task { [weak self] in
            try? await sleep(Self.hideAfter)
            guard !Task.isCancelled, let self, self.generation == mine else { return }
            self.hide()
        }
    }

    /// True when the device has no enrolled biometrics, or the owner passed them.
    private func passBiometricGate(_ field: Field) async -> Bool {
        guard let biometrics, !authenticating else { return biometrics == nil }
        guard await biometrics.canCheck(), !(await biometrics.availableTypes()).isEmpty else { return true }
        let mine = generation
        authenticating = true
        let ok = await biometrics.authenticate(Self.biometricReason)
        guard mine == generation else { return false }
        authenticating = false
        if !ok {
            error = Self.biometricRefused
            errorField = field
        }
        return ok
    }
}
