import Foundation
import Testing
@testable import IntelliStock

/// The /mcp/settings routes through `DataStub`: exact method, path and body
/// bytes, and the errors the screen maps (400 list, 403 password, 409, 429).
struct McpSettingsRepositoryTests {
    @Test func getReadsTheSettings() async throws {
        let stub = DataStub(json: McpFixtures.fullText)
        let s = try await McpSettingsRepository(client: stub.client).settings()
        #expect(stub.last?.method == "GET" && stub.last?.path == "/mcp/settings")
        #expect(stub.last?.queryPairs.isEmpty == true)
        #expect(s == McpFixtures.settings())
    }

    @Test func putSendsOnlyTheChangeAndThePassword() async throws {
        let stub = DataStub(json: McpFixtures.fullText)
        let change = McpSettingsChange(enabled: true, publicBase: .some("https://server7.tail1234.ts.net:8443"), jarvisCallbackPort: .some(8765))
        let s = try await McpSettingsRepository(client: stub.client).update(change, password: "pw")
        let r = try #require(stub.last)
        #expect(r.method == "PUT" && r.path == "/mcp/settings")
        #expect(r.value(forHTTPHeaderField: "Content-Type") == "application/json")
        #expect(r.bodyBytes == #"{"enabled":true,"public_base":"https://server7.tail1234.ts.net:8443","jarvis_callback_port":8765,"password":"pw"}"#)
        #expect(s.enabled)
    }

    @Test func turningOffSendsNoPassword() async throws {
        let stub = DataStub(json: McpFixtures.encode(McpFixtures.settingsJSON(["enabled": false])))
        let s = try await McpSettingsRepository(client: stub.client).update(McpSettingsChange(enabled: false), password: nil)
        #expect(stub.last?.bodyBytes == #"{"enabled":false}"#)
        #expect(!s.enabled)
    }

    @Test func aSuccessThatIsNotAnObjectIsUnexpected() async {
        let stub = DataStub(json: "[]")
        let repo = McpSettingsRepository(client: stub.client)
        await #expect(throws: kMcpUnexpectedResponse) { _ = try await repo.settings() }
        await #expect(throws: kMcpUnexpectedResponse) { _ = try await repo.update(McpSettingsChange(enabled: false), password: nil) }
    }

