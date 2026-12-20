"""The paper book's rule: when to bet, how much, and what a bet pays."""
import pytest

from tennis_trader import book, strategy

NOW = "2026-12-20T04:10:00Z"
FIXTURE = {"id": "atp|1|2|739000", "a_name": "Alan Able", "b_name": "Bob Baker",
           "scheduled_start": "2026-12-20T10:00:00Z",
           "listings": {"kalshi": {"event_key": "KXATPMATCH-26DEC20ABLBAK", "a_index": 1,
                                   "contracts": ["KXATPMATCH-26DEC20ABLBAK-BAK", "KXATPMATCH-26DEC20ABLBAK-ABL"]}}}


def forecast(p_a=0.70, **over):
    return {"id": "forward:atp|1|2|739000:primary", "fixture_key": "atp|1|2|739000", "status": "issued",
            "p_a": p_a, "scheduled_start": "2026-12-20T10:00:00Z", **over}


def quote(bid=0.58, ask=0.60, **over):
    return {"venue": "kalshi", "observed_at": "2026-12-20T04:05:00Z", "bid_a": bid, "ask_a": ask,
            "valid": True, "flags": [], **over}


def decide(**over):
    rules = strategy.normalize(over.pop("rules", {}))
    args = dict(forecast=forecast(), fixture=FIXTURE, quote=quote(), bankroll_cents=100_000, now=NOW)
    args.update(over)
    return book.decide(rules=rules, **args)


def test_it_buys_the_side_the_model_likes_at_the_ask_with_quarter_kelly():
    d = decide()
    # fee 0.07*0.6*0.4 = 0.0168; edge 0.70-0.60-0.0168 = 0.0832; Kelly 0.0832/0.40 = 0.208; a quarter = 5.2%, capped at 5%
    assert (d["action"], d["side"]) == ("buy", "a")
    assert d["price_cents"] == 60 and d["contracts"] == 83 and d["stake_cents"] == 4980
    assert d["edge"] == pytest.approx(0.0832) and d["p"] == pytest.approx(0.70)
    assert d["fee_cents"] == 140                       # ceil(0.07 * 83 * 0.6 * 0.4 * 100)


def test_a_smaller_edge_stakes_a_quarter_of_kelly():
    d = decide(forecast=forecast(p_a=0.66))
    # edge 0.0432; Kelly 0.108; a quarter 2.7% of $1,000 = $27 -> 45 contracts at 60c
    assert d["contracts"] == 45 and d["stake_cents"] == 2700


def test_it_buys_the_other_player_when_that_is_where_the_edge_is():
    d = decide(forecast=forecast(p_a=0.30))
    # buying B costs 1 - bid_a = 0.42; p 0.70; fee 0.07*0.42*0.58 = 0.01705
    assert (d["side"], d["price_cents"]) == ("b", 42)
    assert d["edge"] == pytest.approx(0.70 - 0.42 - 0.07 * 0.42 * 0.58)


@pytest.mark.parametrize("over,reason", [
    (dict(forecast=forecast(p_a=0.65)), "no_edge"),                       # 0.65-0.60-0.0168 = 3.3 points
    (dict(fixture={**FIXTURE, "listings": {}}), "no_kalshi_market"),
    (dict(quote=None), "no_quote"),
    (dict(quote=quote(valid=False, flags=["wide"])), "no_quote"),
    (dict(quote=quote(observed_at="2026-12-20T03:30:00Z")), "stale_quote"),   # 40 minutes old
    (dict(now="2026-12-20T10:00:00Z"), "started"),
    (dict(fixture={**FIXTURE, "state": "live"}), "started"),               # on court before its listed time
    (dict(fixture={**FIXTURE, "status": "closed"}), "started"),
    (dict(bankroll_cents=1_000), "too_small"),                            # 5% of $10 buys no 60c contract
    (dict(forecast=forecast(status="skipped", p_a=None)), "no_forecast"),
    (dict(rules={"tours": ["wta"]}, forecast=forecast(tour="atp")), "outside_strategy"),
    (dict(rules={"min_confidence": 0.75}), "outside_strategy"),             # the model is only 70% sure
    (dict(rules={"side": "underdog"}), "outside_strategy"),                 # the edge is on the favourite
    (dict(rules={"max_price_cents": 55}), "outside_strategy"),              # the price is 60c
])
def test_it_stands_aside(over, reason):
    d = decide(**over)
    assert (d["action"], d["reason"]) == ("skip", reason)


