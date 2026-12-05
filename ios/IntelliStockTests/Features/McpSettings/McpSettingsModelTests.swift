import Foundation
import Testing
@testable import IntelliStock

/// The MCP settings model with a scripted source: the switch, the form, the
/// actions, and the reads that follow an action. No network, no waiting.
@Suite(.serialized)
struct McpSettingsModelTests {
    private func make(_ source: FakeMcpSource, sleep: McpSleepLog = McpSleepLog()) -> McpSettingsModel {
        let devices = ApprovalDevicesModel(
            source: { FakeApprovalsSource() },
            signer: SoftwareApprovalSigner(storage: InMemorySecureStorage()),
            store: ApprovalDeviceStore(storage: InMemorySecureStorage()),
            baseURL: { "https://api.test" }
        )
        return McpSettingsModel(repository: { source }, devices: devices, sleep: sleep.sleep)
    }

    @Test func loadShowsTheSettingsAndSeedsTheForm() async {
        let source = FakeMcpSource()
        let m = make(source)
        #expect(m.settings.isLoading)
        await m.load()
        #expect(m.settings.value == McpFixtures.settings())
        #expect(m.draft == McpSettingsDraft(McpFixtures.settings()))
        #expect(m.pendingChange == nil)
    }

    @Test func anOlderServerSaysSo() async {
        let source = FakeMcpSource()
        source.readError = ApiError(message: "Not Found", statusCode: 404)
        let m = make(source)
        await m.load()
        #expect(m.isUnsupported)
        #expect(m.settings.error.map(mcpSettingsErrorText) == kMcpSettingsNotOnServer)
    }

    @Test func turningOnAsksForWhatIsMissing() async {
        let m = make(FakeMcpSource(reads: [McpFixtures.blank]))
        #expect(m.turnOnPrompt() == nil)                                   // nothing loaded yet
        await m.load()
        #expect(m.turnOnPrompt() == .turnOn(needsAddress: true))
        let configured = make(FakeMcpSource(reads: [McpFixtures.settings(["enabled": false])]))
        await configured.load()
        #expect(configured.turnOnPrompt() == .turnOn(needsAddress: false))
    }

    @Test func turnOnSendsTheSheetFieldsWithThePassword() async throws {
        let source = FakeMcpSource(reads: [McpFixtures.blank])
        source.updateResult = McpFixtures.settings()
        let m = make(source)
        await m.load()
        #expect(await m.turnOn(password: "pw", publicBase: " https://prodhost.tail1234.ts.net:8443 ") == nil)
        let call = try #require(source.updates.first)
        #expect(call.change == McpSettingsChange(enabled: true, publicBase: .some("https://prodhost.tail1234.ts.net:8443")))
        #expect(call.password == "pw")
        #expect(m.settings.value?.enabled == true)
        #expect(!m.saving)
    }

    @Test func turnOnWithAConfiguredServerSendsOnlyTheSwitch() async throws {
        let source = FakeMcpSource(reads: [McpFixtures.settings(["enabled": false])])
        let m = make(source)
        await m.load()
        #expect(await m.turnOn(password: "pw", publicBase: nil) == nil)
        #expect(source.updates.first?.change == McpSettingsChange(enabled: true))
        #expect(source.updates.first?.password == "pw")
    }

    @Test func turnOnRefusesMissingFieldsBeforeTheNetwork() async {
        let source = FakeMcpSource(reads: [McpFixtures.blank])
        let m = make(source)
        await m.load()
        #expect(await m.turnOn(password: "pw", publicBase: "  ") == McpFailure(message: "Enter the public address."))
        #expect(source.updates.isEmpty)
    }

    @Test func aWrongPasswordComesBackForThePasswordField() async {
        let source = FakeMcpSource(reads: [McpFixtures.settings(["enabled": false])])
        source.updateError = ApiError(message: "Incorrect password", statusCode: 403, code: "password_incorrect")
        let m = make(source)
        await m.load()
        let failure = await m.turnOn(password: "nope", publicBase: nil)
        #expect(failure?.passwordMessage == "Incorrect password")
        #expect(m.settings.value?.enabled == false)
        #expect(!m.saving)
    }

