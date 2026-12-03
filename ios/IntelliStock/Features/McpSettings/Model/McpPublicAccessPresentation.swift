import Foundation

// What the Public access section, the "Make this server public" steps, the
// recent sign-ins and the access tiers say, worked out apart from the views
// so the tests can pin it down.

// MARK: - Public access

/// Where public sign-in stands.
nonisolated enum McpPublicMode: Hashable, Sendable {
    /// Only the private network reaches the server.
    case `private`
    /// A public address, but the operator hasn't confirmed public sign-in.
    case pending
    /// Public sign-in is open.
    case live

    var label: String {
        switch self {
        case .private: "Private network"
        case .pending: "Public, not confirmed"
        case .live: "Public, live"
        }
    }

    var tone: DSStatusTone {
        switch self {
        case .private: .off
        case .pending: .warn
        case .live: .live
        }
    }
}

nonisolated func mcpPublicMode(_ s: McpSettings) -> McpPublicMode {
    guard let exposure = s.exposure, exposure.isPublic else { return .private }
    return exposure.publicConfirmed ? .live : .pending
}

/// The public address's host and port: "intellistock-mcp.example.com".
nonisolated func mcpPublicHost(_ s: McpSettings) -> String? {
    McpPublicAddress.host(s.publicBase)
}

/// The mode row's line.
nonisolated func mcpPublicModeLine(_ s: McpSettings) -> String {
    let host = mcpPublicHost(s)
    switch mcpPublicMode(s) {
    case .private:
        return host.map { "Only your private network reaches \($0)" } ?? "Set a public address first"
    case .pending:
        return "Sign-in on \(host ?? "the public address") stays closed until you confirm"
    case .live:
        let since = s.exposure?.publicConfirmedAt.map { " since \(fmtDateTime($0))" } ?? ""
        return "Open on \(host ?? "the public address")\(since)"
    }
}

/// "the trusted proxies and the client address header": each changed
/// setting in words, joined with commas and a final "and".
nonisolated func mcpWithdrawnFieldWords(_ fields: [String]) -> String {
    let words = fields.map { field -> String in
        switch field {
        case "public_base": "the public address"
        case "exposure": "the exposure"
        case "trusted_proxies": "the trusted proxies"
        case "client_ip_header": "the client address header"
        case "totp_fallback": "the authenticator code fallback"
        default: "the " + field.replacingOccurrences(of: "_", with: " ")
        }
    }
    switch words.count {
    case 0: return "a setting"
    case 1: return words[0]
    default: return words.dropLast().joined(separator: ", ") + " and " + words[words.count - 1]
    }
}

/// The amber banner above the Public access rows: shown only while public
/// sign-in is paused because a setting it depends on changed.
nonisolated func mcpWithdrawnBanner(_ s: McpSettings, now: Date) -> (title: String, line: String)? {
    guard mcpPublicMode(s) == .pending, let withdrawn = s.exposure?.withdrawn, withdrawn.settingsChanged else { return nil }
    let ago = withdrawn.at.map { " " + fmtRelative($0, now: now).lowercased() } ?? ""
    return ("Public sign-in paused",
            "You changed \(mcpWithdrawnFieldWords(withdrawn.fields))\(ago). Check readiness and confirm again")
}

/// "2 blockers to fix before you confirm", or "Ready to confirm".
nonisolated func mcpReadinessRowLine(_ readiness: McpReadiness?) -> (text: String, warns: Bool) {
    let n = readiness?.failingBlockers ?? 0
    if n == 0 { return ("Ready to confirm", false) }
    return (n == 1 ? "1 blocker to fix before you confirm" : "\(n) blockers to fix before you confirm", true)
}

/// The Readiness step's summary: "1 blocker left", or "Every blocker is fixed".
nonisolated func mcpReadinessSummary(_ readiness: McpReadiness?) -> (text: String, warns: Bool) {
    let n = readiness?.failingBlockers ?? 0
    if n == 0 { return ("Every blocker is fixed", false) }
    return (n == 1 ? "1 blocker left" : "\(n) blockers left", true)
}