def test_a_skip_for_no_edge_says_how_close_it_was():
    assert decide(forecast=forecast(p_a=0.65))["edge"] == pytest.approx(0.0332)


def test_a_win_pays_a_dollar_a_contract_less_cost_and_fee():
    trade = {"side": "a", "price_cents": 60, "contracts": 83, "fee_cents": 140}
    assert book.settle(trade, "a") == 83 * 40 - 140
    assert book.settle(trade, "b") == -(83 * 60) - 140
    assert book.settle(trade, None) == 0               # void: stake and fee returned


def test_summary_counts_only_real_bets():
    trades = [
        {"action": "buy", "status": "settled", "stake_cents": 4980, "fee_cents": 140, "pnl_cents": 3180, "won": True},
        {"action": "buy", "status": "settled", "stake_cents": 2700, "fee_cents": 76, "pnl_cents": -2776, "won": False},
        {"action": "buy", "status": "open", "stake_cents": 1000, "fee_cents": 30},
        {"action": "skip", "status": "skipped", "reason": "no_edge"},
    ]
    s = book.summary(trades, 100_000)
    assert (s["bets"], s["settled"], s["won"], s["open"], s["skipped"]) == (3, 2, 1, 1, 1)
    assert s["pnl_cents"] == 404 and s["equity_cents"] == 100_404
    assert s["staked_cents"] == 7680 and s["roi"] == pytest.approx(404 / 7680)


def test_a_strategy_changes_the_stake():
    half = decide(forecast=forecast(p_a=0.66), rules={"kelly_fraction": 0.5, "max_stake_frac": 0.10})
    assert half["contracts"] == 90                      # 5.4% of $1,000 at 60c
    assert decide(forecast=forecast(p_a=0.65), rules={"min_edge": 0.03})["action"] == "buy"


def test_an_underdog_strategy_takes_the_underdog():
    d = decide(forecast=forecast(p_a=0.30), quote=quote(bid=0.20, ask=0.22), rules={"side": "underdog"})
    assert (d["action"], d["side"], d["price_cents"]) == ("buy", "a", 22)


def test_settings_are_clamped_to_safe_ranges():
    rules = strategy.normalize({"kelly_fraction": 9, "max_stake_frac": 3, "min_edge": -1, "bankroll_dollars": -5,
                                "side": "nonsense", "tours": ["atp", "golf"], "min_price_cents": 0})
    assert rules["kelly_fraction"] == 1.0 and rules["max_stake_frac"] == 0.25 and rules["min_edge"] == 0.0
    assert rules["bankroll_dollars"] == 1000.0 and rules["side"] == "any" and rules["tours"] == ["atp"]
    assert rules["min_price_cents"] == 1


def test_the_default_strategy_is_quarter_kelly_with_a_four_point_edge():
    rules = strategy.normalize({})
    assert (rules["min_edge"], rules["kelly_fraction"], rules["max_stake_frac"], rules["bankroll_dollars"]) == \
        (0.04, 0.25, 0.05, 1000.0)
    assert {p["id"] for p in strategy.PRESETS} >= {"edge-quarter-kelly", "favourites", "underdog-value"}
    for preset in strategy.PRESETS:
        assert strategy.normalize(preset["config"]) == {**strategy.normalize({}), **preset["config"]}


def test_a_stake_never_exceeds_the_money_not_already_at_risk():
    assert decide(cash_cents=1_300)["contracts"] == 21          # $13 buys 21 at 60c, not the 83 Kelly asks for
    assert decide(cash_cents=50)["reason"] == "too_small"


def test_the_order_is_for_the_market_whose_price_was_seen():
    # Only the first market's book is captured. Here it is Baker's (a_index 1), so the 60c for Able is
    # "No" on Baker's market: in Kalshi's single Yes book, selling Yes at 40c.
    able = decide()
    assert (able["ticker"], able["order_action"], able["order_limit_cents"]) == ("KXATPMATCH-26DEC20ABLBAK-BAK", "sell", 40)
    baker = decide(forecast=forecast(p_a=0.30))
    assert (baker["ticker"], baker["order_action"], baker["order_limit_cents"]) == ("KXATPMATCH-26DEC20ABLBAK-BAK", "buy", 42)
    first = {**FIXTURE, "listings": {"kalshi": {**FIXTURE["listings"]["kalshi"], "a_index": 0}}}
    assert decide(fixture=first)["order_action"] == "buy" and decide(fixture=first)["order_limit_cents"] == 60


