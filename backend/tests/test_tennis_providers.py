"""Venue and data readers, tested on trimmed copies of real responses."""
import copy
import json
from pathlib import Path

import pytest

from tennis.providers import ProviderError, http, iso
from tennis.providers import espn, kalshi, polymarket, tml, wta

FX = Path(__file__).parent / "fixtures" / "tennis"
NOW = "2026-12-18T01:00:00Z"


def load(name):
    return json.loads((FX / f"{name}.json").read_text())


def pm(group):
    return polymarket.parse_events(load("polymarket_events")[group], "atp", NOW)


def test_timestamps_normalise_to_utc_z():
    assert iso("2026-12-17 17:20:00+00") == "2026-12-17T17:20:00Z"
    assert iso("2026-12-17T19:20:00+02:00") == "2026-12-17T17:20:00Z"
    assert iso("2026-12-13T17:41:40.480587Z") == "2026-12-13T17:41:40Z"
    assert iso(None) is None and iso("garbage") is None


def test_polymarket_closed_market_names_the_winner():
    first, second = pm("atp_closed")
    assert first.names == ("Franco Ribero", "Eduardo Ribeiro")
    assert (first.state, first.winner, first.void) == ("closed", 1, False)
    assert (second.state, second.winner) == ("closed", 0)
    assert first.start == "2026-12-17T17:20:00Z"
    assert first.competition == "Blumenau" and first.venue == "polymarket"
    assert first.event_key == "1574027" and first.tour == "atp"


def test_polymarket_only_the_moneyline_market_is_read():
    assert len(pm("atp_closed")) == 2          # each event also carries a set-winner market
    assert all(len(l.contracts) == 2 for l in pm("atp_closed"))


def test_polymarket_open_market_carries_the_book_for_the_first_name():
    listing = pm("atp_open")[-1]
    assert listing.names == ("Robert Strombachs", "James Kent Trotter")
    assert (listing.state, listing.winner) == ("open", None)
    assert (listing.bid, listing.ask) == (0.43, 0.44)
    assert listing.observed_at == NOW


def test_polymarket_ended_but_unresolved_event_is_live_not_open():
    events = copy.deepcopy(load("polymarket_events")["atp_open"][:1])
    events[0]["markets"][0]["closed"] = False
    (listing,) = polymarket.parse_events(events, "atp", NOW)
    assert (listing.state, listing.winner) == ("live", None)


def test_polymarket_split_resolution_is_void():
    events = copy.deepcopy(load("polymarket_events")["atp_closed"][:1])
    events[0]["markets"][0]["outcomePrices"] = '["0.5", "0.5"]'
    (listing,) = polymarket.parse_events(events, "atp", NOW)
    assert (listing.state, listing.winner, listing.void) == ("closed", None, True)


@pytest.mark.parametrize("outcomes", ['["A One/B Two", "C Three/D Four"]', '["Yes", "No"]', '["Only One"]', "not json"])
def test_polymarket_doubles_and_malformed_markets_are_dropped(outcomes):
    events = copy.deepcopy(load("polymarket_events")["atp_closed"][:1])
    events[0]["markets"][0]["outcomes"] = outcomes
    assert polymarket.parse_events(events, "atp", NOW) == []


def k(events=None, milestones=None):
    return kalshi.parse_events(
        events or load("kalshi_events"), milestones or load("kalshi_milestones"), "atp", NOW)


def test_kalshi_start_comes_from_the_milestone_not_the_expiry_estimate():
    listing = {l.event_key: l for l in k()}["KXATPMATCH-26DEC13LANBLA"]
    assert listing.start == "2026-12-13T16:05:00Z"          # occurrence_datetime says 19:00
    assert listing.best_of == 5 and listing.round == "Final"
    assert listing.competition == "Next Gen ATP Finals Men Singles"


def test_kalshi_settled_market_names_the_winner_whatever_the_market_order():
    payload = load("kalshi_events")
    flipped = copy.deepcopy(payload)
    for event in flipped["events"]:
        event["markets"].reverse()
    for a, b in zip(k(payload), k(flipped)):
        assert a == b
    by_key = {l.event_key: l for l in k()}
    kum = by_key["KXATPMATCH-26DEC12KUMBLA"]
    assert kum.names[kum.winner] == "Darwin Blanch" and kum.state == "closed"


def test_kalshi_scalar_result_is_void():
    payload = copy.deepcopy(load("kalshi_events"))
    for market in payload["events"][0]["markets"]:
        market["result"] = "scalar"
    listing = k(payload)[0]
    assert (listing.winner, listing.void, listing.state) == (None, True, "closed")


