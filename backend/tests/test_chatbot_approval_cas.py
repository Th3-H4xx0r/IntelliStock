"""Compare-and-swap for chatbot conversation messages (spec section 7.5).

A tool approval reads the conversation, sees the message pending, then writes
it back resolved. Two approvals that read before either wrote both saw
"pending", and both ran the tool -- which can be submit_live_command. These
tests pin the primitive the approval paths claim through:
``conversations.transition_message``, built on ``store.replace_if`` guarded by
the doc's ``updated_at`` and a ``rev`` token every CAS write rewrites.

The helpers below (``conv``, ``_seed``, ``_StoreProxy``, ``_RacingStore``,
``_race``) are written for reuse by the approval-path tests (mcp_bridge,
orchestration).
"""
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)


@pytest.fixture
def conv(store, monkeypatch):
    """chatbot.conversations, reading and writing through the conftest store."""
    import chatbot.conversations as conversations
    import mcp_settings

    monkeypatch.setattr(conversations, "store", store)
    # The approve paths read the chatbot approval expiry from the MCP settings (none set: never expires).
    monkeypatch.setattr(mcp_settings, "store", store)
    mcp_settings.invalidate_cache()
    return conversations


def _seed(conv, store, *, status="pending_confirmation", source="claude-cli-mcp"):
    """A conversation of user "u1" holding one assistant message that waits on
    a fake_write approval. Written with store.update: append_messages is SQL,
    which the FakeStore cannot run. Returns (conv_id, message_id)."""
    doc = conv.create_conversation(None, "u1")
    msg = conv.new_message(
        "assistant",
        tool_calls=[{"id": "tc-1", "name": "fake_write", "arguments": {"qty": 1}}],
        pending_tool={"tool_call_id": "tc-1", "name": "fake_write",
                      "arguments": {"qty": 1}, "safety": "write",
                      "description": "", "source": source},
        status=status,
    )
    store.update(conv.TABLE, doc["id"], {"messages": [msg], "message_count": 1})
    return doc["id"], msg["id"]


class _StoreProxy:
    """Delegates every attribute to ``inner`` and intercepts ``replace_if``:
    counts the calls, runs ``before_first_replace_if`` once just before the
    first delegated one (an interleaved write), or, with ``always_lose``,
    reports every swap as lost without delegating."""

    def __init__(self, inner, *, before_first_replace_if=None, always_lose=False):
        self._inner = inner
        self._hook = before_first_replace_if
        self._always_lose = always_lose
        self.replace_if_calls = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def replace_if(self, *args, **kwargs):
        self.replace_if_calls += 1
        if self._always_lose:
            return None
        hook, self._hook = self._hook, None
        if hook is not None:
            hook()
        return self._inner.replace_if(*args, **kwargs)


class _RacingStore:
    """Forces two threads to read the same conversation before either writes.

    Each thread's FIRST ``replace_if`` waits at a shared two-party barrier, so
    both have already read and built their write. Every delegated
    ``replace_if`` then runs under one lock, standing in for Postgres' row
    lock (FakeStore is not thread-safe)."""

    def __init__(self, inner):
        self._inner = inner
        self._barrier = threading.Barrier(2, timeout=5)
        self._lock = threading.Lock()
        self._seen = threading.local()

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def replace_if(self, *args, **kwargs):
        if not getattr(self._seen, "waited", False):
            self._seen.waited = True
            self._barrier.wait()
        with self._lock:
            return self._inner.replace_if(*args, **kwargs)


def _race(fn_a, fn_b):
    """Run fn_a and fn_b on two threads at once. Returns one entry per
    function, in argument order: ("ok", its return value) or ("err", the
    exception it raised)."""
    outcomes = [None, None]

    def run(i, fn):
        try:
            outcomes[i] = ("ok", fn())
        except Exception as e:
            outcomes[i] = ("err", e)

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate((fn_a, fn_b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert None not in outcomes, "a racing call never finished"
    return outcomes


# ── transition_message / the CAS primitive ─────────────────────────────────


def test_transition_moves_only_from_the_expected_status(conv, store):
    cid, mid = _seed(conv, store)
    before = conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation",
                                     changes={"status": "executing"})
    assert before["status"] == "pending_confirmation" and before["pending_tool"]["name"] == "fake_write"
    assert conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation",
                                   changes={"status": "executing"}) is None
    msg = conv.find_message(conv.get_conversation(None, "u1", cid), mid)
    assert msg["status"] == "executing" and msg["id"] == mid


