"""openai 3.x is built on httpx2 and refuses an httpx.Timeout; the structured
path must hand the SDK its own library's Timeout (2026-12-03: every OpenRouter
structured call failed with "Invalid timeout ... got <class 'httpx.Timeout'>")."""
import pytest

import llm_utils


def test_sdk_http_is_the_library_the_openai_sdk_imports():
    base = pytest.importorskip("openai._base_client")
    http = llm_utils._openai_sdk_http()
    assert hasattr(http, "Timeout")
    expected = getattr(base, "httpx2", None) or getattr(base, "httpx", None)
    assert http is expected


def test_the_sdk_accepts_the_timeout_we_build():
    openai = pytest.importorskip("openai")
    http = llm_utils._openai_sdk_http()
    client = openai.AsyncOpenAI(api_key="test", timeout=http.Timeout(180.0, connect=15.0), max_retries=0)
    assert client.timeout.read == 180.0