def test_kalshi_empty_book_has_no_bid_or_ask_and_a_real_book_does():
    payload = copy.deepcopy(load("kalshi_events"))
    for market in payload["events"][0]["markets"]:
        market.update(status="active", result="")
    listing = k(payload)[0]
    assert (listing.state, listing.bid, listing.ask) == ("open", None, None)
    first = sorted(payload["events"][0]["markets"], key=lambda m: m["ticker"])[0]
    first.update(yes_bid_dollars="0.6100", yes_ask_dollars="0.6300", last_price_dollars="0.6200")
    listing = k(payload)[0]
    assert listing.names[0] == first["yes_sub_title"]
    assert (listing.bid, listing.ask, listing.last) == (0.61, 0.63, 0.62)


def test_kalshi_event_without_a_milestone_has_no_start():
    listing = k(milestones={"milestones": []})[0]
    assert listing.start is None and listing.best_of is None


def test_kalshi_event_with_other_than_two_markets_is_dropped():
    payload = copy.deepcopy(load("kalshi_events"))
    payload["events"][0]["markets"].pop()
    assert len(k(payload)) == 2


def test_espn_rankings_parse_to_date_and_rows():
    as_of, rows = espn.parse_rankings(load("espn_rankings"))
    assert as_of == "2026-12-10"
    assert rows[0] == ("2375", "Alexander Zverev", 1) and len(rows) == 6


def test_espn_duplicate_ranks_or_players_are_rejected():
    payload = load("espn_rankings")
    payload["rankings"][0]["ranks"][1]["athlete"]["id"] = payload["rankings"][0]["ranks"][0]["athlete"]["id"]
    with pytest.raises(ProviderError):
        espn.parse_rankings(payload)


def test_tml_file_listing_selects_years_and_classifies():
    listing = {"files": [
        {"name": "2025.csv", "url": "https://x/data/2025.csv", "mtime": "m1"},
        {"name": "2026.csv", "url": "https://x/data/2026.csv", "mtime": "m2"},
        {"name": "2026_wta.csv", "url": "https://x/data/2026_wta.csv", "mtime": "m3"},
        {"name": "2026_challenger.csv", "url": "https://x/data/2026_challenger.csv", "mtime": "m4"},
        {"name": "2026_doubles.csv", "url": "https://x/data/2026_doubles.csv", "mtime": "m5"},
        {"name": "players.csv", "url": "https://x/data/players.csv", "mtime": "m6"},
    ]}
    got = tml.files(listing, 2026)
    assert [(f.name, f.tour, f.tier, f.year) for f in got] == [
        ("2026.csv", "atp", "main", 2026),
        ("2026_challenger.csv", "atp", "aux", 2026),
        ("2026_wta.csv", "wta", "main", 2026),
    ]


def test_tml_frame_keeps_names_ages_and_the_archive_columns(tmp_path):
    header = ("tourney_id,tourney_name,surface,draw_size,tourney_level,indoor,tourney_date,match_num,"
              "winner_id,winner_name,winner_age,winner_rank,loser_id,loser_name,loser_age,loser_rank,"
              "score,best_of,round,minutes,"
              + ",".join(s + f for s in ("w_", "l_") for f in
                         ("ace", "df", "svpt", "1stIn", "1stWon", "2ndWon", "SvGms", "bpSaved", "bpFaced")))
    row = "2026-1,United Cup,Hard,18,A,O,20260102,1,B0BI,Sebastian Baez,25.0,43,MU94,Jaume Munar,28.6,38,6-4 6-4,3,RR,103," + ",".join(["1"] * 18)
    path = tmp_path / "2026.csv"
    path.write_text(header + "\n" + row + "\n")
    frame = tml.frame(path, "main")
    assert frame.iloc[0].winner_id == "B0BI" and frame.iloc[0].tier == "main"
    assert frame.iloc[0].winner_name == "Sebastian Baez" and frame.iloc[0].loser_age == 28.6
    assert (frame.iloc[0].winner_rank, frame.iloc[0].loser_rank) == (43, 38)     # each player's rank that week
    assert "draw_size" not in frame.columns


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_get_json_retries_then_succeeds(monkeypatch):
    calls = []
    replies = [FakeResponse(503, {}), FakeResponse(200, {"ok": 1})]

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, params))
        return replies[len(calls) - 1]

    monkeypatch.setattr(http.requests, "get", fake_get)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.get_json("https://x/y", {"a": 1}) == {"ok": 1}
    assert len(calls) == 2


@pytest.mark.parametrize("reply", [FakeResponse(500, {}), FakeResponse(200, ValueError("not json")), FakeResponse(404, {})])
def test_get_json_raises_provider_error_when_attempts_run_out(monkeypatch, reply):
    calls = []
    monkeypatch.setattr(http.requests, "get", lambda *a, **k: calls.append(1) or reply)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    with pytest.raises(ProviderError):
        http.get_json("https://x/y", attempts=3)
    assert len(calls) == (1 if reply.status_code == 404 else 3)       # a 404 is not retried


