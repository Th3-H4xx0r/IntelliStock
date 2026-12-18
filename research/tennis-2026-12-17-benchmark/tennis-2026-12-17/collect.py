"""Download public records only. Run from the data directory."""

import json, requests, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

K = "https://api.elections.kalshi.com/trade-api/v2/"
P = "https://data-api.polymarket.com/v2/"
wallets = {
    "beachboy4": "0xc2e7800b5af46e6093872b177b7a5e7f0563be51",
    "TRCM": "0x42c99f38d2b951b0dc8e8bd5371fa80c9dd19623",
}


def get(url, **params):
    for retry in range(5):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code in (400, 422):
                raise ValueError(r.text[:200])
            r.raise_for_status()
            return r
        except requests.RequestException:
            if retry == 4:
                raise
            time.sleep(2**retry)


def gather(job):
    who, kind = job
    out = Path(f"{who}_{kind.rstrip('/')}.json")
    if out.exists():
        return
    rows = []
    if kind == "matches":
        for year in range(2015, 2027):
            name = str(year) + ("_wta" if who == "wta" else "") + ".csv"
            if not Path(name).exists():
                Path(name).write_bytes(
                    get("https://stats.tennismylife.org/data/" + name).content
                )
        return
    if kind == "trades":
        url, params = P + "trades", dict(
            user=wallets[who], limit=1000, takerOnly="false"
        )
    else:
        url, params = K + kind + "markets", dict(
            series_ticker="KX" + who.upper() + "MATCH", limit=1000
        )
        if not kind:
            params["status"] = "settled"
    for i in range(300):
        d = get(url, **params).json()
        if kind == "trades":
            batch = d["data"]
            cursor = d["pagination"]["next_cursor"]
            fields = "timestamp condition_id side price size outcome outcome_index slug"
        else:
            batch = d["markets"]
            cursor = d.get("cursor")
            fields = "ticker event_ticker yes_sub_title result open_time close_time"
        rows.extend({k: m.get(k) for k in fields.split()} for m in batch)
        if i % 10 == 0:
            print(who, kind, i, len(rows), flush=True)
        if not cursor or (kind == "trades" and batch[-1]["timestamp"] < 1767225600):
            break
        params["cursor"] = cursor
    else:
        raise RuntimeError("pagination incomplete")
    out.write_text(json.dumps(rows))
    print(who, kind, "done", len(rows), flush=True)


if __name__ == "__main__":
    jobs = [
        (w, k)
        for k in ("matches", "historical/", "", "trades")
        for w in (wallets if k == "trades" else ["atp", "wta"])
    ]
    with ThreadPoolExecutor(6) as pool:
        results = [pool.submit(gather, j) for j in jobs]
        for j, r in zip(jobs, results):
            r.result()
