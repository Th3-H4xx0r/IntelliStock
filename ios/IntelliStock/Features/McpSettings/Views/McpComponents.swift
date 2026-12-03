import SwiftUI
import UIKit

// Shared pieces of Settings › MCP server: an app's logo tile, the numbered
// setup steps with copyable code, and the sheet frame the app and platform
// sheets use (`FormSheet`'s metrics, with a logo in the header).

/// The bundled platform logos (one-colour SVGs in Assets.xcassets/McpLogos,
/// sources in its ATTRIBUTIONS.md), template-rendered so they tint like every
/// other glyph. A logo the server names that isn't here draws the monogram.
nonisolated enum McpLogo {
    static let known: Set<String> = [
        "claudecode", "codex", "claude", "openai", "cursor", "visualstudiocode", "googlegemini", "jarvis",
        "modelcontextprotocol",
    ]

    /// The asset for a server `logo` name; nil for an unknown or missing one.
    static func assetName(_ logo: String?) -> String? {
        guard let logo, known.contains(logo) else { return nil }
        return "McpLogo-\(logo)"
    }
}

/// An app's mark: its logo, or its monogram, on a small rounded tile in the
/// raised fill, so every app reads as one family. Decorative: the row or
/// card around it names the app for VoiceOver.
struct McpAppLogo: View {
    let logo: String?
    let monogram: String
    var size: CGFloat = 32

    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    init(logo: String?, monogram: String, size: CGFloat = 32) {
        self.logo = logo
        self.monogram = monogram
        self.size = size
    }

    init(_ client: McpClient, size: CGFloat = 32) {
        self.init(logo: client.logo, monogram: client.monogram, size: size)
    }

    init(_ preset: McpClientPreset, size: CGFloat = 32) {
        self.init(logo: preset.logo, monogram: preset.monogram, size: size)
    }

    var body: some View {
        let side = (size * min(scale, 1.5)).rounded()
        let shape = RoundedRectangle(cornerRadius: (side * 0.25).rounded(), style: .continuous)
        ZStack {
            shape.fill(DS.Surface.raised)
            shape.strokeBorder(DS.Line.card, lineWidth: DS.Line.width)
            if let asset = McpLogo.assetName(logo), UIImage(named: asset) != nil {
                Image(asset)
                    .renderingMode(.template)
                    .resizable()
                    .scaledToFit()
                    .foregroundStyle(DS.Text.soft)
                    .padding(side * 0.24)
            } else {
                Text(verbatim: monogram)
                    .font(.custom(DS.Font.Weight.medium.faceName, fixedSize: side * (monogram.count > 1 ? 0.34 : 0.42)))
                    .foregroundStyle(DS.Text.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                    .padding(.horizontal, 2)
            }
        }
        .frame(width: side, height: side)
        .accessibilityHidden(true)
    }
}

/// Numbered setup steps: each line of text, and its command or value in a
/// monospaced block with Copy.
struct McpSetupStepsView: View {
    let steps: [McpSetupStep]

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
                HStack(alignment: .top, spacing: 12) {
                    Text("\(index + 1)")
                        .font(DS.Font.captionMedium)
                        .foregroundStyle(DS.Text.secondary)
                        .monospacedDigit()
                        .frame(width: 22, height: 22)
                        .overlay { Circle().strokeBorder(DS.Line.input, lineWidth: DS.Line.width) }
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 10) {
                        if !step.text.isEmpty {
                            // Verbatim: the server's words, never read as Markdown.
                            Text(verbatim: step.text)
                                .font(DS.Font.body)
                                .foregroundStyle(DS.Text.label)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.top, 2)
                                .accessibilityLabel("Step \(index + 1): \(step.text)")
                        }
                        if let code = step.code {
                            McpCodeBlock(code: code)
                        }
                    }
                }
            }
        }
    }
}

