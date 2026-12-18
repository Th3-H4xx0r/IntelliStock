"""Folding of player and tournament names from different providers."""
from __future__ import annotations

import re
import unicodedata

_SUFFIXES = (" men singles", " women singles", " women", " men", " wta", " atp")
_EXCLUDED = ("junior", "doubles", "boys", "girls", "wheelchair", "legends", "mixed")


def person(raw) -> str:
    """Lowercase ASCII with punctuation as spaces. Never reorders or abbreviates."""
    text = str(raw or "").replace("'", "").replace("\u2019", "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def loose(raw) -> str:
    """The folded name with its words sorted and joined: survives family-name-first
    order and a given name written as one word or two."""
    return "".join(sorted(person(raw).split()))


def competition(raw) -> tuple[str, str]:
    """(key, stage) for a venue's tournament name.

    stage is main, qualifying, or excluded (juniors, doubles and the like).
    A group or stage after a comma is dropped; a trailing draw label is cut.
    """
    whole = person(raw)
    if any(word in whole for word in _EXCLUDED):
        return whole.replace(" girls", "").replace(" boys", "").strip(), "excluded"
    head, _, tail = str(raw or "").partition(",")
    key = person(head)
    for suffix in _SUFFIXES:
        if key.endswith(suffix):
            key = key[: -len(suffix)]
            break
    return key, "qualifying" if "qualif" in person(tail) else "main"