def test_odd_settings_do_not_crash():
    assert strategy.normalize({"tours": 5})["tours"] == ["atp", "wta"]
    assert strategy.normalize({"tours": "wta"})["tours"] == ["wta"]
    assert strategy.normalize("nonsense") == strategy.normalize({})


# live value of a bet --------------------------------------------------------------------------------
BET = {"id": "t1", "action": "buy", "status": "open", "side": "b", "p": 0.78, "contracts": 89, "price_cents": 57,
       "stake_cents": 5073, "fee_cents": 153, "fixture_key": "k", "decided_at": "2026-12-18T06:33:00Z"}


def test_a_bet_is_marked_at_the_live_price_of_the_side_it_backed():
    live = book.mark(BET, {"mid_a": 0.455, "observed_at": "2026-12-18T07:00:00Z", "valid": True})
    assert live == {"mark_cents": 54.5, "mark_at": "2026-12-18T07:00:00Z", "value_cents": 4850,
                    "unrealized_cents": 4850 - 5073 - 153, "to_win_cents": 8900 - 5073 - 153}
    backed_a = book.mark({**BET, "side": "a"}, {"mid_a": 0.455, "observed_at": "x", "valid": True})
    assert backed_a["mark_cents"] == 45.5


def test_a_bet_with_no_price_yet_has_no_mark_but_still_says_what_it_can_win():
    assert book.mark(BET, None) == {"mark_cents": None, "mark_at": None, "value_cents": None,
                                    "unrealized_cents": None, "to_win_cents": 3674}


def test_summary_adds_what_the_open_bets_are_worth_now():
    trades = [
        {"action": "buy", "status": "settled", "stake_cents": 4980, "fee_cents": 140, "pnl_cents": 3180, "won": True, "edge": 0.06},
        {**BET, "edge": 0.10, "unrealized_cents": -376},
        {"action": "buy", "status": "open", "stake_cents": 1000, "fee_cents": 30, "edge": 0.05, "p": 0.5, "contracts": 20},
        {"action": "skip", "status": "skipped", "edge": 0.9},
    ]
    s = book.summary(trades, 100_000)
    assert s["unrealized_cents"] == -376 and s["marked_equity_cents"] == 100_000 + 3180 - 376
    assert s["equity_cents"] == 103_180                                    # what stakes are sized from is unchanged
    assert s["win_rate"] == 1.0 and s["avg_edge"] == pytest.approx(0.07)
    assert s["expected_cents"] == round(0.78 * 8900 - 5073 - 153) + round(0.5 * 2000 - 1000 - 30)
    assert book.summary([], 100_000)["win_rate"] is None and book.summary([], 100_000)["avg_edge"] is None


def test_the_value_curve_follows_the_price_and_then_the_result():
    won = {**BET, "status": "settled", "settled_at": "2026-12-18T11:00:00Z", "pnl_cents": 3674, "won": True}
    quotes = {"k": [{"venue": "kalshi", "valid": True, "mid_a": 0.45, "observed_at": "2026-12-18T07:00:00Z"},
                    {"venue": "polymarket", "valid": True, "mid_a": 0.10, "observed_at": "2026-12-18T07:30:00Z"},
                    {"venue": "kalshi", "valid": False, "mid_a": 0.90, "observed_at": "2026-12-18T08:00:00Z"},
                    {"venue": "kalshi", "valid": True, "mid_a": 0.30, "observed_at": "2026-12-18T09:00:00Z"},
                    {"venue": "kalshi", "valid": True, "mid_a": 0.99, "observed_at": "2026-12-18T12:00:00Z"}]}
    points = book.curve([won, {"action": "skip", "decided_at": "2026-12-18T06:00:00Z"}], quotes, 100_000, "2026-12-18T13:00:00Z")
    assert points == [
        {"t": "2026-12-18T06:33:00Z", "equity_cents": 100_000 - 153},              # placed: only the fee is gone
        {"t": "2026-12-18T07:00:00Z", "equity_cents": 100_000 + 89 * 55 - 5073 - 153},
        {"t": "2026-12-18T09:00:00Z", "equity_cents": 100_000 + 89 * 70 - 5073 - 153},
        {"t": "2026-12-18T11:00:00Z", "equity_cents": 103_674},                    # settled
        {"t": "2026-12-18T13:00:00Z", "equity_cents": 103_674},                    # now
    ]
    assert book.curve([], {}, 100_000, "2026-12-18T13:00:00Z") == [{"t": "2026-12-18T13:00:00Z", "equity_cents": 100_000}]