def test_transition_refuses_unknown_message_owner_or_conversation(conv, store):
    cid, mid = _seed(conv, store)
    kw = dict(expect_status="pending_confirmation", changes={"status": "executing"})
    assert conv.transition_message(None, "u1", cid, "nope", **kw) is None
    assert conv.transition_message(None, "u2", cid, mid, **kw) is None
    assert conv.transition_message(None, "u1", "missing-conv", mid, **kw) is None
    assert conv.find_message(conv.get_conversation(None, "u1", cid), mid)["status"] == "pending_confirmation"


def test_every_cas_write_rewrites_rev(conv, store):
    cid, mid = _seed(conv, store)
    conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation", changes={"status": "executing"})
    rev1 = conv.get_conversation(None, "u1", cid)["rev"]
    conv.transition_message(None, "u1", cid, mid, expect_status="executing", changes={"status": "complete"})
    assert conv.get_conversation(None, "u1", cid)["rev"] not in (None, rev1)


def test_cas_retries_past_an_interleaved_write_without_losing_it(conv, store, monkeypatch):
    cid, mid = _seed(conv, store)
    proxy = _StoreProxy(store, before_first_replace_if=lambda: store.update(
        conv.TABLE, cid, {"title": "renamed", "updated_at": "2099-01-01T00:00:00Z"}))
    monkeypatch.setattr(conv, "store", proxy)
    assert conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation",
                                   changes={"status": "executing"}) is not None
    doc = conv.get_conversation(None, "u1", cid)
    assert doc["title"] == "renamed" and conv.find_message(doc, mid)["status"] == "executing"
    assert proxy.replace_if_calls == 2


def test_cas_gives_up_after_cas_attempts(conv, store, monkeypatch):
    cid, mid = _seed(conv, store)
    proxy = _StoreProxy(store, always_lose=True)
    monkeypatch.setattr(conv, "store", proxy)
    with pytest.raises(conv.ConversationBusyError):
        conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation", changes={"status": "executing"})
    assert proxy.replace_if_calls == conv.CAS_ATTEMPTS == 5
    assert issubclass(conv.ConversationBusyError, ValueError)


def test_transition_on_a_conversation_deleted_mid_swap_returns_none(conv, store, monkeypatch):
    cid, mid = _seed(conv, store)
    monkeypatch.setattr(conv, "store", _StoreProxy(store, before_first_replace_if=lambda: store.delete(conv.TABLE, cid)))
    assert conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation", changes={"status": "executing"}) is None


def test_a_store_failure_mid_swap_is_not_read_as_a_deleted_row(conv, store, monkeypatch):
    """Only a vanished row means "gone". An outage while the row still exists
    must surface, not pass for an approval that was already resolved."""
    from db import UnavailableError

    cid, mid = _seed(conv, store)

    def outage():
        raise UnavailableError("postgres unavailable")

    monkeypatch.setattr(conv, "store", _StoreProxy(store, before_first_replace_if=outage))
    with pytest.raises(UnavailableError):
        conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation",
                                changes={"status": "executing"})


def test_rev_separates_two_swaps_stamped_in_the_same_microsecond(conv, store, monkeypatch):
    """updated_at alone cannot tell two CAS writes apart when the clock repeats."""
    monkeypatch.setattr(conv, "_now", lambda: "2026-11-19T00:00:00.000000Z")
    cid, mid = _seed(conv, store)
    kw = dict(expect_status="pending_confirmation", changes={"status": "executing"})
    rival = []
    monkeypatch.setattr(conv, "store", _StoreProxy(store, before_first_replace_if=lambda: rival.append(
        conv.transition_message(None, "u1", cid, mid, **kw))))
    assert conv.transition_message(None, "u1", cid, mid, **kw) is None
    assert rival[0] is not None


def test_racing_transitions_have_exactly_one_winner(conv, store, monkeypatch):
    cid, mid = _seed(conv, store)
    monkeypatch.setattr(conv, "store", _RacingStore(store))
    results = []

    def claim():
        results.append(conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation",
                                               changes={"status": "executing"}))

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(results) == 2 and [r is None for r in results].count(True) == 1
    assert conv.find_message(conv.get_conversation(None, "u1", cid), mid)["status"] == "executing"


def test_replace_message_keeps_the_id_and_rewrites_rev(conv, store):
    cid, mid = _seed(conv, store)
    doc = conv.replace_message(None, "u1", cid, mid, {"id": "other", "role": "assistant", "content": "x", "status": "complete"})
    assert conv.find_message(doc, mid)["content"] == "x" and doc["rev"]
    assert conv.replace_message(None, "u1", cid, "nope", {"content": "y"}) is None


