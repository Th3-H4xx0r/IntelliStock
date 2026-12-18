"""Fetch only pinned historical CSVs and verify each Git blob ID."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
from pathlib import Path
import json, time, requests

REV = "83733587353df8a41f2fd4f516147d5aa83f5a8d"
ROOT = "micahp/tennis-point-by-point-archive"
RAW = Path("raw")


def fetch(item):
    name, blob = item
    file = RAW / Path(name).name
    for i in range(5):
        try:
            if file.exists():
                content = file.read_bytes()
            else:
                r = requests.get(
                    f"https://raw.githubusercontent.com/{ROOT}/{REV}/{name}", timeout=60
                )
                r.raise_for_status()
                content = r.content
            if sha1(f"blob {len(content)}\0".encode() + content).hexdigest() != blob:
                raise ValueError(name)
            if not file.exists():
                file.write_bytes(content)
            return sha256(content).hexdigest() + "  " + str(file)
        except (requests.RequestException, ValueError):
            if i == 4:
                raise
            time.sleep(2**i)


if __name__ == "__main__":
    RAW.mkdir(exist_ok=True)
    r = requests.get(
        f"https://api.github.com/repos/{ROOT}/git/trees/{REV}?recursive=1", timeout=60
    )
    r.raise_for_status()
    tree = r.json()
    assert tree["sha"] == REV and not tree["truncated"]
    files = {f["path"]: f["sha"] for f in tree["tree"]}
    names = []
    for t, aux in [("atp", "qual_chall_"), ("wta", "qual_itf_")]:
        names += [
            f"{t}/{t}_rankings_{d}.csv" for d in ["90s", "00s", "10s", "20s", "current"]
        ]
        names += [f"{t}/{t}_players.csv"]
        names += [
            f"{t}/{t}_matches_{tag}{y}.csv"
            for y in range(1991, 2026)
            for tag in ("", aux)
        ]
    with ThreadPoolExecutor(5) as pool:
        checks = list(pool.map(fetch, [(k, files[k]) for k in names]))
    Path("inputs.sha256").write_text("\n".join(checks) + "\n")
    print("Verified", len(checks), "input files at", REV)
