"""The chatbot's internal MCP endpoints authenticate by the per-session token
alone, so the principal a tool runs as must come from the session, never from
the request body."""
import os
import sys
from types import SimpleNamespace

import pytest

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

pytest.importorskip("fastapi")
from fastapi import HTTPException  # noqa: E402


@pytest.fixture
def api(monkeypatch):
    from api import main
    import chatbot.claude_cli_provider as ccp
    import chatbot.mcp_bridge as bridge

    mgr = ccp.ClaudeCliSessionManager()
    monkeypatch.setattr(ccp, "get_session_manager", lambda: mgr)
    seen = []
    monkeypatch.setattr(bridge, "dispatch_mcp_tool_call",
                        lambda **kw: seen.append(kw) or {"ok": True, "result": None})

    def session(user_id):
        sess = ccp._Session(conversation_id="conv-1", model="m", cli_path="claude",
                            system_prompt="s", user_id=user_id)
        mgr._sessions["conv-1"] = sess
        return sess

    return main, session, seen


def _req(token):
    # A loopback peer, as the chatbot MCP server is: once the API-hardening
    # change makes these routes loopback-only, any other peer is a 403.
    return SimpleNamespace(headers={"X-IntelliStock-MCP-Token": token} if token else {},
                           client=SimpleNamespace(host="127.0.0.1"))


def _body(main, **kw):
    return main._McpToolCallBody(conversation_id=kw.pop("conversation_id", "conv-1"),
                                 tool_name="list_instances", **kw)


def test_tool_call_runs_as_the_session_user_not_the_body_user(api):
    main, session, seen = api
    sess = session("owner")
    main.api_mcp_tool_call(_body(main, user_id="someone-else"), _req(sess.mcp_token), conn=None)
    assert seen[0]["user_id"] == "owner"


def test_tool_call_never_takes_the_principal_from_the_body(api):
    # A session with no user must not let the token holder name one.
    main, session, seen = api
    sess = session("")
    main.api_mcp_tool_call(_body(main, user_id="someone-else"), _req(sess.mcp_token), conn=None)
    assert seen[0]["user_id"] == ""


@pytest.mark.parametrize("token,conv,status", [
    ("", "conv-1", 401), ("wrong-token", "conv-1", 401), (None, "conv-2", 403),
])
def test_tool_call_rejects_a_bad_token_or_another_conversation(api, token, conv, status):
    main, session, seen = api
    sess = session("owner")
    with pytest.raises(HTTPException) as e:
        main.api_mcp_tool_call(_body(main, conversation_id=conv),
                               _req(sess.mcp_token if token is None else token), conn=None)
    assert e.value.status_code == status and seen == []