def test_concurrent_append_survives_a_transition(conv, store, monkeypatch):
    from db.fake import FakeStore
    if isinstance(store, FakeStore):
        pytest.skip("append_messages is SQL; needs PG_TEST_DSN")
    cid, mid = _seed(conv, store)
    monkeypatch.setattr(conv, "store", _StoreProxy(store, before_first_replace_if=lambda: conv.append_messages(
        None, "u1", cid, [conv.new_message("assistant", content="late reply")])))
    conv.transition_message(None, "u1", cid, mid, expect_status="pending_confirmation", changes={"status": "executing"})
    doc = conv.get_conversation(None, "u1", cid)
    assert "late reply" in [m.get("content") for m in doc["messages"]]
    assert conv.find_message(doc, mid)["status"] == "executing"


# ── resolve_mcp_pending: approvals claim before they execute ────────────────


def _mcp(conv, store, monkeypatch, *, racing=False, **seed):
    """Seed one fake_write approval and wire mcp_bridge to a recording tool.

    ``calls`` collects the tool's arguments per run and ``appended`` every
    message resolve_mcp_pending appends (append_messages is SQL, which the
    FakeStore cannot run). ``racing`` puts a _RacingStore under the
    conversation store; the single-thread tests keep the plain one, whose
    writes would otherwise wait at the two-party barrier."""
    from chatbot import mcp_bridge

    cid, mid = _seed(conv, store, **seed)
    if racing:
        monkeypatch.setattr(conv, "store", _RacingStore(store))
    calls, appended = [], []
    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           executor=lambda ctx, args: calls.append(dict(args)) or {"done": True})
    monkeypatch.setattr(mcp_bridge, "get_tool", lambda n: tool if n == "fake_write" else None)
    monkeypatch.setattr(conv, "append_messages", lambda c, u, cid_, msgs: appended.extend(msgs))

    def resolve(approved):
        return mcp_bridge.resolve_mcp_pending(conn=None, user={"id": "u1", "username": "op"},
                                              conversation_id=cid, message_id=mid, approved=approved)

    return SimpleNamespace(cid=cid, mid=mid, calls=calls, appended=appended,
                           approve=lambda: resolve(True), decline=lambda: resolve(False))


def test_two_concurrent_mcp_approvals_execute_once(conv, store, monkeypatch):
    m = _mcp(conv, store, monkeypatch, racing=True)
    outcomes = _race(m.approve, m.approve)
    assert m.calls == [{"qty": 1}]
    assert sorted(k for k, _ in outcomes) == ["err", "ok"]
    err = next(v for k, v in outcomes if k == "err")
    assert isinstance(err, ValueError) and "no pending tool" in str(err)
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None
    assert [msg["role"] for msg in m.appended] == ["tool"]


def test_concurrent_mcp_approve_and_decline_apply_exactly_one(conv, store, monkeypatch):
    m = _mcp(conv, store, monkeypatch, racing=True)
    outcomes = _race(m.approve, m.decline)
    assert [k for k, _ in outcomes].count("ok") == 1
    declined = any("user_declined" in (msg.get("content") or "") for msg in m.appended)
    assert len(m.calls) + int(declined) == 1 and len(m.appended) == 1


def test_mcp_approval_of_an_executing_message_never_runs(conv, store, monkeypatch):
    m = _mcp(conv, store, monkeypatch, status="executing")
    with pytest.raises(ValueError, match="no pending tool"):
        m.approve()
    assert m.calls == []


def test_mcp_sequential_double_approve_runs_once(conv, store, monkeypatch):
    m = _mcp(conv, store, monkeypatch)
    m.approve()
    with pytest.raises(ValueError, match="no pending tool"):
        m.approve()
    assert len(m.calls) == 1


def test_mcp_result_is_kept_when_the_row_moved_on_while_the_tool_ran(conv, store, monkeypatch):
    """The tool ran, so its result is appended even when the claimed row is
    no longer "executing" by the time it finishes (here the thread was
    cleared mid-run)."""
    from chatbot import mcp_bridge

    m = _mcp(conv, store, monkeypatch)

    def clear_then_run(ctx, args):
        store.update(conv.TABLE, m.cid, {"messages": [], "message_count": 0})
        m.calls.append(dict(args))
        return {"done": True}

    monkeypatch.setattr(mcp_bridge, "get_tool", lambda n: SimpleNamespace(
        name=n, safety="write", description="", executor=clear_then_run))
    out = m.approve()
    assert m.calls == [{"qty": 1}]
    assert [msg["role"] for msg in out] == ["tool"] and m.appended == out


