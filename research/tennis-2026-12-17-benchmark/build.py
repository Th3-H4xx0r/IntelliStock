from history import fixtures, replay, ordinal, np, pd, Path
import sys, json, time

tour = sys.argv[1]
lag = int(sys.argv[2])
path = Path(f"{tour}{lag}")
path.mkdir(exist_ok=True)
start = time.time()
m, y, t, counts = fixtures(tour)
print(tour, lag, counts, flush=True)
x, audit = replay(tour, m, y, t, lag)
use = np.isfinite(x[:, 0])
assert np.isfinite(x[use]).all()
assert (audit[use, 1] + lag <= m.day.to_numpy()[use]).all()
assert (audit[use, 0] + 10 <= m.day.to_numpy()[use]).all()
for name, z in [("features", x[use]), ("audit", audit[use]), ("labels", y[use])]:
    np.save(path / name, z)
m[use].to_csv(path / "meta.csv", index=False)
test = m.day >= ordinal(20000101)
counts.update(
    test_unique=int(test.sum()),
    test_forecast=int((test & use).sum()),
    test_complete=int((test & (y >= 0)).sum()),
    test_scored=int((test & (y >= 0) & use).sum()),
)
(path / "flow.json").write_text(json.dumps(counts, indent=2))
print(tour, lag, counts, time.time() - start)
