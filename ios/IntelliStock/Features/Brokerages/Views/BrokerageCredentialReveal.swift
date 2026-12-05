import SwiftUI

/// The eye beside a credential's label in the Edit brokerage sheet: reveals
/// the stored key ID and secret, or hides them again.
struct BrokerageRevealButton: View {
    let reveal: BrokerageCredentialRevealModel
    let field: BrokerageCredentialRevealModel.Field
    /// The field's name for VoiceOver ("API key ID").
    let label: String

    var body: some View {
        Button {
            Task { await reveal.toggle(field) }
        } label: {
            Image(systemName: Symbol.named(reveal.values == nil ? "visibility" : "visibility_off"))
        }
        .buttonStyle(.dsIcon)
        .disabled(reveal.authenticating || reveal.busy)
        .accessibilityLabel(reveal.values == nil ? "Reveal the stored \(label)" : "Hide the stored credentials")
    }
}

/// Under a credential field: the password prompt when this field's eye opened
/// it, else the revealed value (read-only, with Copy), else the reveal's error.
/// Nothing here is bound to the form the Save button submits.
struct BrokerageRevealArea: View {
    let reveal: BrokerageCredentialRevealModel
    let field: BrokerageCredentialRevealModel.Field
    let label: String
    /// Shows the legacy plaintext note under this field's value.
    var showsAtRestNote = false

    var body: some View {
        if reveal.prompt == field {
            BrokerageRevealPrompt(reveal: reveal)
        } else if let values = reveal.values {
            BrokerageRevealedValue(
                label: label,
                value: field == .keyId ? values.keyId : values.secret,
                copied: reveal.copied == field
            ) { reveal.copy(field) }
            if showsAtRestNote && !values.encryptedAtRest {
                FormNote("Stored unencrypted. Re-enter the key and secret and save to store them encrypted.")
            }
        } else if let error = reveal.error, reveal.errorField == field {
            Text(error)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Palette.loss)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// The inline password prompt, like the web's.
private struct BrokerageRevealPrompt: View {
    @Bindable var reveal: BrokerageCredentialRevealModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Enter your IntelliStock password to show the stored key ID and secret. They hide again after 30 seconds.")
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.secondary)
                .fixedSize(horizontal: false, vertical: true)
            FormTextField("Your password", text: $reveal.password, secure: true)
                .disabled(reveal.busy)
                .onSubmit { Task { await reveal.submit() } }
            HStack(spacing: 8) {
                Spacer(minLength: 0)
                Button("Cancel") { reveal.hide() }
                    .buttonStyle(.dsGhost)
                Button(reveal.busy ? "Revealing…" : "Reveal") {
                    Task { await reveal.submit() }
                }
                .buttonStyle(.dsSecondary)
                .disabled(reveal.busy || reveal.password.isEmpty)
            }
            if let error = reveal.error {
                Text(error)
                    .font(DS.Font.caption)
                    .foregroundStyle(DS.Palette.loss)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .overlay {
            RoundedRectangle(cornerRadius: DS.Radius.control, style: .continuous)
                .strokeBorder(DS.Line.card, lineWidth: DS.Line.width)
        }
    }
}

/// One revealed value: selectable monospaced text in an input-shaped box, and Copy.
private struct BrokerageRevealedValue: View {
    let label: String
    let value: String
    let copied: Bool
    let onCopy: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Text(verbatim: value.isEmpty ? "Nothing stored" : value)
                .font(FormFont.monoInput)
                .foregroundStyle(value.isEmpty ? DS.Text.faint : DS.Text.soft)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .dsInput(multiline: true)
                .privacySensitive()
                .accessibilityLabel("Stored \(label)")
            Button(copied ? "Copied" : "Copy", action: onCopy)
                .buttonStyle(.dsSecondary)
                .disabled(value.isEmpty)
        }
    }
}
