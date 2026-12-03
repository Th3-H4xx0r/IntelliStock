import Foundation
import Testing
@testable import IntelliStock

/// The operator's enrolment approval reads as a new passkey for an account,
/// never as a trade, and never shows the link's token hash; an agent's
/// request reads as before.
struct McpEnrollmentApprovalTests {
    static func enrollment(username: JSON = "pranav", operationId: JSON? = nil, client: String = "@operator",
                           path: String = "/mcp/settings/enrollment-approval") -> McpApproval {
        var fields: [(String, JSON)] = [
            ("id", "ap_enrol1"), ("created_at", "2026-12-02T17:00:00Z"), ("expires_at", "2026-12-02T17:15:00Z"),
            ("status", "pending"),
            ("summary", "Allow a new MCP sign-in (passkey) for pranav; link made by pranav"),
            ("money_state", "irreversible"), ("client", .string(client)), ("method", "POST"), ("path", .string(path)),
            ("query", [:]), ("body", ["token_hash": .string(String(repeating: "c3", count: 32)), "username": username]),
            ("body_sha256", .string(String(repeating: "d4", count: 32))),
            ("result_status", nil), ("result", nil), ("decided_at", nil), ("device_id", nil),
        ]
        if let operationId { fields.insert(("operation_id", operationId), at: 1) }
        return McpApproval(json: .object(JSONObject(fields)))
    }

    @Test func theEnrolmentApprovalReadsAsANewPasskey() {
        let a = Self.enrollment()
        #expect(a.isEnrollment && a.enrollmentUsername == "pranav")
        let copy = approvalCopy(a)
        #expect(copy.title == "Allow a new MCP sign-in?")
        #expect(copy.line == "A passkey for pranav")
        #expect(copy.explanation == "Approve only if you just created an enrolment link for pranav. It lets that link enrol a new passkey")
        #expect(copy.action == "Enrol a passkey" && copy.account == "pranav")
        #expect(!copy.showsMoneyState && !copy.showsParameters)
        #expect(copy.confirmTitle == "Allow a new MCP sign-in?")
        let everything = [copy.title, copy.line, copy.explanation ?? "", copy.action, copy.confirmTitle, copy.confirmBody].joined(separator: " ")
        #expect(!everything.contains(String(repeating: "c3", count: 32)))
        for word in ["trade", "money", "BUY", "SELL", "order"] {
            #expect(!everything.localizedCaseInsensitiveContains(word))
        }
    }

    @Test func theOperationIdIsUsedWhenTheServerSendsIt() {
        #expect(Self.enrollment(operationId: "approve_mcp_enrollment").isEnrollment)
        #expect(!Self.enrollment(operationId: "place_order").isEnrollment)
    }

    @Test func onlyTheOperatorsOwnRequestCounts() {
        // An agent can't send "@operator" (not a valid X-MCP-Client); any other client is an agent's request.
        let agent = Self.enrollment(client: "claude-code")
        #expect(!agent.isEnrollment)
        #expect(approvalCopy(agent).title == agent.summary)
        #expect(approvalCopy(agent).showsMoneyState && approvalCopy(agent).showsParameters)
        #expect(!Self.enrollment(path: "/mcp/settings/enrollment-link").isEnrollment)
    }

    @Test func aMissingUsernameStillReadsSafely() {
        let copy = approvalCopy(Self.enrollment(username: nil))
        #expect(copy.line == "A new passkey" && copy.account == nil)
        #expect(copy.explanation == "Approve only if you just created an enrolment link for this account. It lets that link enrol a new passkey")
    }

    @Test func hiddenCharactersInTheUsernameAreSpelledOut() {
        let copy = approvalCopy(Self.enrollment(username: "pran\u{200B}av"))
        #expect(copy.line == "A passkey for pran\\u200bav")
    }

    @Test func anAgentsRequestKeepsItsGenericWords() {
        let a = approvalA()
        #expect(!a.isEnrollment)
        let copy = approvalCopy(a)
        #expect(copy.title == "BUY 10 TQQQ on alpaca-main — LIVE")
        #expect(copy.line == "\(a.method) \(a.path)" && copy.action == copy.line)
        #expect(copy.explanation == nil && copy.account == nil)
        #expect(copy.confirmTitle == "Approve this request?")
        #expect(copy.confirmBody == "\(a.summary)\n\(moneyStateLabel(a.moneyState)). It runs as soon as you confirm with Face ID.")
    }
}

