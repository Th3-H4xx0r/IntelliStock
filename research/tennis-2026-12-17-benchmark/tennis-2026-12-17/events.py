from collect import get, json, Path, ThreadPoolExecutor


def events(w):
    url = "https://gamma-api.polymarket.com/events/keyset"
    p = dict(
        series_slug=w,
        closed="true",
        limit=100,
        start_date_min="2026-05-01T00:00:00Z",
        start_date_max="2026-12-15T00:00:00Z",
    )
    rows = []
    while True:
        d = get(url, **p).json()
        for e in d["events"]:
            for m in e["markets"]:
                if m.get("sportsMarketType") == "moneyline" and m.get("gameStartTime"):
                    rows.append(
                        {
                            k: m.get(k)
                            for k in "slug conditionId gameStartTime clobTokenIds outcomes outcomePrices closedTime".split()
                        }
                    )
        print(w, len(rows), rows[-1]["slug"], flush=True)
        Path(w + "_events.json").write_text(json.dumps(rows))
        if not d.get("next_cursor"):
            break
        p["after_cursor"] = d["next_cursor"]


with ThreadPoolExecutor(2) as pool:
    list(pool.map(events, ["atp", "wta"]))
