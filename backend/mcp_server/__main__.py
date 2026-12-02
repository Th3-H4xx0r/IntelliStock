"""python -m mcp_server: the MCP server on uvicorn, port 8090.

Settings come from the environment, with two additions:

- MCP_SERVICE_TOKEN and MCP_TOTP_ENC_KEY, when the environment has none, from
  the files the api generated in the shared secrets volume (MCP_SECRETS_DIR).
- The sign-in settings the operator saved in the IntelliStock app, from one
  sync with the api before the server is built (settings_sync.startup_sync).
  They win over the environment; without an answer the environment applies
  and the running server's first sync restarts it if they differ.

When the settings are missing or invalid the container does not crash-loop: it
serves build_unconfigured_app (/healthz, 503 elsewhere) and logs one line per
problem. When the sign-in settings saved in the app change, the server exits
with RESTART_EXIT_CODE and Docker's restart policy (unless-stopped) starts it
again on the new ones; the switch itself (MCP on or off) applies without a
restart.

uvicorn runs the app object directly, so there is one worker process; sign-in
relies on that (its throttle locks live in the process). The access log stays
off because query strings carry login-transaction and enrollment tokens, and
proxy headers are not trusted.
"""
import asyncio
import logging
import os
import sys
import time

import uvicorn

from mcp_server.api_client import ApiClient
from mcp_server.app import build_app, build_deps, build_unconfigured_app
from mcp_server.config import PORT, SettingsError, load_settings
from mcp_server.settings_sync import (
    SettingsSync, merged_env, startup_sync, with_derived_rp_id, with_secret_files,
)

LISTEN_HOST = "0.0.0.0"
UNCONFIGURED_LOG_LEVEL = "info"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# EX_TEMPFAIL: "start me again"; Docker's restart policy does.
RESTART_EXIT_CODE = 75
# uvicorn's level names (config.LOG_LEVELS) as levels for the service's own loggers.
_LEVELS = {"critical": logging.CRITICAL, "error": logging.ERROR, "warning": logging.WARNING, "info": logging.INFO,
           "debug": logging.DEBUG, "trace": logging.DEBUG}


def _quiet_http_client_logs() -> None:
    """httpx logs every request URL at INFO, tool paths and query arguments included."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _unconfigured(errors, base_env, restart):
    """The idle app, syncing with the api when it has a service token to do it with."""
    token = (base_env.get("MCP_SERVICE_TOKEN") or "").strip()
    if not token:
        return build_unconfigured_app(errors)
    api = ApiClient((base_env.get("MCP_API_BASE") or "http://api:8012").strip(), token, timeout_s=10.0)
    sync = SettingsSync(api, base_env=base_env, settings=None, clock=time.time,
                        on_restart=restart, problems=errors)
    return build_unconfigured_app(errors, sync=sync, api=api)


def fetch_startup_answer(env) -> "dict | None":
    """The api's sync answer before the server is built, or None (its own event loop; never raises)."""
    try:
        return asyncio.run(startup_sync(env))
    except Exception as exc:
        logging.getLogger(__name__).warning("Startup settings sync failed (%s); using the environment.",
                                            type(exc).__name__)
        return None


LIMIT_CONCURRENCY = 64          # connections and tasks at once; beyond it uvicorn answers 503
KEEP_ALIVE_S = 5
MAX_REQUEST_HEAD_BYTES = 16_384


def main() -> None:
    _quiet_http_client_logs()
    base_env = with_secret_files(os.environ)
    answer = fetch_startup_answer(base_env)
    server_box = {}
    restart = {"asked": False}

    def on_restart(reason: str) -> None:
        logging.getLogger(__name__).warning("Restarting: %s.", reason)
        restart["asked"] = True
        server = server_box.get("server")
        if server is not None:
            server.should_exit = True

    try:
        settings = load_settings(with_derived_rp_id(merged_env(base_env, answer)))
    except SettingsError as exc:
        logging.basicConfig(level=_LEVELS[UNCONFIGURED_LOG_LEVEL], format=LOG_FORMAT)
        app, log_level = _unconfigured(exc.errors, base_env, on_restart), UNCONFIGURED_LOG_LEVEL
    else:
        logging.basicConfig(level=_LEVELS[settings.log_level], format=LOG_FORMAT)
        app = build_app(build_deps(settings, base_env=base_env, initial_sync=answer, on_restart=on_restart))
        log_level = settings.log_level
    # proxy_headers stays off: the client's address comes from exposure.client_ip, which reads a forwarding
    # header only from a trusted proxy. The limits bound what one client can hold: connections at once,
    # an idle keep-alive, and the size of an unfinished request head (slow headers are the proxy's to cut).
    server = uvicorn.Server(uvicorn.Config(app, host=LISTEN_HOST, port=PORT, proxy_headers=False,
                                           server_header=False, date_header=False, access_log=False,
                                           log_level=log_level, limit_concurrency=LIMIT_CONCURRENCY,
                                           timeout_keep_alive=KEEP_ALIVE_S,
                                           h11_max_incomplete_event_size=MAX_REQUEST_HEAD_BYTES))
    server_box["server"] = server
    server.run()
    if restart["asked"]:
        sys.exit(RESTART_EXIT_CODE)
    if not server.started:
        sys.exit(3)


if __name__ == "__main__":
    main()