def test_a_long_curve_is_thinned_but_keeps_its_ends():
    quotes = {"k": [{"venue": "kalshi", "valid": True, "mid_a": 0.45, "observed_at": f"2026-12-18T07:{m:02d}:{s:02d}Z"}
                    for m in range(60) for s in range(0, 60, 2)]}
    points = book.curve([BET], quotes, 100_000, "2026-12-18T13:00:00Z", limit=100)
    assert len(points) <= 100 and points[0]["t"] == BET["decided_at"] and points[-1]["t"] == "2026-12-18T13:00:00Z"


# trusting the market -------------------------------------------------------------------------------
def test_a_market_blend_pulls_the_model_toward_the_price_before_it_measures_the_edge():
    # mid 0.59; half model, half market: 0.70 -> 0.645, edge 0.645-0.60-0.0168 = 0.0282, under the 4-point bar
    assert decide(rules={"market_weight": 0.5})["reason"] == "no_edge"
    d = decide(forecast=forecast(p_a=0.80), rules={"market_weight": 0.5})
    # 0.80 -> 0.695, edge 0.0782; the bet still records what the model itself said
    assert d["action"] == "buy" and d["edge"] == pytest.approx(0.0782) and d["p"] == pytest.approx(0.80)
    assert d["contracts"] == 81                         # a quarter of 0.0782/0.40 = 4.89% of $1,000 at 60c


def test_a_market_blend_works_for_the_other_player_too():
    d = decide(forecast=forecast(p_a=0.10), quote=quote(bid=0.38, ask=0.40), rules={"market_weight": 0.5})
    # Baker: model 0.90, market mid 0.61 -> 0.755; price 62c, fee 0.0165; edge 0.1185
    assert (d["side"], d["price_cents"]) == ("b", 62) and d["edge"] == pytest.approx(0.755 - 0.62 - 0.016492)


def test_an_edge_cap_stands_aside_when_the_model_is_far_from_the_price():
    d = decide(forecast=forecast(p_a=0.90), rules={"max_edge": 0.15})          # 28 points apart
    assert (d["action"], d["reason"], d["why"]) == ("skip", "outside_strategy", "edge")
    assert d["edge"] == pytest.approx(0.2832)
    assert decide(rules={"max_edge": 0.15})["action"] == "buy"                 # 8 points: fine


def test_the_new_settings_are_off_by_default_and_clamped():
    rules = strategy.normalize({})
    assert (rules["market_weight"], rules["max_edge"]) == (0.0, 1.0)
    assert decide() == decide(rules={"market_weight": 0.0, "max_edge": 1.0})
    odd = strategy.normalize({"market_weight": 5, "max_edge": -1})
    assert (odd["market_weight"], odd["max_edge"]) == (0.9, 0.01)


def test_the_cautious_strategies_each_change_one_thing_from_the_default():
    by_id = {p["id"]: p["config"] for p in strategy.PRESETS}
    assert by_id["market-blend"] == {"market_weight": 0.5}
    assert by_id["edge-cap"] == {"max_edge": 0.15}
    assert by_id["market-blend-edge-cap"] == {"market_weight": 0.5, "max_edge": 0.15}


def test_a_view_gap_cap_stands_aside_when_rating_and_ranking_disagree():
    split = forecast(p_elo=0.10, p_rank=0.41)                                   # 31 points apart
    d = decide(forecast=split, rules={"max_view_gap": 0.20})
    assert (d["action"], d["reason"], d["why"]) == ("skip", "outside_strategy", "views")
    assert d["view_gap"] == pytest.approx(0.31)
    assert decide(forecast=forecast(p_elo=0.60, p_rank=0.75), rules={"max_view_gap": 0.20})["action"] == "buy"
    assert decide(rules={"max_view_gap": 0.20})["action"] == "buy"              # a forecast without the two views
    assert decide(forecast=split)["action"] == "buy"                            # off by default