/// The new-sign-in push: its session id, its End session action, and where
/// a tap or the action goes.
@Suite(.serialized)
struct McpSessionPushTests {
    @Test func findsTheSessionIdOnlyOnSessionPushes() {
        let aps: [String: Any] = ["alert": ["title": "New MCP sign-in", "body": "Claude Code signed in from 203.0.113.7. Not you? Revoke it now."]]
        #expect(McpSessionPush.sessionId(from: ["aps": aps, "category": "MCP_SESSION", "session_id": "a1b2c3d4e5f6"]) == "a1b2c3d4e5f6")
        #expect(McpSessionPush.sessionId(from: ["aps": ["category": "MCP_SESSION"], "session_id": "A1B2C3D4E5F6"]) == "a1b2c3d4e5f6")
        #expect(McpSessionPush.sessionId(from: ["category": "MCP_APPROVAL", "session_id": "a1b2c3d4e5f6"]) == nil)
        #expect(McpSessionPush.sessionId(from: ["category": "MCP_SESSION"]) == nil)
        #expect(McpSessionPush.sessionId(from: ["category": "MCP_SESSION", "session_id": "../revoke"]) == nil)
        #expect(McpSessionPush.sessionId(from: ["category": "MCP_SESSION", "session_id": "a1b2"]) == nil)
        #expect(McpSessionPush.sessionId(from: ["category": "MCP_SESSION", "session_id": 42]) == nil)
        #expect(ApprovalPush.approvalId(from: ["category": "MCP_SESSION", "session_id": "a1b2c3d4e5f6"]) == nil)
    }

    @Test func theCategoryHasADestructiveEndSessionThatNeedsUnlocking() throws {
        let category = McpSessionPush.notificationCategory()
        #expect(category.identifier == "MCP_SESSION")
        let action = try #require(category.actions.first)
        #expect(category.actions.count == 1)
        #expect(action.identifier == McpSessionPush.endActionId && action.title == "End session")
        #expect(action.options.contains(.destructive) && action.options.contains(.authenticationRequired))
        #expect(action.options.contains(.foreground))   // AppServices attach only once a scene connects
    }

    @Test func aTapOpensRecentSignInsAndEndSessionRevokes() async {
        let delegate = AppDelegate()
        var opened = 0
        var ended: [String] = []
        await delegate.routeSessionPush(sessionId: "a1b2c3d4e5f6", endSession: false)   // before attach: held
        delegate.attach(openMcpSignIns: { opened += 1 }, endMcpSession: { id in ended.append(id); return true })
        #expect(opened == 1)
        #expect(await delegate.routeSessionPush(sessionId: "a1b2c3d4e5f6", endSession: true))
        #expect(ended == ["a1b2c3d4e5f6"] && opened == 1)
    }

    @Test func endSessionPostsTheRevokeWithTheSignedInSession() async throws {
        let stub = DataStub(status: 202, json: McpFixtures.encode(["command": McpFixtures.command("c1", status: "pending")]))
        let services = Self.signedIn(stub)
        #expect(await services.endMcpSession("a1b2c3d4e5f6"))
        let r = try #require(stub.last)
        #expect(r.method == "POST" && r.path == "/mcp/settings/sessions/revoke")
        #expect(r.bodyBytes == #"{"session_id":"a1b2c3d4e5f6"}"#)
        #expect(r.value(forHTTPHeaderField: "Authorization") == "Bearer jwt")
        #expect(!(await services.endMcpSession("not-hex")))
        #expect(stub.requests.count == 1)
    }

    @Test func endSessionNeedsASignedInOperator() async {
        let stub = DataStub(status: 202, json: "{}")
        let signedOut = AppServices(storage: InMemorySecureStorage([ApiBaseUrlStore.storageKey: stub.baseURL]),
                                    widgetSync: WidgetSync(defaults: nil), urlSession: DataStubProtocol.session,
                                    pushRegistrar: NoopPushRegistrar())
        #expect(!(await signedOut.endMcpSession("a1b2c3d4e5f6")))
        #expect(stub.requests.isEmpty)
    }

    @Test func aTapOpensTheMcpScreenWithRecentSignIns() {
        let services = Self.signedIn(DataStub(json: "{}"))
        services.openMcpSignIns()
        #expect(services.router.stack(for: services.router.tab).last == .mcpServer)
        #expect(services.mcpFocus == .recentSignIns)
        services.mcpFocus = nil
        services.openMcpSignIns()                                   // already on top: not pushed twice
        #expect(services.router.stack(for: services.router.tab).filter { $0 == .mcpServer }.count == 1)
        #expect(services.mcpFocus == .recentSignIns)
    }

    static func signedIn(_ stub: DataStub) -> AppServices {
        let storage = InMemorySecureStorage([ApiBaseUrlStore.storageKey: stub.baseURL, SessionStore.tokenKey: "jwt",
                                             SessionStore.userKey: #"{"username": "pk", "has_completed_onboarding": true}"#])
        return AppServices(storage: storage, biometrics: FakeBiometrics(available: true, authResult: true),
                           widgetSync: WidgetSync(defaults: nil), urlSession: DataStubProtocol.session,
                           pushRegistrar: NoopPushRegistrar())
    }
}
