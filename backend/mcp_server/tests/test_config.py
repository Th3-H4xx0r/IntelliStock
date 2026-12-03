"""Settings: every variable validated in one pass, secrets never echoed."""
import base64
import os

import pytest

from mcp_server.config import (
    ACCESS_TOKEN_TTL_S,
    API_MAX_RESPONSE_BYTES,
    AUTH_CODE_TTL_S,
    CLIENT_HEADER_VALUE,
    ENROLL_TTL_S,
    ERROR_DETAIL_MAX_CHARS,
    LOGIN_TXN_TTL_S,
    MAX_DIRECT_TOOLS,
    PORT,
    REFRESH_ABS_LIFETIME_S,
    REFRESH_REUSE_GRACE_S,
    RESULT_CAP_BYTES,
    SCOPE,
    SettingsError,
    load_settings,
)


def _errors(env):
    with pytest.raises(SettingsError) as info:
        load_settings(env)
    assert isinstance(info.value, ValueError)
    return info.value.errors


def _names(errors, name):
    """Messages about one variable. Every message starts with the variable it is about, and
    a message about another variable may still mention this one (MCP_RP_ID's names
    MCP_PUBLIC_BASE), so a substring match would let one rule stand in for another."""
    return [message for message in errors if message.startswith(name + " ")]


PUBLIC_BASE_FORMAT = "MCP_PUBLIC_BASE must be https://host[:port]"


def test_constants_match_the_contract():
    assert ACCESS_TOKEN_TTL_S == 900
    assert REFRESH_ABS_LIFETIME_S == 2_592_000
    assert REFRESH_REUSE_GRACE_S == 120
    assert AUTH_CODE_TTL_S == 120
    assert LOGIN_TXN_TTL_S == 600
    assert ENROLL_TTL_S == 600
    assert RESULT_CAP_BYTES == 102_400
    assert ERROR_DETAIL_MAX_CHARS == 500
    assert SCOPE == "mcp"
    assert CLIENT_HEADER_VALUE == "jarvis"
    assert API_MAX_RESPONSE_BYTES == 10 * 1024 * 1024
    assert MAX_DIRECT_TOOLS == 40
    assert PORT == 8090


def test_load_settings_valid(env):
    s = load_settings(env)
    assert s.resource_url == env["MCP_PUBLIC_BASE"] + "/mcp"
    assert s.issuer == env["MCP_PUBLIC_BASE"] == "https://s7.tail.ts.net:8443"
    assert s.public_origin == "https://s7.tail.ts.net:8443"
    assert s.rp_id == "s7.tail.ts.net"
    assert s.api_base == "http://api:8012"
    assert s.service_token == env["MCP_SERVICE_TOKEN"]
    assert s.jarvis_client_id == "jarvis"
    assert s.jarvis_redirect_uri == "http://127.0.0.1:33418/callback"
    assert s.redirect_origin == "http://127.0.0.1:33418"
    assert s.master_key == bytes(range(32))
    assert s.data_dir == env["MCP_DATA_DIR"]
    assert s.db_path == os.path.join(env["MCP_DATA_DIR"], "mcp_auth.sqlite3")
    assert s.extra_allowed_hosts == ()
    assert s.allowed_hosts == ("s7.tail.ts.net:8443",)
    assert s.log_level == "info"
    assert s.api_timeout_s == 60.0
    assert s.schema_poll_s == 60.0


def test_settings_fixture_is_loaded_from_env(settings, env):
    assert settings == load_settings(env)


def test_defaults_apply_when_unset_or_blank(env):
    for name in ("MCP_API_BASE", "MCP_DATA_DIR", "MCP_JARVIS_CLIENT_ID", "MCP_LOG_LEVEL"):
        env.pop(name, None)
    # compose passes ${VAR:-} through as an empty string: blank means unset
    env["MCP_EXTRA_ALLOWED_HOSTS"] = ""
    env["MCP_API_TIMEOUT_S"] = "  "
    s = load_settings(env)
    assert s.api_base == "http://api:8012"
    assert s.data_dir == "/data"
    assert s.db_path == "/data/mcp_auth.sqlite3"
    assert s.jarvis_client_id == "jarvis"
    assert s.log_level == "info"
    assert s.extra_allowed_hosts == ()
    assert s.api_timeout_s == 60.0
    assert s.schema_poll_s == 60.0


