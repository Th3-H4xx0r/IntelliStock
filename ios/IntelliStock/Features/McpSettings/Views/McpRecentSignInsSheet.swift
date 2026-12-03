import SwiftUI

/// Every recent sign-in, failure and lockout the MCP server reported, newest
/// first. A row whose session is still active can end it.
struct McpRecentSignInsSheet: View {
    let model: McpSettingsModel

    @Environment(\.dismiss) private var dismiss
    @State private var confirm: ConfirmRequest?
    @State private var confirmRunning = false
    @State private var toast: Toast?

    var body: some View {
        let status = model.settings.value?.status
        let events = status?.recentAuth ?? []
        let sessions = status?.sessions ?? []
        McpAppSheetFrame("Recent sign-ins", subtitle: "Sign-ins, failures and lockouts on the MCP server", onClose: { dismiss() }) {
            if events.isEmpty {
                Text("None yet")
                    .font(DS.Font.body)
                    .foregroundStyle(DS.Text.muted)
            } else {
                TimelineView(.periodic(from: .now, by: 30)) { context in
                    VStack(spacing: 0) {
                        ForEach(Array(events.enumerated()), id: \.offset) { index, event in
                            if index > 0 { DSDivider(row: true) }
                            row(event, session: mcpActiveSession(for: event, in: sessions), now: context.date)
                        }
                    }
                }
            }
        } footer: {
            Button("Done") { dismiss() }
                .buttonStyle(.dsPrimary)
        }
        .confirmAlert($confirm, isRunning: $confirmRunning)
        .toast($toast)
    }

    private func row(_ event: McpAuthEvent, session: McpSession?, now: Date) -> some View {
        let tone = mcpAuthEventTone(event.event)
        let color: Color = switch tone {
        case .failure: DS.Palette.loss
        case .lockout: DS.Palette.amber
        case .normal: DS.Text.primary
        }
        let line = mcpAuthEventLine(event, now: now)
        return HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 0) {
                    Text(mcpAuthEventLabel(event.event))
                        .foregroundStyle(color)
                    if let user = event.username {
                        Text(verbatim: " · \(user)")
                            .foregroundStyle(DS.Text.primary)
                    }
                }
                .font(DS.Font.body)
                .lineLimit(1)
                if !line.isEmpty {
                    Text(verbatim: line)
                        .font(DS.Font.caption)
                        .foregroundStyle(DS.Text.muted)
                        .monospacedDigit()
                        .lineLimit(2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            if let session {
                if model.revoking.contains(session.id) {
                    ProgressView()
                        .controlSize(.small)
                } else {
                    Button("End session", role: .destructive) { confirmEnd(session, event: event) }
                        .buttonStyle(.dsSecondary)
                }
            }
        }
        .padding(.vertical, 12)
    }

    private func confirmEnd(_ session: McpSession, event: McpAuthEvent) {
        let model = model
        let toast = $toast
        let app = session.clientLabel ?? event.clientId ?? "The app"
        let who = session.username ?? event.username
        confirm = ConfirmRequest(
            title: "End this session?",
            body: who.map { "\(app) (\($0)) has to sign in again" } ?? "\(app) has to sign in again",
            confirmLabel: "End session",
            role: .destructive,
            onConfirm: {
                try await model.revoke(sessionId: session.id)
                toast.wrappedValue = Toast(mcpCommandSentText("Ending the session", model: model), style: .info)
            },
            onError: { error in toast.wrappedValue = Toast(mcpSettingsErrorText(error), style: .error) }
        )
    }
}
