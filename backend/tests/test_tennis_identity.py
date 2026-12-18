"""Name folding, tournament lookup and player identity."""
import pytest

from tennis import names
from tennis.identity import Directory, Player
from tennis.tournaments import Table

DAY = 739000          # an arbitrary "today"


@pytest.mark.parametrize("raw,key", [
    ("Félix Auger-Aliassime", "felix auger aliassime"),
    ("  McCartney   KESSLER ", "mccartney kessler"),
    ("Jan-Lennard Struff", "jan lennard struff"),
    ("O'Connell, Christopher", "oconnell christopher"),
    ("Christopher O’Connell", "christopher oconnell"),
])
def test_person_names_fold(raw, key):
    assert names.person(raw) == key


@pytest.mark.parametrize("raw,key,stage", [
    ("French Open Men Singles", "french open", "main"),
    ("ATP Montreal", "atp montreal", "main"),
    ("WTA Finals, Group A", "wta finals", "main"),
    ("WTA Finals (Women)", "wta finals", "main"),
    ("China Open, Qualification", "china open", "qualifying"),
    ("US Open Juniors, Girls", "us open juniors", "excluded"),
    ("Wimbledon Men Doubles", "wimbledon men doubles", "excluded"),
    ("'s-Hertogenbosch", "s hertogenbosch", "main"),
])
def test_competition_names_fold_and_classify(raw, key, stage):
    assert names.competition(raw) == (key, stage)


ROWS = [
    ("atp", "Roland Garros", "Clay", "G", "main", 20250525),
    ("atp", "Canada Masters", "Hard", "M", "main", 20250727),
    ("atp", "Queen's Club", "Grass", "500", "main", 20250616),
    ("atp", "Tour Finals", "Hard", "F", "main", 20251109),
    ("atp", "Stockholm", "Hard", "250", "main", 20251013),
    ("atp", "Stockholm", "Carpet", "250", "main", 19990101),     # an old edition on a dead surface
    ("atp", "Blumenau CH", "Clay", "C", "aux", 20251201),
    ("wta", "Montreal", "Hard", "PM", "main", 20250727),
    ("wta", "Beijing", "Hard", "1000", "main", 20250924),
    ("wta", "US Open", "Hard", "G", "main", 20250825),
    ("wta", "BJK Cup Qualifiers", "n", "D", "main", 20250410),
]


@pytest.mark.parametrize("tour,raw,name,surface,tier", [
    ("atp", "French Open Men Singles", "Roland Garros", "Clay", "main"),
    ("atp", "ATP Montreal", "Canada Masters", "Hard", "main"),
    ("atp", "ATP London", "Queen's Club", "Grass", "main"),
    ("atp", "ATP World Tour Finals, Ivan Lendl Group", "Tour Finals", "Hard", "main"),
    ("atp", "BNP Paribas Nordic Open", "Stockholm", "Hard", "main"),
    ("atp", "Blumenau", "Blumenau CH", "Clay", "aux"),
    ("wta", "WTA Montreal", "Montreal", "Hard", "main"),
    ("wta", "China Open, Qualification", "Beijing", "Hard", "aux"),
    ("wta", "US Open WTA", "US Open", "Hard", "main"),
])
def test_tournaments_resolve_from_venue_names(tour, raw, name, surface, tier):
    t = Table(ROWS).resolve(tour, raw)
    assert (t.name, t.surface, t.tier) == (name, surface, tier)


@pytest.mark.parametrize("tour,raw", [
    ("atp", "Some New Event"), ("wta", "Billie Jean King Cup Qualifiers"),
    ("wta", "US Open Juniors, Girls"), ("wta", "Roland Garros"),
])
def test_unknown_or_unusable_tournaments_do_not_resolve(tour, raw):
    assert Table(ROWS).resolve(tour, raw) is None


def test_grand_slam_level_is_exposed_for_best_of_five():
    assert Table(ROWS).resolve("atp", "French Open Men Singles").level == "G"