/// A command or config block: selectable monospaced text over a footer bar
/// holding Copy.
struct McpCodeBlock: View {
    let code: String

    @State private var copied = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: DS.Radius.control, style: .continuous)
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: code)
                .font(DS.Font.mono)
                .foregroundStyle(DS.Text.soft)
                .lineSpacing(3)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
            DSDivider()
            HStack {
                Spacer(minLength: 0)
                Button(action: copy) {
                    Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(DS.Font.captionMedium)
                        .foregroundStyle(copied ? DS.Text.soft : DS.Text.secondary)
                        .frame(minHeight: 32)
                        .padding(.horizontal, 12)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(copied ? "Copied" : "Copy")
            }
        }
        .background(DS.Surface.page, in: shape)
        .overlay { shape.strokeBorder(DS.Line.input, lineWidth: DS.Line.width) }
    }

    private func copy() {
        UIPasteboard.general.string = code
        copied = true
        Task {
            try? await Task.sleep(for: .seconds(1.5))
            copied = false
        }
    }
}

/// A link to an app's own docs, as a quiet text button.
struct McpDocsLink: View {
    let url: URL
    var title = "Open the docs"

    var body: some View {
        Link(destination: url) {
            HStack(spacing: 6) {
                Text(title)
                Image(systemName: "arrow.up.right")
                    .font(.system(size: 11, weight: .medium))
                    .accessibilityHidden(true)
            }
            .font(DS.Font.body)
            .foregroundStyle(DS.Text.secondary)
            .frame(minHeight: 32)
            .contentShape(Rectangle())
        }
        .accessibilityHint("Opens in Safari")
    }
}

/// A key and its value in a sheet's details: the key in 12 pt zinc-500
/// above the value, so long ids and URLs wrap instead of truncating.
struct McpDetailItem<Value: View>: View {
    let key: String
    private let value: Value

    init(_ key: String, @ViewBuilder value: () -> Value) {
        self.key = key
        self.value = value()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(key)
                .font(DS.Font.caption)
                .foregroundStyle(DS.Text.muted)
            value
                .font(DS.Font.body)
                .foregroundStyle(DS.Text.primary)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .combine)
    }
}

/// A sheet in the web modal's shape (`FormSheet`'s metrics): a header with
/// the app's logo, its name and one line, a close button; the content 20 pt
/// apart; a footer bar of actions over a hairline.
struct McpAppSheetFrame<Content: View, Footer: View>: View {
    let title: String
    var subtitle: String?
    let logo: McpAppLogo?
    var closeDisabled = false
    let onClose: () -> Void
    private let content: Content
    private let footer: Footer

    init(
        _ title: String,
        subtitle: String? = nil,
        logo: McpAppLogo? = nil,
        closeDisabled: Bool = false,
        onClose: @escaping () -> Void,
        @ViewBuilder content: () -> Content,
        @ViewBuilder footer: () -> Footer
    ) {
        self.title = title
        self.subtitle = subtitle
        self.logo = logo
        self.closeDisabled = closeDisabled
        self.onClose = onClose
        self.content = content()
        self.footer = footer()
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    content
                }
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 24)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(DS.Surface.card)
            .safeAreaInset(edge: .top, spacing: 0) { header }
            .safeAreaInset(edge: .bottom, spacing: 0) { footerBar }
            .toolbar(.hidden, for: .navigationBar)
            .navigationTitle(title)
        }
        .presentationBackground(DS.Surface.card)
        .presentationDragIndicator(.visible)
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 14) {
            if let logo { logo }
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(DS.Font.sectionTitle)
                    .foregroundStyle(DS.Text.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(DS.Font.body)
                        .foregroundStyle(DS.Text.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(action: onClose) {
                Image(systemName: "xmark")
            }
            .buttonStyle(.dsIcon)
            .disabled(closeDisabled)
            .accessibilityLabel("Close")
        }
        .padding(.horizontal, 24)
        .padding(.top, 20)
        .padding(.bottom, 16)
        .background(DS.Surface.card)
    }

    private var footerBar: some View {
        HStack(spacing: 8) {
            Spacer(minLength: 0)
            footer
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 16)
        .background {
            DS.Surface.card
                .overlay(alignment: .top) { DSDivider() }
                .ignoresSafeArea(edges: .bottom)
        }
    }
}