/// "x-forwarded-for from 172.31.250.1/32"; nil when the proxy isn't set.
nonisolated func mcpProxyLine(_ exposure: McpExposure?) -> String? {
    guard let exposure, let header = exposure.clientIpHeader, header != "none", !exposure.trustedProxies.isEmpty else { return nil }
    return "\(header) from \(exposure.trustedProxies.joined(separator: ", "))"
}

/// "2 passkeys for intellistock-mcp.example.com", or a warning that there is none yet.
nonisolated func mcpPasskeyLine(_ s: McpSettings) -> (text: String, warns: Bool) {
    let rpId = s.rpId ?? McpPublicAddress.hostname(s.publicBase) ?? "this address"
    let n = s.status.passkeysByRpId[rpId] ?? 0
    if n > 0 { return (n == 1 ? "1 passkey for \(rpId)" : "\(n) passkeys for \(rpId)", false) }
    return ("None for \(rpId) yet. Enrol yourself on the new address", true)
}

/// The steps of "Make this server public".
nonisolated enum McpPublicStep: Int, CaseIterable, Hashable, Sendable, Identifiable, Comparable {
    case address = 1, proxy, readiness, confirm

    var id: Int { rawValue }

    var name: String {
        switch self {
        case .address: "Address"
        case .proxy: "Proxy"
        case .readiness: "Readiness"
        case .confirm: "Confirm"
        }
    }

    /// "Step 2 of 4 · Proxy".
    var subtitle: String { "Step \(rawValue) of \(Self.allCases.count) · \(name)" }

    var previous: McpPublicStep? { McpPublicStep(rawValue: rawValue - 1) }
    var next: McpPublicStep? { McpPublicStep(rawValue: rawValue + 1) }

    static func < (a: McpPublicStep, b: McpPublicStep) -> Bool { a.rawValue < b.rawValue }
}

/// Where Continue opens the steps: the first one not done yet.
nonisolated func mcpPublicStartStep(_ s: McpSettings) -> McpPublicStep {
    if s.publicBase == nil { return .address }
    if s.publicReadiness?.check("client_ip")?.isFailing == true { return .proxy }
    return .readiness
}

/// The address field's starting value: the saved address when it is public
/// (or declared public), else empty.
nonisolated func mcpPublicStartAddress(_ s: McpSettings) -> String {
    guard let base = s.publicBase else { return "" }
    return s.publicReach == .public || s.exposure?.declared == "public" ? base : ""
}

/// The rows the readiness fixes lead to.
nonisolated enum McpAnchor: String, Hashable, Sendable {
    case publicAccess, enrollLink, recentSignIns, sessions, lockouts, approvalDevices, sessionLifetime
    case totpFallback, registration, connectedApps, diagnostics
}

/// Where a readiness fix takes the operator.
nonisolated enum McpFixTarget: Hashable, Sendable {
    /// Another step of "Make this server public".
    case step(McpPublicStep)
    /// A row of the MCP server screen.
    case anchor(McpAnchor)
    /// Settings › Agent approvals.
    case approvalDevices
}

/// How to fix one readiness check, and where.
nonisolated struct McpFix: Hashable, Sendable {
    let line: String
    let target: McpFixTarget?
}

/// The fix for a check id; nil for an id this build doesn't know.
nonisolated func mcpFix(for checkId: String) -> McpFix? {
    switch checkId {
    case "address":
        McpFix(line: "Choose an https public address in step 1", target: .step(.address))
    case "container":
        McpFix(line: "Wait a few seconds after saving. If it stays, check the MCP server under Advanced, Diagnostics",
               target: .anchor(.diagnostics))
    case "client_ip":
        McpFix(line: "Pick your proxy in step 2; it fills in the trusted proxies and the header", target: .step(.proxy))
    case "container_client_ip":
        McpFix(line: "The server takes saved values within 5 s. Re-check; if it stays, check Diagnostics",
               target: .anchor(.diagnostics))
    case "passkey":
        McpFix(line: "After confirming, create an enrolment link for yourself and enrol on the new address",
               target: .anchor(.enrollLink))
    case "totp_fallback":
        McpFix(line: "Turn off Authenticator code fallback", target: .anchor(.totpFallback))
    case "dcr":
        McpFix(line: "Turn off Let apps register themselves unless you expect a new app", target: .anchor(.registration))
    case "client_tiers":
        McpFix(line: "Give each app the lowest access it needs", target: .anchor(.connectedApps))
    case "approval_device":
        McpFix(line: "Register this iPhone as an approval device", target: .approvalDevices)
    case "egress":
        McpFix(line: "On the host run scripts/mcp_egress_firewall.sh --apply, then --check", target: nil)
    case "edge":
        McpFix(line: "Rate-limit /login*, /enroll* and /token at the proxy. With Cloudflare, put Access on /login* and /enroll* only",
               target: nil)
    default:
        nil
    }
}

