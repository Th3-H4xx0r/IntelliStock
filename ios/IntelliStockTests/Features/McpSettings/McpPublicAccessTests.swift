import Foundation
import Testing
@testable import IntelliStock

/// Public access to the MCP server: the new keys decode (and their absence
/// doesn't break), the Public access rows, the steps, the readiness fixes,
/// the recent sign-ins, the session limits and the access tiers read as the
/// spec words them, and the model sends the right requests.
@Suite(.serialized)
struct McpPublicAccessTests {
    private let now = Date(timeIntervalSince1970: 1_796_220_000)

    private func make(_ source: FakeMcpSource, sleep: McpSleepLog = McpSleepLog()) -> McpSettingsModel {
        let devices = ApprovalDevicesModel(
            source: { FakeApprovalsSource() },
            signer: SoftwareApprovalSigner(storage: InMemorySecureStorage()),
            store: ApprovalDeviceStore(storage: InMemorySecureStorage()),
            baseURL: { "https://api.test" }
        )
        return McpSettingsModel(repository: { source }, devices: devices, sleep: sleep.sleep)
    }

    // MARK: Wire

    @Test func decodesTheNewKeys() throws {
        let s = McpPublicFixtures.settings(now: now)
        let e = try #require(s.exposure)
        #expect(e.isPublic && !e.publicConfirmed)
        #expect(e.trustedProxies == ["172.31.250.1/32"] && e.clientIpHeader == "x-forwarded-for")
        #expect(e.idleDays == 14 && e.maxDays == 30 && e.jarvisTier == .full)
        #expect(e.withdrawn?.settingsChanged == true)
        #expect(e.withdrawn?.fields == ["trusted_proxies", "client_ip_header"])
        #expect(e.container?.policyReceived == true)
        let r = try #require(s.publicReadiness)
        #expect(r.isPublic && !r.ready)
        #expect(r.failingBlockers == 2 && r.failingWarnings == 1)
        #expect(r.blockers.count == 4 && r.warnings.count == 5 && r.manual.count == 2)
        #expect(r.check("egress")?.isManual == true && r.check("egress")?.isFailing == false)
        #expect(s.status.recentAuth.count == 5 && s.status.recentAuth.first?.event == "session_started")
        #expect(s.status.recentAuth[1].knownDevice)
        #expect(s.status.failuresLastHour == 0)
        #expect(s.status.passkeysByRpId["intellistock-mcp.example.com"] == 0)
        #expect(s.status.lockouts.first?.address == "198.51.100.23" && s.status.lockouts.first?.isAddress == true)
        #expect(s.client("claude-code")?.tier == .paper)
        #expect(s.tier(of: try #require(s.client("jarvis"))) == .full)
        #expect(s.isPublic)
    }

    @Test func anOlderServerWithoutTheKeysStillDecodes() throws {
        let s = McpFixtures.settings()
        #expect(s.exposure == nil && s.publicReadiness == nil)
        #expect(s.status.recentAuth.isEmpty && s.status.failuresLastHour == nil && s.status.passkeysByRpId.isEmpty)
        #expect(s.clients.allSatisfy { $0.tier == nil })
        #expect(s.tier(of: try #require(s.client("claude-code"))) == nil)
        #expect(!s.isPublic)
        #expect(mcpPublicMode(s) == .private)
        // Wrong types are dropped, not fatal.
        let odd = McpFixtures.settings(["exposure": "public", "public_readiness": ["checks": "none"]])
        #expect(odd.exposure == nil)
        #expect(odd.publicReadiness?.checks.isEmpty == true)
    }

    @Test func jarvisTierComesFromTheExposure() throws {
        var json = McpPublicFixtures.settingsJSON(now: now).orderedObjectValue
        json["exposure"] = McpPublicFixtures.exposure(jarvisTier: "paper")
        let s = McpSettings(json: .object(json))
        let jarvis = try #require(s.client("jarvis"))
        let claude = try #require(s.client("claude-code"))
        #expect(s.isJarvis(jarvis) && !s.isJarvis(claude))
        #expect(s.tier(of: jarvis) == .paper)
    }

    // MARK: Public access rows

