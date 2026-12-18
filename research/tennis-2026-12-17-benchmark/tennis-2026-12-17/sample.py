"""All matched Polymarket contracts and a deterministic 25% Kalshi subsample."""

from prices import fixtures, price, Path, ThreadPoolExecutor
import time


def selected(cid):
    return int(cid, 16) % 4 == 0


def run(jobs, spacing, workers):
    with ThreadPoolExecutor(workers) as pool:
        todo = []
        for j in jobs:
            if Path("quotes", j[1] + j[0] + ".json").exists():
                continue
            todo.append(pool.submit(price, j))
            time.sleep(spacing)
        for f in todo:
            f.result()


if __name__ == "__main__":
    Path("quotes").mkdir(exist_ok=True)
    jobs = [j for t in ("wta", "atp") for j in fixtures(t)]
    with ThreadPoolExecutor(2) as pool:
        p = pool.submit(run, [j for j in jobs if j[0] == "p"], 0.085, 5)
        k = pool.submit(
            run, [j for j in jobs if j[0] != "p" and selected(j[1])], 0.44, 2
        )
        p.result()
        k.result()