PLAYERS = [
    Player("atp:1", "atp", "Carlos Alcaraz", 731000, DAY - 10),
    Player("atp:2", "atp", "Juan Martin", 720000, DAY - 30),
    Player("atp:3", "atp", "Juan Martin", 705000, DAY - 9000),      # long retired namesake
    Player("atp:4", "atp", "Alex Smith", 725000, DAY - 20),
    Player("atp:5", "atp", "Alex Smith", 726000, DAY - 40),
    Player("wta:1", "wta", "Carlos Alcaraz", None, DAY - 5),
    Player("atp:6", "atp", "Never Played", 725000, None),
]


def test_a_unique_active_name_resolves_within_its_tour():
    r = Directory(PLAYERS).resolve("atp", "Carlos ALCARAZ", DAY)
    assert (r.status, r.player.key) == ("resolved", "atp:1")


def test_a_retired_namesake_does_not_block_the_active_player():
    r = Directory(PLAYERS).resolve("atp", "Juan Martín", DAY)
    assert (r.status, r.player.key) == ("resolved", "atp:2")


def test_two_active_players_with_one_name_are_ambiguous():
    r = Directory(PLAYERS).resolve("atp", "Alex Smith", DAY)
    assert r.status == "ambiguous" and r.player is None
    assert sorted(p.key for p in r.candidates) == ["atp:4", "atp:5"]


def test_a_birth_date_can_settle_an_ambiguity_or_reject_a_match():
    d = Directory(PLAYERS)
    assert d.resolve("atp", "Alex Smith", DAY, dob_day=726010).player.key == "atp:5"
    assert d.resolve("atp", "Carlos Alcaraz", DAY, dob_day=731000 + 41).status == "unknown"
    assert d.resolve("atp", "Carlos Alcaraz", DAY, dob_day=731000 + 40).status == "resolved"


def test_family_name_first_and_split_given_names_still_resolve():
    d = Directory([Player("a", "atp", "Yibing Wu", 730000, DAY - 5),
                   Player("b", "atp", "Soon Woo Kwon", 729000, DAY - 5),
                   Player("c", "atp", "Christopher Oconnell", 728000, DAY - 5)])
    assert d.resolve("atp", "Wu Yibing", DAY).player.key == "a"
    assert d.resolve("atp", "Soonwoo Kwon", DAY).player.key == "b"
    assert d.resolve("atp", "Christopher O'Connell", DAY).player.key == "c"


def test_an_exact_name_wins_over_a_reordered_one():
    d = Directory([Player("a", "atp", "Wang Xin", 730000, DAY - 5), Player("b", "atp", "Xin Wang", 720000, DAY - 5)])
    assert d.resolve("atp", "Xin Wang", DAY).player.key == "b"


def test_duplicate_records_of_one_person_resolve_to_the_most_recent():
    d = Directory([Player(210084, "atp", "Jakub Mensik", 732000, DAY - 900),
                   Player(210150, "atp", "Jakub Mensik", 732000, DAY - 20),
                   Player(1, "wta", "Ann Dup", 733000, DAY - 300), Player(2, "wta", "Ann Dup", None, DAY - 30),
                   Player(3, "wta", "No Dates", None, DAY - 300), Player(4, "wta", "No Dates", None, DAY - 30)])
    assert d.resolve("atp", "Jakub Mensik", DAY).player.key == 210150
    assert d.resolve("wta", "Ann Dup", DAY).status == "ambiguous"      # one birth date missing: not provably one person
    assert d.resolve("wta", "No Dates", DAY).status == "ambiguous"


@pytest.mark.parametrize("raw", ["Alcaraz", "C. Alcaraz", "Nobody Here", "Never Played", ""])
def test_surnames_initials_strangers_and_the_inactive_never_resolve(raw):
    assert Directory(PLAYERS).resolve("atp", raw, DAY).status == "unknown"
