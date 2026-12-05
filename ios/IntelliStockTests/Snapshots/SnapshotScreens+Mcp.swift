import SwiftUI
import Testing
import UIKit
@testable import IntelliStock

/// Settings › MCP server for the snapshot harness (see SnapshotHarness.swift
/// for how to run it). Every name starts `mcp-`, so `IS_SNAPSHOT_ONLY=mcp-`
/// renders just these.
@Suite(.serialized, .enabled(if: SnapshotConfig.isEnabled))
@MainActor
struct SnapshotScreensMcp {
    /// MCP on with a session, two lockouts, a schema mismatch, a mix of
    /// commands, three apps (Jarvis, Claude Code, Raycast waiting for
    /// approval) and the nine platform cards.
    static var busySettings: JSON {
        var status = McpFixtures.full["status"].orderedObjectValue
        status["mcp_schema_hash"] = .string(McpFixtures.mcpHash)
        let commands: JSON = [
            McpFixtures.command("c3", status: "pending"),
            ["id": "c2", "kind": "clear_lockout", "summary": "Clear lockout for pranav", "status": "failed",
             "created_at": "2026-12-02T16:40:00Z", "result": "MCP server did not answer"],
            McpFixtures.full["commands"][0],
        ]
        return McpFixtures.settingsJSON(["status": .object(status), "commands": commands])
    }

    /// Everything working: no app waiting, the schemas match.
    static var healthySettings: JSON {
        McpFixtures.settingsJSON(["clients": .array(Array(McpFixtures.full["clients"].arrayValue.prefix(2)))])
    }

    static func services(_ settings: JSON = busySettings) -> (services: AppServices, stub: DataStub) {
        services(body: McpFixtures.encode(settings))
    }