def test_mcp_wrong_source_is_rejected_before_any_claim(conv, store, monkeypatch):
    m = _mcp(conv, store, monkeypatch, source="orchestration")
    with pytest.raises(ValueError, match="wasn't produced by claude-cli"):
        m.approve()
    assert conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)["status"] == "pending_confirmation"
    assert m.calls == []


# ── confirm_pending_tool: the /confirm-tool path claims the same way ────────


def _confirm(conv, store, monkeypatch, *, racing=False, source="orchestration", **seed):
    """Seed one fake_write approval and wire orchestration to a recording tool.

    ``calls`` collects the tool's arguments per run. _resume_after_tool_results
    is replaced by an echo of the messages it is handed, so no LLM runs and
    nothing is appended (append_messages is SQL). ``racing`` as in _mcp."""
    from chatbot import orchestration

    cid, mid = _seed(conv, store, source=source, **seed)
    if racing:
        monkeypatch.setattr(conv, "store", _RacingStore(store))
    calls = []
    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           executor=lambda ctx, args: calls.append(dict(args)) or {"done": True})
    monkeypatch.setattr(orchestration, "get_tool", lambda n: tool if n == "fake_write" else None)
    monkeypatch.setattr(orchestration, "_resume_after_tool_results",
                        lambda conn, user, conv_id, appended: list(appended))

    def confirm(approved):
        return orchestration.confirm_pending_tool(None, {"id": "u1", "username": "op"}, cid, mid, approved)

    return SimpleNamespace(cid=cid, mid=mid, calls=calls,
                           approve=lambda: confirm(True), decline=lambda: confirm(False))


def test_two_concurrent_confirm_tool_approvals_execute_once(conv, store, monkeypatch):
    m = _confirm(conv, store, monkeypatch, racing=True)
    outcomes = _race(m.approve, m.approve)
    assert m.calls == [{"qty": 1}]
    assert sorted(k for k, _ in outcomes) == ["err", "ok"]
    err = next(v for k, v in outcomes if k == "err")
    assert isinstance(err, ValueError) and "no pending tool found on that message" in str(err)
    winner = next(v for k, v in outcomes if k == "ok")
    assert [msg["role"] for msg in winner] == ["tool"]
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None


def test_concurrent_confirm_tool_approve_and_decline_apply_exactly_one(conv, store, monkeypatch):
    m = _confirm(conv, store, monkeypatch, racing=True)
    outcomes = _race(m.approve, m.decline)
    assert [k for k, _ in outcomes].count("ok") == 1
    err = next(v for k, v in outcomes if k == "err")
    assert isinstance(err, ValueError) and "no pending tool found on that message" in str(err)
    winner = next(v for k, v in outcomes if k == "ok")
    declined = any("user_declined" in (msg.get("content") or "") for msg in winner)
    assert len(m.calls) + int(declined) == 1 and len(winner) == 1
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None


def test_confirm_tool_on_an_executing_message_never_runs(conv, store, monkeypatch):
    m = _confirm(conv, store, monkeypatch, status="executing")
    with pytest.raises(ValueError, match="no pending tool found on that message"):
        m.approve()
    assert m.calls == []


def test_confirm_tool_final_message_keeps_its_tool_calls(conv, store, monkeypatch):
    m = _confirm(conv, store, monkeypatch)
    out = m.approve()
    assert m.calls == [{"qty": 1}] and [msg["role"] for msg in out] == ["tool"]
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None
    assert final["tool_calls"] == [{"id": "tc-1", "name": "fake_write", "arguments": {"qty": 1}}]


def test_confirm_tool_decline_fills_in_missing_tool_calls(conv, store, monkeypatch):
    """A pending message saved without tool_calls is resolved with one built
    from its pending_tool, so the decline message that follows has a parent."""
    m = _confirm(conv, store, monkeypatch)
    msgs = conv.get_conversation(None, "u1", m.cid)["messages"]
    msgs[0]["tool_calls"] = None
    store.update(conv.TABLE, m.cid, {"messages": msgs})
    out = m.decline()
    assert m.calls == []
    assert [(msg["role"], msg["tool_call_id"]) for msg in out] == [("tool", "tc-1")]
    assert "user_declined" in out[0]["content"]
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None
    assert final["tool_calls"] == [{"id": "tc-1", "name": "fake_write", "arguments": {"qty": 1}}]


