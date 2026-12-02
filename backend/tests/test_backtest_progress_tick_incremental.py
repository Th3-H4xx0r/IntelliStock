"""The daily progress write converts only the rows past each kind's watermark.

2026-12-01 profiling (backtest 460794): the broker ran
_convert_datetimes_to_iso over the WHOLE trade, pv, decision and refusal
history on every simulated day and then wrote only the new tail -- O(run)
per write, O(N^2) per run, ~5% of a one-year run and ~40 min of a five-year
one. write_progress_tick(convert=...) now converts the tail alone. These
tests pin that the rows handed to append_steps, and so the stored bytes,
are exactly what the old whole-list conversion produced.
"""
import ast
import datetime as dt
import os

import backtest_result_store as brs

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = open(os.path.join(_BACKEND, "broker.py"), encoding="utf-8").read()
_NS = {}
for _node in ast.parse(_SRC).body:
    if isinstance(_node, ast.FunctionDef) and _node.name == "_convert_datetimes_to_iso":
        exec(compile(ast.Module(body=[_node], type_ignores=[]), "broker.py", "exec"), _NS)
convert = _NS["_convert_datetimes_to_iso"]   # broker.py's own function

UTC = dt.timezone.utc
T0 = dt.datetime(2025, 1, 2, 14, 30, tzinfo=UTC)


def _trade(i):
    return {"timestamp": T0 + dt.timedelta(minutes=15 * i), "action": "buy",
            "ticker": "TQQQ", "shares": 1.5 * i, "price": 50.0 + i,
            "meta": {"day": dt.date(2025, 1, 2), "legs": [T0, (i, T0.replace(tzinfo=None))]}}


def _pv(i):
    return {"timestamp": T0 + dt.timedelta(minutes=15 * i), "value": 10000.0 + i,
            "cash": 100.0, "positions_snapshot": {"TQQQ": float(i)},
            "prices": {"TQQQ": 50.0 + i}}


def _decision(i):
    return {"timestamp": T0 + dt.timedelta(minutes=15 * i), "symbol": "QQQ",
            "action": "hold", "score": 0, "reasons": [None, "x"]}


def _recorder(monkeypatch):
    calls = []

    def fake_append(backtest_id, kind, entries, *, start_seq, final=False):
        rows = list(entries)
        calls.append((kind, start_seq, [brs._dumps(e) for e in rows]))
        return start_seq + len(rows)

    monkeypatch.setattr(brs, "append_steps", fake_append)
    return calls


def _sources(n):
    return {"trade": [_trade(i) for i in range(n // 7)],
            "pv": [_pv(i) for i in range(n)],
            "decision": [_decision(i) for i in range(4 * n)],
            "refusal": [_decision(i) for i in range(n // 11)]}


def _legacy_tick(src, seqs):
    """What broker.py did before: convert every whole list, then write."""
    return brs.write_progress_tick(1, hot={}, metadata={}, seqs=seqs,
                                   appended={k: convert(list(v)) for k, v in src.items()})


def _new_tick(src, seqs):
    return brs.write_progress_tick(1, hot={}, metadata={}, seqs=seqs,
                                   appended={k: list(v) for k, v in src.items()},
                                   convert=convert)


def _run(monkeypatch, tick, schedule, reseed=None):
    calls = _recorder(monkeypatch)
    seqs = {}
    for step, n in enumerate(schedule):
        if reseed and step in reseed:
            seqs.update(reseed[step])
        tick(_sources(n), seqs)
    return calls, dict(seqs)


SCHEDULE = [0, 1, 26, 26, 64, 130, 131, 400, 977]


def test_the_stored_rows_are_byte_identical_to_the_whole_list_conversion(monkeypatch):
    legacy = _run(monkeypatch, _legacy_tick, SCHEDULE)
    new = _run(monkeypatch, _new_tick, SCHEDULE)
    assert new == legacy
    calls, seqs = new
    assert seqs == {"trade": 977 // 7, "pv": 977, "decision": 4 * 977,
                    "refusal": 977 // 11}
    assert sum(len(rows) for _, _, rows in calls) == sum(seqs.values())
    assert all('"2025-01-02T14:30:00+00:00"' in rows[0]
               for kind, start, rows in calls if kind == "trade" and start == 0)


def test_a_watermark_moved_by_another_writer_reads_identically(monkeypatch):
    """The heartbeat thread re-seeds _steps_written from the database after a
    failed write; the tail is sliced inside write_progress_tick at the same
    moment the old code sliced, so any re-seed lands identically."""
    reseed = {3: {"pv": 20, "decision": 120}, 5: {"pv": 40, "trade": 1},
              7: {"decision": 9999}}
    assert (_run(monkeypatch, _new_tick, SCHEDULE, reseed)
            == _run(monkeypatch, _legacy_tick, SCHEDULE, reseed))


def test_a_shrinking_source_does_not_rewind_either_way(monkeypatch):
    shrink = [64, 26, 26, 130]
    assert (_run(monkeypatch, _new_tick, shrink)
            == _run(monkeypatch, _legacy_tick, shrink))


def test_each_row_is_converted_once_not_once_per_tick(monkeypatch):
    _recorder(monkeypatch)
    converted = []

    def counting(rows):
        converted.append(len(rows))
        return convert(rows)

    seqs = {}
    days = [26 * k for k in range(1, 31)]                 # 30 simulated days
    for n in days:
        src = _sources(n)
        brs.write_progress_tick(1, hot={}, metadata={}, seqs=seqs,
                                appended={k: list(v) for k, v in src.items()},
                                convert=counting)
    assert sum(converted) == sum(seqs.values())           # once per row
    legacy_work = sum(sum(len(v) for v in _sources(n).values()) for n in days)
    assert sum(converted) * 10 < legacy_work              # O(N), not O(N^2)


def test_no_convert_is_the_old_behaviour(monkeypatch):
    calls = _recorder(monkeypatch)
    seqs = {"decision": 2}
    brs.write_progress_tick(1, hot={}, metadata={}, seqs=seqs,
                            appended={"decision": [{"n": i} for i in range(5)]})
    assert calls == [("decision", 2, [brs._dumps({"n": 2}), brs._dumps({"n": 3}),
                                      brs._dumps({"n": 4})])]
    assert seqs == {"decision": 5}


def test_the_broker_hands_raw_lists_and_the_converter_to_the_store():
    block = _SRC[_SRC.index("_appended = {}"):_SRC.index("progress_update_ok = True")]
    assert "_convert_datetimes_to_iso(" not in block.replace(
        "convert=_convert_datetimes_to_iso)", "")
    assert block.count("convert=_convert_datetimes_to_iso") == 1
    assert "_appended['decision'] = list(_backtest_decisions)" in block
    assert "_appended['refusal'] = list(_backtest_refusals)" in block
