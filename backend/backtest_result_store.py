"""The BacktestResults split: metadata row + step rows + hot progress row.

Today three concurrent writers rewrite one multi-MB document: a heartbeat
every 15s re-sending the last 500 log lines (broker.py:12173-12193), a
progress writer every +2% rewriting backtest_decisions and backtest_refusals
IN THEIR ENTIRETY (broker.py:17802-17866), and a terminal write
(broker.py:12933/12936). The live sample is 3.1 MB while still running, 89% of
it backtest_decisions. On Postgres that is ~8 GB of WAL and ~4M dead TOAST
chunks per backtest.

So: BacktestResults.doc keeps every key that is not one of the six step
arrays, verbatim; the arrays become insert-only BacktestSteps rows; and
status/progress/time_elapsed_seconds/_last_active live in a hot
BacktestProgress row. assemble() puts the legacy document back together byte
for byte.

Three conventions the rest of the code depends on:

  * ``seq`` starts at 1. For ``final=true`` rows, ``seq = 0`` is a marker row
    with a JSON-null doc, so "finalized with zero entries" (a stopped run's
    five empty arrays) is distinguishable from "never finalized".
  * Writers append UNCAPPED entries; assemble applies the legacy caps at read
    time -- trades tail-1000, logs tail-500, portfolio history downsampled to
    3000 -- which reproduces exactly what the legacy writer stored.
  * A key that was never written stays ABSENT, except the four arrays the
    stub creates empty. Live documents prove this matters: a stopped, errored
    or finished run carries no ``backtest_refusals`` key at all.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any, Optional, Sequence

from db import store
from db.errors import StoreError

RESULTS_TABLE = "BacktestResults"
STEPS_TABLE = "BacktestSteps"
PROGRESS_TABLE = "BacktestProgress"

_STEP_KEYS = (           # order fixed; drives the SELECT, not the output order
    ("decision", "backtest_decisions", None),
    ("refusal",  "backtest_refusals",  None),
    ("trade",    "backtest_trades",    ("tail", 1000)),
    ("pv",       "portfolio_value_history", ("downsample", 3000)),
    ("log",      "logs",               ("tail", 500)),
    ("price",    "backtest_prices",    None),
)
STEP_KINDS = tuple(kind for kind, _, _ in _STEP_KEYS)
KEY_FOR_KIND = {kind: key for kind, key, _ in _STEP_KEYS}
KIND_FOR_KEY = {key: kind for kind, key, _ in _STEP_KEYS}
_CAP_FOR_KIND = {kind: cap for kind, _, cap in _STEP_KEYS}

# The four arrays the stub creates empty at backtest_engine.py:952-955, so
# they exist from the first read exactly as today. backtest_decisions and
# backtest_refusals appear only once written, matching today.
_ALWAYS_PRESENT = {"portfolio_value_history", "backtest_trades",
                   "backtest_prices", "logs"}

# The keys the hot row owns. They stay in doc too (unchanged); the overlay
# just wins on read, so a stale doc status can never beat the hot row.
_PROGRESS_KEYS = ("status", "progress", "time_elapsed_seconds", "_last_active")


def _bid(backtest_id) -> str:
    return store.coerce_id(RESULTS_TABLE, backtest_id)


def _dumps(value: Any) -> str:
    from db import json as dbjson
    return dbjson.dumps(value)


# ---- split ---------------------------------------------------------------

def split_doc(doc: dict):
    """(metadata_doc, {kind: [entry, ...]}, progress_payload)."""
    if not isinstance(doc, dict) or doc.get("id") is None:
        raise StoreError("BacktestResults document needs an id")
    meta = {k: v for k, v in doc.items() if k not in KIND_FOR_KEY}
    steps = {}
    for kind, key, _cap in _STEP_KEYS:
        if key in doc:
            steps[kind] = list(doc[key] or [])
    progress = {k: doc[k] for k in _PROGRESS_KEYS if k in doc}
    return meta, steps, progress


def write_split(doc: dict, *, final: bool) -> None:
    """Write a whole legacy document into the three tables.

    Used by the terminal writer, by the migration script, and by tests. The
    incremental writers use append_steps/write_progress instead.
    """
    meta, steps, progress = split_doc(doc)
    store.insert(RESULTS_TABLE, meta, conflict="replace")
    for kind in STEP_KINDS:
        entries = steps.get(kind)
        if entries is None:
            continue
        if final:
            finalize_steps(doc["id"], kind, entries)
        else:
            append_steps(doc["id"], kind, entries, start_seq=0)
    if progress:
        write_progress(doc["id"], progress)


# ---- steps ---------------------------------------------------------------

def append_steps(backtest_id, kind: str, entries: Sequence, *,
                 start_seq: int, final: bool = False) -> int:
    """Append entries at seq = start_seq+1 ... and return the new watermark."""
    if kind not in KEY_FOR_KIND:
        raise StoreError("unknown step kind %r" % kind)
    rows = list(entries)
    if not rows:
        return start_seq
    bid = _bid(backtest_id)
    seqs = [start_seq + offset for offset in range(1, len(rows) + 1)]
    store.sql(
        'INSERT INTO "BacktestSteps" (backtest_id, kind, seq, final, doc) '
        "SELECT %s, %s, s, %s, d FROM unnest("
        "  %s::bigint[], %s::jsonb[]"
        ") AS t(s, d) "
        "ON CONFLICT (backtest_id, kind, final, seq) DO NOTHING",
        (bid, kind, bool(final), seqs, [_dumps(e) for e in rows]))
    return start_seq + len(rows)


def finalize_steps(backtest_id, kind: str, entries: Sequence) -> None:
    """Write the authoritative array for one kind, plus the seq=0 marker."""
    if kind not in KEY_FOR_KIND:
        raise StoreError("unknown step kind %r" % kind)
    bid = _bid(backtest_id)
    store.sql('DELETE FROM "BacktestSteps" WHERE backtest_id = %s '
              "AND kind = %s AND final", (bid, kind))
    store.sql('INSERT INTO "BacktestSteps" (backtest_id, kind, seq, final, doc) '
              "VALUES (%s, %s, 0, true, 'null'::jsonb)", (bid, kind))
    append_steps(backtest_id, kind, entries, start_seq=0, final=True)


def watermarks(backtest_id) -> dict:
    """kind -> max(seq) over the LIVE rows. A reconnecting writer re-reads
    this so it never duplicates or skips."""
    rows = store.sql('SELECT kind, max(seq) AS m FROM "BacktestSteps" '
                     "WHERE backtest_id = %s AND NOT final GROUP BY kind",
                     (_bid(backtest_id),))
    return {r["kind"]: int(r["m"]) for r in rows}


def _fetch_steps(backtest_id, kinds: Optional[Sequence[str]] = None) -> dict:
    """{kind: (final_entries, live_entries, has_final)}, ordered by seq.

    kinds, when given, limits the read to those kinds, and reads the live rows
    only of a kind that has no final rows: assemble() ignores the live rows of
    a finalized kind, and a finished run keeps both copies (bt 903517: 1.39M
    rows, 395 MB, 12 s, where its trades and equity curve are 96k rows). With
    kinds None every row of the backtest is read, as before.
    """
    if kinds is None:
        wanted = STEP_KINDS
        rows = store.sql('SELECT kind, seq, final, doc FROM "BacktestSteps" '
                         "WHERE backtest_id = %s ORDER BY kind, final, seq",
                         (_bid(backtest_id),))
    else:
        wanted = tuple(kind for kind in STEP_KINDS if kind in set(kinds))
        rows = []
        if wanted:
            bid = _bid(backtest_id)
            rows = list(store.sql('SELECT kind, seq, final, doc FROM "BacktestSteps" '
                                  "WHERE backtest_id = %s AND kind = ANY(%s) AND final "
                                  "ORDER BY kind, seq", (bid, list(wanted))))
            finalized = {row["kind"] for row in rows}
            live = [kind for kind in wanted if kind not in finalized]
            if live:
                rows += store.sql('SELECT kind, seq, final, doc FROM "BacktestSteps" '
                                  "WHERE backtest_id = %s AND kind = ANY(%s) AND NOT final "
                                  "ORDER BY kind, seq", (bid, live))
    out = {kind: ([], [], False) for kind in wanted}
    for row in rows:
        kind = row["kind"]
        if kind not in out:
            continue
        final_entries, live_entries, has_final = out[kind]
        if row["final"]:
            has_final = True
            if row["seq"] > 0:
                final_entries.append(row["doc"])
        else:
            live_entries.append(row["doc"])
        out[kind] = (final_entries, live_entries, has_final)
    return out


def _apply_cap(values: list, cap) -> list:
    if cap is None:
        return values
    mode, n = cap
    if mode == "tail":
        return values[-n:]
    if mode == "downsample":
        # Keep the true start and the shape, do not tail-slice: a long,
        # high-cadence RUNNING backtest must show the real start value.
        from broker_snapshot_helpers import downsample_history
        return list(downsample_history(values, n))
    raise StoreError("unknown cap %r" % (cap,))


# ---- progress ------------------------------------------------------------

def write_progress(backtest_id, payload: dict, *, last_active=None) -> None:
    """Upsert the hot row. ``payload`` carries the legacy scalar VALUES
    verbatim, so their JSON types survive (a stopped run's progress is an int,
    a running run's is a float)."""
    bid = _bid(backtest_id)
    when = last_active
    if when is None and payload.get("_last_active"):
        try:
            when = _dt.datetime.fromisoformat(str(payload["_last_active"]))
        except ValueError:
            when = None
    store.sql(
        'INSERT INTO "BacktestProgress" (id, payload, last_active) '
        "VALUES (%s, %s::jsonb, %s) "
        "ON CONFLICT (id) DO UPDATE SET "
        '  payload = jsonb_deep_merge("BacktestProgress".payload, EXCLUDED.payload), '
        "  last_active = coalesce(EXCLUDED.last_active, "
        '                         "BacktestProgress".last_active), '
        "  updated_at = now()",
        (bid, _dumps(payload), when))


def write_stub(stub: dict) -> None:
    """The row-creation write: metadata WITHOUT the six arrays, plus the hot
    progress row. Resets nothing -- backtest_engine.py:1126-1127 calls it
    twice in a row (pending, then running), and a broker may already have
    appended steps by then.
    """
    meta, _steps, _progress = split_doc(stub)
    store.insert(RESULTS_TABLE, meta, conflict="replace")
    write_progress(stub["id"], {k: stub.get(k) for k in
                                ("status", "progress", "time_elapsed_seconds")
                                if k in stub})


def heartbeat(backtest_id, *, last_active: str, elapsed_seconds=None,
              new_log_lines: Sequence = (), log_seq: int = 0) -> int:
    """The 15-second liveness write.

    The legacy version re-sent the whole last-500-line log list every tick
    (broker.py:12191). This writes two scalars into the hot row and appends
    only the lines past ``log_seq``; assemble() still tails 500 on read, so
    the document the UI sees is unchanged.

    Returns the new log watermark. A writer that has lost its in-process
    watermark re-seeds it from watermarks(backtest_id).

    The heartbeat is the ONLY writer of the ``log`` kind: the log buffer is
    trimmed FIFO to 500 lines, so slicing it correctly needs the logger's
    monotonic emitted counter, and exactly one writer may own that watermark.
    """
    payload = {"_last_active": last_active}
    if elapsed_seconds is not None:
        payload["time_elapsed_seconds"] = elapsed_seconds
    write_progress(backtest_id, payload)
    if new_log_lines:
        return append_steps(backtest_id, "log", new_log_lines, start_seq=log_seq)
    return log_seq


def write_progress_tick(backtest_id, *, hot: dict, metadata: dict,
                        appended, seqs, convert=None) -> dict:
    """The +2%-of-progress write.

    The legacy version rewrote backtest_trades (last 1000), the downsampled
    portfolio history, the last 500 logs, and backtest_decisions +
    backtest_refusals IN THEIR ENTIRETY every tick -- 2.7 MB on the live
    sample, growing with every tick. This writes four scalars to the hot row,
    a small deep-merge patch to doc, and only the entries past each kind's
    watermark.

    ``appended`` maps a kind to its FULL uncapped source list; the caps are
    applied by assemble() on read. It may NOT carry ``log``: the log buffer is
    trimmed FIFO to 500 lines, so slicing it correctly needs the logger's
    monotonic emitted counter and exactly one writer -- the heartbeat -- may
    own that watermark.

    ``convert``, if given, runs on the rows past the watermark only (the
    broker used to convert each whole list every tick: O(run) per tick). It
    must map element by element, so convert(rows)[w:] == convert(rows[w:]).
    """
    if "log" in (appended or {}):
        raise StoreError(
            "write_progress_tick may not append the 'log' kind: the heartbeat "
            "is its only writer (the buffer is trimmed FIFO, so two owners "
            "would duplicate or drop lines)")
    if hot:
        write_progress(backtest_id, hot)
    if metadata:
        store.update(RESULTS_TABLE, backtest_id, metadata)
    for kind, values in (appended or {}).items():
        written = int(seqs.get(kind, 0))
        rows = list(values or [])
        if len(rows) > written:
            tail = rows[written:]
            if convert is not None:
                tail = convert(tail)
            seqs[kind] = append_steps(backtest_id, kind, tail,
                                      start_seq=written)
        else:
            seqs.setdefault(kind, written)
    return dict(seqs)


def write_difficulty(backtest_id, difficulty) -> None:
    """Patch the ``difficulty`` scalar onto the metadata document.

    The engine computes it once, right after the stub write; broker.py:12037
    reads it back to carry it onto the running stub, and broker.py:17909 puts
    it in the Discord embed. A deep-merge patch, not a replace: the stub the
    engine just wrote must survive.
    """
    store.update(RESULTS_TABLE, backtest_id, {"difficulty": difficulty})


def write_terminal(backtest_id, result: dict) -> None:
    """The end-of-run write.

    Metadata is deep-merged into doc (the legacy call was ``.update(...)``,
    which merges); each array present in ``result`` is finalized into
    BacktestSteps with final=true, superseding the live rows; the hot row is
    set to the terminal status.

    Update only. The legacy code had an insert branch for the case where the
    broker had no row id, but that branch was already unreachable -- a broker
    with no _backtest_result_id exits long before the terminal write -- and
    the terminal ``result`` dict carries ``backtest_id``, never ``id``, so the
    branch could only ever have raised. R16: deleted rather than repaired.

    assert_secret_free() is the CALLER's responsibility and stays at
    broker.py's terminal write, unchanged.
    """
    meta, steps, progress = split_doc(
        dict(result, id=result.get("id", backtest_id)))
    store.update(RESULTS_TABLE, backtest_id, meta)
    for kind in STEP_KINDS:
        if kind in steps:
            finalize_steps(backtest_id, kind, steps[kind])
    if progress:
        write_progress(backtest_id, progress)


def set_status(backtest_id, status: str, *, timestamp: Optional[str] = None,
               extra_metadata: Optional[dict] = None) -> None:
    """Status goes to the hot row; timestamp and anything else deep-merges
    into doc. This is the stop/error/pause path."""
    write_progress(backtest_id, {"status": status})
    patch = dict(extra_metadata or {})
    if timestamp is not None:
        patch["timestamp"] = timestamp
    if patch:
        store.update(RESULTS_TABLE, backtest_id, patch)


def patch_metadata(backtest_id, patch: dict) -> None:
    """Deep-merge into doc. Never touches the hot row or the steps.

    ``{"k": None}`` sets JSON null, it does not delete the key -- which is
    what broker.py's nexus_lookback clear expects.
    """
    if patch:
        store.update(RESULTS_TABLE, backtest_id, patch)


def read_status(backtest_id) -> Optional[str]:
    """The run's status, hot row first (R4: doc.status is advisory after the
    split). Falls back to doc only when no hot row exists, which is exactly
    the precedence assemble() applies."""
    progress = read_progress(backtest_id)
    if progress is not None and "status" in progress:
        return progress.get("status")
    row = store.get(RESULTS_TABLE, backtest_id)
    return None if row is None else row.get("status")


def stop_running(ids: Optional[Sequence] = None) -> int:
    """Mark every run the hot row still calls ``running`` as ``stopped`` and
    return how many rows changed.

    The stop-all sweep (interactive_utils) used to be
    ``filter(status == "running").update(status = "stopped")`` on the
    multi-MB document. Under R4 that predicate reads BacktestProgress, never
    BacktestResults' stale generated column.
    """
    query = ('UPDATE "BacktestProgress" SET '
             "  payload = jsonb_deep_merge(payload, '{\"status\":\"stopped\"}'::jsonb), "
             "  updated_at = now() "
             "WHERE payload ->> 'status' = 'running'")
    params: tuple = ()
    if ids is not None:
        query += " AND id = ANY(%s)"
        params = ([_bid(i) for i in ids],)
    return len(store.sql(query + " RETURNING id", params))


def resume_from_critical_pause(backtest_id, cleared_fields: dict) -> bool:
    """Compare-and-swap: flip the hot row to "running" and clear the stale
    pause_* metadata ONLY when the status is "paused_llm_critical", so a
    manual pause is never stomped. Replaces the server-side r.branch inside
    .replace(lambda row: ...) the changefeed used to run.
    """
    rows = store.sql(
        'UPDATE "BacktestProgress" SET '
        "  payload = jsonb_deep_merge(payload, '{\"status\":\"running\"}'::jsonb), "
        "  updated_at = now() "
        "WHERE id = %s AND payload ->> 'status' = 'paused_llm_critical' "
        "RETURNING id",
        (_bid(backtest_id),))
    if not rows:
        return False
    patch = dict(cleared_fields or {})
    patch["resumed_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    store.update(RESULTS_TABLE, backtest_id, patch)
    return True


def active_run_age(backtest_id) -> Optional[float]:
    """Seconds since the last heartbeat of a run the hot row still calls
    ``running``, or None when no live-run evidence exists.

    The duplicate-run guard (broker.py:12029) used to read ``status`` and
    ``_last_active`` off the multi-MB document; both now live on the hot row
    (R4: doc.status is advisory after the split). An unparseable timestamp
    returns 9999, matching the legacy guard's "stale, overwrite" fallback --
    a parse failure must never look like a live duplicate.
    """
    progress = read_progress(backtest_id) or {}
    if progress.get("status") != "running":
        return None
    last_active = progress.get("_last_active") or ""
    if not last_active:
        return None
    try:
        when = _dt.datetime.fromisoformat(str(last_active).replace("Z", "+00:00"))
        now = _dt.datetime.now(_dt.timezone.utc)
        return (now - when).total_seconds()
    except Exception:
        return 9999


def read_progress(backtest_id) -> Optional[dict]:
    rows = store.sql('SELECT payload FROM "BacktestProgress" WHERE id = %s',
                     (_bid(backtest_id),))
    return rows[0]["payload"] if rows else None


# ---- assemble ------------------------------------------------------------

def assemble(backtest_id, keys: Optional[Sequence[str]] = None) -> Optional[dict]:
    """Reconstruct the legacy JSON document, byte for byte.

    keys, when given, names the step arrays to put back (portfolio_value_history,
    backtest_trades, ...); the other step arrays are neither read nor present,
    and every metadata key is. Each array that is present is exactly what the
    whole document would carry.
    """
    row = store.get(RESULTS_TABLE, backtest_id)
    if row is None:
        return None
    doc = dict(row)                                  # verbatim metadata
    kinds = None if keys is None else [KIND_FOR_KEY[key] for key in keys if key in KIND_FOR_KEY]
    steps = _fetch_steps(backtest_id, kinds)
    for kind, key, cap in _STEP_KEYS:
        if kinds is not None and kind not in kinds:
            continue
        final_entries, live_entries, has_final = steps.get(kind, ([], [], False))
        if has_final:                                # terminal write happened
            values = list(final_entries)             # ORDER BY seq, no cap
        elif live_entries:
            values = _apply_cap(list(live_entries), cap)
        elif key in _ALWAYS_PRESENT:
            values = []
        else:
            continue                                 # absent, matching today
        doc[key] = values
    progress = read_progress(backtest_id)
    if progress:                                     # hot row wins over doc
        for key in _PROGRESS_KEYS:
            if key in progress:
                doc[key] = progress[key]
    # Lexicographic key order, matching RethinkDB's keys(), so a naive
    # json.dumps(doc) produces the same bytes as before. Every fingerprint
    # independently goes through db.json.canonical, so this is belt and
    # braces, not the guarantee.
    return dict(sorted(doc.items()))


def assemble_field(backtest_id, key: str):
    """One step array, capped the same way assemble() would cap it, without
    paying for the whole document. interactive_utils.py:6841 reads only
    portfolio_value_history."""
    kind = KIND_FOR_KEY.get(key)
    if kind is None:
        doc = assemble(backtest_id)
        return None if doc is None else doc.get(key)
    final_entries, live_entries, has_final = _fetch_steps(backtest_id, (kind,)).get(
        kind, ([], [], False))
    if has_final:
        return list(final_entries)
    if live_entries:
        return _apply_cap(list(live_entries), _CAP_FOR_KIND[kind])
    return [] if key in _ALWAYS_PRESENT else None


# One point per curve row, as JSON text: [seq, 1, <its value>] for an object
# point, [seq, 0, <the point>] for anything else. Built as text, because a
# jsonb_agg of 92k arrays costs twice as much on the server.
_CURVE_POINT_SQL = (
    "seq::text || CASE WHEN jsonb_typeof(doc) = 'object' "
    "THEN ',1,' || coalesce((doc->'value')::text, 'null') "
    "ELSE ',0,' || coalesce(doc::text, 'null') END")


def _curve_entries(bid: str, final: bool):
    """[[seq, is_object, value-or-point], ...] of the pv rows of one copy,
    ordered by seq (a final copy's seq-0 marker left out), or None when that
    copy has no rows at all."""
    from db import json as dbjson
    rows = store.sql(
        "SELECT count(*) AS n, '[[' || string_agg(" + _CURVE_POINT_SQL + ", '],[' ORDER BY seq) "
        "FILTER (WHERE NOT final OR seq > 0) || ']]' AS points "
        'FROM "BacktestSteps" WHERE backtest_id = %s AND kind = %s AND final = %s',
        (bid, "pv", bool(final)))
    if not rows or not rows[0]["n"]:
        return None
    points = rows[0]["points"]
    return dbjson.loads(points) if points else []


def assemble_curve(backtest_id, whole_positions) -> list:
    """portfolio_value_history as assemble() carries it, for a reader that
    needs every point's value but only some points whole.

    The backtest summary walks every value of the curve (drawdown, volatility,
    high and low) but shows only 512 of its points. bt 903517's curve is 92k
    points of ~300 bytes (each carries its prices and a positions snapshot);
    decoding all of them was most of the 1.8 s that summary took. Here each
    object point is {"value": <its value>}, unless it is at one of the
    positions whole_positions(n) names, which are read whole: n is the number
    of object points and a position counts object points only. A point that
    is not a JSON object is carried as it is. The rows are the ones assemble()
    would use: the final copy, else the live one capped the same way.
    """
    bid = _bid(backtest_id)
    final = True
    entries = _curve_entries(bid, final=True)
    if entries is None:
        final = False
        entries = _apply_cap(_curve_entries(bid, final=False) or [], _CAP_FOR_KIND["pv"])
    points = [{"value": payload} if is_object else payload for _seq, is_object, payload in entries]
    objects = [index for index, entry in enumerate(entries) if entry[1]]   # where the object points are
    wanted = {}                                                             # seq -> index in points
    for position in whole_positions(len(objects)):
        index = objects[position]
        wanted[int(entries[index][0])] = index
    if wanted:
        for row in store.sql('SELECT seq, doc FROM "BacktestSteps" WHERE backtest_id = %s '
                             "AND kind = %s AND final = %s AND seq = ANY(%s)",
                             (bid, "pv", final, sorted(wanted))):
            points[wanted[int(row["seq"])]] = row["doc"]
    return points


def final_curve_identity(backtest_id) -> Optional[tuple]:
    """(the xmin of its seq-0 marker, its last seq) for a backtest whose
    portfolio history has a final copy, else None (a running backtest).

    finalize_steps deletes the final copy, writes a new marker and then every
    entry in one INSERT, so a final copy only ever changes by being replaced
    (a new marker) or by its entries landing (a new last seq). Two index
    lookups, so a cache can check it on every read.
    """
    bid = _bid(backtest_id)
    rows = store.sql(
        'SELECT m.xmin::text AS marker, (SELECT max(seq) FROM "BacktestSteps" s '
        "WHERE s.backtest_id = m.backtest_id AND s.kind = m.kind AND s.final) AS last "
        'FROM "BacktestSteps" m WHERE m.backtest_id = %s AND m.kind = %s AND m.final AND m.seq = 0',
        (bid, "pv"))
    if not rows:
        return None
    return (str(rows[0]["marker"]), int(rows[0]["last"] or 0))


def delete_backtest(backtest_id) -> bool:
    """Remove the row from all three tables. False when nothing was there."""
    bid = _bid(backtest_id)
    existed = store.get(RESULTS_TABLE, backtest_id) is not None
    store.sql('DELETE FROM "BacktestSteps" WHERE backtest_id = %s', (bid,))
    store.sql('DELETE FROM "BacktestProgress" WHERE id = %s', (bid,))
    store.delete(RESULTS_TABLE, backtest_id)
    return existed


# ---- the list endpoint ---------------------------------------------------

#: The 16 summary fields the list page renders, in the order the legacy
#: ``.pluck(...)`` named them (interactive_utils.py:5223-5228). ``pnl`` and
#: ``pnl_percent`` are load-bearing: the merge below the query does
#: ``current["pnl"] = row.get("pnl")``, and sort_by=pnl ranks on them.
LIST_FIELDS = ("id", "backtest_id", "instance_id", "instance", "tickers",
               "start_date", "end_date", "status", "progress", "pnl",
               "pnl_percent", "time_elapsed_seconds", "started_at",
               "created_at", "timestamp", "completed_at")

# Summary values only -- the six step arrays live in BacktestSteps and are
# never touched here, and no whole document crosses the wire. The legacy
# pluck still materialised every 5-13 MB document server-side, which is why
# one list render read the entire table in 12.2s for 1,426 rows
# (scripts/create_backtest_list_indices.py:6-11). status, progress and
# time_elapsed_seconds come from the hot row (R4: BacktestResults' generated
# status column is stale by design after the split), falling back to doc only
# where no hot row exists -- exactly the precedence assemble() applies.
_LIST_SELECT = '''
SELECT r.id,
       r.doc -> 'backtest_id'          AS backtest_id,
       r.doc -> 'instance_id'          AS instance_id,
       r.doc -> 'instance'             AS instance,
       r.doc -> 'pnl'                  AS pnl,
       r.doc -> 'pnl_percent'          AS pnl_percent,
       r.start_date, r.end_date, r.started_at, r.created_at,
       r.timestamp, r.completed_at,
       coalesce(p.payload -> 'status',   r.doc -> 'status')   AS status,
       coalesce(p.payload -> 'progress', r.doc -> 'progress') AS progress,
       coalesce(p.payload -> 'time_elapsed_seconds',
                r.doc -> 'time_elapsed_seconds')              AS time_elapsed_seconds,
       coalesce(jsonb_path_query_array(r.doc, ('$.tickers[0 to '
                || %(preview)s::text || ']')::jsonpath), '[]'::jsonb) AS tickers,
       r.tickers_total
FROM "BacktestResults" r
LEFT JOIN "BacktestProgress" p ON p.id = r.id
'''

# The status_norm index expression, verbatim, so the active scan is an index
# read rather than a sequential scan of the hot table.
_STATUS_NORM = ("(CASE WHEN lower(p.status) LIKE 'paused%%' THEN 'paused' "
                "      ELSE lower(p.status) END) COLLATE \"C\"")

_ACTIVE_STATUSES = ("running", "queued", "pending", "paused")

_LIST_VALUE_KEYS = ("backtest_id", "instance_id", "instance", "pnl",
                    "pnl_percent", "start_date", "end_date", "started_at",
                    "created_at", "timestamp", "completed_at", "status",
                    "progress", "time_elapsed_seconds")


def _list_row(row: dict) -> dict:
    out = {"id": int(row["id"]) if str(row["id"]).lstrip("-").isdigit()
           else row["id"]}
    for key in _LIST_VALUE_KEYS:
        value = row.get(key)
        if value is not None:                 # ReQL pluck OMITS absent keys
            out[key] = value
    out["tickers"] = row.get("tickers") or []
    out["tickers_total"] = int(row.get("tickers_total") or 0)
    return out


def list_rows(*, instance_filter, page: int, per_page: int, sort_order: str,
              ticker_preview: int, paged: bool = True):
    """(active_rows, page_rows, db_total) for the backtest list endpoint.

    ``paged=False`` returns every matching row and no active rows: the
    pnl / pnl_percent sorts rank the whole table in python, so the page
    window cannot be applied at the database.
    """
    preview = max(int(ticker_preview) - 1, 0)
    direction = "DESC" if sort_order == "desc" else "ASC"
    where, params = "", {"preview": preview}
    if instance_filter:
        # coalesce(instance_id, instance, '') is the instance_or_instance_id
        # index expression, and ->> stringifies, so the NUMBER/STRING split
        # across 592/833 live rows stops mattering.
        where = ("WHERE coalesce(r.doc->>'instance_id', r.doc->>'instance', '') "
                 "COLLATE \"C\" = %(instance)s ")
        params["instance"] = str(instance_filter)

    # ``where`` is written against the ``r`` alias, so the count reuses it
    # verbatim. Extra keys in the params mapping (``preview``) are ignored.
    count_sql = 'SELECT count(*) AS n FROM "BacktestResults" r ' + where
    db_total = int(store.sql(count_sql, params)[0]["n"])

    if not paged:
        return [], [_list_row(r) for r in store.sql(_LIST_SELECT + where,
                                                    params)], db_total

    active_sql = (_LIST_SELECT + where +
                  ("AND " if where else "WHERE ") +
                  _STATUS_NORM + " = ANY(%(active)s::text[])")
    active_params = dict(params, active=list(_ACTIVE_STATUSES))
    active_rows = [_list_row(r) for r in store.sql(active_sql, active_params)]

    page_i = max(1, int(page))
    pp = max(1, min(100, int(per_page)))
    # The list_ts index expression, verbatim: coalesce(doc->>'timestamp','')
    # COLLATE "C". Bytewise, so ISO-8601 lexicographic order is chronological.
    order_expr = "coalesce(r.doc->>'timestamp', '') COLLATE \"C\""
    page_sql = (_LIST_SELECT + where + "ORDER BY " + order_expr + " " +
                direction + " LIMIT %(limit)s OFFSET %(offset)s")
    page_params = dict(params, limit=pp, offset=(page_i - 1) * pp)
    page_rows = [_list_row(r) for r in store.sql(page_sql, page_params)]
    return active_rows, page_rows, db_total


def best_by_strategy_rows() -> list:
    """Every row's five summary fields, summary columns only.

    Replaces interactive_utils.py's full-table
    .pluck("id","instance_id","pnl","pnl_percent","status"), which
    materialised every 5-13 MB document server-side. Absent keys are OMITTED,
    not emitted as null, matching ReQL pluck -- the caller's
    ``row.get("status") or ""`` and ``float(row.get("pnl") or 0)`` read the
    same values either way, but ``set(row)`` does not. Status comes from the
    hot row (R4).
    """
    rows = store.sql('''
        SELECT r.id,
               r.doc -> 'instance_id' AS instance_id,
               r.doc -> 'pnl'         AS pnl,
               r.doc -> 'pnl_percent' AS pnl_percent,
               coalesce(p.payload -> 'status', r.doc -> 'status') AS status
        FROM "BacktestResults" r
        LEFT JOIN "BacktestProgress" p ON p.id = r.id
    ''')
    out = []
    for row in rows:
        rid = row["id"]
        picked = {"id": int(rid) if str(rid).lstrip("-").isdigit() else rid}
        for key in ("instance_id", "pnl", "pnl_percent", "status"):
            if row.get(key) is not None:
                picked[key] = row[key]
        out.append(picked)
    return out