@pytest.mark.parametrize("outer", ["confirm_tool", "mcp_confirm"])
def test_an_approval_on_the_other_endpoint_while_the_tool_runs_is_refused(conv, store, monkeypatch, outer):
    """/mcp-confirm and /confirm-tool claim through the same compare-and-swap,
    so an approval that lands on one endpoint while the other's tool is
    running is refused instead of running the tool a second time."""
    from chatbot import mcp_bridge, orchestration

    m = _mcp(conv, store, monkeypatch)
    monkeypatch.setattr(orchestration, "_resume_after_tool_results",
                        lambda conn, user, conv_id, appended: list(appended))
    via = {
        "mcp_confirm": m.approve,
        "confirm_tool": lambda: orchestration.confirm_pending_tool(
            None, {"id": "u1", "username": "op"}, m.cid, m.mid, True),
    }
    inner = next(fn for name, fn in via.items() if name != outer)
    inner_outcome = []

    def run_while_the_other_endpoint_approves(ctx, args):
        m.calls.append(dict(args))
        if len(m.calls) == 1:
            try:
                inner()
                inner_outcome.append("ran")
            except ValueError as e:
                inner_outcome.append(str(e))
        return {"done": True}

    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           executor=run_while_the_other_endpoint_approves)
    monkeypatch.setattr(mcp_bridge, "get_tool", lambda n: tool if n == "fake_write" else None)
    monkeypatch.setattr(orchestration, "get_tool", lambda n: tool if n == "fake_write" else None)
    via[outer]()
    assert m.calls == [{"qty": 1}]
    assert len(inner_outcome) == 1 and "no pending tool" in inner_outcome[0]
    final = conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)
    assert final["status"] == "complete" and final["pending_tool"] is None


def test_llm_history_tolerates_a_stranded_executing_message():
    from chatbot import orchestration

    stranded = {"id": "a1", "role": "assistant", "content": "needs approval", "status": "executing",
                "tool_calls": [{"id": "tc-1", "name": "fake_write", "arguments": {}}]}
    out = orchestration._llm_messages_for_call([{"id": "u", "role": "user", "content": "hi"}, stranded], "sys")
    assert out == [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"},
                   {"role": "assistant", "content": "needs approval"}]


# ── a finishing swap that fails after the tool ran ─────────────────────────


class _FinishFails(_StoreProxy):
    """Lets the first ``replace_if`` (the claim) through and fails every later
    one, so the swap that marks the message complete after the tool ran
    cannot land: ``"busy"`` loses each swap (ConversationBusyError after
    CAS_ATTEMPTS), ``"outage"`` raises UnavailableError."""

    def __init__(self, inner, failure):
        super().__init__(inner)
        self._failure = failure

    def replace_if(self, *args, **kwargs):
        self.replace_if_calls += 1
        if self.replace_if_calls == 1:
            return self._inner.replace_if(*args, **kwargs)
        if self._failure == "busy":
            return None
        from db import UnavailableError
        raise UnavailableError("postgres unavailable")


@pytest.mark.parametrize("failure", ["busy", "outage"])
def test_mcp_result_survives_a_failed_finish_after_the_tool_ran(conv, store, monkeypatch, failure):
    """The tool already ran (it can be submit_live_command), so a finishing
    swap that cannot land must not drop its result or tell the user to try
    again. The message stays "executing", which no approval can claim."""
    m = _mcp(conv, store, monkeypatch)
    monkeypatch.setattr(conv, "store", _FinishFails(store, failure))
    out = m.approve()
    assert m.calls == [{"qty": 1}]
    assert [msg["role"] for msg in out] == ["tool"] and m.appended == out
    assert json.loads(out[0]["content"]) == {"done": True}
    assert conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)["status"] == "executing"
    with pytest.raises(ValueError, match="no pending tool"):
        m.approve()
    assert m.calls == [{"qty": 1}]


@pytest.mark.parametrize("failure", ["busy", "outage"])
def test_confirm_tool_result_survives_a_failed_finish_after_the_tool_ran(conv, store, monkeypatch, failure):
    """The /confirm-tool twin: the turn still resumes with the tool's result."""
    m = _confirm(conv, store, monkeypatch)
    monkeypatch.setattr(conv, "store", _FinishFails(store, failure))
    out = m.approve()
    assert m.calls == [{"qty": 1}]
    assert [(msg["role"], msg["tool_call_id"]) for msg in out] == [("tool", "tc-1")]
    assert conv.find_message(conv.get_conversation(None, "u1", m.cid), m.mid)["status"] == "executing"
    with pytest.raises(ValueError, match="no pending tool found on that message"):
        m.approve()
    assert m.calls == [{"qty": 1}]


