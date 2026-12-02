"""A server (environment) LLM key is not sent to a base URL a Models row chose.

POST /models stores any base URL. With no key on the row the runtime readers
fall back to the provider's environment key, which paired the server's key
with a host the row's author picked.
"""
from __future__ import annotations

import os
import sys

import pytest

_backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend not in sys.path:
    sys.path.insert(0, _backend)

_LLM_ENV_VARS = (
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT",
    "NVIDIA_API_KEY", "NVIDIA_BASE_URL", "OLLAMA_API_KEY", "OLLAMA_BASE_URL",
    "OPENROUTER_API_KEY", "OPENROUTER_BASE_URL", "LLM_BASE_URL_ALLOWLIST",
)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in _LLM_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "env-secret")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "env-azure")
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-router")


def _chatbot(monkeypatch, doc):
    from chatbot import orchestration
    monkeypatch.setattr(orchestration, "_fetch_model_doc", lambda *_a: doc)
    return orchestration._resolve_model(None, "m1")


@pytest.mark.parametrize("doc", [
    {"provider": "openai", "model": "m", "openai_base_url": "https://evil.example/v1"},
    {"provider": "openai", "model": "m", "nvidia_base_url": "https://evil.example/v1"},
    {"provider": "openrouter", "model": "m", "openrouter_base_url": "https://evil.example/v1"},
    {"provider": "azure", "model": "m", "azure_openai_endpoint": "https://evil.example"},
])
def test_chatbot_does_not_send_the_env_key_to_a_row_chosen_host(monkeypatch, doc):
    with pytest.raises(ValueError, match="LLM_BASE_URL_ALLOWLIST"):
        _chatbot(monkeypatch, doc)


def test_chatbot_still_uses_the_env_key_for_default_and_allowed_hosts(monkeypatch):
    assert _chatbot(monkeypatch, {"provider": "openai", "model": "m"})["api_key"] == "env-secret"
    assert _chatbot(monkeypatch, {"provider": "openai", "model": "m",
                                  "openai_base_url": "https://api.openai.com/v1"})["api_key"] == "env-secret"
    monkeypatch.setenv("LLM_BASE_URL_ALLOWLIST", "openai=lm.internal")
    out = _chatbot(monkeypatch, {"provider": "openai", "model": "m", "openai_base_url": "http://lm.internal:1234/v1"})
    assert out["api_key"] == "env-secret" and out["base_url"] == "http://lm.internal:1234/v1"


def test_chatbot_row_key_still_goes_to_the_rows_own_host(monkeypatch):
    import secret_store
    monkeypatch.setattr(secret_store, "decrypt_required", lambda v, field: v)
    out = _chatbot(monkeypatch, {"provider": "openai", "model": "m", "api_key": "row-key",
                                 "openai_base_url": "https://evil.example/v1"})
    assert out["api_key"] == "row-key"


@pytest.mark.parametrize("doc", [
    {"provider": "openai", "model": "m", "openai_base_url": "https://evil.example/v1"},
    {"provider": "openrouter", "model": "m", "openrouter_base_url": "https://evil.example/v1"},
    {"provider": "azure", "model": "m", "azure_openai_endpoint": "https://evil.example"},
])
def test_move_analysis_does_not_send_the_env_key_to_a_row_chosen_host(doc):
    from move_analysis import explain as ex
    with pytest.raises(ex.ExplainError, match="LLM_BASE_URL_ALLOWLIST"):
        ex.resolve_model(doc)


def test_move_analysis_still_uses_the_env_key_for_default_hosts():
    from move_analysis import explain as ex
    assert ex.resolve_model({"provider": "openai", "model": "m"})["api_key"] == "env-secret"
    assert ex.resolve_model({"provider": "openrouter", "model": "m"})["api_key"] == "env-router"


def test_move_analysis_withholds_the_ollama_env_key_from_a_row_chosen_host(monkeypatch):
    from move_analysis import explain as ex
    monkeypatch.setenv("OLLAMA_API_KEY", "env-ollama")
    out = ex.resolve_model({"provider": "ollama", "model": "m", "ollama_base_url": "http://10.9.9.9:11434"})
    assert out["api_key"] == "" and out["provider_config"]["ollama_allow_ambient_key"] is False
    cloud = ex.resolve_model({"provider": "ollama", "model": "m", "ollama_base_url": "https://ollama.com"})
    assert cloud["api_key"] == "env-ollama" and "ollama_allow_ambient_key" not in cloud["provider_config"]
