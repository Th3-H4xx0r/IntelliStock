import Foundation
import Testing
@testable import IntelliStock

/// The Edit brokerage sheet's "reveal stored credentials" flow: the request,
/// the biometric gate, one call, the 30 s hide, the scene rules, Copy, and
/// that Save never sends a revealed secret.
@Suite(.serialized)
struct BrokerageRevealTests {
    static let keyId = "PKREVEALCANARY000FLQY"
    static let secret = "CanaryRevealSecret00000000000000000000x"
    static let okBody = #"{"brokerage_id": "b-1", "brokerage_type": "alpaca", "key_id": "PKREVEALCANARY000FLQY", "secret": "CanaryRevealSecret00000000000000000000x", "encrypted_at_rest": true}"#

    /// What Copy put on the pasteboard.
    final class Pasted {
        var values: [String] = []
    }

    /// Records each requested sleep and returns at once, so the auto-hide runs when awaited.
    final class Sleeps {
        private(set) var durations: [Duration] = []
        func sleep(_ duration: Duration) async throws { durations.append(duration) }
    }

    private func make(
        _ stub: DataStub,
        biometrics: FakeBiometrics? = FakeBiometrics(available: false, authResult: false),
        sleeps: Sleeps = Sleeps(),
        copied: (@MainActor (String) -> Void)? = nil
    ) -> BrokerageCredentialRevealModel {
        let client = stub.client
        return BrokerageCredentialRevealModel(
            brokerageId: "b-1",
            repository: { BrokerageRepository(client: client) },
            biometrics: biometrics,
            sleep: sleeps.sleep,
            pasteboard: copied ?? { _ in }
        )
    }

    private func revealed(_ m: BrokerageCredentialRevealModel) async {
        await m.toggle(.keyId)
        m.password = "my-password"
        await m.submit()
    }

    @Test func theRepositoryPostsThePasswordInTheBodyOnly() async throws {
        let stub = DataStub(json: Self.okBody)
        let values = try await BrokerageRepository(client: stub.client).revealCredentials("b-1", password: "pw")
        #expect(stub.last?.method == "POST")
        #expect(stub.last?.path == "/brokerages/b-1/reveal-credentials")
        #expect(stub.last?.url?.query == nil)
        #expect(stub.last?.jsonBody["password"].string == "pw")
        #expect(stub.last?.jsonBody.objectValue.count == 1)
        #expect(values == RevealedBrokerageCredentials(keyId: Self.keyId, secret: Self.secret, encryptedAtRest: true))
    }

    @Test func oneCallRevealsBothValuesAndClearsThePassword() async {
        let stub = DataStub(json: Self.okBody)
        let m = make(stub)
        await m.toggle(.keyId)
        #expect(m.prompt == .keyId)
        m.password = "my-password"
        await m.submit()
        #expect(stub.requests.count == 1)
        #expect(m.values == RevealedBrokerageCredentials(keyId: Self.keyId, secret: Self.secret, encryptedAtRest: true))
        #expect(m.prompt == nil)
        #expect(m.password.isEmpty)
        // The other eye hides; it does not call again.
        await m.toggle(.secret)
        #expect(m.values == nil)
        #expect(stub.requests.count == 1)
    }

    @Test func biometricsGateThePromptWhenTheDeviceHasThem() async {
        let stub = DataStub(json: Self.okBody)
        let granted = FakeBiometrics(available: true, authResult: true)
        let m = make(stub, biometrics: granted)
        await m.toggle(.secret)
        #expect(granted.reasons == [BrokerageCredentialRevealModel.biometricReason])
        #expect(m.prompt == .secret)

        let refused = FakeBiometrics(available: true, authResult: false)
        let n = make(stub, biometrics: refused)
        await n.toggle(.keyId)
        #expect(refused.reasons.count == 1)
        #expect(n.prompt == nil)
        #expect(n.error == BrokerageCredentialRevealModel.biometricRefused)
        #expect(n.errorField == .keyId)
        #expect(stub.requests.isEmpty)
    }

    @Test func withoutBiometricsThePasswordAloneOpensThePrompt() async {
        let none = FakeBiometrics(available: false, authResult: false)
        let m = make(DataStub(json: Self.okBody), biometrics: none)
        await m.toggle(.keyId)
        #expect(none.reasons.isEmpty)
        #expect(m.prompt == .keyId)
    }