# ── append_messages: the trim past the cap claims nothing back ─────────────


class _AppendStore(_StoreProxy):
    """Runs append_messages on either store, and calls ``on_trim_write`` once,
    just before the first write (``update`` or ``replace_if``) that follows
    the append: the trim's write, so the callback lands after the trim has
    read the conversation. On the FakeStore, which has no SQL engine, ``sql``
    stands in for append_messages' one UPDATE (append the batch, add to
    message_count, merge the scalars); on Postgres the real statement runs."""

    def __init__(self, inner, on_trim_write=None, **kwargs):
        super().__init__(inner, **kwargs)
        self._on_trim_write = on_trim_write
        self._appended = False

    def sql(self, query, params=()):
        from db.fake import FakeStore

        self._appended = True
        if not isinstance(self._inner, FakeStore):
            return self._inner.sql(query, params)
        assert query.startswith('UPDATE "ChatbotConversations"')
        row = self._inner.get("ChatbotConversations", params["id"])
        old = row.get("messages") or []
        row["messages"] = old + json.loads(params["msgs"])
        row["message_count"] = len(old) + params["added"]
        row.update(json.loads(params["scalars"]))
        self._inner.replace("ChatbotConversations", params["id"], row)
        return []

    def _before_trim_write(self):
        if self._appended and self._on_trim_write is not None:
            hook, self._on_trim_write = self._on_trim_write, None
            hook()

    def update(self, *args, **kwargs):
        self._before_trim_write()
        return self._inner.update(*args, **kwargs)

    def replace_if(self, *args, **kwargs):
        self._before_trim_write()
        return super().replace_if(*args, **kwargs)


def _seed_at_cap(conv, store):
    """_seed, with older chat messages ahead of the pending one up to exactly
    MAX_MESSAGES_PER_CONVERSATION, so the next append crosses the cap."""
    cid, mid = _seed(conv, store)
    filler = [conv.new_message("user" if i % 2 == 0 else "assistant", content=f"m{i}")
              for i in range(conv.MAX_MESSAGES_PER_CONVERSATION - 1)]
    msgs = filler + conv.get_conversation(None, "u1", cid)["messages"]
    store.update(conv.TABLE, cid, {"messages": msgs, "message_count": len(msgs)})
    return cid, mid


def test_trim_past_the_cap_cannot_undo_a_claim(conv, store, monkeypatch):
    """Past the cap every append trims. The trim used to rewrite every
    message from its own read, so a claim landing between that read and its
    write was undone: the message went back to pending, and a later Approve
    ran the tool a second time."""
    cid, mid = _seed_at_cap(conv, store)
    claim = dict(expect_status="pending_confirmation", changes={"status": "executing"})
    claimed = []
    monkeypatch.setattr(conv, "store", _AppendStore(store, on_trim_write=lambda: claimed.append(
        conv.transition_message(None, "u1", cid, mid, **claim))))
    conv.append_messages(None, "u1", cid, [conv.new_message("assistant", content="late reply")])
    assert len(claimed) == 1 and claimed[0] is not None
    doc = conv.get_conversation(None, "u1", cid)
    cap = conv.MAX_MESSAGES_PER_CONVERSATION
    assert len(doc["messages"]) == doc["message_count"] == cap
    assert doc["messages"][0]["content"] == "m1" and doc["messages"][-1]["content"] == "late reply"
    assert conv.find_message(doc, mid)["status"] == "executing"
    assert conv.transition_message(None, "u1", cid, mid, **claim) is None


