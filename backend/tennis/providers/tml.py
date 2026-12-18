"""TennisMyLife season files: completed matches with serve statistics.

Same columns as the Tennis Abstract archive. ATP files identify players by
ATP's alphanumeric codes and WTA files by the archive's numbers, so ids are
read as text and matched to the archive by name and age elsewhere. The feed's
own rank columns are dropped: rankings come from dated snapshots only.
Noncommercial data; files are downloaded to a local directory, never committed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

from tennis.archive import COLUMNS
from tennis.providers import ProviderError
from tennis.providers.http import HEADERS, get_json

LISTING = "https://stats.tennismylife.org/api/data-files"
EXTRA = ["tourney_name", "tourney_level", "winner_name", "loser_name", "winner_age", "loser_age"]
_NAME = re.compile(r"^(\d{4})(_wta)?(_challenger|_qual|_qualifying|_itf|_125)?\.csv$")


@dataclass(frozen=True)
class SeasonFile:
    name: str
    url: str
    tour: str
    tier: str
    year: int
    mtime: str


def files(listing, min_year: int) -> list:
    out = []
    for entry in (listing or {}).get("files") or []:
        match = _NAME.match(str(entry.get("name")))
        if not match or int(match.group(1)) < min_year:
            continue
        out.append(SeasonFile(
            entry["name"], entry["url"], "wta" if match.group(2) else "atp",
            "aux" if match.group(3) else "main", int(match.group(1)), str(entry.get("mtime"))))
    return sorted(out, key=lambda f: (f.tour, f.year, f.tier != "main", f.name))


def frame(path, tier: str):
    d = pd.read_csv(path, usecols=COLUMNS + EXTRA, dtype={"winner_id": str, "loser_id": str})
    d["tier"] = tier
    return d


def listing():
    return get_json(LISTING)


def download(season_file: SeasonFile, directory) -> Path:
    """GET one season file into directory and return its path."""
    if not season_file.url.startswith("https://stats.tennismylife.org/"):
        raise ProviderError(f"unexpected file host: {season_file.url}")
    target = Path(directory) / season_file.name
    try:
        response = requests.get(season_file.url, timeout=60, headers=HEADERS)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ProviderError(f"{season_file.url}: {type(exc).__name__}") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(response.content)
    return target
