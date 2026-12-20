"""A tennis strategy: the settings one instance bets by.

Stored on the instance as tennis_config. Every value is clamped here, so a
hand-edited row cannot stake more than a quarter of the bankroll on a match.
"""
from __future__ import annotations

TOURS = ("atp", "wta")
SIDES = ("any", "favorite", "underdog")
NEWS_MODES = ("off", "adjust")

DEFAULTS = {
    "bankroll_dollars": 1000.0,   # paper money the instance starts with
    "min_edge": 0.04,             # model probability minus price minus fee
    "kelly_fraction": 0.25,       # share of the Kelly stake
    "max_stake_frac": 0.05,       # most of the bankroll on one match
    "min_price_cents": 1,
    "max_price_cents": 99,
    "side": "any",                # any, or only the model's favourite / underdog
    "min_confidence": 0.5,        # how sure the model must be of its pick
    "market_weight": 0.0,         # share of the market's own price mixed into the model before the edge
    "max_edge": 1.0,              # stand aside when the model alone is further than this from the price
    "max_view_gap": 1.0,          # stand aside when the model's rating view and ranking view differ by more than this
    "news_mode": "off",           # "adjust": an LLM reads both players' recent news and moves the model's probability
    "news_model": "",             # a saved model (Settings > Models) by name, id or model id; blank: the server's default
    "news_max_shift": 0.08,       # the most the news can move the model's probability
    "tours": ["atp", "wta"],
}

PRESETS = [
    {"id": "edge-quarter-kelly", "name": "Edge, quarter Kelly",
     "about": "Bet whenever the model beats the price by 4 points after fees. Stake a quarter of Kelly, 5% at most.",
     "config": {}},
    {"id": "favourites", "name": "Favourites only",
     "about": "Only back the player the model favours, and only when it is at least 65% sure.",
     "config": {"side": "favorite", "min_confidence": 0.65}},
    {"id": "underdog-value", "name": "Underdog value",
     "about": "Only back the model's underdog, needing a 6-point edge. Smaller stakes: an eighth of Kelly.",
     "config": {"side": "underdog", "min_edge": 0.06, "kelly_fraction": 0.125}},
    {"id": "wide-net", "name": "Wide net",
     "about": "A lower bar: bet on a 2-point edge. More bets, thinner margin.",
     "config": {"min_edge": 0.02}},
    {"id": "market-blend", "name": "Half model, half market",
     "about": "Average the model with Kalshi's price before measuring the edge, so only large disagreements become bets.",
     "config": {"market_weight": 0.5}},
    {"id": "edge-cap", "name": "Edge cap",
     "about": "The default, but stand aside when the model is more than 15 points from the price: a gap that big is more often a model error.",
     "config": {"max_edge": 0.15}},
    {"id": "market-blend-edge-cap", "name": "Half market, with edge cap",
     "about": "Both cautions together: average with Kalshi's price, and skip gaps over 15 points.",
     "config": {"market_weight": 0.5, "max_edge": 0.15}},
    {"id": "view-gap", "name": "Views must agree",
     "about": "The default, but stand aside when the model's rating view and its ranking view of the match are more than 20 points apart: that usually means a player's match history is thin or out of date.",
     "config": {"max_view_gap": 0.20}},
    {"id": "news-check", "name": "News check",
     "about": "The default, plus a news check: an LLM reads each player's headlines from the last week and lowers the chances of a player who is injured, ill or worn out.",
     "config": {"news_mode": "adjust"}},
    {"id": "half-kelly", "name": "Aggressive, half Kelly",
     "about": "The same 4-point bar with twice the stake: half Kelly, 10% at most.",
     "config": {"kelly_fraction": 0.5, "max_stake_frac": 0.10}},
]


def _number(raw, key, lo, hi):
    try:
        value = float(raw.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        value = float(DEFAULTS[key])
    if value != value:                                   # NaN
        value = float(DEFAULTS[key])
    return min(hi, max(lo, value))


def normalize(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    bankroll = _number(raw, "bankroll_dollars", -1e12, 1e7)
    wanted = raw.get("tours")
    wanted = [wanted] if isinstance(wanted, str) else wanted if isinstance(wanted, (list, tuple)) else TOURS
    tours = [t for t in TOURS if t in wanted]
    low = int(_number(raw, "min_price_cents", 1, 99))
    return {
        "bankroll_dollars": bankroll if bankroll > 0 else DEFAULTS["bankroll_dollars"],
        "min_edge": _number(raw, "min_edge", 0.0, 0.5),
        "kelly_fraction": _number(raw, "kelly_fraction", 0.0, 1.0),
        "max_stake_frac": _number(raw, "max_stake_frac", 0.001, 0.25),
        "min_price_cents": low,
        "max_price_cents": max(low, int(_number(raw, "max_price_cents", 1, 99))),
        "side": raw.get("side") if raw.get("side") in SIDES else "any",
        "min_confidence": _number(raw, "min_confidence", 0.5, 1.0),
        "market_weight": _number(raw, "market_weight", 0.0, 0.9),
        "max_edge": _number(raw, "max_edge", 0.01, 1.0),
        "max_view_gap": _number(raw, "max_view_gap", 0.01, 1.0),
        "news_mode": raw.get("news_mode") if raw.get("news_mode") in NEWS_MODES else "off",
        "news_model": raw["news_model"].strip()[:200] if isinstance(raw.get("news_model"), str) else "",
        "news_max_shift": _number(raw, "news_max_shift", 0.0, 0.2),
        "tours": tours or list(TOURS),
    }