/// A choice among a few (an access tier, a reverse proxy): a radio mark, a
/// title with an optional quiet badge ("Recommended"), and one line under it.
struct McpRadioRow: View {
    let title: String
    var badge: String?
    var detail: String?
    let selected: Bool
    var disabled = false
    let action: () -> Void

    init(_ title: String, badge: String? = nil, detail: String? = nil, selected: Bool, disabled: Bool = false,
         action: @escaping () -> Void) {
        self.title = title
        self.badge = badge
        self.detail = detail
        self.selected = selected
        self.disabled = disabled
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 17))
                    .foregroundStyle(selected ? DS.Text.primary : DS.Text.faint)
                    .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 5 }
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(verbatim: title)
                            .font(DS.Font.body)
                            .foregroundStyle(DS.Text.primary)
                        if let badge {
                            Text(badge)
                                .font(DS.Font.caption)
                                .foregroundStyle(DS.Text.secondary)
                        }
                    }
                    if let detail, !detail.isEmpty {
                        Text(verbatim: detail)
                            .font(DS.Font.caption)
                            .foregroundStyle(DS.Text.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 12)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled && !selected ? 0.6 : 1)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
    }
}

/// Radio rows on one outlined block, hairlines between them.
struct McpChoiceGroup<Content: View>: View {
    private let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: DS.Radius.control, style: .continuous)
        VStack(alignment: .leading, spacing: 0) {
            Group(subviews: content) { rows in
                ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                    if index > 0 { DSDivider() }
                    row
                }
            }
        }
        .padding(.horizontal, 14)
        .background(DS.Surface.page, in: shape)
        .overlay { shape.strokeBorder(DS.Line.input, lineWidth: DS.Line.width) }
    }
}

/// A row of the MCP screen: an icon tile, a title (after a status dot when
/// given), one helper line (amber when it warns), and one trailing control
/// that stays its own target.
struct McpRow<Trailing: View>: View {
    let tile: String
    let title: String
    var dot: DSStatusTone?
    let helper: String?
    var warns = false
    @ViewBuilder let trailing: Trailing

    init(tile: String, title: String, dot: DSStatusTone? = nil, helper: String?, warns: Bool = false,
         @ViewBuilder trailing: () -> Trailing) {
        self.tile = tile
        self.title = title
        self.dot = dot
        self.helper = helper
        self.warns = warns
        self.trailing = trailing()
    }

    var body: some View {
        HStack(spacing: 12) {
            HStack(spacing: 12) {
                SettingsIconTile(systemImage: tile)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        if let dot { DSStatusDot(dot) }
                        Text(title)
                            .font(DS.Font.body)
                            .foregroundStyle(DS.Text.primary)
                    }
                    if let helper, !helper.isEmpty {
                        Text(verbatim: helper)
                            .font(DS.Font.caption)
                            .foregroundStyle(warns ? DS.Palette.amber : DS.Text.muted)
                            .lineLimit(3)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .accessibilityElement(children: .combine)
            trailing
        }
        .frame(minHeight: 40)
    }
}

/// A row the readiness fixes lead to: briefly lit when `lit`.
struct McpHighlight: ViewModifier {
    let lit: Bool

    func body(content: Content) -> some View {
        content
            .background {
                RoundedRectangle(cornerRadius: DS.Radius.control, style: .continuous)
                    .fill(DS.Surface.hover)
                    .padding(.horizontal, -10)
                    .padding(.vertical, -6)
                    .opacity(lit ? 1 : 0)
            }
    }
}