def test_collects_every_error():
    errors = _errors({})
    for name in ("MCP_PUBLIC_BASE", "MCP_RP_ID", "MCP_SERVICE_TOKEN", "MCP_TOTP_ENC_KEY"):
        assert _names(errors, name), name
    # the variables with defaults, and the optional legacy client's callback, are not reported
    for name in ("MCP_API_BASE", "MCP_DATA_DIR", "MCP_JARVIS_CLIENT_ID", "MCP_JARVIS_REDIRECT_URI", "MCP_LOG_LEVEL"):
        assert not _names(errors, name), name


def test_the_legacy_client_callback_is_optional(env):
    from mcp_server.clients import ClientRegistry
    from mcp_server.pages import security_headers

    del env["MCP_JARVIS_REDIRECT_URI"]
    s = load_settings(env)
    assert (s.jarvis_redirect_uri, s.redirect_origin) == (None, None)
    registry = ClientRegistry(s)
    assert registry.lookup(s.jarvis_client_id) is None and not registry.is_builtin(s.jarvis_client_id)
    csp = security_headers(s)["Content-Security-Policy"]
    assert "form-action 'self';" in csp
    assert "form-action 'self' https://claude.ai;" in security_headers(
        s, redirect_origin="https://claude.ai")["Content-Security-Policy"]


def test_collects_errors_across_variables(env):
    env["MCP_PUBLIC_BASE"] = "https://h/x"
    env["MCP_RP_ID"] = "h"  # consistent with the host, so only the public-base rule can fire
    env["MCP_SERVICE_TOKEN"] = "short"
    env["MCP_LOG_LEVEL"] = "verbose"
    errors = _errors(env)
    assert len(errors) == 3, errors
    (public_base,) = _names(errors, "MCP_PUBLIC_BASE")
    assert public_base.startswith(PUBLIC_BASE_FORMAT)
    (token,) = _names(errors, "MCP_SERVICE_TOKEN")
    assert token == "MCP_SERVICE_TOKEN must be at least 32 bytes"
    (level,) = _names(errors, "MCP_LOG_LEVEL")
    assert level.startswith("MCP_LOG_LEVEL must be one of ")


# rp_id matches each value's host, so the MCP_RP_ID rule stays quiet and the only
# error left is the public-base format rule's.
@pytest.mark.parametrize("value, rp_id", [
    ("https://h/", "h"),
    ("https://h/x", "h"),
    ("http://h.ts.net", "h.ts.net"),
    ("https://h?x=1", "h"),
    ("https://h?", "h"),
    ("https://h#frag", "h"),
    ("https://user:pw@h.ts.net", "h.ts.net"),
    ("https://h.ts.net:", "h.ts.net"),
    ("https://h.ts.net:0", "h.ts.net"),
    ("https://h.ts.net:70000", "h.ts.net"),
    ("https://H.ts.net", "h.ts.net"),
    ("HTTPS://h.ts.net", "h.ts.net"),
    ("ftp://h.ts.net", "h.ts.net"),
    ("h.ts.net", "h.ts.net"),
    ("https://", "h"),
    # urlsplit itself raises ValueError for these; that must still be a SettingsError.
    ("https://[hunter2]:8443", "h"),
    ("https://[abc:8443", "h"),
    # A browser never puts the default port in Origin, so every sign-in POST would be refused.
    ("https://h.ts.net:443", "h.ts.net"),
    ("http://127.0.0.1:80", "127.0.0.1"),
])
def test_public_base_rejected(env, value, rp_id):
    env["MCP_PUBLIC_BASE"] = value
    env["MCP_RP_ID"] = rp_id
    errors = _errors(env)
    assert len(errors) == 1, errors
    assert errors[0].startswith(PUBLIC_BASE_FORMAT)


@pytest.mark.parametrize("value, rp_id", [
    ("https://h.ts.net:8443", "h.ts.net"),
    ("https://h.ts.net", "h.ts.net"),
    ("http://127.0.0.1:8090", "127.0.0.1"),
])
def test_public_base_accepted(env, value, rp_id):
    env["MCP_PUBLIC_BASE"] = value
    env["MCP_RP_ID"] = rp_id
    s = load_settings(env)
    assert s.public_base == value
    assert s.issuer == value
    assert s.resource_url == value + "/mcp"


