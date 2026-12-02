import SwiftUI
import Testing
import UIKit
@testable import IntelliStock

/// Settings › MCP (Jarvis) for the snapshot harness (see SnapshotHarness.swift
/// for how to run it). Every name starts `mcp-`, so `IS_SNAPSHOT_ONLY=mcp-`
/// renders just these.
@Suite(.serialized, .enabled(if: SnapshotConfig.isEnabled))
@MainActor
struct SnapshotScreensMcp {
    /// MCP on with a session, two lockouts, a schema mismatch, a mix of commands, and
/// three clients (Jarvis, Claude Code, a self-registered one waiting for approval).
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

    static func services(_ settings: JSON = busySettings) -> (services: AppServices, stub: DataStub) {
        let env = Snapshot.makeServices()
        let body = McpFixtures.encode(settings)
        let devices = SnapshotFixtures.json(["devices": [
            ["device_id": "dev_1", "name": "Pranav's iPhone", "created_at": "2026-11-20T10:00:00Z", "active_at": "2026-11-20T10:10:00Z"],
            ["device_id": "dev_2", "name": "iPad", "created_at": "2026-11-21T10:00:00Z", "active_at": "2026-11-21T10:10:00Z"],
        ]])
        env.stub.handler = { request in
            switch (request.method, request.path) {
            case ("GET", "/mcp/settings"): (200, body)
            case ("PUT", "/mcp/settings"):
                (400, #"{"detail": "public_base must be https://host[:port]", "errors": ["public_base must be https://host[:port]", "jarvis_callback_port must be an integer from 10 to 65535"]}"#)
            case ("GET", "/mcp/approval-devices"): (200, devices)
            case ("POST", "/mcp/settings/enrollment-link"):
                (201, #"{"link": "https://server7.tail1234.ts.net:8443/enroll?t=mcpen_7Qm2kV9xLr4", "username": "pranav", "expires_at": "\#(Date().addingTimeInterval(600).formatted(.iso8601))"}"#)
            case ("POST", "/mcp/settings/lockouts/clear"):
                (403, #"{"detail": "Incorrect password", "code": "password_incorrect"}"#)
            case ("PUT", let path) where path.hasPrefix("/mcp/settings/clients/"):
                (403, #"{"detail": "Incorrect password", "code": "password_incorrect"}"#)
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

    /// Settings with the MCP row collapsed: the switch and the one-line status.
    @Test func mcpRow() async throws {
        try await Snapshot.capture("mcp-row", environment: Self.services()) { services in
            SnapshotHost.shell(services, tab: .more, stack: [.settings])
        }
    }

    /// The row opened: status, settings, clients, enrollment, sessions, lockouts, devices, commands.
    @Test func mcpExpanded() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        model.expanded = true
        try await Snapshot.capture("mcp-expanded", environment: env, pages: 9) { _ in
            NavigationStack {
                List {
                    DSSection("Security") {
                        McpSettingsRow(model: model, prompt: .constant(nil), confirm: .constant(nil), toast: .constant(nil))
                    }
                    McpSettingsSections(model: model, thisDeviceId: "dev_1", prompt: .constant(nil),
                                        confirm: .constant(nil), toast: .constant(nil))
                }
                .dsList()
                .navigationTitle("Settings")
                .navigationBarTitleDisplayMode(.inline)
            }
        }
    }

    /// MCP off with a revoke queued: enrollment disabled, the command waits for MCP.
    @Test func mcpOffExpanded() async throws {
        var off = Self.busySettings.orderedObjectValue
        off["enabled"] = false
        let env = Self.services(.object(off))
        let model = Self.model(env.services)
        await model.load()
        model.expanded = true
        try await Snapshot.capture("mcp-off-expanded", environment: env, pages: 5) { _ in
            NavigationStack {
                List {
                    McpSettingsSections(model: model, thisDeviceId: "dev_1", prompt: .constant(nil),
                                        confirm: .constant(nil), toast: .constant(nil))
                }
                .dsList()
            }
        }
    }

    /// Turning on a server with no address or port: the sheet asks for both.
    @Test func mcpTurnOnSheet() async throws {
        let env = Self.services(McpFixtures.encodeBlank)
        let model = Self.model(env.services)
        await model.load()
        try await Snapshot.capture("mcp-turn-on", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .turnOn(needsAddress: true, needsPort: true), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// The link, shown once after the password is accepted.
    @Test func mcpEnrollLink() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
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
        let model = Self.model(env.services)
        await model.load()
        try await Snapshot.capture("mcp-enroll-link-hidden", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in }
                    .environment(\.scenePhase, .inactive)
            }
        }
    }

    /// A wrong password: the server's 403 next to the password field.
    @Test func mcpWrongPassword() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        try await Snapshot.capture("mcp-wrong-password", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .clearLockouts(username: nil), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// A rejected save: the 400's problems listed.
    @Test func mcpSaveRejected() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        let change = McpSettingsChange(publicBase: .some("http://bad"), jarvisCallbackPort: .some(5))
        try await Snapshot.capture("mcp-save-rejected", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .save(change), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// Add client from the Claude Code preset: the form comes prefilled.
    @Test func mcpAddClientSheet() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        let preset = try #require(model.settings.value?.clientPresets.first)
        try await Snapshot.capture("mcp-add-client", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .addClient(preset), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// The same form when Claude Code is already registered: the problem shows
    /// before the request, and the password stays typed.
    @Test func mcpAddClientProblems() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        let preset = try #require(model.settings.value?.clientPresets.first)
        try await Snapshot.capture("mcp-add-client-problems", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .addClient(preset), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// Approving a self-registered client: a wrong password.
    @Test func mcpApproveClient() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        let clients = model.settings.value?.clients ?? []
        let pending = try #require(clients.first { $0.isPending })
        try await Snapshot.capture("mcp-approve-client", environment: env, prepare: Self.submitPassword) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enableClient(pending), model: model, username: "pranav") { _ in }
            }
        }
    }

    /// The enrollment sheet before the link exists.
    @Test func mcpEnrollSheet() async throws {
        let env = Self.services()
        let model = Self.model(env.services)
        await model.load()
        try await Snapshot.capture("mcp-enroll", environment: env) { _ in
            SnapshotHost.sheet {
                McpPasswordSheet(prompt: .enroll, model: model, username: "pranav") { _ in }
            }
        }
    }
}

extension McpFixtures {
    /// MCP off and unconfigured, as a body.
    static var encodeBlank: JSON {
        [
            "enabled": false, "public_base": nil, "rp_id": nil, "jarvis_client_id": "jarvis",
            "jarvis_callback_port": nil, "jarvis_redirect_uri": nil, "extra_allowed_hosts": [],
            "chatbot_approval_ttl_min": nil,
            "secrets": ["service_token": "generated", "totp_enc_key": "missing"],
            "status": ["listener_running": true, "mcp_reachable": false, "sessions": [], "lockouts": []],
            "commands": [],
        ]
    }
}
