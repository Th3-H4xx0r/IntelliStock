import SwiftUI
import Testing
import UIKit
@testable import IntelliStock

/// Settings › MCP server on a public address, for the snapshot harness: the
/// Public access section, the "Make this server public" steps, an app's
/// access tier, the recent sign-ins, and the enrolment approval. Every name
/// starts `mcp-`, so `IS_SNAPSHOT_ONLY=mcp-` renders these with the rest.
@Suite(.serialized, .enabled(if: SnapshotConfig.isEnabled))
@MainActor
struct SnapshotScreensMcpPublic {
    static let enrolmentId = "ap_enrol7c"

    /// The operator's enrolment approval as `GET /mcp/approvals/{id}` answers it.
    static var enrolmentApproval: String {
        let body: JSON = ["token_hash": .string(String(repeating: "5e", count: 32)), "username": "pranav"]
        let query: JSON = [:]
        let path = McpEnrollmentApproval.path
        let hash = ApprovalFingerprint.sha256Hex(method: "POST", path: path, query: query, body: body) ?? ""
        let row = JSONObject([
            ("id", .string(enrolmentId)), ("created_at", .string(McpPublicFixtures.iso(-40))),
            ("expires_at", .string(McpPublicFixtures.iso(14 * 60))), ("status", "pending"),
            ("summary", "Allow a new MCP sign-in (passkey) for pranav; link made by pranav"),
            ("money_state", "irreversible"), ("client", "@operator"), ("method", "POST"), ("path", .string(path)),
            ("query", query), ("body", body), ("body_sha256", .string(hash)),
            ("result_status", nil), ("result", nil), ("decided_at", nil), ("device_id", nil),
        ])
        return McpFixtures.encode(.object(row))
    }

    /// The MCP screen's routes, plus the proxy guides and the enrolment approval.
    static func services(_ settings: JSON) -> (services: AppServices, stub: DataStub) {
        let env = SnapshotScreensMcp.services(body: McpFixtures.encode(settings))
        let base = env.stub.handler
        let guides = McpPublicFixtures.guidesText
        let approval = enrolmentApproval
        let approvalPath = "/mcp/approvals/" + enrolmentId
        env.stub.handler = { request in
            switch (request.method, request.path) {
            case ("GET", "/mcp/settings/proxy-guides"): return (200, guides)
            case ("GET", approvalPath): return (200, approval)
            case ("GET", "/mcp/approvals"): return (200, "[" + approval + "]")
            default: return try base(request)
            }
        }
        return env
    }

    private static func loaded(_ env: (services: AppServices, stub: DataStub)) async -> McpSettingsModel {
        let model = McpSettingsModel(
            repository: { env.services.mcpSettingsRepository },
            devices: ApprovalDevicesModel(source: { env.services.approvalsRepository }, signer: env.services.approvalSigner,
                                          store: env.services.approvalDeviceStore, baseURL: { env.services.apiClient.baseURL })
        )
        await model.load()
        await model.devices.load()
        return model
    }

    // MARK: The section

    /// Pending, paused by a settings change: the amber banner, the mode, two
    /// blockers, the proxy and no passkey yet. Opened the way a fix or a push
    /// opens it: scrolled to the section.
    @Test func mcpPublicPending() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        env.services.mcpFocus = .publicAccess
        try await Snapshot.capture("mcp-public-pending", environment: env, settle: .seconds(4)) { _ in
            NavigationStack { McpServerView(model: model) }
        }
    }

    /// Live: Stop, the proxy, a passkey; the code fallback row under security.
    @Test func mcpPublicLive() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON(confirmed: true, passkeys: 1, failures: 2))
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-public-live", environment: env, pages: 5) { _ in
            NavigationStack { McpServerView(model: model) }
        }
    }

    /// Private, with the new keys: Make public.
    @Test func mcpPublicPrivate() async throws {
        let env = Self.services(McpFixtures.settingsJSON([
            "exposure": McpPublicFixtures.exposure(inForce: "private", proxies: [], header: nil),
            "public_readiness": McpPublicFixtures.privateReadiness,
        ]))
        let model = await Self.loaded(env)
        env.services.mcpFocus = .publicAccess
        try await Snapshot.capture("mcp-public-private", environment: env, settle: .seconds(4)) { _ in
            NavigationStack { McpServerView(model: model) }
        }
    }

    // MARK: The steps

    @Test func mcpPublicStepperAddress() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-public-stepper-address", environment: env) { _ in
            SnapshotHost.sheet { McpPublicAccessSheet(model: model, start: .address) { _ in } }
        }
    }

    @Test func mcpPublicStepperProxy() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-public-stepper-proxy", environment: env, pages: 4) { _ in
            SnapshotHost.sheet { McpPublicAccessSheet(model: model, start: .proxy) { _ in } }
        }
    }

    @Test func mcpPublicStepperReadiness() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-public-stepper-readiness", environment: env, pages: 3) { _ in
            SnapshotHost.sheet { McpPublicAccessSheet(model: model, start: .readiness) { _ in } }
        }
    }

    @Test func mcpPublicStepperConfirm() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON(failing: ["passkey"]))
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-public-stepper-confirm", environment: env) { _ in
            SnapshotHost.sheet { McpPublicAccessSheet(model: model, start: .confirm) { _ in } }
        }
    }

    // MARK: Apps, sign-ins, limits

    /// A connected app's sheet: the Access group with its three tiers.
    @Test func mcpClientTier() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-client-tier", environment: env) { _ in
            SnapshotHost.sheet { McpClientSheet(clientId: "claude-code", model: model) }
        }
    }

    /// Raising a tier: the password, with the tier's description.
    @Test func mcpClientTierPassword() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        let claude = try #require(model.settings.value?.client("claude-code"))
        try await Snapshot.capture("mcp-client-tier-password", environment: env) { _ in
            SnapshotHost.sheet { McpPasswordSheet(prompt: .setTier(claude, .full), model: model, username: "pranav") { _ in } }
        }
    }

    @Test func mcpRecentSignIns() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON(failures: 1))
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-recent-signins", environment: env) { _ in
            SnapshotHost.sheet { McpRecentSignInsSheet(model: model) }
        }
    }

    @Test func mcpSessionLifetime() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-session-lifetime", environment: env) { _ in
            SnapshotHost.sheet { McpPasswordSheet(prompt: .sessionLifetime, model: model, username: "pranav") { _ in } }
        }
    }

    /// Enrolment on a public address: the signed-in username, fixed.
    @Test func mcpEnrollPublic() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-enroll-public", environment: env) { _ in
            SnapshotHost.sheet { McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in } }
        }
    }

    // MARK: The enrolment approval

    @Test func mcpEnrolApproval() async throws {
        let env = Self.services(McpPublicFixtures.settingsJSON())
        try await Snapshot.capture("mcp-enrol-approval", environment: env) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.approval(Self.enrolmentId)])
        }
    }
}
