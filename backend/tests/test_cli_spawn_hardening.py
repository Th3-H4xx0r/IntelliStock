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


# ── codex-cli ──────────────────────────────────────────────────────────────

import ast  # noqa: E402

import chatbot.codex_cli_provider as cxp  # noqa: E402


@pytest.fixture
def codex_spawn(monkeypatch, tmp_path):
    for name in _CANARIES + ("LANGFUSE_SECRET_KEY", "USER_DB_PASSWORD", "HOME_ASSISTANT_TOKEN"):
        monkeypatch.setenv(name, "canary-" + name)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(cxp, "_resolve_cli_path", lambda p=None: "/usr/local/bin/codex")
    cxp._VERSION_CACHE.clear()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append({"argv": list(argv), **kwargs})
        return types.SimpleNamespace(stdout="codex 1.0\n", stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def _assert_clean(env):
    assert isinstance(env, dict), "codex inherited the whole server environment"
    leaked = {k for k in env if "canary-" in str(env[k])}
    assert not leaked, "server secrets reached the codex child: %s" % sorted(leaked)


def test_codex_child_env_keeps_what_codex_needs_and_no_secret(codex_spawn):
    env = cxp._codex_child_env()
    _assert_clean(env)
    assert env["PATH"] == os.environ["PATH"] and env["HOME"] == os.environ["HOME"]
    assert env["CODEX_HOME"] == os.environ["CODEX_HOME"]


@pytest.mark.parametrize("call", [
    lambda: cxp.get_version("codex"),
    lambda: cxp._probe_auth_uncached("/usr/local/bin/codex"),
    lambda: cxp.logout("codex"),
])
def test_codex_run_sites_pass_the_allowlisted_env(codex_spawn, call):
    call()
    assert codex_spawn
    for c in codex_spawn:
        _assert_clean(c.get("env"))


def test_codex_installer_env_does_not_match_secrets_by_prefix(codex_spawn):
    _assert_clean(cxp.CodexInstaller._sanitized_env())


def test_every_codex_spawn_site_sets_env_and_none_copies_os_environ():
    src = open(cxp.__file__, encoding="utf-8").read()
    assert "os.environ.copy()" not in src
    sites = [
        n for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"
        and n.func.attr in ("run", "Popen", "check_output", "call")
    ]
    assert len(sites) >= 6
    for n in sites:
        assert any(k.arg == "env" for k in n.keywords), "spawn at line %d has no env=" % n.lineno
