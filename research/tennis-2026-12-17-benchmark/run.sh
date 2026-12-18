#!/bin/sh
# Run in a new directory, e.g. sh ../run.sh
set -eu
base=$(CDPATH="" cd -- "$(dirname -- "$0")" && pwd)
for name in atp16 atp28 wta16 wta28 results ledger.csv.gz checks.txt; do
    if [ -e "$name" ]; then
        echo "Choose a clean working directory. Found $name." >&2
        exit 1
    fi
done
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python3 "$base/download.py"
cmp inputs.sha256 "$base/inputs.sha256"
run_tour() {
    python3 "$base/build.py" "$1" "$2"
    python3 "$base/forecast.py" "$1" "$2"
}
for lag in 28 16; do
    run_tour atp "$lag" &
    pid=$!
    run_tour wta "$lag"
    wait "$pid"
done
python3 "$base/verify.py" > checks.txt
cat checks.txt
python3 "$base/grade.py"
python3 "$base/inspect_ledger.py"
