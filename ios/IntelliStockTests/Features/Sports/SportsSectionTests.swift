import Testing
@testable import IntelliStock

struct SportsSectionTests {
    @Test func holdsKalshiThenTennis() {
        #expect(SportsSection.allCases.map(\.title) == ["Kalshi", "Tennis"])
    }

    @Test func restoresTheStoredSection() {
        #expect(SportsSection(stored: "tennis") == .tennis)
    }

    @Test func anUnknownStoredValueOpensKalshi() {
        #expect(SportsSection(stored: "") == .kalshi)
        #expect(SportsSection(stored: "golf") == .kalshi)
    }
}