def test_public_base_value_never_echoed(env):
    env["MCP_PUBLIC_BASE"] = "https://user:hunter2-secret@h.ts.net"
    env["MCP_RP_ID"] = "h.ts.net"
    errors = _errors(env)
    assert [message for message in errors if message.startswith(PUBLIC_BASE_FORMAT)] == errors
    assert "hunter2-secret" not in " ".join(errors)


@pytest.mark.parametrize("rp_id, ok", [
    ("s7.tail.ts.net", True),
    ("tail.ts.net", True),
    ("evil.net", False),
    ("il.ts.net", False),
    ("s7.tail.ts.net.evil", False),
    ("S7.tail.ts.net", False),
    ("https://s7.tail.ts.net", False),
    ("s7.tail.ts.net:8443", False),
])
def test_rp_id_must_match_host(env, rp_id, ok):
    env["MCP_RP_ID"] = rp_id
    if ok:
        assert load_settings(env).rp_id == rp_id
    else:
        assert _names(_errors(env), "MCP_RP_ID")


def test_rp_id_on_ip_host_must_be_exact(env):
    env["MCP_PUBLIC_BASE"] = "http://127.0.0.1:8090"
    env["MCP_RP_ID"] = "0.0.1"
    assert _names(_errors(env), "MCP_RP_ID")


@pytest.mark.parametrize("uri", [
    "http://127.0.0.1:33418/callback",
    "http://127.0.0.1:10/callback",
    "http://127.0.0.1:65535/callback",
])
def test_redirect_uri_loopback_accepted(env, uri):
    env["MCP_JARVIS_REDIRECT_URI"] = uri
    s = load_settings(env)
    assert s.jarvis_redirect_uri == uri
    assert s.redirect_origin == uri[: -len("/callback")]


@pytest.mark.parametrize("uri", [
    "http://localhost:33418/callback",
    "https://127.0.0.1:33418/callback",
    "http://127.0.0.1:33418/cb",
    "http://127.0.0.1:0/callback",
    "http://127.0.0.1:70000/callback",
    "http://127.0.0.1:65536/callback",
    "http://127.0.0.1:7/callback",
    "http://127.0.0.1/callback",
    "http://127.0.0.1:33418/callback/",
    "http://127.0.0.1:33418/callback?x=1",
    "http://127.0.0.1:033418/callback",
    "http://127.0.0.2:33418/callback",
])
def test_redirect_uri_exact_loopback(env, uri):
    env["MCP_JARVIS_REDIRECT_URI"] = uri
    assert _names(_errors(env), "MCP_JARVIS_REDIRECT_URI")


def test_service_token_min_32_bytes(env):
    env["MCP_SERVICE_TOKEN"] = "t" * 31
    errors = _errors(env)
    assert _names(errors, "MCP_SERVICE_TOKEN")
    assert "t" * 31 not in " ".join(errors)
    env["MCP_SERVICE_TOKEN"] = "t" * 32
    assert load_settings(env).service_token == "t" * 32


@pytest.mark.parametrize("token", [
    "has whitespace " + "x" * 32,
    "x" * 32 + "\n",
    "\u00e9" * 32,
])
def test_service_token_must_be_header_safe(env, token):
    env["MCP_SERVICE_TOKEN"] = token
    errors = _errors(env)
    assert _names(errors, "MCP_SERVICE_TOKEN")
    assert token.strip() not in " ".join(errors)


def test_master_key_exactly_32_bytes(env):
    for size in (31, 33, 16, 0):
        raw = os.urandom(size)
        for encoded in (base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode()):
            env["MCP_TOTP_ENC_KEY"] = encoded or "="
            errors = _errors(env)
            assert _names(errors, "MCP_TOTP_ENC_KEY"), (size, encoded)
            if encoded:
                assert encoded not in " ".join(errors)


def test_master_key_std_and_urlsafe_accepted(env):
    raw = bytes([0xFB, 0xFF, 0xBF]) * 10 + b"\xfe\xff"  # forces + / and - _ in the encodings
    assert len(raw) == 32
    std = base64.b64encode(raw).decode()
    urlsafe = base64.urlsafe_b64encode(raw).decode()
    assert "+" in std or "/" in std
    assert "-" in urlsafe or "_" in urlsafe
    for encoded in (std, urlsafe, urlsafe.rstrip("="), " " + std + "\n"):
        env["MCP_TOTP_ENC_KEY"] = encoded
        assert load_settings(env).master_key == raw, encoded


