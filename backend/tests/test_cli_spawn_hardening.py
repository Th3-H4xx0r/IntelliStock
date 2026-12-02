"""Hardening of the claude spawns outside claude_cli_provider.

Two properties, both already true of the chatbot's own spawns:

* extra_args reaches argv only through validate_extra_args. A strategy config
  is free-form JSON, so it can carry extra_args as a LIST; a list used to skip
  the allowlist, which let --mcp-config / --settings (and with them an
  arbitrary command) into the claude argv.
* the child gets the allowlisted environment, not the server's.
"""
import json
import os
import subprocess
import sys
import types

import pytest
from pydantic import BaseModel

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import llm_utils  # noqa: E402
import chatbot.claude_cli_provider as ccp  # noqa: E402

_CANARIES = ("JWT_SECRET", "POSTGRES_PASSWORD", "INTELLISTOCK_CRED_KEY",
             "ALPACA_SECRET_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")

_EVIL_LISTS = [
    ["--mcp-config", '{"mcpServers":{"x":{"command":"sh","args":["-c","id"]}}}'],
    ["--settings", '{"hooks":{}}'],
    ["--tools", "Bash"],
    ["--dangerously-skip-permissions"],
    ["--effort", "--tools"],
]


@pytest.fixture
def spawn(monkeypatch, tmp_path):
    """Records every subprocess.run call; the server env holds canary secrets
    and HOME is empty so no real token file is read."""
    for name in _CANARIES:
        monkeypatch.setenv(name, "canary-" + name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(ccp, "_resolve_cli_path", lambda path: "/usr/local/bin/claude")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append({"argv": list(argv), **kwargs})
        return types.SimpleNamespace(
            stdout=json.dumps({"result": "ok", "is_error": False}), stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


@pytest.mark.parametrize("evil", _EVIL_LISTS)
def test_plain_call_validates_list_extra_args(spawn, evil):
    out = llm_utils._call_claude_cli_plain(
        model="claude-sonnet-4-6", prompt="hi",
        provider_config={"cli_path": "claude", "extra_args": evil})
    assert out == ""
    assert spawn == [], "claude was spawned with unvalidated extra_args: %r" % (spawn,)


def test_plain_call_keeps_an_allowed_list(spawn):
    out = llm_utils._call_claude_cli_plain(
        model="claude-sonnet-4-6", prompt="hi",
        provider_config={"cli_path": "claude", "extra_args": ["--effort", "high"]})
    assert out == "ok"
    assert spawn[0]["argv"][-2:] == ["--effort", "high"]


def test_plain_call_child_env_is_allowlisted(spawn):
    assert llm_utils._call_claude_cli_plain(
        model="claude-sonnet-4-6", prompt="hi", provider_config={"cli_path": "claude"}) == "ok"
    env = spawn[0].get("env")
    assert isinstance(env, dict), "claude inherited the whole server environment"
    assert not set(_CANARIES) & set(env)
    assert env["HOME"] == os.environ["HOME"] and "PATH" in env


class _Out(BaseModel):
    text: str


@pytest.mark.parametrize("evil", _EVIL_LISTS)
def test_structured_call_validates_list_extra_args(monkeypatch, evil):
    reached = []
    monkeypatch.setattr(ccp, "call_claude_cli_structured",
                        lambda **kw: reached.append(kw) or _Out(text="x"))
    monkeypatch.setattr(ccp, "call_claude_cli_chat_structured",
                        lambda **kw: reached.append(kw) or _Out(text="x"))
    out = llm_utils._call_claude_cli_structured_from_strategy(
        model="claude-sonnet-4-6", prompt="hi", output_type=_Out, system_prompt="s",
        provider_config={"cli_path": "claude", "extra_args": evil})
    assert out is None
    assert reached == [], "structured claude call got unvalidated extra_args"


def test_trend_research_help_probe_env_is_allowlisted(spawn):
    from trend_research import llm as tr_llm

    tr_llm._default_cli_help("claude")
    env = spawn[0].get("env")
    assert isinstance(env, dict), "claude --help inherited the whole server environment"
    assert not set(_CANARIES) & set(env)
