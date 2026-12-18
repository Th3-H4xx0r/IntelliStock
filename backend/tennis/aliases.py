"""Review names the worker could not link to a player.

    python -m tennis.aliases list
    python -m tennis.aliases approve PROVIDER TOUR "NAME AS LISTED" PLAYER_KEY

Approving records that a provider's spelling means one known player. It
changes no forecast already issued.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone

from tennis import names


def approve(repo, provider: str, tour: str, raw: str, player, now: str) -> dict:
    key = names.person(raw)
    old = repo.alias(provider, tour, key) or {}
    doc = {**old, "provider": provider, "tour": tour, "key": key, "raw": raw, "player": player,
           "status": "approved", "approved_at": now}
    repo.save_alias(doc)
    return doc


def main(argv=None) -> int:
    from tennis.repository import Repository

    parser = argparse.ArgumentParser(prog="python -m tennis.aliases")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    one = sub.add_parser("approve")
    one.add_argument("provider"); one.add_argument("tour"); one.add_argument("name")
    one.add_argument("player", help="archive player number, or a tml:CODE key")
    args = parser.parse_args(argv)
    repo = Repository()
    if args.command == "list":
        for row in sorted(repo.aliases("quarantined"), key=lambda r: r["id"]):
            print(row["id"], "|", row.get("raw"), "|", row.get("reason"), "|", row.get("candidates"))
        return 0
    player = int(args.player) if args.player.isdigit() else args.player
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(approve(repo, args.provider, args.tour, args.name, player, now))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