def test_the_view_gap_cap_is_off_by_default_clamped_and_has_a_preset():
    assert strategy.normalize({})["max_view_gap"] == 1.0
    assert strategy.normalize({"max_view_gap": -3})["max_view_gap"] == 0.01
    by_id = {p["id"]: p["config"] for p in strategy.PRESETS}
    assert by_id["view-gap"] == {"max_view_gap": 0.20}


# news ----------------------------------------------------------------------------------------------
def test_a_news_shift_moves_the_models_probability_before_the_edge():
    d = decide(news_shift=-0.08)                       # 0.70 -> 0.62: edge 0.62-0.60-0.0168 = 0.0032
    assert (d["action"], d["reason"]) == ("skip", "no_edge") and d["edge"] == pytest.approx(0.0032)
    d = decide(forecast=forecast(p_a=0.62), news_shift=0.08)
    # 0.62 -> 0.70 bets as an unshifted 0.70 would; the bet records the model's own p and the shifted one
    assert (d["action"], d["contracts"]) == ("buy", 83) and d["edge"] == pytest.approx(0.0832)
    assert d["p"] == pytest.approx(0.62) and d["p_news"] == pytest.approx(0.70)


def test_a_news_shift_can_move_the_bet_to_the_other_player():
    d = decide(forecast=forecast(p_a=0.45), news_shift=-0.15)      # Baker 0.55 -> 0.70 at 42c
    assert (d["action"], d["side"], d["price_cents"]) == ("buy", "b", 42)
    assert d["p"] == pytest.approx(0.55) and d["p_news"] == pytest.approx(0.70)
    assert d["edge"] == pytest.approx(0.70 - 0.42 - 0.07 * 0.42 * 0.58)


def test_a_news_shift_comes_before_the_market_blend_and_the_edge_cap():
    d = decide(forecast=forecast(p_a=0.72), news_shift=0.08, rules={"market_weight": 0.5})
    assert d["edge"] == pytest.approx(0.0782) and d["p"] == pytest.approx(0.72)    # as a model at 0.80
    d = decide(news_shift=0.2, rules={"max_edge": 0.15})                          # 0.90 is 28 points away
    assert (d["reason"], d["why"]) == ("outside_strategy", "edge")


def test_a_shifted_probability_stays_between_one_and_ninety_nine_percent():
    assert decide(forecast=forecast(p_a=0.95), news_shift=0.2)["p_news"] == pytest.approx(0.99)
    d = decide(forecast=forecast(p_a=0.05), quote=quote(bid=0.50, ask=0.52), news_shift=-0.2)
    assert (d["side"], d["p_news"]) == ("b", pytest.approx(0.99))


def test_without_news_the_rule_is_exactly_as_before():
    assert decide(news_shift=0.0) == decide() and "p_news" not in decide()
    d = decide(forecast=forecast(p_a=0.995))                       # never clamped without news
    assert d["p"] == 0.995 and d["edge"] == pytest.approx(0.995 - 0.60 - 0.0168)


def test_the_news_settings_are_off_by_default_and_clamped():
    rules = strategy.normalize({})
    assert (rules["news_mode"], rules["news_model"], rules["news_max_shift"]) == ("off", "", 0.08)
    odd = strategy.normalize({"news_mode": "panic", "news_model": 7, "news_max_shift": 3})
    assert (odd["news_mode"], odd["news_model"], odd["news_max_shift"]) == ("off", "", 0.2)
    set_ = strategy.normalize({"news_mode": "adjust", "news_model": "  openai/gpt-5.4-nano ", "news_max_shift": -1})
    assert (set_["news_mode"], set_["news_model"], set_["news_max_shift"]) == ("adjust", "openai/gpt-5.4-nano", 0.0)


def test_the_news_check_strategy_changes_one_thing_from_the_default():
    preset = next(p for p in strategy.PRESETS if p["id"] == "news-check")
    assert preset["name"] == "News check" and preset["config"] == {"news_mode": "adjust"}
    assert preset["about"].endswith(".") and preset["about"].count(". ") == 0      # one plain sentence