    @Test func enrollmentLinkPostsUsernameAndPassword() async throws {
        let stub = DataStub(status: 201, json: #"{"link": "https://server7.tail1234.ts.net:8443/enroll?t=mcpen_abc", "username": "pranav", "expires_at": "2026-12-02T17:10:00.000000Z"}"#)
        let link = try await McpSettingsRepository(client: stub.client).createEnrollmentLink(username: "pranav", password: "pw")
        #expect(stub.last?.method == "POST" && stub.last?.path == "/mcp/settings/enrollment-link")
        #expect(stub.last?.bodyBytes == #"{"username":"pranav","password":"pw"}"#)
        #expect(link.link == "https://server7.tail1234.ts.net:8443/enroll?t=mcpen_abc" && link.username == "pranav")
        #expect(link.expiresAt == DartDateTime.tryParse("2026-12-02T17:10:00Z"))
    }

    @Test func anEnrollmentAnswerWithoutALinkIsUnexpected() async {
        let stub = DataStub(status: 201, json: #"{"username": "pranav"}"#)
        await #expect(throws: kMcpUnexpectedResponse) {
            _ = try await McpSettingsRepository(client: stub.client).createEnrollmentLink(username: "pranav", password: "pw")
        }
    }

    @Test func revokeBodies() async throws {
        let stub = DataStub(status: 202, json: McpFixtures.encode(["command": McpFixtures.command("c1", status: "pending")]))
        let repo = McpSettingsRepository(client: stub.client)

        let one = try await repo.revokeSession("a1b2c3d4e5f6")
        #expect(stub.last?.method == "POST" && stub.last?.path == "/mcp/settings/sessions/revoke")
        #expect(stub.last?.bodyBytes == #"{"session_id":"a1b2c3d4e5f6"}"#)
        #expect(one?.id == "c1" && one?.isPending == true)

        _ = try await repo.revokeAllSessions(username: nil)
        #expect(stub.last?.bodyBytes == #"{"all":true}"#)
        _ = try await repo.revokeAllSessions(username: "pranav")
        #expect(stub.last?.bodyBytes == #"{"all":true,"username":"pranav"}"#)

        stub.respond(status: 202, json: "{}")
        #expect(try await repo.revokeSession("x") == nil)
    }

    @Test func clearLockoutsSendsTheUsernameOrNull() async throws {
        let stub = DataStub(status: 202, json: McpFixtures.encode(["command": McpFixtures.command("c2", status: "pending")]))
        let repo = McpSettingsRepository(client: stub.client)
        let command = try await repo.clearLockouts(username: nil, password: "pw")
        #expect(stub.last?.method == "POST" && stub.last?.path == "/mcp/settings/lockouts/clear")
        #expect(stub.last?.bodyBytes == #"{"username":null,"password":"pw"}"#)
        #expect(command?.id == "c2")
        _ = try await repo.clearLockouts(username: "pranav", password: "pw")
        #expect(stub.last?.bodyBytes == #"{"username":"pranav","password":"pw"}"#)
    }

    // MARK: Errors

    private func failure(status: Int, json: String, headers: [String: String] = [:]) async -> McpFailure? {
        let stub = DataStub()
        stub.respond(status: status, json: json, headers: headers)
        do {
            _ = try await McpSettingsRepository(client: stub.client).update(McpSettingsChange(publicBase: .some("x")), password: "pw")
            return nil
        } catch {
            return McpFailure(error)
        }
    }

    @Test func aValidationErrorListsEveryProblem() async throws {
        let f = try #require(await failure(status: 400, json: #"{"detail": "public_base must be https://host[:port]", "errors": ["public_base must be https://host[:port]", "jarvis_callback_port must be 10-65535"]}"#))
        #expect(f.message == "public_base must be https://host[:port]")
        #expect(f.lines == ["public_base must be https://host[:port]", "jarvis_callback_port must be 10-65535"])
        #expect(f.passwordMessage == nil)
    }

    @Test func aValidationErrorWithoutAListShowsTheDetail() async throws {
        let f = try #require(await failure(status: 400, json: #"{"detail": "Turning MCP on needs a public_base"}"#))
        #expect(f.lines == ["Turning MCP on needs a public_base"])
    }

    @Test func passwordProblemsGoToThePasswordField() async throws {
        let wrong = try #require(await failure(status: 403, json: #"{"detail": "Incorrect password", "code": "password_incorrect"}"#))
        #expect(wrong.passwordMessage == "Incorrect password" && wrong.lines.isEmpty && wrong.message == nil)
        let missing = try #require(await failure(status: 403, json: #"{"detail": "Password required", "code": "password_required"}"#))
        #expect(missing.passwordMessage == "Password required" && missing.lines.isEmpty)
        let bare = try #require(await failure(status: 403, json: #"{"code": "password_incorrect"}"#))
        #expect(bare.passwordMessage == "That password is incorrect.")
    }

    @Test func aForbiddenWithoutAPasswordCodeIsAPlainError() async throws {
        let f = try #require(await failure(status: 403, json: #"{"detail": "human callers only"}"#))
        #expect(f.passwordMessage == nil && f.lines == ["human callers only"])
    }

    @Test func aPasswordProblemIsNeverA401() async throws {
        // 401 still means the session ended; the client clears it.
        let tokens = FakeTokens(token: "jwt")
        let stub = DataStub(status: 401, json: #"{"detail": "Not authenticated"}"#)
        await #expect(throws: ApiError.self) {
            _ = try await McpSettingsRepository(client: stub.client(tokens: tokens)).settings()
        }
        #expect(tokens.clears == 1)
    }

    @Test func rateLimitedSaysWhenToTryAgain() async throws {
        let body = try #require(await failure(status: 429, json: #"{"detail": "Too many password attempts", "retry_after_s": 30}"#))
        #expect(body.lines == ["Too many attempts. Try again in 30 s."] && body.retryAfterSeconds == 30)
        let header = try #require(await failure(status: 429, json: #"{"detail": "Too many password attempts"}"#, headers: ["Retry-After": "120"]))
        #expect(header.lines == ["Too many attempts. Try again in 2 min."] && header.retryAfterSeconds == 120)
        let none = try #require(await failure(status: 429, json: #"{"detail": "Slow down"}"#))
        #expect(none.lines == ["Slow down"] && none.retryAfterSeconds == nil)
    }

    @Test func aConflictShowsItsDetail() async throws {
        let stub = DataStub(status: 409, json: #"{"detail": "MCP is off. Turn it on first."}"#)
        do {
            _ = try await McpSettingsRepository(client: stub.client).createEnrollmentLink(username: "pranav", password: "pw")
            Issue.record("expected a 409")
        } catch {
            #expect(McpFailure(error).lines == ["MCP is off. Turn it on first."])
        }
    }

    @Test func aMissingRouteMeansAnOlderServer() async throws {
        let f = try #require(await failure(status: 404, json: #"{"detail": "Not Found"}"#))
        #expect(f.lines == [kMcpSettingsNotOnServer])
        let own = try #require(await failure(status: 404, json: #"{"detail": "user not found"}"#))
        #expect(own.lines == ["user not found"])
    }
}

/// The extra fields `ApiError` reads from an error body.
struct ApiErrorExtrasTests {
    @Test func readsErrorsCodeAndRetry() {
        let e = ApiError.from(status: 400, body: Data(#"{"detail": "a", "errors": ["a", {"msg": "b"}, "", 3], "code": "bad", "retry_after_s": 5}"#.utf8), transport: nil)
        #expect(e.message == "a" && e.statusCode == 400)
        #expect(e.errors == ["a", "b", "3"])
        #expect(e.code == "bad" && e.retryAfterSeconds == 5)
    }

    @Test func theHeaderIsTheFallbackWait() {
        let e = ApiError.from(status: 429, body: Data(#"{"detail": "x"}"#.utf8), transport: nil, retryAfter: " 7 ")
        #expect(e.retryAfterSeconds == 7)
        let body = ApiError.from(status: 429, body: Data(#"{"retry_after_s": 9}"#.utf8), transport: nil, retryAfter: "7")
        #expect(body.retryAfterSeconds == 9)
        #expect(body.message == "The server responded with status 429.")
    }

    @Test func aPlainDetailStillEqualsTheTwoFieldError() {
        let e = ApiError.from(status: 409, body: Data(#"{"detail": "not pending"}"#.utf8), transport: nil)
        #expect(e == ApiError(message: "not pending", statusCode: 409))
        #expect(e.errors.isEmpty && e.code == nil && e.retryAfterSeconds == nil)
    }

    @Test func aNonStringCodeIsIgnored() {
        let e = ApiError.from(status: 403, body: Data(#"{"detail": "x", "code": 7}"#.utf8), transport: nil)
        #expect(e.code == nil)
    }
}