    @Test func modesAndTheirLines() {
        let pending = McpPublicFixtures.settings(now: now)
        #expect(mcpPublicMode(pending) == .pending)
        #expect(mcpPublicMode(pending).label == "Public, not confirmed" && mcpPublicMode(pending).tone == .warn)
        #expect(mcpPublicModeLine(pending) == "Sign-in on intellistock-mcp.example.com stays closed until you confirm")

        let live = McpPublicFixtures.settings(confirmed: true, now: now)
        #expect(mcpPublicMode(live) == .live && mcpPublicMode(live).label == "Public, live")
        #expect(mcpPublicModeLine(live).hasPrefix("Open on intellistock-mcp.example.com since "))

        let priv = McpPublicFixtures.privateSettings
        #expect(mcpPublicMode(priv) == .private && mcpPublicMode(priv).label == "Private network")
        #expect(mcpPublicModeLine(priv) == "Only your private network reaches prodhost.tail1234.ts.net:8443")
        let noAddress = McpSettings(json: McpFixtures.settingsJSON([
            "public_base": nil, "exposure": McpPublicFixtures.exposure(inForce: "private"),
        ]))
        #expect(mcpPublicModeLine(noAddress) == "Set a public address first")
    }

    @Test func theWithdrawnBannerShowsOnlyForASettingsChange() {
        let pending = McpPublicFixtures.settings(now: now)
        let banner = mcpWithdrawnBanner(pending, now: now)
        #expect(banner?.title == "Public sign-in paused")
        #expect(banner?.line == "You changed the trusted proxies and the client address header 5m ago. Check readiness and confirm again")
        #expect(mcpWithdrawnBanner(McpPublicFixtures.settings(withdrawn: false, now: now), now: now) == nil)
        #expect(mcpWithdrawnBanner(McpPublicFixtures.settings(confirmed: true, now: now), now: now) == nil)
        var json = McpPublicFixtures.settingsJSON(now: now).orderedObjectValue
        json["exposure"] = McpPublicFixtures.exposure(withdrawn: ["at": "2026-12-02T17:00:00Z", "reason": "stopped", "fields": []])
        #expect(mcpWithdrawnBanner(McpSettings(json: .object(json)), now: now) == nil)
    }

