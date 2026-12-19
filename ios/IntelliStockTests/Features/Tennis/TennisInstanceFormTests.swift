import Foundation
import Testing
@testable import IntelliStock

/// The create and edit form: a preset fills the settings, the four the form
/// shows are typed in points and percent, and every other setting is sent
/// back as the preset or the instance had it.
struct TennisInstanceFormTests {
    private func strategies() throws -> TennisStrategies { try TennisTradingFixtures.strategiesValue() }

    @Test func aNewFormStartsOnTheFirstPresetWithTheServersDefaults() throws {
        let form = TennisInstanceForm(new: try strategies())
        #expect(form.name == "")
        #expect(form.presetId == "edge-quarter-kelly")
        #expect(form.brokerageId == nil)
        #expect(form.bankroll == "1000")
        #expect(form.minEdge == "4")
        #expect(form.kelly == "25")
        #expect(form.maxStake == "5")
        #expect(form.side == .any)
    }

    @Test func choosingAPresetFillsTheSettingsAndKeepsTheMoney() throws {
        let s = try strategies()
        var form = TennisInstanceForm(new: s)
        form.name = "Presets"
        form.bankroll = "2500"
        form.applyPreset("underdog-value", from: s)
        #expect(form.presetId == "underdog-value")
        #expect(form.minEdge == "6")
        #expect(form.kelly == "12.5")
        #expect(form.maxStake == "5")
        #expect(form.side == .underdog)
        #expect(form.bankroll == "2500")

        form.applyPreset("favourites", from: s)
        #expect(form.side == .favorite)
        #expect(form.minEdge == "4")
        #expect(form.kelly == "25")
        #expect(form.draft()?.config.minConfidence == 0.65)
    }

    @Test func anUnknownPresetChangesNothing() throws {
        let s = try strategies()
        var form = TennisInstanceForm(new: s)
        form.minEdge = "7"
        form.applyPreset("nope", from: s)
        #expect(form.presetId == "edge-quarter-kelly")
        #expect(form.minEdge == "7")
    }

