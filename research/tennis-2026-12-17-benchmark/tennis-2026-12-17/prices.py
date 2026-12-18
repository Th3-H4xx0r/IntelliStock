"""Fetch only historical observations, using the listed Polymarket match time."""

from collect import get, K, P, Path, json, ThreadPoolExecutor
from datetime import datetime
from collections import defaultdict
import csv, re, unicodedata


def norm(name):
    return re.sub("[^a-z]", "", unicodedata.normalize("NFKD", name).lower())


def epoch(s):
    return int(datetime.fromisoformat(s).timestamp())


def fixtures(tour):
    with open("2026" + ("_wta" if tour == "wta" else "") + ".csv") as f:
        pairs = {
            frozenset([norm(m["winner_name"]), norm(m["loser_name"])])
            for m in csv.DictReader(f)
        }
    groups = defaultdict(list)
    for tag in ["historical", ""]:
        for m in json.load(open(f"{tour}_{tag}.json")):
            groups[m["event_ticker"]].append((m, tag))
    kal = defaultdict(list)
    for g in groups.values():
        if len(g) == 2:
            kal[frozenset(norm(m["yes_sub_title"]) for m, _ in g)].append(g)
    for e in json.load(open(tour + "_events.json")):
        names = list(map(norm, json.loads(e["outcomes"])))
        pair = frozenset(names)
        if (
            pair not in pairs
            or len(pair) != 2
            or sorted(json.loads(e["outcomePrices"])) != ["0", "1"]
        ):
            continue
        start = epoch(e["gameStartTime"])
        if epoch(e["closedTime"]) < start:
            continue
        cutoff = (start // 3600 - 6) * 3600
        yield ("p", e["conditionId"], json.loads(e["clobTokenIds"])[0], cutoff)
        g = [g for g in kal[pair] if abs(epoch(g[0][0]["close_time"]) - start) < 86400]
        if len(g) == 1:
            m, tag = next(
                (a, b) for a, b in g[0] if norm(a["yes_sub_title"]) == names[0]
            )
            if epoch(m["open_time"]) < cutoff < epoch(m["close_time"]):
                yield ("h" if tag else "k", e["conditionId"], m["ticker"], cutoff)


def price(job):
    source, cid, token, end = job
    path = Path("quotes", cid + source + ".json")
    if path.exists():
        return
    if source == "p":
        data = get(P + "prices-history", tokenId=token, asOf=end).json()["data"]
    else:
        prefix = (
            "historical/" if source == "h" else "series/" + token.split("-")[0] + "/"
        )
        url = K + prefix + "markets/" + token + "/candlesticks"
        data = get(url, start_ts=end - 4 * 3600, end_ts=end, period_interval=60).json()[
            "candlesticks"
        ]
    path.write_text(json.dumps([token, end, data]))