@pytest.mark.parametrize("value", [
    "not base64 at all!!",
    "AAAA" * 10 + "A",
    base64.b64encode(bytes(range(32))).decode()[:-4] + "-+==",
])
def test_master_key_must_be_base64(env, value):
    env["MCP_TOTP_ENC_KEY"] = value
    errors = _errors(env)
    assert _names(errors, "MCP_TOTP_ENC_KEY")
    assert value not in " ".join(errors)


def test_allowed_hosts(env):
    env["MCP_EXTRA_ALLOWED_HOSTS"] = " s7:8443 , 127.0.0.1:8090,, localhost "
    s = load_settings(env)
    assert s.extra_allowed_hosts == ("s7:8443", "127.0.0.1:8090", "localhost")
    assert s.allowed_hosts == ("s7.tail.ts.net:8443", "s7:8443", "127.0.0.1:8090", "localhost")


def test_allowed_hosts_without_port(env):
    env["MCP_PUBLIC_BASE"] = "https://s7.tail.ts.net"
    assert load_settings(env).allowed_hosts == ("s7.tail.ts.net",)


@pytest.mark.parametrize("entry", ["https://s7:8443", "s7/x", "user@s7", "s7:*", "s7:99999", "S7"])
def test_extra_allowed_hosts_must_be_host_port(env, entry):
    env["MCP_EXTRA_ALLOWED_HOSTS"] = "ok.example," + entry
    assert _names(_errors(env), "MCP_EXTRA_ALLOWED_HOSTS")


def test_extra_allowed_hosts_errors_give_positions_not_values(env):
    env["MCP_EXTRA_ALLOWED_HOSTS"] = "ok.example, https://u:pw-secret@h, fine:443, bad host"
    (message,) = _names(_errors(env), "MCP_EXTRA_ALLOWED_HOSTS")
    assert "2, 4" in message
    assert "pw-secret" not in message


@pytest.mark.parametrize("value", ["ftp://api:8012", "http://api:8012/x", "http://u:p@api:8012",
                                   "http://api:8012?x=1", "api:8012", "http://",
                                   "http://[hunter2]:8012", "http://[abc:8012"])
def test_api_base_rejected(env, value):
    env["MCP_API_BASE"] = value
    errors = _errors(env)
    assert _names(errors, "MCP_API_BASE")
    assert "hunter2" not in " ".join(errors)


def test_api_base_trailing_slash_dropped(env):
    env["MCP_API_BASE"] = "http://api:8012/"
    assert load_settings(env).api_base == "http://api:8012"


def test_data_dir_must_be_absolute(env):
    env["MCP_DATA_DIR"] = "relative/data"
    assert _names(_errors(env), "MCP_DATA_DIR")


@pytest.mark.parametrize("value", ["", "has space", "x" * 65, "jar/vis"])
def test_client_id_rules(env, value):
    env["MCP_JARVIS_CLIENT_ID"] = value
    if value == "":
        assert load_settings(env).jarvis_client_id == "jarvis"
    else:
        assert _names(_errors(env), "MCP_JARVIS_CLIENT_ID")


def test_log_level(env):
    env["MCP_LOG_LEVEL"] = "DEBUG"
    assert load_settings(env).log_level == "debug"
    env["MCP_LOG_LEVEL"] = "verbose"
    assert _names(_errors(env), "MCP_LOG_LEVEL")
    # uvicorn's trace level logs every request's ASGI scope, and so the query string: an enrollment
    # link's token or a login transaction's id, which is why the access log is off.
    env["MCP_LOG_LEVEL"] = "trace"
    assert _names(_errors(env), "MCP_LOG_LEVEL") == [
        "MCP_LOG_LEVEL must be one of critical, error, warning, info, debug"]


@pytest.mark.parametrize("name", ["MCP_API_TIMEOUT_S", "MCP_SCHEMA_POLL_S"])
def test_seconds_must_be_positive_finite(env, name):
    env[name] = "12.5"
    s = load_settings(env)
    assert (s.api_timeout_s if name == "MCP_API_TIMEOUT_S" else s.schema_poll_s) == 12.5
    for bad in ("0", "-1", "nan", "inf", "abc"):
        env[name] = bad
        assert _names(_errors(env), name), bad


def test_repr_hides_secrets(env):
    s = load_settings(env)
    text = repr(s)
    assert env["MCP_SERVICE_TOKEN"] not in text
    assert repr(s.master_key) not in text
    assert repr(s.public_base) in text  # positive control: the repr does show the fields that are not secret