    static func services(body: String) -> (services: AppServices, stub: DataStub) {
        let env = Snapshot.makeServices()
        let devices = SnapshotFixtures.json(["devices": [
            ["device_id": "dev_1", "name": "Pranav's iPhone", "created_at": "2026-11-20T10:00:00Z", "active_at": "2026-11-20T10:10:00Z"],
            ["device_id": "dev_2", "name": "iPad", "created_at": "2026-11-21T10:00:00Z", "active_at": "2026-11-21T10:10:00Z"],
        ]])
        let wrongPassword = #"{"detail": "Incorrect password", "code": "password_incorrect"}"#
        env.stub.handler = { request in
            switch (request.method, request.path) {
            case ("GET", "/mcp/settings"): (200, body)
            case ("PUT", "/mcp/settings"):
                (400, #"{"detail": "public_base must be https://host[:port]", "errors": ["public_base must be https://host[:port]", "extra_allowed_hosts entries must be host[:port]"]}"#)
            case ("GET", "/mcp/approval-devices"): (200, devices)
            case ("POST", "/mcp/settings/enrollment-link"):
                (201, #"{"link": "https://prodhost.tail1234.ts.net:8443/enroll?t=mcpen_7Qm2kV9xLr4", "username": "pranav", "expires_at": "\#(Date().addingTimeInterval(600).formatted(.iso8601))"}"#)
            case ("POST", "/mcp/settings/lockouts/clear"): (403, wrongPassword)
            case ("POST", "/mcp/settings/clients"): (403, wrongPassword)
            case ("PUT", let path) where path.hasPrefix("/mcp/settings/clients/"): (403, wrongPassword)
            case ("POST", "/mcp/settings/sessions/revoke"):
                (202, McpFixtures.encode(["command": McpFixtures.command("c4", status: "pending")]))
            default: SnapshotFixtures.respond(request)
            }
        }
        return env
    }

    /// Types a password into the sheet's last field and presses return, as a person would.
    private static func submitPassword(_ window: UIWindow) async {
        var fields: [UITextField] = []
        func visit(_ view: UIView) {
            if let field = view as? UITextField { fields.append(field) }
            view.subviews.forEach(visit)
        }
        visit(window)
        guard let field = fields.last else { return }
        field.becomeFirstResponder()
        field.insertText("pw")
        field.insertText("\n")
        try? await Task.sleep(for: .milliseconds(800))
        window.endEditing(true)
    }

    private static func model(_ services: AppServices) -> McpSettingsModel {
        McpSettingsModel(
            repository: { services.mcpSettingsRepository },
            devices: ApprovalDevicesModel(source: { services.approvalsRepository }, signer: services.approvalSigner,
                                          store: services.approvalDeviceStore, baseURL: { services.apiClient.baseURL })
        )
    }

    private static func loaded(_ env: (services: AppServices, stub: DataStub)) async -> McpSettingsModel {
        let model = Self.model(env.services)
        await model.load()
        await model.devices.load()
        return model
    }

    // MARK: Settings

    /// Settings › Security: the MCP server row with its status line, and Agent approvals.
    @Test func mcpRow() async throws {
        try await Snapshot.capture("mcp-row", environment: Self.services()) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings])
        }
    }

    /// Settings › Agent approvals, renamed from Jarvis approvals.
    @Test func mcpAgentApprovals() async throws {
        try await Snapshot.capture("mcp-agent-approvals", environment: Self.services()) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings, .approvalDevices])
        }
    }

    // MARK: The screen

    /// The screen as the app opens it: header with its problems, the cards,
    /// the connected apps, sign-in and security, Advanced closed.
    @Test func mcpScreen() async throws {
        try await Snapshot.capture("mcp-screen", environment: Self.services(), pages: 5) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings, .mcpServer])
        }
    }

    /// Nothing wrong: one status line, no warnings.
    @Test func mcpHealthy() async throws {
        try await Snapshot.capture("mcp-healthy", environment: Self.services(Self.healthySettings)) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings, .mcpServer])
        }
    }

    /// MCP off with no address (the backend's own body): every card needs an address.
    @Test func mcpOff() async throws {
        try await Snapshot.capture("mcp-off", environment: Self.services(body: McpBackendFixtures.offText), pages: 4) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings, .mcpServer])
        }
    }

    /// Advanced opened: the address form, diagnostics and recent commands.
    @Test func mcpAdvanced() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        model.advancedExpanded = true
        try await Snapshot.capture("mcp-advanced", environment: env, pages: 6) { _ in
            NavigationStack {
                McpServerView(model: model)
            }
        }
    }

    // MARK: Platform cards and apps

    /// A connected card: its setup steps.
    @Test func mcpPresetConnected() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-preset-connected", environment: env) { _ in
            SnapshotHost.sheet { McpPresetSheet(presetKey: "claude-code", model: model) }
        }
    }

    /// A card that can't work with a private address: the reason and the docs, no steps.
    @Test func mcpPresetUnavailable() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-preset-unavailable", environment: env) { _ in
            SnapshotHost.sheet { McpPresetSheet(presetKey: "claude-ai", model: model) }
        }
    }

    /// A card ready to connect.
    @Test func mcpPresetConnect() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-preset-connect", environment: env) { _ in
            SnapshotHost.sheet { McpPresetSheet(presetKey: "codex", model: model) }
        }
    }

    /// Other app: the generic steps and Add app manually.
    @Test func mcpPresetOther() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-preset-other", environment: env) { _ in
            SnapshotHost.sheet { McpPresetSheet(presetKey: "other", model: model) }
        }
    }

    /// A connected app's details: steps, client ID, redirect URIs.
    @Test func mcpClientDetail() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-client-detail", environment: env) { _ in
            SnapshotHost.sheet { McpClientSheet(clientId: "claude-code", model: model) }
        }
    }

    /// An app that registered itself, waiting for approval.
    @Test func mcpClientPending() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-client-pending", environment: env) { _ in
            SnapshotHost.sheet { McpClientSheet(clientId: "dcr_7f3a9c", model: model) }
        }
    }

    /// The active sessions.
    @Test func mcpSessions() async throws {
        let env = Self.services(body: McpBackendFixtures.onText)
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-sessions", environment: env) { _ in
            SnapshotHost.sheet { McpSessionsSheet(model: model) }
        }
    }

    // MARK: Password sheets

    /// Connect from a card: only the password.
    @Test func mcpConnectPassword() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        let codex = try #require(model.settings.value?.preset("codex"))
        try await Snapshot.capture("mcp-connect-password", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .connectPreset(codex), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// Turning on a server with no address: the sheet asks for it.
    @Test func mcpTurnOnSheet() async throws {
        let env = Self.services(McpFixtures.encodeBlank)
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-turn-on", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .turnOn(needsAddress: true), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// The link, shown once after the password is accepted.
    @Test func mcpEnrollLink() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-enroll-link", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in }
                    .environment(\.scenePhase, .active)
            }
        }
    }

    /// The same link while the app is not active: blanked for the app switcher.
    @Test func mcpEnrollLinkHidden() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-enroll-link-hidden", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in }
                    .environment(\.scenePhase, .inactive)
            }
        }
    }

    /// The enrollment sheet before the link exists.
    @Test func mcpEnrollSheet() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-enroll", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in }
            }
        }
    }

    /// A wrong password: the server's 403 next to the password field.
    @Test func mcpWrongPassword() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-wrong-password", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .clearLockouts(username: nil), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// A rejected save: the restart warning, then the 400's problems listed.
    @Test func mcpSaveRejected() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        let change = McpSettingsChange(publicBase: .some("http://bad"), extraAllowedHosts: .some(["bad host"]))
        try await Snapshot.capture("mcp-save-rejected", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .save(change), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// Add app manually (from Other app): the empty form.
    @Test func mcpAddClientSheet() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-add-client", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .addClient, model: model, username: "pranav") { _ in }
            }
        }
    }

    /// The same form sent empty: the problems show before any request, and
    /// the password stays typed.
    @Test func mcpAddClientProblems() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        try await Snapshot.capture("mcp-add-client-problems", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .addClient, model: model, username: "pranav") { _ in }
            }
        }
    }

    /// Approving a self-registered app: a wrong password.
    @Test func mcpApproveClient() async throws {
        let env = Self.services()
        let model = await Self.loaded(env)
        let pending = try #require(model.settings.value?.pendingClients.first)
        try await Snapshot.capture("mcp-approve-client", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enableClient(pending), model: model, username: "pranav") { _ in }
            }
        }
    }
}

extension McpFixtures {
    /// MCP off and unconfigured, as a body.
    static var encodeBlank: JSON {
        [
            "enabled": false, "public_base": nil, "public_reach": nil, "rp_id": nil, "extra_allowed_hosts": [],
            "chatbot_approval_ttl_min": nil, "registry_migrated": true,
            "secrets": ["service_token": "generated", "totp_enc_key": "missing"],
            "status": ["listener_running": true, "mcp_reachable": false, "sessions": [], "lockouts": []],
            "commands": [], "clients": [], "client_presets": [],
        ]
    }
}
