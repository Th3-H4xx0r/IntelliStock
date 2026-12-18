"""Archive loader: filtering, labels and manifest verification on tiny files."""
import hashlib

import numpy as np
import pytest

from tennis import archive
from tennis.history import FIELDS, ordinal

HEAD = ["tourney_date", "tourney_id", "winner_id", "loser_id", "round", "score",
        "surface", "best_of", "minutes"] + [s + f for s in ("w_", "l_") for f in FIELDS]
BOX = "60,40,30,10,5,2,3,4,70,42,25,12,3,4,5,9"


def _write(path, rows):
    path.write_text(",".join(HEAD) + "\n" + "".join(r + "," + BOX + "\n" for r in rows))


@pytest.fixture
def raw(tmp_path):
    _write(tmp_path / "atp_matches_2000.csv", [
        "20000110,2000-2,5,3,R32,6-4 6-4,Hard,3,90",        # completed: B (5) beat A (3)
        "20000103,2000-1,4,9,F,6-4 2-1 RET,Clay,3,40",      # retirement: ungraded
        "20000103,2000-1,4,8,SF,6-1 6-1,Carpet,3,50",       # unsupported surface
        "20000103,2000-1,1,2,R32,6-1 6-1,Hard,3,50",        # same pair, same day, twice
        "20000103,2000-1,2,1,R16,6-1 6-1,Hard,3,50",
    ])
    _write(tmp_path / "atp_matches_qual_chall_2000.csv", [
        "20000103,2000-9,6,7,Q1,7-6(3) 6-7(5) 6-3,grass,3,120",
    ])
    (tmp_path / "atp_players.csv").write_text(
        "player_id,name_first,name_last,hand,dob,ioc\n3,A,B,R,19750301,USA\n5,C,D,R,,ESP\n")
    for dec in ("90s", "00s", "10s", "20s"):
        (tmp_path / f"atp_rankings_{dec}.csv").write_text("ranking_date,rank,player,points\n")
    (tmp_path / "atp_rankings_00s.csv").write_text(
        "ranking_date,rank,player,points\n"
        "20000103,1,3,100\n20000103,2,5,90\n"
        "20000110,1,5,100\n20000110,2,3,90\n20000110,3,3,80\n"      # player 3 listed twice
        "20000117,1,3,100\n")
    return tmp_path


def test_fixtures_filter_label_and_order(raw):
    meta, labels, totals, flow = archive.fixtures(raw, "atp", start=2000, end=2000)
    assert flow == {"source": 6, "metadata_ok": 5, "unique": 3, "complete": 2}
    assert list(zip(meta.day, meta.a, meta.b, meta.tier, meta.surface)) == [
        (ordinal(20000103), 6, 7, "aux", "Grass"),     # Q1 sorts before F on the same day
        (ordinal(20000103), 4, 9, "main", "Clay"),
        (ordinal(20000110), 3, 5, "main", "Hard"),
    ]
    assert labels.tolist() == [1, -1, 0]
    assert totals.shape == (3, 17) and totals[2, 0] == 90 and totals[2, 1] == 60


def test_birthdates_skip_missing_values(raw):
    assert archive.birthdates(raw, "atp") == {3: ordinal(19750301)}


def test_rankings_drop_ambiguous_players_and_respect_the_cutoff(raw):
    got = list(archive.rankings(raw, "atp", until=ordinal(20000110)))
    assert got == [(ordinal(20000103), {3: 1, 5: 2}), (ordinal(20000110), {5: 1})]


def test_verify_detects_a_changed_file(raw, tmp_path):
    name = "atp_players.csv"
    digest = hashlib.sha256((raw / name).read_bytes()).hexdigest()
    manifest = tmp_path / "inputs.sha256"
    manifest.write_text(f"{digest}  raw/{name}\n")
    archive.verify(raw, manifest)
    (raw / name).write_text("tampered")
    with pytest.raises(ValueError, match=name):
        archive.verify(raw, manifest)


def test_verify_detects_a_missing_file(raw, tmp_path):
    manifest = tmp_path / "inputs.sha256"
    manifest.write_text("00  raw/absent.csv\n")
    with pytest.raises(ValueError, match="absent.csv"):
        archive.verify(raw, manifest)


def test_replay_always_verifies_the_archive_against_the_packaged_manifest(raw, tmp_path):
    from tennis import replay
    with pytest.raises(ValueError, match="missing or changed"):
        replay.main(["--raw", str(raw), "--out", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_the_packaged_manifest_is_the_benchmarks():
    from pathlib import Path
    research = Path(__file__).resolve().parents[2] / "research" / "tennis-2026-12-17-benchmark" / "inputs.sha256"
    assert archive.MANIFEST.read_text() == research.read_text()


def test_download_fetches_every_file_the_manifest_checks(tmp_path, monkeypatch):
    # verify() reads the manifest, so download() must fetch exactly those files
    import requests

    wanted = sorted(line.split()[1].split("/")[-1]
                    for line in archive.MANIFEST.read_text().splitlines() if line.strip())
    body = b"x"
    blob = hashlib.sha1(b"blob 1\0" + body).hexdigest()

    class Reply:
        content = body

        def __init__(self, payload=None):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def get(url, timeout):
        if "git/trees" in url:
            tree = [{"path": f"{n[:3]}/{n}", "sha": blob} for n in wanted]
            return Reply({"sha": archive.REVISION, "truncated": False, "tree": tree})
        return Reply()

    monkeypatch.setattr(requests, "get", get)
    archive.download(tmp_path)
    assert sorted(f.name for f in tmp_path.iterdir()) == wanted