    @Test func fieldWordsJoinWithCommasAndAnd() {
        #expect(mcpWithdrawnFieldWords(["public_base"]) == "the public address")
        #expect(mcpWithdrawnFieldWords(["exposure", "totp_fallback"]) == "the exposure and the authenticator code fallback")
        #expect(mcpWithdrawnFieldWords(["public_base", "trusted_proxies", "client_ip_header"])
                == "the public address, the trusted proxies and the client address header")
    }

    @Test func readinessProxyAndPasskeyLines() {
        let pending = McpPublicFixtures.settings(now: now)
        #expect(mcpReadinessRowLine(pending.publicReadiness) == ("2 blockers to fix before you confirm", true))
        let one = McpPublicFixtures.settings(failing: ["container"], now: now)
        #expect(mcpReadinessRowLine(one.publicReadiness) == ("1 blocker to fix before you confirm", true))
        #expect(mcpReadinessRowLine(McpPublicFixtures.settings(failing: [], now: now).publicReadiness) == ("Ready to confirm", false))
        #expect(mcpReadinessSummary(pending.publicReadiness) == ("2 blockers left", true))
        #expect(mcpReadinessSummary(McpPublicFixtures.settings(failing: [], now: now).publicReadiness) == ("Every blocker is fixed", false))

        #expect(mcpProxyLine(pending.exposure) == "x-forwarded-for from 172.31.250.1/32")
        #expect(mcpProxyLine(McpExposure(json: McpPublicFixtures.exposure(header: nil))) == nil)
        #expect(mcpProxyLine(McpExposure(json: McpPublicFixtures.exposure(proxies: []))) == nil)

        #expect(mcpPasskeyLine(pending) == ("None for intellistock-mcp.example.com yet. Enrol yourself on the new address", true))
        #expect(mcpPasskeyLine(McpPublicFixtures.settings(passkeys: 1, now: now)) == ("1 passkey for intellistock-mcp.example.com", false))
        #expect(mcpPasskeyLine(McpPublicFixtures.settings(passkeys: 3, now: now)) == ("3 passkeys for intellistock-mcp.example.com", false))
    }

    @Test func continueOpensTheFirstStepNotDone() {
        #expect(mcpPublicStartStep(McpPublicFixtures.settings(now: now)) == .readiness)
        #expect(mcpPublicStartStep(McpPublicFixtures.settings(failing: ["client_ip"], now: now)) == .proxy)
        #expect(mcpPublicStartStep(McpSettings(json: McpPublicFixtures.settingsJSON(now: now).merging(["public_base": nil]))) == .address)
        #expect(McpPublicStep.proxy.subtitle == "Step 2 of 4 · Proxy")
        #expect(McpPublicStep.address.previous == nil && McpPublicStep.readiness.next == .confirm)
        #expect(mcpPublicStartAddress(McpPublicFixtures.settings(now: now)) == "https://intellistock-mcp.example.com")
        #expect(mcpPublicStartAddress(McpFixtures.settings()) == "")
    }

    @Test func everyCheckHasItsFix() {
        #expect(mcpFix(for: "address") == McpFix(line: "Choose an https public address in step 1", target: .step(.address)))
        #expect(mcpFix(for: "client_ip")?.target == .step(.proxy))
        #expect(mcpFix(for: "container")?.target == .anchor(.diagnostics))
        #expect(mcpFix(for: "container_client_ip")?.line == "The server takes saved values within 5 s. Re-check; if it stays, check Diagnostics")
        #expect(mcpFix(for: "passkey")?.target == .anchor(.enrollLink))
        #expect(mcpFix(for: "totp_fallback")?.target == .anchor(.totpFallback))
        #expect(mcpFix(for: "dcr")?.target == .anchor(.registration))
        #expect(mcpFix(for: "client_tiers") == McpFix(line: "Give each app the lowest access it needs", target: .anchor(.connectedApps)))
        #expect(mcpFix(for: "approval_device") == McpFix(line: "Register this iPhone as an approval device", target: .approvalDevices))
        #expect(mcpFix(for: "egress")?.target == nil && mcpFix(for: "edge")?.target == nil)
        #expect(mcpFix(for: "edge")?.line.hasPrefix("Rate-limit /login*, /enroll* and /token at the proxy") == true)
        #expect(mcpFix(for: "something_new") == nil)
    }

    // MARK: Steps

    @Test func addressRules() {
        #expect(McpPublicAddress.isValid("https://intellistock-mcp.example.com"))
        #expect(McpPublicAddress.isValid("https://mcp.example.com:8443"))
        #expect(McpPublicAddress.problem("http://mcp.example.com") == "Start with https://")
        #expect(McpPublicAddress.problem("https://mcp.example.com/") == "Host and port only, with no path, query or trailing slash")
        #expect(McpPublicAddress.problem("https://mcp.example.com/mcp") != nil)
        #expect(McpPublicAddress.problem("https://mcp.example.com?x=1") != nil)
        #expect(McpPublicAddress.problem("https://MCP.example.com") == "Use lowercase")
        #expect(McpPublicAddress.problem("https://mcp.example.com:443") == "Leave out the default port :443")
        #expect(McpPublicAddress.problem("https://") == "Add the host name")
        #expect(McpPublicAddress.problem("") == nil && !McpPublicAddress.isValid(""))
        #expect(McpPublicAddress.host("https://mcp.example.com:8443") == "mcp.example.com:8443")
        #expect(McpPublicAddress.hostname("https://mcp.example.com:8443") == "mcp.example.com")
    }

    @Test func theSuggestionNeedsAPublicDnsName() {
        #expect(McpPublicAddress.suggestion(apiHost: "api.pranav.dev") == "https://intellistock-mcp.pranav.dev")
        #expect(McpPublicAddress.suggestion(apiHost: "intellistock.app") == "https://intellistock-mcp.intellistock.app")
        #expect(McpPublicAddress.suggestion(apiHost: "prodhost.tail1234.ts.net") == nil)
        #expect(McpPublicAddress.suggestion(apiHost: "100.64.0.7") == nil)
        #expect(McpPublicAddress.suggestion(apiHost: "localhost") == nil)
        #expect(McpPublicAddress.suggestion(apiHost: "prodhost") == nil)
        #expect(McpPublicAddress.suggestion(apiHost: "s1a2b3c4.stub.test") == nil)
        #expect(McpPublicAddress.suggestion(apiHost: nil) == nil)
    }

    @Test func trustedProxiesAreChecked() {
        #expect(McpTrustedProxies.list("172.31.250.1/32, 10.0.0.1\n::1") == ["172.31.250.1/32", "10.0.0.1", "::1"])
        #expect(McpTrustedProxies.problems("172.31.250.1/32 fd00::/8").isEmpty)
        #expect(McpTrustedProxies.problems("172.31.250.1/33") == ["172.31.250.1/33 is not an IP address or CIDR range"])
        #expect(McpTrustedProxies.problems("proxy.local") == ["proxy.local is not an IP address or CIDR range"])
        let many = (1...21).map { "10.0.0.\($0)" }.joined(separator: ",")
        #expect(McpTrustedProxies.problems(many) == ["Use at most 20 trusted proxies"])
    }

    @Test func proxyGuidesDecodeFromTheBackend() throws {
        let g = McpPublicFixtures.guides
        #expect(g.host == "intellistock-mcp.example.com")
        #expect(g.guides.map(\.key) == ["cloudflare", "caddy", "nginx", "traefik", "tailscale_funnel"])
        let cloudflare = try #require(g.guide("cloudflare"))
        #expect(cloudflare.recommended && cloudflare.clientIpHeader == "x-forwarded-for")
        #expect(cloudflare.trustedProxies == ["172.31.250.1/32"] && cloudflare.trustedProxiesHint != nil)
        #expect(!cloudflare.steps.isEmpty)
        #expect(g.guide("nginx")?.clientIpHeader == "x-real-ip")
    }

    @Test func theProxyStepStartsOnTheRightGuide() {
        let g = McpPublicFixtures.guides
        let saved = McpExposure(json: McpPublicFixtures.exposure())
        #expect(mcpInitialGuide(g, exposure: saved, address: McpPublicFixtures.base)?.key == "cloudflare")
        let realIp = McpExposure(json: McpPublicFixtures.exposure(header: "x-real-ip"))
        #expect(mcpInitialGuide(g, exposure: realIp, address: McpPublicFixtures.base)?.key == "nginx")
        var funnel = McpPublicFixtures.exposure().orderedObjectValue
        funnel["declared"] = "public"
        let declared = McpExposure(json: .object(funnel))
        #expect(mcpInitialGuide(g, exposure: declared, address: "https://prodhost.tail1234.ts.net")?.key == "tailscale_funnel")
        #expect(mcpFunnelAddressWarning(g.guide("tailscale_funnel"), address: McpPublicFixtures.base)
                == "Tailscale Funnel serves only this machine's .ts.net name. Go back and use it as the address")
        #expect(mcpFunnelAddressWarning(g.guide("tailscale_funnel"), address: "https://prodhost.tail1234.ts.net") == nil)
        #expect(mcpFunnelAddressWarning(g.guide("caddy"), address: McpPublicFixtures.base) == nil)
    }

    @Test func saveAndContinueSendsOnlyWhatChanged() throws {
        let s = McpPublicFixtures.settings(now: now)
        let g = McpPublicFixtures.guides
        let same = mcpPublicAccessChange(s, address: McpPublicFixtures.base, proxies: ["172.31.250.1/32"],
                                         header: "x-forwarded-for", guide: g.guide("cloudflare"))
        #expect(same.isEmpty)
        let nginx = mcpPublicAccessChange(s, address: McpPublicFixtures.base, proxies: ["172.31.250.1/32"],
                                          header: "x-real-ip", guide: g.guide("nginx"))
        var expected = McpSettingsChange()
        expected.clientIpHeader = "x-real-ip"
        #expect(nginx == expected)
        #expect(nginx.touchesPolicy && nginx.requiresPassword(current: s))
        let moved = mcpPublicAccessChange(s, address: "https://mcp.example.org", proxies: ["10.0.0.1"],
                                          header: "x-forwarded-for", guide: g.guide("cloudflare"))
        #expect(moved.publicBase == .some("https://mcp.example.org") && moved.trustedProxies == ["10.0.0.1"])
        #expect(moved.clientIpHeader == nil && moved.exposure == nil)
        let funnel = mcpPublicAccessChange(s, address: McpPublicFixtures.base, proxies: ["172.31.250.1/32"],
                                           header: "x-forwarded-for", guide: g.guide("tailscale_funnel"))
        #expect(funnel.exposure == g.guide("tailscale_funnel")?.exposure)
    }

    @Test func confirmStepLines() {
        let s = McpPublicFixtures.settings(now: now)
        #expect(mcpConfirmProxyText(s.exposure) == "x-forwarded-for from 172.31.250.1/32")
        #expect(mcpConfirmProxyText(nil) == "Not set")
        #expect(mcpWarningsToRead(s.publicReadiness) == "1 warning to read")
        #expect(mcpWarningsToRead(McpReadiness(json: McpPublicFixtures.readiness())) == nil)
    }

    // MARK: Recent sign-ins

    @Test func signInEventsRead() throws {
        #expect(mcpAuthEventLabel("login_ok") == "Signed in")
        #expect(mcpAuthEventLabel("login_failed") == "Wrong password")
        #expect(mcpAuthEventLabel("passkey_failed") == "Passkey failed")
        #expect(mcpAuthEventLabel("totp_failed") == "Wrong code")
        #expect(mcpAuthEventLabel("lockout") == "Locked out")
        #expect(mcpAuthEventLabel("session_started") == "New session")
        #expect(mcpAuthEventLabel("enrolled") == "Enrolled")
        #expect(mcpAuthEventLabel("refresh_reuse_revoked") == "Session ended: token reused")
        #expect(mcpAuthEventLabel("session_revoked") == "Session ended")
        for failure in ["login_failed", "passkey_failed", "totp_failed", "refresh_reuse_revoked"] {
            #expect(mcpAuthEventTone(failure) == .failure)
        }
        #expect(mcpAuthEventTone("lockout") == .lockout && mcpAuthEventTone("login_ok") == .normal)

        let events = McpPublicFixtures.settings(now: now).status.recentAuth
        #expect(mcpAuthEventTitle(events[0]) == "New session · pranav")
        #expect(mcpAuthEventLine(events[0], now: now) == "claude-code · 203.0.113.7 · 2m ago")
        #expect(mcpAuthEventLine(events[1], now: now) == "passkey · 203.0.113.7 · 2m ago · known device")
        #expect(mcpAuthEventTitle(events[3]) == "Locked out")
        #expect(mcpAuthEventLine(events[3], now: now) == "198.51.100.23 · 26m ago")
    }

    @Test func theRecentSignInsRowLine() {
        #expect(mcpRecentSignInsLine(McpPublicFixtures.settings(now: now), now: now) == ("Last: New session 2m ago", false))
        #expect(mcpRecentSignInsLine(McpPublicFixtures.settings(failures: 1, now: now), now: now) == ("1 failed sign-in in the last hour", true))
        #expect(mcpRecentSignInsLine(McpPublicFixtures.settings(failures: 4, now: now), now: now) == ("4 failed sign-ins in the last hour", true))
        #expect(mcpRecentSignInsLine(McpPublicFixtures.privateSettings, now: now) == ("None yet", false))
    }

    @Test func anEventFindsItsActiveSession() {
        let s = McpPublicFixtures.settings(now: now)
        let events = s.status.recentAuth
        #expect(mcpActiveSession(for: events[0], in: s.status.sessions)?.id == "a1b2c3d4e5f6")
        #expect(mcpActiveSession(for: events[1], in: s.status.sessions) == nil)
        #expect(mcpActiveSession(for: events[0], in: []) == nil)
    }

    // MARK: Session limits, the code fallback, lockouts, cards

    @Test func sessionLifetime() throws {
        let e = McpExposure(json: McpPublicFixtures.exposure())
        #expect(mcpSessionLifetimeLine(e) == "Ends after 14 days unused, or 30 days after sign-in")
        #expect(mcpSessionLifetimeLine(McpExposure(json: McpPublicFixtures.exposure(idle: 1, max: 7))) == "Ends after 1 day unused, or 7 days after sign-in")
        #expect(mcpDayOptions(kMcpIdleDayOptions, current: 14) == [1, 3, 7, 14, 30, 60, 90])
        #expect(mcpDayOptions(kMcpMaxDayOptions, current: 45) == [1, 7, 14, 30, 45, 60, 90])
        guard case .failure(let failure) = mcpSessionLifetimeChange(e, idle: 60, max: 30) else { Issue.record("allowed"); return }
        #expect(failure.text == "The unused limit can't be longer than the lifetime")
        let change = try mcpSessionLifetimeChange(e, idle: 7, max: 30).get()
        #expect(change.sessionIdleDays == 7 && change.sessionMaxDays == nil)
        #expect(try mcpSessionLifetimeChange(e, idle: 14, max: 30).get().isEmpty)
    }

    @Test func theCodeFallbackLine() {
        #expect(mcpTotpFallbackLine(false) == ("Off: only a passkey signs in on the public address", false))
        #expect(mcpTotpFallbackLine(true) == ("On: a 6-digit code also signs in from the internet", true))
    }

    @Test func addressLockoutsReadAsTheirAddress() {
        let ip = McpLockout(json: ["scope": "ip", "username": nil, "address": "198.51.100.23", "until": "2026-12-02T17:15:00Z"])
        let net = McpLockout(json: ["scope": "net", "address": "198.51.100.0/24"])
        let user = McpLockout(json: ["scope": "user", "username": "pranav"])
        #expect(mcpLockoutTitle(ip) == "Address 198.51.100.23" && mcpLockoutTitle(net) == "Network 198.51.100.0/24")
        #expect(mcpLockoutTitle(user) == "pranav")
        #expect(ip.clearUsername == nil && user.clearUsername == "pranav")
        #expect(ip.id != net.id && ip.id != user.id)
    }

    @Test func aCloudCardWaitsForTheConfirmation() throws {
        let pending = McpPublicFixtures.settings(now: now)
        let claude = try #require(pending.preset("claude-ai"))
        #expect(mcpPresetStatus(claude, in: pending) == ("Public sign-in not confirmed", .warn))
        // Live: the card can be set up.
        let live = McpPublicFixtures.settings(confirmed: true, now: now)
        #expect(mcpPresetStatus(try #require(live.preset("claude-ai")), in: live) == ("Set up", nil))
        // A local app is never held back.
        #expect(mcpPresetStatus(try #require(pending.preset("codex")), in: pending) == ("Set up", nil))
        // A private address still says it needs one.
        let priv = McpFixtures.settings()
        #expect(mcpPresetStatus(try #require(priv.preset("claude-ai")), in: priv) == ("Needs a public address", nil))
    }

    @Test func tiers() {
        #expect(McpTier.allCases.map(\.label) == ["Read only", "Paper trading", "Full access"])
        #expect(McpTier.read.summary == "Reads accounts, positions and research. Changes nothing")
        #expect(McpTier.paper.summary == "Also changes settings and trades paper accounts")
        #expect(McpTier.full.summary == "Everything, including real money")
        #expect(McpTier.full.raises(from: .paper) && !McpTier.read.raises(from: .paper) && McpTier.read.raises(from: nil))
        #expect(mcpTierPromptTitle("Claude Code", .full) == "Give Claude Code Full access?")
        #expect(kMcpTierFootnote == "Real-money trades always wait for your approval on your iPhone")
    }

    // MARK: Model

    @Test func raisingATierAsksForThePassword() async throws {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        let m = make(source)
        await m.load()
        let claude = try #require(m.settings.value?.client("claude-code"))
        #expect(m.tierNeedsPassword(claude, .full))
        #expect(await m.setTier(claude, .full, password: nil)?.passwordMessage == "Enter your password.")
        #expect(source.clientUpdates.isEmpty)
        #expect(await m.setTier(claude, .full, password: "pw") == nil)
        let call = try #require(source.clientUpdates.first)
        #expect(call.clientId == "claude-code" && call.change.tier == .full && call.password == "pw")
    }

    @Test func loweringARegistryAppsTierSendsNoPassword() async throws {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        let m = make(source)
        await m.load()
        let claude = try #require(m.settings.value?.client("claude-code"))
        #expect(!m.tierNeedsPassword(claude, .read))
        #expect(await m.setTier(claude, .read, password: "typed anyway") == nil)
        let call = try #require(source.clientUpdates.first)
        #expect(call.change.tier == .read && call.password == nil)
        #expect(await m.setTier(claude, .paper, password: nil) == nil)        // already paper: nothing sent
        #expect(source.clientUpdates.count == 1)
    }

    @Test func jarvisTierGoesThroughTheSettingsWithThePassword() async throws {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        let m = make(source)
        await m.load()
        let jarvis = try #require(m.settings.value?.client("jarvis"))
        #expect(m.tierNeedsPassword(jarvis, .read))                           // lowering Jarvis asks too
        #expect(await m.setTier(jarvis, .read, password: "pw") == nil)
        #expect(source.clientUpdates.isEmpty)
        let call = try #require(source.updates.first)
        #expect(call.change == McpSettingsChange(jarvisTier: .read) && call.password == "pw")
    }

    @Test func confirmingAllowsPublicSignIn() async {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(failing: [], now: now)])
        source.confirmResult = McpPublicFixtures.settings(confirmed: true, now: now)
        let m = make(source)
        await m.load()
        #expect(await m.confirmPublic(password: "pw") == .confirmed)
        #expect(source.confirms == ["pw"])
        #expect(m.settings.value.map(mcpPublicMode) == .live)
        await m.followUpFinished()
    }

    @Test func aConfirmationTheServerRefusesReadsAgain() async {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(failing: [], now: now), McpPublicFixtures.settings(now: now)])
        source.confirmError = ApiError(message: "Public sign-in is not ready: fix every blocker in public_readiness first.", statusCode: 409)
        let m = make(source)
        await m.load()
        #expect(await m.confirmPublic(password: "pw")
                == .notReady("Public sign-in is not ready: fix every blocker in public_readiness first."))
        #expect(source.readCount == 2)
        #expect(m.settings.value?.publicReadiness?.failingBlockers == 2)
    }

    @Test func aWrongPasswordStaysOnTheConfirmStep() async {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(failing: [], now: now)])
        source.confirmError = ApiError(message: "password_incorrect", statusCode: 403, code: "password_incorrect")
        let m = make(source)
        await m.load()
        guard case .failed(let failure) = await m.confirmPublic(password: "nope") else { Issue.record("not a failure"); return }
        #expect(failure.passwordMessage != nil)
    }

    @Test func stoppingWithdrawsWithoutAPassword() async throws {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(confirmed: true, now: now)])
        source.withdrawResult = McpPublicFixtures.settings(withdrawn: false, now: now)
        let m = make(source)
        await m.load()
        try await m.withdrawPublic()
        #expect(source.withdrawals == 1)
        #expect(m.settings.value.map(mcpPublicMode) == .pending)
        await m.followUpFinished()
    }

    @Test func theProxyStepsSaveReadsUntilReady() async {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        source.updateResult = McpPublicFixtures.settings(now: now)
        let sleeps = McpSleepLog()
        let m = make(source, sleep: sleeps)
        await m.load()
        var change = McpSettingsChange()
        change.clientIpHeader = "x-real-ip"
        #expect(await m.savePublicAccess(McpSettingsChange(), password: "pw") == nil)
        #expect(source.updates.isEmpty)                                       // nothing changed: no request
        source.reads = [McpPublicFixtures.settings(now: now), McpPublicFixtures.settings(failing: [], now: now)]
        #expect(await m.savePublicAccess(change, password: "pw") == nil)
        #expect(source.updates.first?.change == change && source.updates.first?.password == "pw")
        await m.followUpFinished()
        #expect(m.settings.value?.publicReadiness?.ready == true)
        #expect(sleeps.waits.count == 2)
        #expect(McpSettingsModel.followUpInterval * McpSettingsModel.readinessRounds <= .seconds(15))
    }

    @Test func sessionLimitsAndTheCodeFallbackSave() async throws {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        let m = make(source)
        await m.load()
        #expect(await m.saveSessionLifetime(idle: 60, max: 30, password: "pw")?.text == "The unused limit can't be longer than the lifetime")
        #expect(await m.saveSessionLifetime(idle: 14, max: 30, password: "pw") == nil)
        #expect(source.updates.isEmpty)
        #expect(await m.saveSessionLifetime(idle: 7, max: 60, password: "pw") == nil)
        var limits = McpSettingsChange()
        limits.sessionIdleDays = 7
        limits.sessionMaxDays = 60
        #expect(source.updates.last?.change == limits && source.updates.last?.password == "pw")
        await m.followUpFinished()
        #expect(await m.setTotpFallback(true, password: "pw") == nil)
        #expect(source.updates.last?.change == McpSettingsChange(totpFallback: true))
        await m.followUpFinished()
    }

    @Test func guidesAreFetchedForTheDraftAddress() async {
        let source = FakeMcpSource(reads: [McpPublicFixtures.settings(now: now)])
        source.guides = McpPublicFixtures.guides
        let m = make(source)
        guard case .success(let g) = await m.proxyGuides(for: McpPublicFixtures.base) else { Issue.record("failed"); return }
        #expect(g.guides.count == 5 && source.guideRequests == [McpPublicFixtures.base])
        source.guidesError = ApiError(message: "Service Unavailable", statusCode: 503)
        guard case .failure = await m.proxyGuides(for: nil) else { Issue.record("no failure"); return }
    }

    // MARK: Requests

    @Test func publicAccessRoutes() async throws {
        let stub = DataStub(json: McpFixtures.encode(McpPublicFixtures.settingsJSON(confirmed: true, now: now)))
        let repo = McpSettingsRepository(client: stub.client)
        let confirmed = try await repo.confirmPublic(password: "pw")
        #expect(stub.last?.method == "POST" && stub.last?.path == "/mcp/settings/public-exposure/confirm")
        #expect(stub.last?.bodyBytes == #"{"password":"pw"}"#)
        #expect(confirmed.exposure?.publicConfirmed == true)
        _ = try await repo.withdrawPublic()
        #expect(stub.last?.method == "POST" && stub.last?.path == "/mcp/settings/public-exposure/withdraw")
        #expect(stub.last?.bodyBytes == "{}")
    }

    @Test func policyAndTierBodies() async throws {
        let stub = DataStub(json: McpFixtures.encode(McpPublicFixtures.settingsJSON(now: now)))
        let repo = McpSettingsRepository(client: stub.client)
        var change = McpSettingsChange()
        change.trustedProxies = ["172.31.250.1/32"]
        change.clientIpHeader = "x-real-ip"
        _ = try await repo.update(change, password: "pw")
        #expect(stub.last?.method == "PUT" && stub.last?.path == "/mcp/settings")
        #expect(stub.last?.bodyBytes == #"{"trusted_proxies":["172.31.250.1/32"],"client_ip_header":"x-real-ip","password":"pw"}"#)
        _ = try await repo.update(McpSettingsChange(jarvisTier: .paper), password: "pw")
        #expect(stub.last?.bodyBytes == #"{"jarvis_tier":"paper","password":"pw"}"#)
        _ = try await repo.updateClient("claude-code", McpClientChange(tier: .full), password: "pw")
        #expect(stub.last?.method == "PUT" && stub.last?.path == "/mcp/settings/clients/claude-code")
        #expect(stub.last?.bodyBytes == #"{"tier":"full","password":"pw"}"#)
        _ = try await repo.updateClient("claude-code", McpClientChange(tier: .read), password: nil)
        #expect(stub.last?.bodyBytes == #"{"tier":"read"}"#)
    }

    @Test func proxyGuidesRequestCarriesTheAddress() async throws {
        let stub = DataStub(json: McpPublicFixtures.guidesText)
        let repo = McpSettingsRepository(client: stub.client)
        let g = try await repo.proxyGuides(publicBase: McpPublicFixtures.base)
        #expect(stub.last?.method == "GET" && stub.last?.path == "/mcp/settings/proxy-guides")
        #expect(stub.last?.queryItems == ["public_base": McpPublicFixtures.base])
        #expect(g.guides.first?.key == "cloudflare")
        _ = try await repo.proxyGuides(publicBase: nil)
        #expect(stub.last?.queryPairs.isEmpty == true)
    }
}

private extension JSON {
    /// The object with `edits` written over it.
    func merging(_ edits: [String: JSON]) -> JSON {
        var o = orderedObjectValue
        for (key, value) in edits { o[key] = value }
        return .object(o)
    }
}