def test_wta_ranking_pages_parse_to_date_and_rows():
    row = lambda i, name, rank: {"player": {"id": i, "fullName": name}, "ranking": rank,      # noqa: E731
                                 "rankedAt": "2026-12-07T00:00:00Z"}
    pages = [[row(324166, "Elena Rybakina", 1)], [row(9, "Wendy Wide", 301)]]
    assert wta.parse(pages) == ("2026-12-07", [("324166", "Elena Rybakina", 1), ("9", "Wendy Wide", 301)])
    with pytest.raises(ProviderError):
        wta.parse([[]])
    with pytest.raises(ProviderError):
        wta.parse([[row(1, "A", 1), row(1, "A", 2)]])
    with pytest.raises(ProviderError):
        wta.parse([[{"player": {}, "ranking": 1}]])


def test_tml_frame_keeps_the_rank_columns_when_the_file_has_them(tmp_path):
    import pandas as pd
    from tennis.archive import COLUMNS
    cols = COLUMNS + tml.EXTRA
    pd.DataFrame([[1] * len(cols)], columns=cols).to_csv(tmp_path / "2026.csv", index=False)
    assert "winner_rank" not in tml.frame(tmp_path / "2026.csv", "main").columns          # an older file
    pd.DataFrame([[1] * (len(cols) + 2)], columns=cols + tml.RANKS).to_csv(tmp_path / "2026.csv", index=False)
    assert list(tml.frame(tmp_path / "2026.csv", "main")[tml.RANKS].iloc[0]) == [1, 1]


def test_this_weeks_tournaments_give_a_new_event_its_surface(tmp_path):
    from tennis import data, tournaments
    (tmp_path / "challenger_ongoing_tourneys.csv").write_text(
        "tourney_name,surface,tourney_level,tourney_date,winner_name\nGuanzate,Hard,C,20261214,X\n")
    (tmp_path / "wta_ongoing_tourneys.csv").write_text("")
    frames = data.ongoing_frames(tmp_path, "atp")
    assert [(tour, tier) for tour, tier, _ in frames] == [("atp", "aux")]
    found = tournaments.from_history(frames).resolve("atp", "Guanzate")
    assert (found.surface, found.tier) == ("Hard", "aux")
    assert data.ongoing_frames(tmp_path, "wta") == [] and data.ongoing_frames(None, "atp") == []
    listing = {"files": [{"name": "ongoing_tourneys.csv", "url": "https://stats.tennismylife.org/data/ongoing_tourneys.csv"},
                         {"name": "2026.csv", "url": "https://stats.tennismylife.org/data/2026.csv"}]}
    assert [f.name for f in tml.ongoing(listing)] == ["ongoing_tourneys.csv"]


def test_kalshi_reads_the_challenger_series_and_names_their_tournament(monkeypatch):
    asked = []
    monkeypatch.setattr(kalshi, "_pages", lambda path, params, key: asked.append(params["series_ticker"]) or [])
    kalshi.fetch("atp", "2026-12-18T06:00:00Z", {})
    kalshi.fetch("wta", "2026-12-18T06:00:00Z", {})
    assert asked == ["KXATPMATCH", "KXATPCHALLENGERMATCH", "KXWTAMATCH", "KXWTACHALLENGERMATCH"]
    ticker = "KXATPCHALLENGERMATCH-26DEC18DEBDEC"
    event = {"event_ticker": ticker, "product_metadata": {"competition": "ATP Challenger"}, "markets": [
        {"ticker": ticker + "-DEB", "yes_sub_title": "Gabriel Debru", "status": "active",
         "yes_bid_dollars": "0.5600", "yes_ask_dollars": "0.5700"},
        {"ticker": ticker + "-DEC", "yes_sub_title": "Alec Deckers", "status": "active"}]}
    milestones = {"milestones": [{"related_event_tickers": [ticker], "start_date": "2026-12-18T09:00:00Z",
                                  "details": {"best_of": "3", "tournament_name": "ATP Challenger Guanzate"}}]}
    got = kalshi.parse_events({"events": [event]}, milestones, "atp", "2026-12-18T06:00:00Z")[0]
    assert (got.competition, got.start, got.ask) == ("Guanzate", "2026-12-18T09:00:00Z", 0.57)
    event["product_metadata"] = {"competition": "Qatar Open"}
    assert kalshi.parse_events({"events": [event]}, milestones, "atp", "x")[0].competition == "Qatar Open"