    @Test func turningOffNeedsNoPassword() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["enabled": false])
        let m = make(source)
        await m.load()
        try await m.turnOff()
        #expect(source.updates.first?.change == McpSettingsChange(enabled: false))
        #expect(source.updates.first?.password == nil)
        #expect(m.settings.value?.enabled == false)
    }

    @Test func aFailedTurnOffThrowsWhatToShow() async {
        let source = FakeMcpSource()
        source.updateError = ApiError(message: "boom", statusCode: 500)
        let m = make(source)
        await m.load()
        await #expect(throws: McpFailure(message: "boom")) { try await m.turnOff() }
    }

    @Test func anExpiryOnlySaveSendsNoPassword() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["chatbot_approval_ttl_min": 15])
        let m = make(source)
        await m.load()
        m.draft.approvalTtl = "15"
        let change = try #require(try m.pendingChange?.get())
        #expect(change == McpSettingsChange(chatbotApprovalTtlMin: .some(15)))
        #expect(!change.requiresPassword(current: m.settings.value))
        #expect(await m.save(change, password: "typed anyway") == nil)
        #expect(source.updates.first?.password == nil)
        #expect(m.draft.approvalTtl == "15" && m.pendingChange == nil)
    }

    @Test func anAddressSaveSendsThePasswordAndResetsTheForm() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["public_base": "https://new.example:8443", "extra_allowed_hosts": ["a:1", "b:2"]])
        let m = make(source)
        await m.load()
        m.draft.publicBase = "https://new.example:8443"
        m.draft.extraHosts = "a:1,b:2"
        let change = try #require(try m.pendingChange?.get())
        #expect(change.requiresPassword(current: m.settings.value))
        #expect(await m.save(change, password: "pw") == nil)
        #expect(source.updates.first?.password == "pw")
        // The server's spelling replaces what was typed.
        #expect(m.draft.extraHosts == "a:1, b:2" && m.pendingChange == nil)
    }

    @Test func aRefreshKeepsUnsavedEdits() async {
        let source = FakeMcpSource(reads: [McpFixtures.settings(), McpFixtures.settings(["chatbot_approval_ttl_min": 60, "public_base": "https://server.example:8443"])])
        let m = make(source)
        await m.load()
        m.draft.publicBase = "https://typed.example:8443"
        await m.refresh()
        #expect(m.draft.publicBase == "https://typed.example:8443")
        #expect(m.draft.approvalTtl == "60")
        m.revertDraft()
        #expect(m.draft.publicBase == "https://server.example:8443" && m.pendingChange == nil)
    }

    @Test func aFailedRefreshKeepsWhatIsShown() async {
        let source = FakeMcpSource()
        let m = make(source)
        await m.load()
        source.readError = ApiError(message: "offline")
        await m.refresh()
        #expect(m.settings.value == McpFixtures.settings())
    }

    @Test func aBadNumberIsAFormFailureNotARequest() async {
        let source = FakeMcpSource()
        let m = make(source)
        #expect(m.pendingChange == nil)                                    // nothing loaded
        await m.load()
        m.draft.approvalTtl = "3 0"
        #expect(m.pendingChange == .failure(McpFailure(message: "Approval expiry must be a whole number of minutes.")))
        #expect(source.updates.isEmpty)
    }

    @Test func revokeShowsThePendingCommandThenFollowsItUntilDone() async throws {
        let pending = McpFixtures.settings(["commands": [McpFixtures.command("c9", status: "pending")]])
        let done = McpFixtures.settings(["commands": [McpFixtures.command("c9", status: "done")], "status": ["active_sessions": 0, "mcp_reachable": true, "listener_running": true, "settings_applied": true]])
        let source = FakeMcpSource(reads: [McpFixtures.settings(), pending, pending, done])
        source.command = McpCommand(json: McpFixtures.command("c9", status: "pending"))
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        try await m.revoke(sessionId: "a1b2c3d4e5f6")
        #expect(source.revokes == ["a1b2c3d4e5f6"])
        #expect(m.settings.value?.commands.first?.id == "c9")
        #expect(m.revoking.isEmpty)
        await m.followUpFinished()
        #expect(m.settings.value?.commands.first?.status == "done")
        #expect(m.settings.value?.status.sessions.isEmpty == true)
        #expect(source.readCount == 4)                                      // load + 3 follow-up reads
        #expect(sleeps.waits == [.seconds(2), .seconds(2), .seconds(2)])
        #expect(!m.following)
    }

    @Test func theFollowUpGivesUpAfterAboutFifteenSeconds() async throws {
        let pending = McpFixtures.settings(["commands": [McpFixtures.command("c9", status: "pending")]])
        let source = FakeMcpSource(reads: [pending])
        source.command = McpCommand(json: McpFixtures.command("c9", status: "pending"))
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        try await m.revokeAll()
        await m.followUpFinished()
        #expect(source.revokeAlls == [nil])
        #expect(sleeps.waits.count == McpSettingsModel.followUpRounds)
        #expect(source.readCount == 1 + McpSettingsModel.followUpRounds)
        #expect(McpSettingsModel.followUpInterval * McpSettingsModel.followUpRounds >= .seconds(15))
    }

    /// `settings_applied` is null until the container reports after the save:
    /// the reads go on until it is true or a report lands after `updated_at`.
    @Test func aSaveIsFollowedUntilTheContainerReports() async throws {
        func s(applied: JSON, report: String) -> McpSettings {
            var status = McpFixtures.full["status"].orderedObjectValue
            status["settings_applied"] = applied
            status["last_report_at"] = .string(report)
            return McpSettings(json: McpFixtures.settingsJSON(["status": .object(status), "updated_at": "2026-12-02T17:30:00Z"]))
        }
        let waiting = s(applied: nil, report: "2026-12-02T17:00:00Z")
        let reported = s(applied: nil, report: "2026-12-02T17:30:04Z")
        let source = FakeMcpSource(reads: [McpFixtures.settings(), waiting, waiting, reported])
        source.updateResult = waiting
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        #expect(await m.save(McpSettingsChange(chatbotApprovalTtlMin: .some(5)), password: nil) == nil)
        await m.followUpFinished()
        #expect(sleeps.waits.count == 3 && source.readCount == 4)
        #expect(m.settings.value == reported)
    }

    @Test func aSettledSaveStopsAfterOneRead() async throws {
        let source = FakeMcpSource()                                            // applied: true
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        #expect(await m.save(McpSettingsChange(chatbotApprovalTtlMin: .some(5)), password: nil) == nil)
        await m.followUpFinished()
        #expect(sleeps.waits.count == 1 && source.readCount == 2)
    }

    @Test func aConflictShowsTheDetailAndReadsTheSettingsAgain() async throws {
        let elsewhere = McpFixtures.settings(["chatbot_approval_ttl_min": 90, "updated_by": "web"])
        let source = FakeMcpSource(reads: [McpFixtures.settings(), elsewhere])
        source.updateError = ApiError(message: "Settings changed elsewhere. Review and save again.", statusCode: 409, code: "conflict")
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        m.draft.extraHosts = "edited:1"
        let change = try #require(try m.pendingChange?.get())
        let failure = await m.save(change, password: "pw")
        #expect(failure?.lines == ["Settings changed elsewhere. Review and save again."])
        #expect(source.readCount == 2)
        #expect(m.settings.value == elsewhere)
        #expect(m.draft.extraHosts == "edited:1" && m.draft.approvalTtl == "90")
        #expect(!m.saving)
    }

    @Test func aCommandSentWhileOffIsNotFollowed() async throws {
        let off = McpFixtures.settings(["enabled": false, "commands": [McpFixtures.command("c9", status: "pending")]])
        let source = FakeMcpSource(reads: [off])
        source.command = McpCommand(json: McpFixtures.command("c9", status: "pending"))
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        try await m.revoke(sessionId: "a1b2c3d4e5f6")
        await m.followUpFinished()
        #expect(sleeps.waits.count == 1 && source.readCount == 2)
        #expect(m.settings.value?.commands.first?.isPending == true)
    }

    @Test func useServerValueKeepsOtherUnsavedEdits() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["public_base": "https://env.example:8443",
                                                    "sources": ["public_base": "env", "extra_allowed_hosts": "app"]])
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        m.draft.approvalTtl = "45"
        let change = McpSignInField.publicBase.useServerValue
        #expect(await m.save(change, password: "pw") == nil)
        #expect(source.updates.first?.change == change && source.updates.first?.password == "pw")
        #expect(m.draft.publicBase == "https://env.example:8443")
        #expect(m.draft.approvalTtl == "45" && m.isDraftDirty)
        m.revertDraft()
        #expect(!m.isDraftDirty)
    }

    @Test func stoppingTheFollowUpStopsTheReads() async throws {
        let pending = McpFixtures.settings(["commands": [McpFixtures.command("c9", status: "pending")]])
        let source = FakeMcpSource(reads: [pending])
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        m.startFollowUp(.commands)
        m.stopFollowUp()
        await m.followUpFinished()
        #expect(source.readCount <= 2)
        #expect(!m.following)
    }

    @Test func aFailedRevokeThrowsWhatToShow() async {
        let source = FakeMcpSource()
        source.commandError = ApiError(message: "MCP server unreachable", statusCode: 409)
        let m = make(source)
        await m.load()
        await #expect(throws: McpFailure(message: "MCP server unreachable")) { try await m.revoke(sessionId: "s1") }
        #expect(m.revoking.isEmpty)
    }

    @Test func clearLockoutsSendsTheUserAndPassword() async {
        let source = FakeMcpSource()
        source.command = McpCommand(json: McpFixtures.command("c3", status: "pending"))
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        #expect(await m.clearLockouts(username: nil, password: "pw") == nil)
        #expect(source.clears.count == 1 && source.clears[0].username == nil && source.clears[0].password == "pw")
        #expect(m.settings.value?.commands.first?.id == "c3")
        source.commandError = ApiError(message: "slow down", statusCode: 429, retryAfterSeconds: 45)
        #expect(await m.clearLockouts(username: "pranav", password: "pw")?.lines == ["Too many attempts. Try again in 45 s."])
        await m.followUpFinished()
    }

    @Test func anEnrollmentLinkIsReturnedNotKept() async throws {
        let source = FakeMcpSource()
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        let link = try await m.createEnrollmentLink(username: " pranav ", password: "pw").get()
        #expect(link.link.hasSuffix("t=mcpen_x"))
        #expect(source.enrollments.count == 1 && source.enrollments[0].username == "pranav" && source.enrollments[0].password == "pw")
        #expect(await m.createEnrollmentLink(username: "  ", password: "pw") == .failure(McpFailure(message: "Enter a username.")))
        source.linkError = ApiError(message: "MCP is off", statusCode: 409)
        #expect(await m.createEnrollmentLink(username: "pranav", password: "pw") == .failure(McpFailure(message: "MCP is off")))
        await m.followUpFinished()
    }

    // MARK: Clients

    @Test func connectingAPlatformCardSendsItsKeyWithThePassword() async throws {
        let source = FakeMcpSource(reads: [McpFixtures.jarvisOnly, McpFixtures.settings()])
        source.clientResult = McpFixtures.settings()
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        let card = try #require(m.settings.value?.preset("claude-code"))
        #expect(card.canConnect)
        #expect(await m.connectPreset(card, password: "pw") == nil)
        let call = try #require(source.presetAdds.first)
        #expect(call.preset == McpPresetClient(key: "claude-code") && call.password == "pw")
        #expect(source.clientAdds.isEmpty)
        #expect(m.settings.value?.clients.map(\.clientId) == ["jarvis", "claude-code", "dcr_7f3a9c"])
        #expect(m.settings.value?.preset("claude-code")?.connected == true)
        #expect(m.clientsBusy.isEmpty)
        await m.followUpFinished()
        #expect(sleeps.waits.count == 1 && source.readCount == 2)            // applied: one follow-up read
    }

    @Test func aCardThatCantConnectIsRefusedBeforeTheNetwork() async {
        let source = FakeMcpSource()
        let m = make(source)
        await m.load()
        #expect(await m.connectPreset(McpFixtures.preset("claude-code"), password: "pw") == McpFailure(message: "Claude Code is already connected."))
        #expect(await m.connectPreset(McpFixtures.preset("other"), password: "pw") == McpFailure(message: "Add this app with its own client ID."))
        #expect(source.presetAdds.isEmpty)
    }

    @Test func aWrongPasswordOnConnectComesBackForThePasswordField() async {
        let source = FakeMcpSource()
        source.clientError = ApiError(message: "Incorrect password", statusCode: 403, code: "password_incorrect")
        let m = make(source)
        await m.load()
        let failure = await m.connectPreset(McpFixtures.preset("codex"), password: "nope")
        #expect(failure?.passwordMessage == "Incorrect password")
        #expect(source.presetAdds.map(\.preset.key) == ["codex"])
        #expect(m.clientsBusy.isEmpty && m.settings.value == McpFixtures.settings())
    }

    @Test func addingAnAppByHandSendsTheFormWithThePassword() async throws {
        let source = FakeMcpSource(reads: [McpFixtures.jarvisOnly])
        source.clientResult = McpFixtures.settings()
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        var draft = McpClientDraft()
        draft.name = "My app"
        draft.clientId = "my-app"
        draft.redirectUris = "http://localhost/callback"
        #expect(await m.addClient(draft, password: "pw") == nil)
        let call = try #require(source.clientAdds.first)
        #expect(call.client == McpNewClient(name: "My app", clientId: "my-app", redirectUris: ["http://localhost/callback"]))
        #expect(call.password == "pw" && source.presetAdds.isEmpty)
        await m.followUpFinished()
    }

    @Test func aBadClientFormIsRefusedBeforeTheNetwork() async {
        let source = FakeMcpSource()
        let m = make(source)
        await m.load()
        var draft = McpClientDraft()
        draft.name = "Claude Code"
        draft.clientId = "claude-code"                                     // taken
        draft.redirectUris = "http://localhost/callback"
        #expect(await m.addClient(draft, password: "pw")?.lines == ["Claude Code already uses that client ID."])
        draft.clientId = "claude-code-2"
        draft.redirectUris = "http://example.com/cb"
        #expect(await m.addClient(draft, password: "pw")?.lines
            == ["http://example.com/cb is not a valid redirect URI. Use http://localhost/callback or https://host/path."])
        #expect(source.clientAdds.isEmpty)
    }

    @Test func approvingSendsEnabledWithThePassword() async throws {
        let source = FakeMcpSource()
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        #expect(await m.enableClient("dcr_7f3a9c", password: "pw") == nil)
        let call = try #require(source.clientUpdates.first)
        #expect(call.clientId == "dcr_7f3a9c" && call.change == McpClientChange(enabled: true) && call.password == "pw")
        #expect(m.clientsBusy.isEmpty)
        await m.followUpFinished()
    }

    @Test func turningAClientOffAndRemovingItNeedNoPassword() async throws {
        let source = FakeMcpSource()
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        try await m.turnOffClient("claude-code")
        #expect(source.clientUpdates.first?.clientId == "claude-code")
        #expect(source.clientUpdates.first?.change == McpClientChange(enabled: false))
        #expect(source.clientUpdates.first?.password == nil)
        try await m.removeClient("claude-code")
        #expect(source.clientRemoves == ["claude-code"])
        await m.followUpFinished()
    }

    @Test func endingAnAppsSessionsSendsItsClientIdWithoutAPassword() async throws {
        let source = FakeMcpSource()
        source.command = McpCommand(json: McpFixtures.command("c7", status: "pending"))
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        try await m.endSessions(of: "jarvis")
        #expect(source.clientRevokes == ["jarvis"])
        #expect(m.settings.value?.commands.first?.id == "c7")
        #expect(m.revoking.isEmpty)
        source.commandError = ApiError(message: "Unknown client", statusCode: 404)
        await #expect(throws: McpFailure(message: "Unknown client")) { try await m.endSessions(of: "gone") }
        #expect(m.revoking.isEmpty)
        await m.followUpFinished()
    }

    @Test func theApprovalExpiryMenuSavesWithoutAPassword() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["chatbot_approval_ttl_min": 60])
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        #expect(await m.setApprovalExpiry(30) == nil)                        // unchanged: nothing sent
        #expect(source.updates.isEmpty)
        #expect(await m.setApprovalExpiry(60) == nil)
        #expect(source.updates.first?.change == McpSettingsChange(chatbotApprovalTtlMin: .some(60)))
        #expect(source.updates.first?.password == nil)
        #expect(m.settings.value?.chatbotApprovalTtlMin == 60)
        // "Never" clears it.
        #expect(await m.setApprovalExpiry(nil) == nil)
        #expect(source.updates.last?.change == McpSettingsChange(chatbotApprovalTtlMin: .some(nil)))
        await m.followUpFinished()
    }

    @Test func aFailedClientChangeSaysWhatToShow() async {
        let source = FakeMcpSource()
        source.clientError = ApiError(message: "Unknown client", statusCode: 404)
        let m = make(source)
        await m.load()
        await #expect(throws: McpFailure(message: "Unknown client")) { try await m.removeClient("gone") }
        await #expect(throws: McpFailure(message: "Unknown client")) { try await m.turnOffClient("gone") }
        #expect(m.clientsBusy.isEmpty)
        source.clientError = ApiError(message: "Incorrect password", statusCode: 403, code: "password_incorrect")
        #expect(await m.enableClient("dcr_7f3a9c", password: "nope")?.passwordMessage == "Incorrect password")
        #expect(m.settings.value == McpFixtures.settings())
    }

    @Test func anEditSendsOnlyTheChangedFields() async throws {
        let source = FakeMcpSource()
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        let claude = McpFixtures.client("claude-code")
        var draft = McpClientDraft(client: claude)
        #expect(await m.updateClient(claude, draft: draft, password: "pw") == McpFailure(message: "Nothing changed."))
        #expect(source.clientUpdates.isEmpty)
        draft.redirectUris = "http://localhost/callback\nhttp://127.0.0.1/callback"
        #expect(await m.updateClient(claude, draft: draft, password: "pw") == nil)
        #expect(source.clientUpdates.first?.change == McpClientChange(redirectUris: ["http://localhost/callback", "http://127.0.0.1/callback"]))
        #expect(source.clientUpdates.first?.password == "pw")
        await m.followUpFinished()
    }

    @Test func aClientConflictReadsTheSettingsAgain() async {
        let elsewhere = McpFixtures.jarvisOnly
        let source = FakeMcpSource(reads: [McpFixtures.settings(), elsewhere])
        source.clientError = ApiError(message: "Clients changed elsewhere. Reload and try again.", statusCode: 409, code: "conflict")
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        #expect(await m.enableClient("dcr_7f3a9c", password: "pw")?.lines == ["Clients changed elsewhere. Reload and try again."])
        #expect(source.readCount == 2 && m.settings.value == elsewhere)
        #expect(m.clientsBusy.isEmpty)
    }

    @Test func registrationOnNeedsThePasswordOffNeedsNone() async throws {
        let source = FakeMcpSource()
        source.updateResult = McpFixtures.settings(["dcr_enabled": true])
        let m = make(source, sleep: McpSleepLog())
        await m.load()
        #expect(await m.setRegistration(true, password: "pw") == nil)
        #expect(source.updates.first?.change == McpSettingsChange(dcrEnabled: true) && source.updates.first?.password == "pw")
        #expect(m.settings.value?.dcrEnabled == true)
        #expect(await m.setRegistration(false, password: "pw") == nil)
        #expect(source.updates.last?.change == McpSettingsChange(dcrEnabled: false) && source.updates.last?.password == nil)
        await m.followUpFinished()
    }

    @Test func theDevicesAreTheApprovalsModel() async {
        let approvals = FakeApprovalsSource()
        approvals.devicesList = [McpApprovalDevice(json: ["device_id": "dev_1", "name": "iPhone"])]
        let devices = ApprovalDevicesModel(source: { approvals }, signer: SoftwareApprovalSigner(storage: InMemorySecureStorage()),
                                           store: ApprovalDeviceStore(storage: InMemorySecureStorage()), baseURL: { "https://api.test" })
        let m = McpSettingsModel(repository: { FakeMcpSource() }, devices: devices)
        await m.devices.load()
        #expect(m.devices.devices.value?.map(\.id) == ["dev_1"])
        #expect(await m.devices.remove("dev_1") == nil)
        #expect(approvals.deleteCalls == ["dev_1"])
    }

    @Test func servicesBuildTheRepository() {
        let stub = DataStub()
        let services = AppServices(apiClient: stub.client)
        #expect(services.mcpSettingsRepository.client.baseURL == stub.baseURL)
    }
}