def test_an_approval_inside_the_trim_window_runs_the_tool_once(conv, store, monkeypatch):
    """End to end on the MCP path: an approval that lands while an append is
    trimming (a chat turn finishing in a long conversation) runs the tool,
    and a later Approve of the same card is refused."""
    from chatbot import mcp_bridge

    cid, mid = _seed_at_cap(conv, store)
    calls = []
    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           executor=lambda ctx, args: calls.append(dict(args)) or {"done": True})
    monkeypatch.setattr(mcp_bridge, "get_tool", lambda n: tool if n == "fake_write" else None)

    def approve():
        return mcp_bridge.resolve_mcp_pending(conn=None, user={"id": "u1", "username": "op"},
                                              conversation_id=cid, message_id=mid, approved=True)

    first = []
    monkeypatch.setattr(conv, "store", _AppendStore(store, on_trim_write=lambda: first.append(approve())))
    conv.append_messages(None, "u1", cid, [conv.new_message("assistant", content="late reply")])
    assert calls == [{"qty": 1}] and [msg["role"] for msg in first[0]] == ["tool"]
    with pytest.raises(ValueError, match="no pending tool"):
        approve()
    assert calls == [{"qty": 1}]
    doc = conv.get_conversation(None, "u1", cid)
    assert len(doc["messages"]) == doc["message_count"] == conv.MAX_MESSAGES_PER_CONVERSATION
    assert conv.find_message(doc, mid)["status"] == "complete"
    assert [(msg["role"], msg.get("content")) for msg in doc["messages"][-2:]] == [
        ("assistant", "late reply"), ("tool", json.dumps({"done": True}))]


def test_a_trim_that_loses_every_swap_does_not_fail_the_append(conv, store, monkeypatch):
    """The batch is already written when the trim runs. A trim that loses
    every swap leaves the conversation over the cap until the next append,
    instead of failing a write that landed (ConversationBusyError is a
    ValueError, which the API turns into a 400)."""
    cid, _ = _seed_at_cap(conv, store)
    monkeypatch.setattr(conv, "store", _AppendStore(store, always_lose=True))
    conv.append_messages(None, "u1", cid, [conv.new_message("assistant", content="late reply")])
    doc = conv.get_conversation(None, "u1", cid)
    assert len(doc["messages"]) == doc["message_count"] == conv.MAX_MESSAGES_PER_CONVERSATION + 1
    assert doc["messages"][-1]["content"] == "late reply"


# ── after the tool ran, nothing may drop its result ────────────────────────


def _confirm_real_resume(conv, store, monkeypatch, executor):
    """A fake_write approval on /confirm-tool with the REAL
    _resume_after_tool_results. Returns (orchestration, conv_id, message_id,
    persisted messages)."""
    from chatbot import orchestration

    cid, mid = _seed(conv, store, source="orchestration")
    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           render_only=False, executor=executor)
    monkeypatch.setattr(orchestration, "get_tool", lambda n: tool if n == "fake_write" else None)
    persisted = []
    monkeypatch.setattr(conv, "append_messages", lambda c, u, cid_, msgs: persisted.extend(msgs))
    return orchestration, cid, mid, persisted


def test_confirm_tool_keeps_the_result_when_the_turn_cannot_resume(conv, store, monkeypatch):
    # The model was deleted (or lost its key) while the approval waited. The
    # order is placed; a 400 "model not found" with no record of it invites a
    # second order.
    ran = []
    orchestration, cid, mid, persisted = _confirm_real_resume(
        conv, store, monkeypatch, lambda ctx, args: ran.append(args) or {"placed": True})

    def gone(conn, model_id):
        raise ValueError("Model m1 not found. Open the chatbot settings to pick another.")

    monkeypatch.setattr(orchestration, "_resolve_model", gone)
    out = orchestration.confirm_pending_tool(None, {"id": "u1"}, cid, mid, True)
    assert ran == [{"qty": 1}]
    tool_msgs = [m for m in out if m["role"] == "tool"]
    assert len(tool_msgs) == 1 and json.loads(tool_msgs[0]["content"]) == {"placed": True}
    assert [m["id"] for m in persisted] == [m["id"] for m in out]
    assert "not found" in out[-1]["content"] and out[-1]["role"] == "assistant"
    assert conv.find_message(conv.get_conversation(None, "u1", cid), mid)["status"] == "complete"


@pytest.mark.parametrize("payload", [{"type": "block"}, {"type": "block", "block": "x"}])
def test_confirm_tool_survives_a_malformed_block_result(conv, store, monkeypatch, payload):
    ran = []
    orchestration, cid, mid, _ = _confirm_real_resume(
        conv, store, monkeypatch, lambda ctx, args: ran.append(args) or payload)
    monkeypatch.setattr(orchestration, "_resume_after_tool_results",
                        lambda conn, user, conv_id, appended: appended)
    out = orchestration.confirm_pending_tool(None, {"id": "u1"}, cid, mid, True)
    assert len(ran) == 1 and out[0]["role"] == "tool" and "blocks" not in out[0]