    @Test func theValuesHideAgainAfterThirtySeconds() async {
        let sleeps = Sleeps()
        let stub = DataStub(json: Self.okBody)
        let m = make(stub, sleeps: sleeps)
        await revealed(m)
        #expect(m.values != nil)
        await m.hideTask?.value
        #expect(sleeps.durations.contains(.seconds(30)))
        #expect(m.values == nil)
        #expect(stub.requests.count == 1)
    }

    @Test func aWrongPasswordShowsTheServersWordsAndKeepsNothing() async {
        let stub = DataStub(status: 403, json: #"{"detail": "Password check failed."}"#)
        let m = make(stub)
        await revealed(m)
        #expect(m.values == nil)
        #expect(m.error == "Password check failed.")
        #expect(m.password.isEmpty)
        #expect(m.prompt == .keyId)
    }

    @Test func goingInactiveHidesRevealedValuesButNotABiometricPrompt() async {
        let stub = DataStub(json: Self.okBody)
        let m = make(stub)
        await m.toggle(.keyId)
        m.sceneBecameInactive()                 // the Face ID sheet itself does this
        #expect(m.prompt == .keyId)
        m.password = "my-password"
        await m.submit()
        #expect(m.values != nil)
        m.sceneBecameInactive()                 // the app switcher
        #expect(m.values == nil)

        await revealed(m)
        #expect(m.values != nil)
        m.sceneEnteredBackground()
        #expect(m.values == nil && m.prompt == nil && m.password.isEmpty)
        #expect(stub.requests.count == 2)
    }

    @Test func hideDropsAReplyStillInFlight() async {
        let stub = DataStub(json: Self.okBody)
        let m = make(stub)
        await m.toggle(.keyId)
        m.password = "my-password"
        let pending = Task { await m.submit() }
        await Task.yield()
        m.hide()
        await pending.value
        #expect(stub.requests.count == 1)        // the reply arrived, and was dropped
        #expect(m.values == nil)
        #expect(m.password.isEmpty)
        #expect(!m.busy)
    }

    @Test func copyPutsOneValueOnThePasteboard() async {
        let pasted = Pasted()
        let stub = DataStub(json: Self.okBody)
        let m = make(stub, copied: { pasted.values.append($0) })
        await revealed(m)
        m.copy(.secret)
        #expect(pasted.values == [Self.secret])
        #expect(m.copied == .secret)
        #expect(stub.requests.count == 1)
    }

    @Test func theValuesNeverPrint() {
        let values = RevealedBrokerageCredentials(keyId: Self.keyId, secret: Self.secret, encryptedAtRest: true)
        for text in [String(describing: values), String(reflecting: values), "\(values)"] {
            #expect(!text.contains(Self.secret) && !text.contains(Self.keyId))
        }
        #expect(RevealedBrokerageCredentials(json: ["key_id": "k", "secret": "s", "encrypted_at_rest": false]).encryptedAtRest == false)
    }

    @Test func saveNeverSendsARevealedSecret() async throws {
        let stub = DataStub()
        let okBody = Self.okBody
        stub.handler = { request in
            request.url?.path.hasSuffix("/reveal-credentials") == true ? (200, okBody) : (200, #"{"updated": true}"#)
        }
        let account = Brokerage(id: "b-1", brokerageType: "alpaca", accountName: "Paper", paper: true)
        let client = stub.client
        let form = LinkBrokerageFormModel(editAccount: account, repository: { BrokerageRepository(client: client) })
        let m = make(stub)
        await revealed(m)
        #expect(m.values?.secret == Self.secret)
        #expect(form.alpacaSecret.isEmpty && form.alpacaKey.isEmpty)

        #expect(await form.submitAlpaca())
        let put = try #require(stub.last)
        #expect(put.method == "PUT" && put.path == "/brokerages/b-1")
        #expect(put.jsonBody["secret"].isNull && put.jsonBody["key"].isNull)
        #expect(put.jsonBody["account_name"].string == "Paper")
    }

    @Test func onlyAlpacaAndBinanceAreOffered() {
        #expect(BrokerageCredentialRevealModel.supports("alpaca"))
        #expect(BrokerageCredentialRevealModel.supports("binanceus"))
        #expect(!BrokerageCredentialRevealModel.supports("kalshi"))
    }
}