    @Test func theBodyCarriesEverySetting() throws {
        let s = try strategies()
        var form = TennisInstanceForm(new: s)
        form.name = "  Underdogs  "
        form.applyPreset("underdog-value", from: s)
        form.minEdge = "6.5"
        form.maxStake = "2.5"
        let draft = try #require(form.draft())
        #expect(draft.json == [
            "name": "Underdogs",
            "preset": "underdog-value",
            "config": [
                "bankroll_dollars": 1000.0, "min_edge": 0.065, "kelly_fraction": 0.125, "max_stake_frac": 0.025,
                "min_price_cents": 1, "max_price_cents": 99, "side": "underdog", "min_confidence": 0.5,
                "tours": ["atp", "wta"], "news_mode": "off", "news_model": "",
            ],
            "brokerage_id": .null,
        ])
    }

    @Test func theNewsCheckAndItsModelGoInTheBody() throws {
        var form = TennisInstanceForm(new: try strategies())
        #expect(form.newsMode == .off)
        #expect(form.newsModel == "")
        form.name = "News"
        form.newsMode = .adjust
        form.newsModel = "  Haiku 4.5 Low "
        let config = try #require(form.draft()).json["config"]
        #expect(config["news_mode"] == "adjust")
        #expect(config["news_model"] == "Haiku 4.5 Low")
        #expect(TennisNewsMode.allCases.map(\.label) == ["Off", "Adjust for news"])
    }

    @Test func aPresetOrAnInstanceSetsTheNewsCheck() throws {
        let s = TennisStrategies(json: try JSON(data: Data(#"""
        {"presets": [{"id": "news-check", "name": "News check", "about": "Reads the news.",
                      "config": {"news_mode": "adjust"}}],
         "defaults": {"bankroll_dollars": 1000.0, "min_edge": 0.04, "kelly_fraction": 0.25, "max_stake_frac": 0.05,
                      "min_price_cents": 1, "max_price_cents": 99, "side": "any", "min_confidence": 0.5,
                      "tours": ["atp", "wta"], "news_mode": "off", "news_model": ""}}
        """#.utf8)))
        #expect(TennisInstanceForm(new: s).newsMode == .adjust)
        let instance = TennisTradingInstance(json: try JSON(data: Data(#"""
        {"id": "t3", "name": "News", "preset": "news-check",
         "config": {"bankroll_dollars": 1000.0, "min_edge": 0.04, "kelly_fraction": 0.25, "max_stake_frac": 0.05,
                    "min_price_cents": 1, "max_price_cents": 99, "side": "any", "min_confidence": 0.5,
                    "tours": ["atp", "wta"], "news_mode": "adjust", "news_model": "openai/gpt-5.4-nano"}}
        """#.utf8)))
        let editing = TennisInstanceForm(editing: instance)
        #expect(editing.newsMode == .adjust)
        #expect(editing.newsModel == "openai/gpt-5.4-nano")
        // An instance saved before the news check reads as off.
        #expect(TennisInstanceForm(editing: try TennisTradingFixtures.instancesValue()[0]).newsMode == .off)
    }

    @Test func aDemoAccountIsSentByIdAndCustomSendsNoPreset() throws {
        var form = TennisInstanceForm(new: try strategies())
        form.name = "Demo"
        form.brokerageId = "a"
        form.presetId = nil
        let body = try #require(form.draft()).json
        #expect(body["brokerage_id"] == "a")
        #expect(body["preset"] == .null)
        #expect(body.orderedObject?.dictionary["preset"] == nil)
    }

    @Test func editingStartsFromTheInstance() throws {
        let instances = try TennisTradingFixtures.instancesValue()
        let underdogs = TennisInstanceForm(editing: instances[0])
        #expect(underdogs.name == "Underdogs")
        #expect(underdogs.presetId == "underdog-value")
        #expect(underdogs.brokerageId == "d1")
        #expect(underdogs.bankroll == "1000")
        #expect(underdogs.minEdge == "6")
        #expect(underdogs.kelly == "12.5")
        #expect(underdogs.side == .underdog)
        // Settings the form does not show go back unchanged.
        #expect(underdogs.draft()?.config.minPriceCents == 5)
        #expect(underdogs.draft()?.config.maxPriceCents == 95)

        let custom = TennisInstanceForm(editing: instances[1])
        #expect(custom.presetId == nil)
        #expect(custom.brokerageId == nil)
        #expect(custom.bankroll == "500")
        #expect(custom.draft()?.config.tours == ["atp"])
    }

    @Test(arguments: [
        (0.04, "4"), (0.125, "12.5"), (0.07, "7"), (0.333333, "33.33"), (0.001, "0.1"), (0.0, "0"),
    ])
    func fractionsShowAsPercent(fraction: Double, text: String) {
        #expect(TennisTradingFormat.percentText(fraction) == text)
    }

    @Test func moneyShowsWithoutTrailingZeros() {
        #expect(TennisTradingFormat.numberText(1000.0) == "1000")
        #expect(TennisTradingFormat.numberText(1250.5) == "1250.5")
    }

    @Test func theNameIsRequired() throws {
        var form = TennisInstanceForm(new: try strategies())
        form.name = "   "
        #expect(form.problem == "Name is required")
        #expect(form.draft() == nil)
    }

    @Test(arguments: [
        ("bankroll", "abc", "Starting paper money must be $1 to $10,000,000"),
        ("bankroll", "0", "Starting paper money must be $1 to $10,000,000"),
        ("bankroll", "20000000", "Starting paper money must be $1 to $10,000,000"),
        ("minEdge", "60", "Smallest edge must be 0 to 50 points"),
        ("minEdge", "-1", "Smallest edge must be 0 to 50 points"),
        ("kelly", "150", "Share of Kelly must be 0 to 100%"),
        ("kelly", "", "Share of Kelly must be 0 to 100%"),
        ("maxStake", "30", "Most on one match must be 0.1 to 25%"),
        ("maxStake", "0", "Most on one match must be 0.1 to 25%"),
    ])
    func outOfRangeNumbersAreRefused(field: String, value: String, message: String) throws {
        var form = TennisInstanceForm(new: try strategies())
        form.name = "Test"
        switch field {
        case "bankroll": form.bankroll = value
        case "minEdge": form.minEdge = value
        case "kelly": form.kelly = value
        default: form.maxStake = value
        }
        #expect(form.problem == message)
        #expect(form.draft() == nil)
    }

    @Test func numbersMayCarrySpacesAndACommaThousandsSeparator() throws {
        var form = TennisInstanceForm(new: try strategies())
        form.name = "Big"
        form.bankroll = " 2,500 "
        #expect(form.problem == nil)
        #expect(form.draft()?.config.bankrollDollars == 2500)
    }
}