@pytest.mark.parametrize("payload", [{"type": "block"}, {"type": "block", "block": "x"}])
def test_mcp_confirm_survives_a_malformed_block_result(conv, store, monkeypatch, payload):
    from chatbot import mcp_bridge

    cid, mid = _seed(conv, store)
    ran = []
    tool = SimpleNamespace(name="fake_write", safety="write", description="",
                           executor=lambda ctx, args: ran.append(args) or payload)
    monkeypatch.setattr(mcp_bridge, "get_tool", lambda n: tool if n == "fake_write" else None)
    persisted = []
    monkeypatch.setattr(conv, "append_messages", lambda c, u, cid_, msgs: persisted.extend(msgs))
    out = mcp_bridge.resolve_mcp_pending(conn=None, user={"id": "u1"}, conversation_id=cid,
                                         message_id=mid, approved=True)
    assert len(ran) == 1 and out[0]["role"] == "tool" and persisted == out



# -- approval expiry (MCP security review finding C-10) -------------------------------------------------


def _expire_after(store, minutes):
    """The operator's chatbot approval expiry, as the app's MCP settings save it."""
    import mcp_settings

    store.insert("McpSettings", {"id": "settings", "chatbot_approval_ttl_min": minutes}, conflict="replace")
    mcp_settings.invalidate_cache()


def _age(conv, store, cid, mid, minutes):
    """Make the pending message minutes old."""
    from datetime import datetime, timedelta

    doc = store.get(conv.TABLE, cid)
    messages = [dict(m) for m in doc["messages"]]
    for m in messages:
        if m["id"] == mid:
            m["created_at"] = (datetime.utcnow() - timedelta(minutes=minutes)).isoformat() + "Z"
    store.update(conv.TABLE, cid, {"messages": messages})


def _path(name, conv, store, monkeypatch):
    appended = []
    handle = (_mcp if name == "mcp_confirm" else _confirm)(conv, store, monkeypatch)
    monkeypatch.setattr(conv, "append_messages", lambda c, u, cid_, msgs: appended.extend(msgs))
    handle.recorded = appended
    return handle


@pytest.mark.parametrize("name", ["mcp_confirm", "confirm_tool"])
def test_an_expired_approval_never_runs(conv, store, monkeypatch, name):
    h = _path(name, conv, store, monkeypatch)
    _expire_after(store, 30)
    _age(conv, store, h.cid, h.mid, 31)
    with pytest.raises(ValueError, match="expired"):
        h.approve()
    assert h.calls == []
    msg = conv.find_message(conv.get_conversation(None, "u1", h.cid), h.mid)
    assert msg["status"] == conv.STATUS_COMPLETE and msg.get("pending_tool") is None
    assert [json.loads(m["content"])["error"] for m in h.recorded] == ["approval_expired"]
    with pytest.raises(ValueError):
        h.approve()                                   # nothing pending any more
    assert h.calls == []


@pytest.mark.parametrize("name", ["mcp_confirm", "confirm_tool"])
def test_an_approval_inside_the_expiry_runs_once(conv, store, monkeypatch, name):
    h = _path(name, conv, store, monkeypatch)
    _expire_after(store, 30)
    _age(conv, store, h.cid, h.mid, 29)
    h.approve()
    assert h.calls == [{"qty": 1}]


@pytest.mark.parametrize("name", ["mcp_confirm", "confirm_tool"])
def test_with_no_expiry_set_an_old_approval_still_runs(conv, store, monkeypatch, name):
    # Today's behaviour stays the default: nothing expires until the operator sets a limit.
    h = _path(name, conv, store, monkeypatch)
    _age(conv, store, h.cid, h.mid, 60 * 24 * 30)
    h.approve()
    assert h.calls == [{"qty": 1}]


@pytest.mark.parametrize("name", ["mcp_confirm", "confirm_tool"])
def test_a_decline_is_never_blocked_by_the_expiry(conv, store, monkeypatch, name):
    h = _path(name, conv, store, monkeypatch)
    _expire_after(store, 30)
    _age(conv, store, h.cid, h.mid, 31)
    h.decline()
    assert h.calls == []


@pytest.mark.parametrize("name", ["mcp_confirm", "confirm_tool"])
def test_unreadable_settings_refuse_the_approval_and_keep_it_pending(conv, store, monkeypatch, name):
    import mcp_settings

    h = _path(name, conv, store, monkeypatch)
    broken = SimpleNamespace(get=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    monkeypatch.setattr(mcp_settings, "store", broken)
    mcp_settings.invalidate_cache()
    with pytest.raises(ValueError, match="unavailable"):
        h.approve()
    assert h.calls == []
    msg = conv.find_message(conv.get_conversation(None, "u1", h.cid), h.mid)
    assert msg["status"] == "pending_confirmation"
