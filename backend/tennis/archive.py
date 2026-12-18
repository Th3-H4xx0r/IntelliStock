"""Loader for the pinned Tennis Abstract archive (1991-2025 ATP and WTA singles).

Data by Jeff Sackmann / Tennis Abstract, CC BY-NC-SA 4.0, read from a pinned
mirror. Noncommercial use only. Files are never committed; verify() checks
them against the manifest that is.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

import numpy as np
import pandas as pd

from tennis.history import FIELDS, ORDER, ordinal, valid_result

REVISION = "83733587353df8a41f2fd4f516147d5aa83f5a8d"
MIRROR = "micahp/tennis-point-by-point-archive"
MANIFEST = Path(__file__).with_name("archive_inputs.sha256")
AUX = {"atp": "qual_chall_", "wta": "qual_itf_"}
COLUMNS = [
    "tourney_date", "tourney_id", "winner_id", "loser_id", "round", "score",
    "surface", "best_of", "minutes",
] + [side + f for side in ("w_", "l_") for f in FIELDS]


def fixtures(raw_dir, tour: str, start: int = 1991, end: int = 2025):
    """Neutral fixtures with outcomes held apart.

    Returns (meta, labels, totals, flow). A is the lower player ID. labels is 1
    when A won, 0 when B won and -1 when the score is not a standard completed
    match. The schedule is not filtered on whether a match can be graded.
    """
    raw_dir = Path(raw_dir)
    pieces = []
    for year in range(start, end + 1):
        for tag in ("", AUX[tour]):
            m = pd.read_csv(raw_dir / f"{tour}_matches_{tag}{year}.csv", usecols=COLUMNS)
            m["tier"] = "aux" if tag else "main"
            pieces.append(m)
    d = pd.concat(pieces, ignore_index=True)
    flow = {"source": len(d)}
    d["surface"] = d.surface.str.title()
    d = d[
        d.surface.isin(["Hard", "Grass", "Clay"])
        & d.best_of.isin([3, 5])
        & (d.winner_id > 0)
        & (d.loser_id > 0)
        & (d.winner_id != d.loser_id)
    ].copy()
    flow["metadata_ok"] = len(d)
    d["day"] = d.tourney_date.map({v: ordinal(v) for v in d.tourney_date.unique()})
    d["a"] = np.minimum(d.winner_id, d.loser_id)
    d["b"] = np.maximum(d.winner_id, d.loser_id)
    d = d.drop_duplicates(["day", "a", "b"], keep=False).copy()
    flow["unique"] = len(d)
    d["stage"] = d["round"].map({k: i for i, k in enumerate(ORDER)}).fillna(-1)
    d = d.sort_values(["day", "stage", "a", "b"]).reset_index(drop=True)
    eligible = np.fromiter(
        (valid_result(s, n) for s, n in zip(d.score, d.best_of)), bool, len(d))
    flow["complete"] = int(eligible.sum())
    labels = np.where(eligible, (d.winner_id == d.a).astype(int), -1).astype("int8")
    totals = d[["minutes"] + COLUMNS[9:]].to_numpy(dtype=float)
    meta = d[["day", "a", "b", "surface", "best_of", "tier", "tourney_id", "round"]].copy()
    return meta, labels, totals, flow


def birthdates(raw_dir, tour: str) -> dict[int, int]:
    d = pd.read_csv(Path(raw_dir) / f"{tour}_players.csv", usecols=["player_id", "dob"], dtype=str)
    days = pd.to_datetime(d.dob, format="%Y%m%d", errors="coerce")
    return {int(i): day.toordinal() for i, day in zip(d.player_id, days) if pd.notna(day)}


def rankings(raw_dir, tour: str, until: int):
    """Yield (day, {player: rank}) for each release dated on or before until.

    A player listed twice in one release is dropped from it; nothing is backfilled.
    """
    pages = []
    for decade in ("90s", "00s", "10s", "20s"):
        r = pd.read_csv(
            Path(raw_dir) / f"{tour}_rankings_{decade}.csv",
            usecols=["ranking_date", "player", "rank"])
        r["day"] = r.ranking_date.map({k: ordinal(k) for k in r.ranking_date.unique()})
        pages.append(r[r.day <= until])
    data = pd.concat(pages, ignore_index=True).drop_duplicates()
    data = data.drop_duplicates(["day", "player"], keep=False).sort_values("day")
    for day, rows in data.groupby("day", sort=True):
        yield int(day), dict(zip(rows.player.astype(int), rows["rank"].astype(int)))


def verify(raw_dir, manifest_path=MANIFEST) -> None:
    """Raise ValueError naming the first file that is missing or differs from the manifest."""
    raw_dir = Path(raw_dir)
    for line in Path(manifest_path).read_text().splitlines():
        if not line.strip():
            continue
        digest, name = line.split()
        file = raw_dir / Path(name).name
        if not file.exists() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError(f"archive file missing or changed: {file.name}")


def download(raw_dir) -> None:
    """Fetch the pinned files, checking each against its Git blob ID. GET only."""
    import requests

    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    r = requests.get(
        f"https://api.github.com/repos/{MIRROR}/git/trees/{REVISION}?recursive=1", timeout=60)
    r.raise_for_status()
    tree = r.json()
    if tree["sha"] != REVISION or tree["truncated"]:
        raise ValueError("unexpected archive tree")
    blobs = {f["path"]: f["sha"] for f in tree["tree"]}
    names = []
    for tour, aux in AUX.items():
        names += [f"{tour}/{tour}_rankings_{d}.csv" for d in ("90s", "00s", "10s", "20s")]
        names += [f"{tour}/{tour}_players.csv"]
        names += [f"{tour}/{tour}_matches_{tag}{y}.csv" for y in range(1991, 2026) for tag in ("", aux)]
    for name in names:
        file = raw_dir / Path(name).name
        for attempt in range(5):
            try:
                if file.exists():
                    content = file.read_bytes()
                else:
                    got = requests.get(
                        f"https://raw.githubusercontent.com/{MIRROR}/{REVISION}/{name}", timeout=60)
                    got.raise_for_status()
                    content = got.content
                blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
                if blob != blobs[name]:
                    raise ValueError(f"blob mismatch for {name}")
                file.write_bytes(content)
                break
            except (requests.RequestException, ValueError):
                if attempt == 4:
                    raise
                time.sleep(2**attempt)