/// The guide the Proxy step starts on: nginx when x-real-ip is saved,
/// Tailscale Funnel for a declared-public .ts.net address, else the
/// recommended one.
nonisolated func mcpInitialGuide(_ guides: McpProxyGuides, exposure: McpExposure?, address: String) -> McpProxyGuide? {
    if exposure?.clientIpHeader == "x-real-ip", let nginx = guides.guide("nginx") { return nginx }
    if exposure?.declared == "public", McpPublicAddress.hostname(address)?.hasSuffix(".ts.net") == true,
       let funnel = guides.guide("tailscale_funnel") {
        return funnel
    }
    return guides.guides.first(where: \.recommended) ?? guides.guides.first
}

/// Tailscale Funnel serves only the machine's .ts.net name.
nonisolated func mcpFunnelAddressWarning(_ guide: McpProxyGuide?, address: String) -> String? {
    guard guide?.key == "tailscale_funnel", McpPublicAddress.hostname(address)?.hasSuffix(".ts.net") != true else { return nil }
    return "Tailscale Funnel serves only this machine's .ts.net name. Go back and use it as the address"
}

/// What Save and continue sends: only the fields that differ from the
/// server's (the address, the proxies, the header, and the guide's exposure
/// when it differs from the declared one).
nonisolated func mcpPublicAccessChange(_ s: McpSettings, address: String, proxies: [String], header: String,
                                      guide: McpProxyGuide?) -> McpSettingsChange {
    var change = McpSettingsChange()
    let base = address.trimmingCharacters(in: .whitespacesAndNewlines)
    if !base.isEmpty, base != s.publicBase { change.publicBase = .some(base) }
    let exposure = s.exposure
    if proxies != (exposure?.trustedProxies ?? []) { change.trustedProxies = proxies }
    if !header.isEmpty, header != exposure?.clientIpHeader { change.clientIpHeader = header }
    if let guide, guide.exposure != (exposure?.declared ?? "auto") { change.exposure = guide.exposure }
    return change
}

/// The Confirm step's proxy line: "x-forwarded-for from 172.31.250.1/32", or "Not set".
nonisolated func mcpConfirmProxyText(_ exposure: McpExposure?) -> String {
    mcpProxyLine(exposure) ?? "Not set"
}

/// "1 warning to read"; nil when every warning passes.
nonisolated func mcpWarningsToRead(_ readiness: McpReadiness?) -> String? {
    let n = readiness?.failingWarnings ?? 0
    if n == 0 { return nil }
    return n == 1 ? "1 warning to read" : "\(n) warnings to read"
}

// MARK: - Recent sign-ins

/// How a sign-in event reads.
nonisolated enum McpEventTone: Hashable, Sendable {
    case normal, failure, lockout
}

nonisolated func mcpAuthEventLabel(_ event: String) -> String {
    switch event {
    case "login_ok": "Signed in"
    case "login_failed": "Wrong password"
    case "passkey_failed": "Passkey failed"
    case "totp_failed": "Wrong code"
    case "lockout": "Locked out"
    case "session_started": "New session"
    case "enrolled": "Enrolled"
    case "refresh_reuse_revoked": "Session ended: token reused"
    case "session_revoked": "Session ended"
    default: event.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

nonisolated func mcpAuthEventTone(_ event: String) -> McpEventTone {
    switch event {
    case "login_failed", "passkey_failed", "totp_failed", "refresh_reuse_revoked": .failure
    case "lockout": .lockout
    default: .normal
    }
}

/// "Signed in · pranav".
nonisolated func mcpAuthEventTitle(_ e: McpAuthEvent) -> String {
    let label = mcpAuthEventLabel(e.event)
    return e.username.map { "\(label) · \($0)" } ?? label
}

/// "claude-code · 203.0.113.7 · 5m ago · known device", missing parts skipped.
nonisolated func mcpAuthEventLine(_ e: McpAuthEvent, now: Date) -> String {
    var parts: [String] = []
    if let who = e.clientId ?? e.via { parts.append(who) }
    if let ip = e.ip { parts.append(ip) }
    if let at = e.at { parts.append(fmtRelative(at, now: now).lowercased()) }
    if e.knownDevice { parts.append("known device") }
    return parts.joined(separator: " · ")
}

/// The Recent sign-ins row's line: failures in the last hour (amber), else
/// the newest event, else "None yet".
nonisolated func mcpRecentSignInsLine(_ s: McpSettings, now: Date) -> (text: String, warns: Bool) {
    if let n = s.status.failuresLastHour, n > 0 {
        return (n == 1 ? "1 failed sign-in in the last hour" : "\(n) failed sign-ins in the last hour", true)
    }
    guard let newest = s.status.recentAuth.first else { return ("None yet", false) }
    let ago = newest.at.map { " " + fmtRelative($0, now: now).lowercased() } ?? ""
    return ("Last: \(mcpAuthEventLabel(newest.event))\(ago)", false)
}

/// The active session an event names (its 12-hex id prefixes the session's, or the other way).
nonisolated func mcpActiveSession(for e: McpAuthEvent, in sessions: [McpSession]) -> McpSession? {
    guard let id = e.sessionId?.lowercased(), id.count >= 8 else { return nil }
    return sessions.first { session in
        let sid = session.id.lowercased()
        return !sid.isEmpty && (sid.hasPrefix(id) || id.hasPrefix(sid))
    }
}

// MARK: - Session lifetime and the code fallback

nonisolated let kMcpIdleDayOptions = [1, 3, 7, 14, 30, 60, 90]
nonisolated let kMcpMaxDayOptions = [1, 7, 14, 30, 60, 90]

/// "1 day", "14 days".
nonisolated func mcpDays(_ n: Int) -> String { n == 1 ? "1 day" : "\(n) days" }

/// "Ends after 14 days unused, or 30 days after sign-in".
nonisolated func mcpSessionLifetimeLine(_ e: McpExposure) -> String {
    "Ends after \(mcpDays(e.idleDays)) unused, or \(mcpDays(e.maxDays)) after sign-in"
}

/// A picker's choices, with the current value when it is not one of them.
nonisolated func mcpDayOptions(_ options: [Int], current: Int) -> [Int] {
    options.contains(current) ? options : (options + [current]).sorted()
}

/// What saving the lifetime sends: only the limits that changed. The unused
/// limit can't be longer than the lifetime.
nonisolated func mcpSessionLifetimeChange(_ e: McpExposure, idle: Int, max: Int) -> Result<McpSettingsChange, McpFailure> {
    if idle > max { return .failure(McpFailure(message: "The unused limit can't be longer than the lifetime")) }
    var change = McpSettingsChange()
    if idle != e.idleDays { change.sessionIdleDays = idle }
    if max != e.maxDays { change.sessionMaxDays = max }
    return .success(change)
}

/// The Authenticator code fallback row's line; on reads as a warning.
nonisolated func mcpTotpFallbackLine(_ on: Bool) -> (text: String, warns: Bool) {
    on ? ("On: a 6-digit code also signs in from the internet", true)
       : ("Off: only a passkey signs in on the public address", false)
}

// MARK: - Access tiers

/// "Give Claude Code Full access?"
nonisolated func mcpTierPromptTitle(_ name: String, _ tier: McpTier) -> String {
    "Give \(name) \(tier.label)?"
}

nonisolated let kMcpTierFootnote = "Real-money trades always wait for your approval on your iPhone"
