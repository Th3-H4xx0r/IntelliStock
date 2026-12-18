"""
IntelliStock REST API - Exposes all CLI commands as JSON endpoints.
Auth: JWT Bearer; signup requires SECRET_AUTH_KEY. Default admin created on server startup.
Run from backend: uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
"""

import json
import os
import re
import sys

_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)
os.chdir(_backend_dir)

from dotenv import load_dotenv
load_dotenv(os.path.join(_backend_dir, ".env"))
load_dotenv(os.path.join(os.path.dirname(_backend_dir), ".env"))

import asyncio
import threading
import time
from contextlib import contextmanager
from typing import Annotated, Any, Dict, List, Optional, Union

from fastapi import Body, FastAPI, HTTPException, Depends, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from llm_utils import (
    call_llm_by_provider,
    call_structured_llm_by_provider,
    get_last_plain_llm_call_error,
    get_last_structured_llm_call_metadata,
    get_last_ollama_reasoning,
    normalize_reasoning_effort,
    resolve_api_key_for_provider,
)
from llm_url_policy import (
    ROW_BASE_URL_FIELD,
    BaseUrlInvalid,
    BaseUrlNotAllowed,
    guard_key_for_base_url,
    is_allowed_base_url,
    parse_base_url,
)
from db import pool as db_pool
from db import store as db_store
from db.store import P as _Pred
from auth_utils import (
    create_user,
    get_user_by_username,
    get_user_by_id,
    list_users,
    update_user,
    delete_user,
    verify_password,
    verify_secret_auth_key,
    clear_login_attempts,
    burn_password_check,
    create_access_token,
    login_is_rate_limited,
    record_failed_login,
    record_failed_login_host,
    login_rate_limit_config,
    record_signup_attempt,
    signup_is_rate_limited,
    token_version_of,
    decode_access_token,
    renewed_token_if_stale,
    user_doc_to_public,
    ensure_users_table,
    count_users,
    set_onboarding_completed,
    MIN_PASSWORD_LENGTH,
)
from api.server_config import trusted_proxy_configured, trusted_proxy_entries
from strategies_meta import get_available_strategies
from stock_credential_boundary import StockCredentialError
# Module level so it is monkeypatchable, and because it imports nothing heavier
# than live_readiness -- the Docker import is inside the call.
from deployed_artifact import deployed_artifact_digest
from mcp_policy import mcp_policy
from api import mcp_gate
from interactive_utils import (
    get_conn,
    InstanceExistsError,
    TICKER_PATTERN,
    validate_tickers,
    parse_granularity_to_seconds,
    action_clear_instance_state,
    action_status,
    action_tickers,
    action_add_ticker,
    action_remove_ticker,
    action_prices,
    action_history,
    action_instances,
    action_create_instance,
    action_edit_instance,
    action_get_instance,
    action_delete_instance,
    action_add_stock,
    action_remove_stock,
    action_start_instance,
    action_stop_instance,
    action_terminate_price,
    action_terminate_discover,
    action_start_broker,
    action_discover_control_get,
    action_discover_control_set,
    action_strategies,
    action_get_strategy,
    action_create_strategy,
    action_edit_strategy,
    action_preview_strategy_config_change,
    action_delete_strategy,
    action_link_strategy,
    action_unlink_strategy,
    action_link_brokerage_to_instance,
    action_link_data_brokerage_to_instance,
    action_list_backtests,
    action_create_backtest,
    action_delete_backtest,
    action_stop_backtest,
    action_stop_all_backtests,
    action_pause_backtest,
    action_resume_backtest,
    action_get_backtest_status,
    action_summarize_backtest,
    action_backtest_logs,
    action_list_nexus_graph_builds,
    action_get_nexus_graph_build,
    action_nexus_graph_build_logs,
    action_backtest_best_per_strategy,
    action_graph_backtest_data,
    action_get_backtest_playback_data,
    action_agent_control_get,
    action_agent_control_set,
    action_agent_restart,
    action_resume_timer,
    action_agent_increment_backtest_count,
    action_list_ai_backtest_results,
    action_insert_ai_backtest_result,
    action_agent_get_best,
    action_agent_set_best,
    action_agent_get_top5,
    action_agent_update_top5,
    action_digest_control_get,
    action_digest_control_set,
    action_digest_trigger_send_now,
    action_nexus_control_get,
    action_nexus_control_set,
    action_nexus_status,
    action_nexus_cache_entries,
    action_nexus_rebuild,
    action_nexus_delete_edges,
    action_list_trends,
    action_get_trend,
    action_end_trend,
    action_delete_trend,
    action_list_discovered_stocks,
    action_remove_discovered_stock,
    action_nexus_trade_contexts,
    action_nexus_outcome_stats,
    action_nexus_config_get,
    action_nexus_config_set,
    action_list_brokerages,
    action_link_alpaca,
    alpaca_run_diagnostic_suite,
    action_delete_brokerage,
    action_update_brokerage,
    action_get_portfolio_history,
    action_ensure_ai_alpaca_brokerage,
    action_agent_cycle_log_create,
    action_agent_cycle_log_update,
    action_list_agent_runs,
    action_agent_run_force_stop,
    action_list_bot_trade_decisions,
    action_learning_findings,
    action_learning_funnels,
    action_learning_acknowledge,
    action_learning_get_control,
    action_learning_activity,
    action_learning_engine_status,
    action_learning_approvals,
    action_learning_budget,
    action_learning_intents,
    action_learning_llm_usage,
    action_learning_permissions,
    action_learning_purge,
    action_learning_decide_approval,
    action_learning_experiments,
    action_learning_hypotheses,
    action_learning_reports,
    action_learning_targets,
    action_learning_roles,
    action_learning_levers,
    action_learning_noise_floors,
    action_learning_outcomes,
    action_learning_observations,
    action_learning_overview,
    action_learning_set_control,
    action_list_models,
    action_get_model,
    action_get_model_raw,
    _looks_masked,
    action_create_model,
    action_edit_model,
    action_delete_model,
    action_model_strategies,
    action_resolve_model_for_runtime,
    action_get_live_state,
    action_submit_live_command,
    action_get_live_command,
    action_live_trading_logs,
    LiveInstanceNotFoundError,
    action_get_notification_preferences,
    action_set_notification_preferences,
    action_register_push_device,
    action_delete_push_device,
    action_list_push_devices,
    SwingBrokerUnavailableError,
    SwingDecisionRaceError,
    SwingRegradeMismatchError,
    SwingResendConflictError,
    SwingDismissConflictError,
    action_swing_list_signals,
    action_swing_get_signal,
    action_swing_decide_signal,
    action_swing_resend_signal,
    action_swing_dismiss_signal,
    action_wheel_overview,
    action_swing_calibration,
    action_swing_regrade_signal,
    action_wheel_manual_scan,
    action_wheel_manual_scan_status,
)

# OpenAPI / Swagger UI off in production unless API_DOCS_PUBLIC says otherwise.
# The schema enumerates every endpoint and parameter — useful for development,
# an attack surface map for production.
_API_DOCS_PUBLIC = os.environ.get("API_DOCS_PUBLIC", "").strip().lower() in ("1", "true", "yes")
app = FastAPI(
    title="IntelliStock API",
    description="REST API for IntelliStock backend (CLI-equivalent).",
    docs_url="/docs" if _API_DOCS_PUBLIC else None,
    redoc_url="/redoc" if _API_DOCS_PUBLIC else None,
    openapi_url="/openapi.json" if _API_DOCS_PUBLIC else None,
)

# Allowed CORS origins. Default is "no cross-origin" (single-host install
# behind nginx in the same container fleet doesn't need CORS at all).
# Operators with split frontend/API hosts set CORS_ALLOW_ORIGINS=
# "https://app.example.com,https://staging.example.com".
_cors_origins_raw = os.environ.get("CORS_ALLOW_ORIGINS", "").strip()
_cors_origins = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,  # JWT-in-Authorization-header is not a credential
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Refreshed-Token"],
    )

# The MCP gate (contract §2). On the public listener it hands every request to
# the app untouched; on the MCP listener (MCP_API_PORT) it is the whole gate.
app.add_middleware(mcp_gate.McpGateMiddleware)

security = HTTPBearer(auto_error=True)


@app.on_event("startup")
def api_startup_ensure_auth_tables():
    """Ensure the Users table exists. Retries for DB readiness.

    No account is created here. A deployment with an empty Users table opens
    the first-run bootstrap on ``POST /auth/users`` instead, so the first
    password is chosen by the operator at the login page and never lives in
    the deployment environment.
    """
    import time
    import logging
    log = logging.getLogger("uvicorn.error")
    for attempt in range(1, 6):
        try:
            conn = get_conn()
            try:
                ensure_users_table(conn)
                # Chatbot conversations table — first per-user resource in this codebase.
                try:
                    from chatbot.conversations import ensure_chatbot_tables
                    ensure_chatbot_tables(conn)
                except Exception as ce:
                    log.warning("Chatbot table init failed: %s", ce)
                # The MCP gate's tables. Registering a table does not create
                # it; a failure here retries like the Users table.
                mcp_gate.ensure_mcp_tables()
                if attempt > 1:
                    log.info("Auth table setup succeeded on attempt %d", attempt)
                try:
                    if count_users(conn) == 0:
                        log.warning(
                            "No user accounts exist. The login page will offer "
                            "'Create the first account' until one is created.")
                except Exception:
                    pass
                break
            finally:
                conn.close()
        except Exception as e:
            log.warning("Auth table setup (attempt %d/5): %s", attempt, e)
            if attempt == 5:
                break
            time.sleep(2)


@app.on_event("startup")
async def _startup_mcp_approval_sweep():
    """Start the MCP approval sweep: it expires abandoned pending approvals and
    scrubs the secrets in their stored bodies without waiting for a read. It
    runs with MCP_ENABLED off too, and a failure here never stops the API."""
    try:
        import mcp_approvals
        mcp_approvals.start_sweep_task()
    except Exception as e:
        import logging
        logging.getLogger("uvicorn.error").warning("MCP approval sweep not started (%s)", type(e).__name__)


@app.on_event("startup")
def _startup_init_telemetry():
    """Wire the LLM telemetry sink into the FastAPI lifecycle.

    The sink runs a background flusher that batches LLMUsage rows to
    Postgres. Pricing comes from backend/llm_pricing.yaml with optional
    per-model overrides via the Models table (see Task 10). The sink is
    idempotent — calling configure() twice just re-applies the last set
    of parameters; the flusher thread is reused.
    """
    import logging
    log = logging.getLogger("uvicorn.error")
    try:
        import llm_telemetry

        def _conn_factory():
            # R26: the store takes its own pooled connection per operation.
            # The factory stays because llm_telemetry's "not configured for DB
            # writes" gate is `conn_factory is None or r_module is None`, and
            # the tests that must NOT write configure neither.
            return None

        _override_pm_cache = {}  # (provider, model) -> (ts, override|None)

        def _models_override_lookup(model_id, provider=None, model=None):
            """Return any cost-override fields set on a Models row, else None.
            Prefers an exact ``model_id`` match; falls back to a
            (provider, model) match so per-model pricing applies even when the
            call site didn't thread the Models-row id (model_id is None on the
            plain / raw-json structured paths). Used by the cost computer to
            prefer user-set per-model pricing over the YAML defaults."""
            keys = (
                "input_cost_per_1m",
                "output_cost_per_1m",
                "cache_creation_cost_per_1m",
                "cache_read_cost_per_1m",
            )

            def _extract(row):
                if not row:
                    return None
                out = {k: row.get(k) for k in keys if row.get(k) is not None}
                return out or None

            try:
                if model_id:
                    res = _extract(db_store.get("Models", model_id))
                    if res is not None:
                        return res
                if provider and model:
                    ck = (str(provider), str(model))
                    hit = _override_pm_cache.get(ck)
                    if hit and (time.time() - hit[0]) < 60.0:
                        return hit[1]
                    matches = db_store.run(db_store.filter(
                        "Models", {"provider": provider, "model": model}))
                    chosen = next((m for m in matches if _extract(m) is not None), None)
                    res = _extract(chosen)
                    _override_pm_cache[ck] = (time.time(), res)
                    return res
                return None
            except Exception:
                return None

        pricing_path = os.path.join(_backend_dir, "llm_pricing.yaml")
        llm_telemetry.configure(
            db_conn_factory=_conn_factory,
            enabled=True,
            flush_interval_s=5.0,
            max_buffer=50,
            pricing_yaml_path=pricing_path,
            # `r_module` is now the STORE handle the flusher writes through.
            r_module=db_store,
            db_name="IntelliStock",
            models_override_lookup=_models_override_lookup,
        )
        try:
            from llm_telemetry import ensure_llm_usage_tables
            ensure_llm_usage_tables(conn=None, r=db_store, db_name="IntelliStock")
        except Exception as e:
            log.warning("llm telemetry table setup failed: %s", e)
    except Exception as e:
        # Telemetry must never block API startup.
        log.warning("llm telemetry init failed: %s", e)


@app.on_event("shutdown")
def api_shutdown_close_claude_cli_sessions():
    """Gracefully close any persistent ``claude`` subprocesses still alive
    in the chatbot session pool when the API shuts down. codex-cli does
    not use a persistent session manager (each call spawns + closes its
    own ``codex app-server`` subprocess), so nothing to do for codex here.
    """
    try:
        from chatbot.claude_cli_provider import shutdown_session_manager
        shutdown_session_manager()
    except Exception:
        # Provider module may not be importable yet on a partial install;
        # never block API shutdown on this.
        pass


def _store_now() -> str:
    """R24 replacement for ``r.now()``.

    ReQL wrote a native TIME; the driver read it back as a tz-aware datetime,
    which FastAPI then serialised to exactly this string on the way out. A
    datetime is not jsonb-serialisable, so the string is written directly.
    """
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _ts_key(ms) -> str:
    """LLMUsage.ts as the generated column stores it.

    ``ts`` is ``int(time.time() * 1000)`` (llm_telemetry.py:414), so every
    value from 2001 to 2286 is exactly 13 digits -- and over fixed-width digit
    strings a bytewise COLLATE "C" comparison is the numeric comparison. The
    generated column is text (doc->>'ts'), so the bounds must be text too:
    an int bound would ask Postgres to compare text against integer.
    """
    return str(int(ms))


def conn_dependency():
    conn = get_conn()
    try:
        yield conn
    finally:
        conn.close()


def get_current_user(
    response: Response,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    conn=Depends(conn_dependency),
    request: Request = None,
) -> dict:
    """Validate JWT and return current user dict (id, username). Raises 401 if invalid."""
    # A call the MCP gate admitted on its own listener: the principal it put in
    # the scope (contract §2). Only in-process code can set that scope key.
    principal = mcp_gate.principal_from_scope(request.scope) if request is not None else None
    if principal is not None:
        return principal
    token = credentials.credentials
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = get_user_by_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    # Revocation. The row's token_version is bumped on every password change,
    # so a token minted against the old password stops authenticating the
    # moment the operator rotates it. Missing on either side reads as 0, which
    # is how tokens and rows that predate revocation keep matching.
    try:
        claimed_version = int(payload.get("token_version") or 0)
    except (TypeError, ValueError):
        claimed_version = 0
    if claimed_version != token_version_of(user):
        raise HTTPException(status_code=401, detail="Token has been revoked")
    # Sliding renewal: once the token passes half-life, hand back a fresh one via
    # a response header so active sessions never reach expiry. Best-effort — a
    # renewal hiccup must never break the request.
    # NOTE: this header only reaches the client when the endpoint RETURNS A DICT
    # (FastAPI merges the injected Response's headers). If an authed endpoint is
    # ever changed to return a `Response`/`JSONResponse` object directly, the
    # header is dropped for that route — set it on that response explicitly.
    try:
        renewed = renewed_token_if_stale(payload)
        if renewed:
            response.headers["X-Refreshed-Token"] = renewed
    except Exception:
        pass
    return {
        "id": user.get("id"),
        "username": user.get("username"),
    }


# Same scheme, but a missing Authorization header resolves to None instead of
# refusing. Exactly one route uses it — see get_current_user_optional.
security_optional = HTTPBearer(auto_error=False)


def get_current_user_optional(
    response: Response,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_optional),
    conn=Depends(conn_dependency),
) -> Optional[dict]:
    """The signed-in user, or None when no credentials were presented at all.

    A token that IS presented is still validated and still 401s when it is
    bad: "optional" means the header may be absent, never that a forged one
    is waved through. The only caller is the first-run bootstrap on
    ``POST /auth/users``, which pairs the absent header with an empty Users
    table.
    """
    if credentials is None:
        return None
    return get_current_user(response=response, credentials=credentials, conn=conn)


def _no_users_exist(conn) -> bool:
    """True only when the Users table is provably empty.

    Fails closed. A database hiccup here would otherwise advertise the
    bootstrap window on a deployment that has accounts, which is the one
    mistake in this file that hands out an account to a stranger.
    """
    try:
        return count_users(conn) == 0
    except Exception:
        return False


def _build_llm_test_provider_config(body: "LlmConfigTestBody") -> dict[str, Any]:
    provider = (body.provider or "").strip().lower()
    config: dict[str, Any] = {}
    if provider == "openai":
        base_url = str(body.openai_base_url or "").strip()
        if base_url:
            config["base_url"] = base_url
    if provider == "azure":
        endpoint = str(body.azure_openai_endpoint or "").strip()
        api_version = str(body.azure_openai_api_version or "").strip()
        if endpoint:
            config["azure_endpoint"] = endpoint
        if api_version:
            config["api_version"] = api_version
    if provider == "nvidia":
        config["base_url"] = "https://integrate.api.nvidia.com/v1"
    if provider == "ollama":
        base = str(body.ollama_base_url or "").strip()
        if base:
            config["ollama_base_url"] = base
        keep_alive = str(body.ollama_keep_alive or "").strip()
        if keep_alive:
            config["ollama_keep_alive"] = keep_alive
        think = str(body.ollama_think or "").strip()
        if think:
            config["ollama_think"] = think
    if provider == "bedrock":
        region = str(body.bedrock_region or "").strip()
        if region:
            config["bedrock_region"] = region
        reasoning = str(body.bedrock_reasoning or "").strip().lower()
        if reasoning:
            config["bedrock_reasoning"] = reasoning
    if provider == "openrouter":
        base = str(body.openrouter_base_url or "").strip()
        config["openrouter_base_url"] = base or "https://openrouter.ai/api/v1"
        referer = str(body.openrouter_referer or "").strip()
        if referer:
            config["openrouter_referer"] = referer
        title = str(body.openrouter_title or "").strip()
        if title:
            config["openrouter_title"] = title
    reasoning_effort = normalize_reasoning_effort(body.reasoning_effort)
    # claude-cli accepts ``--effort`` (low/medium/high/xhigh/max) too —
    # its session manager folds it into the spawn argv. Drop the value
    # only for providers where the LLM dispatcher doesn't actually
    # forward it (gemini/deepseek/anthropic-direct as of today).
    if provider in {"openai", "azure", "nvidia", "openrouter", "claude-cli", "codex-cli"} and reasoning_effort:
        config["reasoning_effort"] = reasoning_effort
    return config


# --- Request/response models (optional; we also accept dicts) ---


class AddTickerBody(BaseModel):
    symbols: List[str] = Field(..., min_length=1)


def _validated_stocks(value):
    """Upper-case and validate a symbol list on the way in.

    Symbols become argv for the broker child process (instance.py:588-594), so
    "--INITIAL-CASH" in a request body would become a flag on the command line
    of the process that trades real money. Validating in the model rejects it
    at the boundary; the actions re-validate for the CLI and chatbot paths.
    """
    if value is None:
        return None
    try:
        return validate_tickers(value)
    except ValueError as e:
        raise ValueError(str(e))


class CreateInstanceBody(BaseModel):
    id: str = Field(..., min_length=1)
    name: Optional[str] = None
    strategy_id: Optional[int] = None
    key: Optional[str] = None
    secret: Optional[str] = None
    granularity: Optional[str] = "60"
    run_command: Optional[bool] = False
    created_by: Optional[str] = "user"
    brokerage_id: Optional[str] = None
    max_usage: Optional[float] = None
    # Crypto instances: kind="crypto" + a crypto_config blob (band + allocations)
    # + an optional fixed symbol universe. Ignored for equity instances.
    kind: Optional[str] = None
    crypto_config: Optional[dict] = None
    stocks: Optional[List[str]] = None

    _check_stocks = field_validator("stocks", mode="before")(_validated_stocks)


class EditInstanceBody(BaseModel):
    name: Optional[str] = None
    granularity: Optional[str] = None
    max_usage: Optional[float] = None
    brokerage_id: Optional[str] = None
    crypto_config: Optional[dict] = None
    stocks: Optional[List[str]] = None
    # The clean-room baseline. instance.py refuses to launch a broker when
    # clean_room_mode is on and initial_value is absent, and the adapter
    # measures every drawdown against it -- so `gt=0` is the contract, not a
    # nicety: zero is exactly what the preflight already reads as "unset", and
    # a negative baseline inverts the circuit it protects.
    initial_value: Optional[float] = Field(None, gt=0)
    clean_room_mode: Optional[bool] = None
    # False keeps a live Alpaca instance off its login's one market-data
    # websocket (read at live boot, so it applies from the next start).
    market_data_stream: Optional[bool] = None

    _check_stocks = field_validator("stocks", mode="before")(_validated_stocks)


class DeleteInstanceBody(BaseModel):
    force: bool = False


class AddStockBody(BaseModel):
    # Upper-cased BEFORE the pattern runs: the rest of the system stores
    # tickers upper-case, so validating the raw input would accept a symbol in
    # one form and store it in another.
    symbol: str = Field(..., min_length=1, pattern=TICKER_PATTERN)

    @field_validator("symbol", mode="before")
    @classmethod
    def _upper(cls, v):
        return str(v).strip().upper() if isinstance(v, str) else v


class CreateStrategyBody(BaseModel):
    name: str = Field(..., min_length=1)
    strategies: List[dict] = Field(..., min_length=1)


class EditStrategyBody(BaseModel):
    name: Optional[str] = None
    strategies: Optional[List[dict]] = None
    # When true, re-stamp existing Nexus saved-state to the new model identities
    # so the next boot reuses it (no destructive lookback + cleanup). The web /
    # mobile editors set this after the operator confirms the preserve-history
    # popup that fires on a hash-changing edit.
    preserve_history: bool = False


class ConfigChangePreviewBody(BaseModel):
    strategies: List[dict] = Field(default_factory=list)


class DeleteStrategyBody(BaseModel):
    force: bool = False


class LinkStrategyBody(BaseModel):
    strategy_id: int


class LinkBrokerageToInstanceBody(BaseModel):
    brokerage_id: Optional[str] = None


class LlmConfigTestBody(BaseModel):
    provider: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    api_key: Optional[str] = None
    # When editing an existing model the form leaves the key blank (or shows the
    # masked value) — pass the row id so the test can reuse the SAVED key instead
    # of forcing the user to re-enter it just to run a test.
    model_id: Optional[str] = None
    openai_base_url: Optional[str] = None
    nvidia_base_url: Optional[str] = None
    azure_openai_endpoint: Optional[str] = None
    azure_openai_api_version: Optional[str] = None
    reasoning_effort: Optional[str] = None
    # Ollama provider config — base_url defaults to http://localhost:11434
    # when omitted; keep_alive controls how long Ollama keeps the model
    # loaded between calls (e.g. "5m", "60m", "-1" for forever).
    ollama_base_url: Optional[str] = Field(default=None, max_length=512)
    ollama_keep_alive: Optional[str] = Field(default=None, max_length=16)
    # ollama_think: "" (default), "true"/"false" for binary thinking, or
    # "low"/"medium"/"high" for gpt-oss-style effort. Normalised in
    # llm_utils._normalize_ollama_think before reaching Ollama.
    ollama_think: Optional[str] = Field(default=None, max_length=16)
    # Bedrock provider config — region is required (AWS is regional);
    # bedrock_reasoning is "off"/"low"/"medium"/"high" (Claude 3.7+ only).
    bedrock_region: Optional[str] = Field(default=None, max_length=32)
    bedrock_reasoning: Optional[str] = Field(default=None, max_length=16)
    # OpenRouter provider config — base_url defaults to the public API when
    # omitted; referer/title are optional leaderboard-attribution headers
    # (HTTP-Referer / X-Title).
    openrouter_base_url: Optional[str] = Field(default=None, max_length=512)
    openrouter_referer: Optional[str] = Field(default=None, max_length=512)
    openrouter_title: Optional[str] = Field(default=None, max_length=128)


class LlmConfigTestOutput(BaseModel):
    # ``ok`` is the real connectivity signal. provider/model are optional: the
    # test prompt asks the model to echo them, but terser models (e.g. Bedrock
    # GPT-OSS) return only {"ok": true}. Requiring the echo made the probe fail
    # for working models, so we don't — Stage 2's smoke generation still
    # exercises the real call path.
    ok: bool
    provider: Optional[str] = None
    model: Optional[str] = None


class CreateModelBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    provider: str = Field(..., min_length=1, max_length=32)
    model: str = Field(..., min_length=1, max_length=128)
    api_key: Optional[str] = Field(default=None, max_length=4096)
    openai_base_url: Optional[str] = Field(default=None, max_length=512)
    nvidia_base_url: Optional[str] = Field(default=None, max_length=512)
    azure_openai_endpoint: Optional[str] = Field(default=None, max_length=512)
    azure_openai_api_version: Optional[str] = Field(default=None, max_length=32)
    reasoning_effort: Optional[str] = Field(default=None, max_length=16)
    # claude-cli only — locally-installed `claude` binary path + free-text
    # extra args (whitelisted server-side, rejects --tools/--mcp-config/etc).
    # The caps prevent argv-length DoS and pathological allowed-flag
    # repetition; the allowlist itself caps token count too.
    cli_path: Optional[str] = Field(default=None, max_length=256)
    extra_args: Optional[str] = Field(default=None, max_length=1024)
    # Ollama provider config — base_url defaults to http://localhost:11434
    # when omitted (also accepts https://ollama.com/v1 for cloud).
    # keep_alive: how long Ollama keeps the model resident between calls
    # (e.g. "5m", "60m", "-1" for forever).
    ollama_base_url: Optional[str] = Field(default=None, max_length=512)
    ollama_keep_alive: Optional[str] = Field(default=None, max_length=16)
    ollama_think: Optional[str] = Field(default=None, max_length=16)
    # Bedrock provider config — region required; reasoning is the bedrock
    # equivalent of ollama_think ("off"/"low"/"medium"/"high", Claude 3.7+).
    bedrock_region: Optional[str] = Field(default=None, max_length=32)
    bedrock_reasoning: Optional[str] = Field(default=None, max_length=16)
    # OpenRouter provider config — base_url defaults to the public API;
    # referer/title are optional leaderboard-attribution headers.
    openrouter_base_url: Optional[str] = Field(default=None, max_length=512)
    openrouter_referer: Optional[str] = Field(default=None, max_length=512)
    openrouter_title: Optional[str] = Field(default=None, max_length=128)
    # Optional cache-grouping tag: rows sharing this value share LLM cache (same
    # underlying model across providers/names). See canonical_model_cache_key.
    model_cache_family: Optional[str] = Field(default=None, max_length=64)
    # Optional per-model pricing override ($/1M tokens). When set, these
    # win over backend/llm_pricing.yaml at telemetry-cost time. Leave
    # None to fall back to the YAML defaults.
    input_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    output_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    cache_creation_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    cache_read_cost_per_1m: Optional[float] = Field(default=None, ge=0)


class EditModelBody(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    provider: Optional[str] = Field(default=None, max_length=32)
    model: Optional[str] = Field(default=None, max_length=128)
    api_key: Optional[str] = Field(default=None, max_length=4096)
    openai_base_url: Optional[str] = Field(default=None, max_length=512)
    nvidia_base_url: Optional[str] = Field(default=None, max_length=512)
    azure_openai_endpoint: Optional[str] = Field(default=None, max_length=512)
    azure_openai_api_version: Optional[str] = Field(default=None, max_length=32)
    reasoning_effort: Optional[str] = Field(default=None, max_length=16)
    cli_path: Optional[str] = Field(default=None, max_length=256)
    extra_args: Optional[str] = Field(default=None, max_length=1024)
    ollama_base_url: Optional[str] = Field(default=None, max_length=512)
    ollama_keep_alive: Optional[str] = Field(default=None, max_length=16)
    ollama_think: Optional[str] = Field(default=None, max_length=16)
    bedrock_region: Optional[str] = Field(default=None, max_length=32)
    bedrock_reasoning: Optional[str] = Field(default=None, max_length=16)
    openrouter_base_url: Optional[str] = Field(default=None, max_length=512)
    openrouter_referer: Optional[str] = Field(default=None, max_length=512)
    openrouter_title: Optional[str] = Field(default=None, max_length=128)
    model_cache_family: Optional[str] = Field(default=None, max_length=64)
    input_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    output_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    cache_creation_cost_per_1m: Optional[float] = Field(default=None, ge=0)
    cache_read_cost_per_1m: Optional[float] = Field(default=None, ge=0)


class BenzingaTestBody(BaseModel):
    api_key: Optional[str] = None
    sources: Optional[List[str]] = None  # if None, test all 10


_RESEARCH_ONLY = "Deterministic-replay research only; leave unset for an ordinary backtest."


class CreateBacktestBody(BaseModel):
    """A backtest request: instance_id, start_date, end_date and granularity are what an ordinary run needs."""
    instance_id: Optional[str] = Field(
        None, description="Required: the instance whose strategy is backtested, such as f14-paper (list_instances).")
    stocks: List[str] = Field(  # V7.3: Allow empty for pure discovery
        default_factory=list,
        description="Symbols to trade, such as [\"TQQQ\", \"GLD\"]; empty lets the strategy choose its own.")
    start_date: str = Field(..., min_length=1, description="First day of the window, YYYY-MM-DD.")
    end_date: str = Field(..., min_length=1, description="Last day of the window, YYYY-MM-DD.")
    granularity: Optional[str] = Field(
        "60", description="Step size in SECONDS, as a string. Pass \"900\" (15-minute steps) unless the operator "
                          "asked otherwise; the default \"60\" steps every minute and costs far more.")
    key: Optional[str] = Field(
        None, description="Leave unset: the instance's linked brokerage supplies credentials (refused for equities).")
    secret: Optional[str] = Field(
        None, description="Leave unset: the instance's linked brokerage supplies credentials (refused for equities).")
    initial_cash: Optional[float] = Field(100000.0, description="Starting cash in dollars.")
    # Crypto only: emulate a specific venue's taker fee instead of the instance's
    # own brokerage. None / "default" = use the instance's linked brokerage.
    # Recognized: binanceus | alpaca | kraken | coinbase (see broker_adapters.fees).
    emulate_fee_venue: Optional[str] = Field(
        None, description="Crypto only: charge this venue's taker fee (binanceus, alpaca, kraken or coinbase) "
                          "instead of the linked brokerage's. Leave unset otherwise.")
    # Deterministic-replay evidence contract (2026-07-28). All optional; a POST
    # that omits them queues an ordinary backtest exactly as before. Validated
    # by backtest_evidence_options before the row is written, and again at
    # broker startup so a hand-edited row cannot smuggle anything past here.
    evidence_mode: Optional[str] = Field(  # off | record | record_extend | replay
        None, description="Replay evidence mode: off, record, record_extend or replay. " + _RESEARCH_ONLY)
    fixture_build_id: Optional[str] = Field(None, description=_RESEARCH_ONLY)  # required for record modes
    replay_fixture_id: Optional[str] = Field(None, description=_RESEARCH_ONLY)  # required for formal replay
    matrix_manifest_id: Optional[str] = Field(None, description=_RESEARCH_ONLY)  # required for every non-off mode
    matrix_arm_id: Optional[str] = Field(None, description=_RESEARCH_ONLY)
    cost_scenario_id: Optional[str] = Field(None, description=_RESEARCH_ONLY)
    equity_total_cost_bps: Optional[float] = Field(  # nominal (absent), 25 or 50
        None, description="Equities: charge 25 or 50 bps per trade instead of the default flat 23.2 bps. "
                          "Leave unset for the default.")
    equity_cost_tiers: Optional[str] = Field(  # None (flat 23.2 bps) or "etf-liquid"
        None, description="Equities: \"etf-liquid\" charges liquid ETFs their lower real cost instead of the flat "
                          "23.2 bps. Leave unset for the flat cost.")
    fixture_ordinal: Optional[int] = Field(None, description=_RESEARCH_ONLY)  # which preregistered fixture this run builds
    pit_mode: Optional[str] = Field(  # strict (default) | research (declared lookahead bias)
        None, description="Point-in-time data mode, strict or research; equities default to research. Leave unset.")
    nexus_candidate_overrides: Optional[Dict[str, Any]] = Field(None, description=_RESEARCH_ONLY)


class KalshiBacktestBody(BaseModel):
    name: str = ""
    instance_id: Optional[str] = None
    leagues: List[str] = Field(default_factory=list)
    start_date: str = Field(..., min_length=1)
    end_date: str = Field(..., min_length=1)
    bankroll_cents: int = 0
    bankroll_dollars: Optional[float] = None
    config: dict = Field(default_factory=dict)


class AgentControlBody(BaseModel):
    running: Optional[bool] = None
    paused: Optional[bool] = None
    special_request: Optional[str] = None


class ResumeTimerBody(BaseModel):
    days: Optional[int] = 0
    hours: Optional[int] = 0
    minutes: Optional[int] = 0
    seconds: Optional[int] = 0


class AgentRestartBody(BaseModel):
    special_request: Optional[str] = None


class AgentResultBody(BaseModel):
    strategy_snapshot: dict
    backtest_id: Optional[int] = None
    instance_id: Optional[str] = None
    strategy_id: Optional[int] = None
    overall_profit: Optional[float] = None
    pnl_percent: Optional[float] = None
    pnl_per_stock: Optional[dict] = None
    pnl_percent_per_stock: Optional[dict] = None
    stock_price_change: Optional[dict] = None
    start_date: str = ""
    end_date: str = ""
    stocks_used: List[str] = Field(default_factory=list)
    status: str = "passed"
    agent_notes: Optional[str] = None


class AgentSetBestBody(BaseModel):
    strategy_snapshot: dict
    overall_profit: Optional[float] = None
    pnl_percent: Optional[float] = None
    results_summary: Optional[dict] = None


class AgentUpdateTop5Body(BaseModel):
    strategy_snapshot: dict
    overall_profit: Optional[float] = None
    pnl_percent: Optional[float] = None
    strategy_id: Optional[int] = None
    backtest_id: Optional[int] = None
    results_summary: Optional[dict] = None


class AgentCycleLogCreateBody(BaseModel):
    cycle_id: str
    name: str


class AgentCycleLogUpdateBody(BaseModel):
    status: Optional[str] = None
    stages: Optional[List[Any]] = None
    final_result: Optional[str] = None


class DigestControlBody(BaseModel):
    running: Optional[bool] = None
    send_now: Optional[bool] = None


class LearningControlBody(BaseModel):
    running: Optional[bool] = None
    config: Optional[dict] = None


class LearningStatusBody(BaseModel):
    status: str = "acknowledged"


class LearningPurgeBody(BaseModel):
    confirm: bool = False


class LearningApprovalBody(BaseModel):
    decision: str
    reason: Optional[str] = None


class DiscoverControlBody(BaseModel):
    running: Optional[bool] = None


class _LegacyNexusControlBody(BaseModel):
    running: Optional[bool] = None
    start_phase: Optional[Union[int, str]] = None  # execution-order 1-14 or selector like 2b / 6b
    end_phase: Optional[Union[int, str]] = None    # execution-order 1-14 or selector like 2b / 6b


class NexusControlBody(BaseModel):
    running: Optional[bool] = None
    start_phase: Optional[Union[int, str]] = None
    end_phase: Optional[Union[int, str]] = None
    selected_phases: Optional[List[Union[int, str]]] = None
    force_bootstrap_rebuild: Optional[bool] = None
    auto_update_enabled: Optional[bool] = None
    auto_update_interval_hours: Optional[int] = None
    auto_update_start_phase: Optional[Union[int, str]] = None
    auto_update_end_phase: Optional[Union[int, str]] = None
    phase7_history_quarters: Optional[int] = None
    historical_mode_enabled: Optional[bool] = None
    historical_start_date: Optional[str] = None


class NexusRebuildBody(BaseModel):
    confirm: bool = False
    destructive: bool = False
    force_bootstrap_rebuild: bool = False
    delete_cache_paths: List[str] = Field(default_factory=list)


class NexusDeleteBody(BaseModel):
    selected_phases: List[Union[int, str]] = Field(default_factory=list)


# --- Auth body models ---


class SignupBody(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=6)
    secret_auth_key: str = Field(..., min_length=1)


class LoginBody(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class CreateUserBody(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=MIN_PASSWORD_LENGTH)
    email: Optional[str] = None


class UpdateUserBody(BaseModel):
    password: Optional[str] = Field(None, min_length=MIN_PASSWORD_LENGTH)
    email: Optional[str] = None
    # The CALLER's own password, required whenever ``password`` is set,
    # whoever the target is. Ignored when ``password`` is absent.
    current_password: Optional[str] = None


class EndTrendBody(BaseModel):
    reason: Optional[str] = "ended via API"


class NexusConfigUpdateBody(BaseModel):
    trend_tracking_enabled: Optional[bool] = None
    stock_finder_enabled: Optional[bool] = None
    sell_enforcement_enabled: Optional[bool] = None
    max_discovered_stocks: Optional[int] = None
    trend_min_strength_to_buy: Optional[float] = None
    trend_max_age_days: Optional[int] = None
    nexus_portfolio_pct: Optional[float] = None
    google_news_enabled: Optional[bool] = None


class LinkBrokerageBody(BaseModel):
    brokerage_type: str = Field(..., pattern="^(alpaca|kalshi|binanceus)$")
    account_name: str = Field(..., min_length=1)
    # Kalshi (RSA-PSS v2): API key id + PEM private key + demo/live environment.
    kalshi_key_id: Optional[str] = None
    kalshi_private_key: Optional[str] = None
    kalshi_environment: Optional[str] = Field(default="demo", pattern="^(demo|live)$")
    # Alpaca
    key: Optional[str] = None
    secret: Optional[str] = None
    paper: Optional[bool] = True
    # 2026-04-23: alpaca bars-feed choice (iex=free, sip=paid). Backend
    # validates the live account has the subscription before accepting.
    alpaca_data_feed: Optional[str] = Field(default="iex", pattern="^(iex|sip)$")


class UpdateBrokerageBody(BaseModel):
    account_name: Optional[str] = None
    # Alpaca
    key: Optional[str] = None
    secret: Optional[str] = None
    paper: Optional[bool] = None
    alpaca_data_feed: Optional[str] = Field(default=None, pattern="^(iex|sip)$")


#: Headers a proxy adds on the way in. Traefik sets them on every request it
#: forwards; the in-container callers (llm_utils, the chatbot MCP server) never do.
_FORWARDING_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")


def _require_loopback(request) -> None:
    """Reject anything that did not originate inside the container.

    llm_utils posts raw model output to /llm/outputs over plain HTTP with no
    token, and the chatbot MCP server calls /chatbot/internal/* back over
    loopback; the boundary for them is the network. Without it /llm/outputs
    is an unauthenticated disk-fill primitive.

    A loopback peer is not enough. Behind a trusted proxy uvicorn rewrites the
    client address from X-Forwarded-For, so a forged "127.0.0.1" sent through
    it would read as loopback here. A request carrying any forwarding header
    came through a proxy, and is refused whatever its client address says.
    """
    host = ""
    try:
        host = (request.client.host or "") if request.client else ""
    except Exception:
        host = ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="loopback only")
    try:
        forwarded = any(name in request.headers for name in _FORWARDING_HEADERS)
    except Exception:
        forwarded = True
    if forwarded:
        raise HTTPException(status_code=403, detail="loopback only")


def _run(f, *args, **kwargs) -> Any:
    try:
        return f(*args, **kwargs)
    except HTTPException:
        raise
    except InstanceExistsError as e:
        # Before the 400 branch: InstanceExistsError IS a ValueError. Creating
        # an id that is already taken is a conflict, not a malformed request —
        # and the create no longer replaces the existing row, so the caller
        # needs to be told rather than congratulated.
        raise HTTPException(status_code=409, detail=str(e))
    except StockCredentialError as e:
        # Nothing is broken server-side: one stored credential is still legacy
        # plaintext (or otherwise undecryptable) and strict decryption
        # correctly refuses it. A 500 misdiagnoses that as a backend fault, and
        # since the dashboard fans out over every brokerage, one un-migrated
        # row took down the whole panel. 409 lets the other accounts render and
        # flags the one that needs re-saving. The boundary's message is
        # deliberately identity-only, never the credential itself.
        raise HTTPException(
            status_code=409,
            detail=(f"{e} — open this brokerage and re-save its Alpaca API "
                    "key and secret to store them encrypted."),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except LookupError as e:
        # NexusBuildNotFoundError (and any other LookupError-derived "missing"
        # signal from an action) — distinct 404 so the UI can show "nothing yet"
        # instead of conflating with real backend failures (5xx).
        raise HTTPException(status_code=404, detail=str(e))


# --- Health check (public, no-auth) ---


# Paths are relative to the BACKEND root, not the repo root: the image is built
# with `context: ./backend`, so `backend/broker.py` in git is `/app/broker.py`
# in the container. Anchoring on the repo layout would make every hash read
# "unreadable" in production, which is the one place this has to work.
_CODE_FINGERPRINT_FILES = (
    "broker.py",
    # 2026-09-16: the adapter that SUBMITS every live order was not here, so a
    # push that changed only it reported "all 16 files match" seconds after the
    # push — a green check that proved nothing about the code actually running.
    # Same class as the EB omission on 2026-09-03.
    "broker_adapters/alpaca.py",
    "strategies/graph_nexus_analysis.py",
    "core_sleeve.py",
    # The LLM layer decides trades as surely as the broker does — the overlay's
    # buy_block veto alone suppressed half the buy candidates in one run — and
    # model_resolver picks WHICH model makes those calls. A green check that
    # omitted them once reported "all match" while an unshipped llm_utils fix
    # was the thing being verified.
    "llm_utils.py",
    "chatbot/claude_cli_provider.py",
    "model_resolver.py",
    "api/main.py",
    # Strategy X decides the whole book on the instances that run it — the core
    # leg, both sleeves, and every order size. It was omitted at first because
    # the schema endpoint echoes its DEFAULTS, which felt like proof enough; it
    # is not. DEFAULTS and the sizing logic live in the same file but ship in
    # different commits, so a stale image can serve a current-looking schema
    # while running the old `targets_to_orders` — exactly the sizing bug that
    # left a 20% sleeve unfunded for an entire run.
    "strategy_x.py",
    "strategies/strategy_x.py",
    # Backtests share this cache policy. A stale image here can serve empty or
    # incomplete market data even when the strategy and broker hashes match.
    "price_utils.py",
    # The backtest engine itself (swing port, spec 12): a push that changes
    # only the simulator must not read as deployed before its image exists.
    "simulated_execution.py",
    "portfolio_emulator.py",
    "backtest_bar_events.py",
    # Strategy EB is the paper instance's live strategy and the lab's engine
    # subject; 2026-09-03 a push that changed only these two files read as
    # "deployed" before the image existed, and a pre-registered run started
    # on the old code.
    "strategy_eb.py",
    "strategies/strategy_eb.py",
    "strategy_etf_allocation.py",
    "strategies/strategy_etf_allocation.py",
    "strategy_etf_allocation_live.py",
    "outlier_sleeve.py",
    "strategies/outlier_sleeve.py",
    "outlier_features.py",
    # Strategy HX, for the same reason as the EB pair one line up — and for a
    # second one: `scripts/check_deployed_code.py` keys this response by
    # basename, so a file it hashes locally but this tuple omits reports
    # "deployed <missing>". That reads as green output for a file nobody
    # verified, which is the 2026-09-03 failure wearing the other list's
    # clothes.
    "strategy_hx.py",
    "strategies/strategy_hx.py",
    # 2026-09-24 swing port: see scripts/check_deployed_code.py. Both lists
    # must stay identical up to the backend/ prefix.
    "live_orders/__init__.py",
    "live_orders/types.py",
    "live_orders/store.py",
    "live_orders/gate.py",
    "live_orders/service.py",
    "live_orders/reconcile.py",
    "broker_adapters/base.py",
    "broker_adapters/errors.py",
    "live_pending_orders.py",
    "live_risk_state.py",
    "live_broker_fetch.py",
    "strategies/strategy_swing.py",
    "strategies/strategy_wheel.py",
    "swing_trader/__init__.py",
    "swing_trader/account.py",
    "swing_trader/clock.py",
    "swing_trader/constants.py",
    "swing_trader/indicators.py",
    "swing_trader/signals.py",
    "swing_trader/regime.py",
    "swing_trader/universe.py",
    "swing_trader/sectors.py",
    "swing_trader/wheel_rules.py",
    "swing_trader/ai_analyst.py",
    "swing_trader/market_data.py",
    "swing_trader/iv.py",
    "swing_trader/calibration.py",
    "swing_trader/approvals.py",
    "swing_trader/notify.py",
    "swing_trader/refdata.py",
    "swing_trader/signals_store.py",
    "swing_trader/wheel_manual.py",
    "swing_trader/refdata_build.py",
    "swing_trader/refdata_sync.py",
    "swing_trader/backtest_bars.py",
    "db/schema.py",
    "notification_types.py",
    "interactive_utils.py",
    # 2026-11-05 TR (deep-research trend picker): the engine lane and the
    # package it replays and builds the ledger with. Must match
    # scripts/check_deployed_code.py up to the backend/ prefix.
    "strategies/strategy_trend_research.py",
    "trend_research/__init__.py",
    "trend_research/book.py",
    "trend_research/build_ledger.py",
    "trend_research/calendar_data.py",
    "trend_research/digest.py",
    "trend_research/filings.py",
    "trend_research/ingest_alpaca_news.py",
    "trend_research/ingest_gdelt.py",
    "trend_research/ingest_gkg.py",
    "trend_research/ingest_macro.py",
    "trend_research/jobs.py",
    "trend_research/ledger.py",
    "trend_research/llm.py",
    "trend_research/market_tape.py",
    "trend_research/pit_store.py",
    "trend_research/prompts.py",
    "trend_research/regime_windows.py",
    "trend_research/schemas.py",
    "trend_research/scorecard.py",
)
_CODE_FINGERPRINT_CACHE: "dict[str, str] | None" = None


def _code_fingerprint() -> "dict[str, str]":
    """Hash the source files that actually decide trades, as loaded here.

    This exists because the deploy pipeline has twice accepted a push and kept
    serving the old image, and both times the way we found out was a backtest
    that quietly exercised stale code — an expensive way to learn a container
    did not restart. Hashing the files on disk answers "is my commit live?"
    without a build-arg, a rebuild, or any cooperation from the deploy tooling:
    compare against `git show HEAD:<path> | shasum -a 256` locally.

    Computed once per process. A stale value here would defeat the whole point,
    but the files cannot change under a running interpreter without a restart,
    and a restart re-imports this module.
    """
    global _CODE_FINGERPRINT_CACHE
    if _CODE_FINGERPRINT_CACHE is not None:
        return _CODE_FINGERPRINT_CACHE
    import hashlib as _hashlib
    import os as _os

    # .../backend/api/main.py -> .../backend  (== /app in the container)
    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    out: "dict[str, str]" = {}
    # Key on the basename, EXCEPT where two entries share one. `strategy_x.py`
    # exists at both the backend root and under `strategies/`, and keying both
    # to "strategy_x.py" made the second silently overwrite the first — the
    # check then reported "all match" while never hashing the module that owns
    # order sizing. A collision must widen the key, not drop a file.
    _seen: "dict[str, int]" = {}
    for rel in _CODE_FINGERPRINT_FILES:
        _seen[rel.split("/")[-1]] = _seen.get(rel.split("/")[-1], 0) + 1
    for rel in _CODE_FINGERPRINT_FILES:
        base = rel.split("/")[-1]
        key = base if _seen.get(base, 0) == 1 else rel
        path = _os.path.join(root, rel)
        try:
            with open(path, "rb") as fh:
                out[key] = _hashlib.sha256(fh.read()).hexdigest()[:12]
        except Exception as exc:  # missing file is itself a deploy signal
            out[key] = f"unreadable: {type(exc).__name__}"
    _CODE_FINGERPRINT_CACHE = out
    return out


def _mcp_schema_hash() -> "str | None":
    """The MCP schema hash for /health (contract §4), or None when the schema
    cannot be built: a liveness probe never fails on it."""
    try:
        return mcp_routes.schema_hash(app)
    except Exception as exc:
        import logging
        # The type only: a message can quote the schema.
        logging.getLogger("uvicorn.error").warning("mcp: schema hash unavailable (%s)", type(exc).__name__)
        return None


@app.get("/health", response_class=JSONResponse, operation_id="health", openapi_extra=mcp_policy("read"))
def api_health():
    """Liveness probe for load balancers / Dockploy / monitoring.

    Returns 200 with a Postgres ping result. No authentication required so
    external probes can hit it.

    The old ``rethinkdb`` key is gone: nothing consumes it. The Flutter probe
    (mobile/lib/features/connect/presentation/connect_screen.dart) only reads
    the status code, and the web frontend never reads this payload at all --
    its only "rethinkdb" reference is the unrelated ``rethinkdb_cleared`` flag
    on the Nexus rebuild response.

    Live-readiness OPS #1 (2026-04-29): added so Dockploy and external
    probes can verify the API container is responding (not just running).

    ``mcp_schema_hash`` is the MCP schema's x-mcp-schema-hash (contract §4):
    the MCP server polls it and refetches the schema when it changes.
    """
    import socket as _sock
    try:
        _db_status = db_pool.health()
        _ok = bool(_db_status.get("ok"))
    except Exception as _e:
        _db_status = {"ok": False, "size": 0, "dsn_host": "unknown",
                      "error": type(_e).__name__}
        _ok = False
    payload = {
        "status": "ok" if _ok else "degraded",
        "postgres": _db_status,
        "host": _sock.gethostname(),
        "code": _code_fingerprint(),
        "mcp_schema_hash": _mcp_schema_hash(),
    }
    if not _ok:
        return JSONResponse(status_code=503, content=payload)
    return payload


# --- Help / commands list (public) ---


@app.get("/help", response_class=JSONResponse, operation_id="help", openapi_extra=mcp_policy("read"))
def api_help():
    """List all available API commands (CLI-equivalent). Public."""
    return {
        "commands": [
            {"path": "POST /auth/signup", "body": "username, password, secret_auth_key", "description": "Register (requires SECRET_AUTH_KEY)"},
            {"path": "POST /auth/login", "body": "username, password", "description": "Login, returns access_token"},
            {"path": "GET /auth/me", "description": "Current user (auth required)"},
            {"path": "GET /onboarding/state", "description": "Get current user's onboarding state + resource counts"},
            {"path": "POST /onboarding/complete", "description": "Mark onboarding as complete for current user"},
            {"path": "POST /onboarding/reset", "description": "Reset onboarding so it shows again"},
            {"path": "GET /chatbot/conversations", "description": "List current user's chatbot conversations"},
            {"path": "POST /chatbot/conversations", "body": "ChatbotCreateBody", "description": "Create a new chatbot conversation"},
            {"path": "GET /chatbot/conversations/{id}", "description": "Get a conversation with full message history"},
            {"path": "PATCH /chatbot/conversations/{id}", "body": "ChatbotUpdateBody", "description": "Update a conversation's title / model / settings"},
            {"path": "DELETE /chatbot/conversations/{id}", "description": "Delete a conversation"},
            {"path": "POST /chatbot/conversations/{id}/clear", "description": "Wipe a conversation's messages"},
            {"path": "POST /chatbot/conversations/{id}/turn", "body": "ChatbotTurnBody", "description": "Send a message and run the LLM↔tool loop"},
            {"path": "POST /chatbot/conversations/{id}/confirm-tool", "body": "ChatbotConfirmBody", "description": "Approve or decline a pending tool call"},
            {"path": "GET /chatbot/tools", "description": "Get the curated tool catalog the chatbot can use"},
            {"path": "GET /auth/users", "description": "List users"},
            {"path": "POST /auth/users", "body": "CreateUserBody", "description": "Create user"},
            {"path": "GET /auth/users/{id}", "description": "Get user"},
            {"path": "PUT /auth/users/{id}", "body": "UpdateUserBody", "description": "Update user"},
            {"path": "DELETE /auth/users/{id}", "description": "Delete user"},
            {"path": "GET /status", "description": "Config, service flags, and engines status table (all services/engines with running state and details)"},
            {"path": "GET /tickers", "description": "List tickers (LivePricesStocks)"},
            {"path": "POST /tickers", "body": {"symbols": ["AAPL", "MSFT"]}, "description": "Add ticker(s)"},
            {"path": "DELETE /tickers/{symbol}", "description": "Remove a ticker"},
            {"path": "GET /prices", "description": "Current prices (LivePrices)"},
            {"path": "GET /history", "params": "ticker, limit", "description": "Price history"},
            {"path": "GET /instances", "description": "List instances"},
            {"path": "POST /instances", "body": "CreateInstanceBody", "description": "Create instance"},
            {"path": "PATCH /instances/{id}", "body": "EditInstanceBody", "description": "Edit instance info"},
            {"path": "DELETE /instances/{id}", "body": "force?", "description": "Delete instance"},
            {"path": "POST /instances/{id}/stocks", "body": {"symbol": "AAPL"}, "description": "Add stock to instance"},
            {"path": "DELETE /instances/{id}/stocks/{symbol}", "description": "Remove stock from instance"},
            {"path": "POST /instances/{id}/start", "description": "Start instance"},
            {"path": "POST /instances/{id}/stop", "description": "Stop instance"},
            {"path": "POST /config/terminate-price", "description": "Terminate price service"},
            {"path": "POST /config/terminate-discover", "description": "Terminate discover service"},
            {"path": "POST /config/start-broker", "description": "Start broker"},
            {"path": "GET /strategies/available", "description": "List available strategy types with schema and description"},
            {"path": "GET /strategies", "description": "List strategies"},
            {"path": "GET /strategies/{id}", "description": "Get one strategy"},
            {"path": "POST /strategies", "body": "CreateStrategyBody", "description": "Create strategy"},
            {"path": "PUT /strategies/{id}", "body": "EditStrategyBody", "description": "Edit strategy"},
            {"path": "DELETE /strategies/{id}", "body": "force?", "description": "Delete strategy"},
            {"path": "POST /instances/{instance_id}/link-strategy", "body": {"strategy_id": 5}, "description": "Link strategy to instance"},
            {"path": "GET /backtests", "description": "List backtests"},
            {"path": "POST /backtests", "body": "CreateBacktestBody", "description": "Create backtest"},
            {"path": "DELETE /backtests/{id}", "description": "Delete backtest"},
            {"path": "POST /backtests/{id}/stop", "description": "Stop running backtest"},
            {"path": "POST /backtests/stop-all", "description": "Stop all running backtests and clear the queue"},
            {"path": "POST /backtests/{id}/pause", "description": "Pause running backtest"},
            {"path": "POST /backtests/{id}/resume", "description": "Resume paused backtest"},
            {"path": "GET /backtests/{id}/status", "description": "Backtest status and progress (from BacktestResults)"},
            {"path": "GET /backtests/{id}/summary", "description": "Backtest summary"},
            {"path": "GET /backtests/{id}/logs", "description": "Backtest logs"},
            {"path": "GET /backtests/{id}/graph-data", "description": "Backtest data for plotting"},
            {"path": "GET /agent/control", "description": "Get AI backtesting agent status (running, count_today)"},
            {"path": "POST /agent/control", "body": "AgentControlBody", "description": "Start or stop AI backtesting agent"},
            {"path": "GET /agent/results", "description": "List AI backtesting results (profitable strategies)"},
            {"path": "GET /agent/best", "description": "Get best strategy (tag Best) with details and settings"},
            {"path": "POST /agent/best", "body": "AgentSetBestBody", "description": "Set best strategy if outperforms current (persists in Strategies with tag Best)"},
            {"path": "GET /digest/control", "description": "Get daily digest engine status (running, send_now, last_sent_at)"},
            {"path": "POST /digest/control", "body": "DigestControlBody", "description": "Start or stop digest engine (running), or set send_now to trigger immediate send"},
            {"path": "POST /digest/send-now", "description": "Trigger digest engine to send a brief immediately (morning style)"},
            {"path": "GET /discover/control", "description": "Get discover engine status (running, terminate)"},
            {"path": "POST /discover/control", "body": "DiscoverControlBody", "description": "Start or stop the discover engine"},
            {"path": "GET /nexus/control", "description": "Get Graph Nexus service control (running)"},
            {"path": "POST /nexus/control", "body": "NexusControlBody", "description": "Start/stop Graph Nexus, request phase reruns, and configure auto-update scheduling."},
            {"path": "GET /nexus/status", "description": "Comprehensive Graph Nexus status: control, graph build progress, SEC scraper progress, graph_built"},
            {"path": "GET /nexus/cache", "description": "List top-level cache entries from the mounted Nexus cache root or the running Nexus container so the rebuild UI can offer selective cache deletion."},
            {"path": "POST /nexus/rebuild", "body": "NexusRebuildBody", "description": "Queue a Nexus rebuild from phase 1. Supports non-destructive in-place reruns or destructive Neo4j/Rethink resets, plus optional cache deletion from the mounted cache root or the running Nexus container."},
        ]
    }


# --- Auth endpoints (signup/login public; rest protected) ---


def _client_host(request: Request | None) -> str:
    """The peer address uvicorn hands the route, or "unknown".

    Behind Traefik that is Traefik's own address unless FORWARDED_ALLOW_IPS
    names it, in which case uvicorn has already swapped in the client from
    X-Forwarded-For (api.server_config).
    """
    try:
        if request is not None and request.client is not None:
            return str(request.client.host or "unknown")
    except Exception:
        pass
    return "unknown"


# Peers already named in an unnamed-proxy warning (_from_unnamed_proxy).
# Capped, so a stream of distinct peers cannot grow it without bound; past the
# cap new peers are still treated as unnamed proxies, just not logged.
_UNNAMED_PROXY_WARNED: set = set()
_UNNAMED_PROXY_WARNED_MAX = 256


def _forwarded_for_hosts(request: Request | None) -> set:
    """Every X-Forwarded-For entry on the request, as written and as uvicorn reads it.

    Uvicorn sets ``request.client`` to one entry's host, without a ``:port``
    or IPv6 brackets, so both spellings are kept. Every header line counts.
    """
    hosts: set = set()
    try:
        values = request.headers.getlist("x-forwarded-for")
    except Exception:
        return hosts
    for value in values:
        for entry in str(value).split(","):
            entry = entry.strip()
            if not entry:
                continue
            hosts.add(entry)
            if entry.startswith("["):
                end = entry.find("]")
                if end > 1:
                    hosts.add(entry[1:end])
            elif entry.count(":") == 1:
                hosts.add(entry.split(":", 1)[0])
    return hosts


def _from_unnamed_proxy(request: Request | None, client_host: str) -> bool:
    """Whether the request came through a proxy FORWARDED_ALLOW_IPS does not name.

    Uvicorn replaces the client address with an X-Forwarded-For entry only
    for a peer named there. A request that carries the header while its client
    is none of the entries was passed on by a hop that is not named: the web
    frontend's nginx ``/api/`` fallback, a ``tailscale serve`` path onto the
    published port, or Traefik after its address changed. Every client behind
    that hop shares its address. Logs one warning per peer, naming the address
    to add. A direct caller can forge the header to land here, which only
    takes it back to the per-(username, IP) limit. A client behind the hop
    that writes the hop's own address into the header is not caught here, so
    its failures count against the hop's address; but only requests that list
    the hop are ever checked against that count, so it locks out no one else.
    """
    hosts = _forwarded_for_hosts(request)
    if not hosts or client_host in hosts:
        return False
    if (client_host not in _UNNAMED_PROXY_WARNED
            and len(_UNNAMED_PROXY_WARNED) < _UNNAMED_PROXY_WARNED_MAX):
        _UNNAMED_PROXY_WARNED.add(client_host)
        import logging
        logging.getLogger("uvicorn.error").warning(
            "Login from %s carries X-Forwarded-For, but FORWARDED_ALLOW_IPS (%s) does "
            "not name that peer, so every client behind it shares its address; the "
            "per-IP login limit is skipped for it. If %s is a proxy in front of the "
            "API, add it to FORWARDED_ALLOW_IPS (docs/runbooks/users-and-login.md).",
            client_host,
            ",".join(trusted_proxy_entries(os.environ.get("FORWARDED_ALLOW_IPS"))),
            client_host,
        )
    return True


def _per_ip_limit_applies(request: Request | None, client_host: str) -> bool:
    """Whether a failed login also counts against the host across usernames.

    With no proxy named in FORWARDED_ALLOW_IPS, a non-loopback peer is the
    reverse proxy itself: every client arrives from its one address, so a
    per-IP count would be one global count and a stranger's spray would lock
    out everyone, the operator included. The count applies once a proxy is
    named (uvicorn then hands the route the real client) or when the peer is
    loopback, except for a request from a hop that is not named
    (``_from_unnamed_proxy``), whose address is shared in the same way. The
    per-(username, IP) limit and the signup limit apply either way.
    """
    if _from_unnamed_proxy(request, client_host):
        return False
    return trusted_proxy_configured() or client_host in ("127.0.0.1", "::1", "localhost")


@app.post("/auth/signup", response_class=JSONResponse, operation_id="signup", openapi_extra=mcp_policy("never"))
def api_signup(body: SignupBody, request: Request = None, conn=Depends(conn_dependency)):
    """Register a new user. Requires SECRET_AUTH_KEY to match env.

    Rate limited per client host (5 attempts / hour by default), and every
    attempt counts, so SECRET_AUTH_KEY cannot be guessed online at speed.
    Behind a proxy that FORWARDED_ALLOW_IPS does not name, every client shares
    the proxy's address and so one count.
    """
    ip = _client_host(request)
    if signup_is_rate_limited(ip):
        raise HTTPException(
            status_code=429,
            detail="Too many signup attempts. Try again later.",
        )
    record_signup_attempt(ip)
    if not verify_secret_auth_key(body.secret_auth_key):
        raise HTTPException(status_code=403, detail="Invalid signup key")
    try:
        user = create_user(conn, body.username, body.password)
        token = create_access_token(user["id"], user["username"],
                                    token_version_of(user))
        return {"access_token": token, "token_type": "bearer", "user": user}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/auth/login", response_class=JSONResponse, operation_id="login", openapi_extra=mcp_policy("never"))
def api_login(body: LoginBody, request: Request = None, conn=Depends(conn_dependency)):
    """Login with username/password. Returns JWT access_token.

    On a deployment with no accounts at all the refusal carries
    ``detail.code == "no_users"``, which is how the login page learns to offer
    "Create the first account" -- it cannot call GET /auth/users to find out,
    because that needs the session it is trying to obtain.

    Rate limited per username+client host (10 attempts / 15 minutes by
    default): the route accepted unlimited guesses, so a password was only as
    strong as the time an attacker cared to spend. A correct password clears
    the bucket, so a legitimate operator who mistypes is never locked out for
    longer than it takes to type it right. Failures also count per client
    host across usernames (30 by default) where ``_per_ip_limit_applies``;
    a correct password does not clear that count.
    """
    username = (body.username or "").strip().lower()
    client_host = _client_host(request)
    per_ip = _per_ip_limit_applies(request, client_host)
    if login_is_rate_limited(username, client_host, per_ip=per_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Try again in a few minutes.",
        )
    user = get_user_by_username(conn, username)
    if not user and _no_users_exist(conn):
        # A deployment with no accounts has no password to guess, so this
        # is not a failed attempt and is not counted as one -- it is the
        # login page asking whether to offer the first-run bootstrap. The
        # answer is a structured detail so the client can branch on the
        # code rather than on a message string.
        raise HTTPException(
            status_code=401,
            detail={
                "code": "no_users",
                "message": "No accounts exist yet. Create the first account.",
            },
        )
    # The attempt is charged before the password is checked, and the charge is
    # cleared on success. Checked first and counted after, guesses sent
    # together all passed the check above while bcrypt ran for each of them.
    if record_failed_login(username, client_host, per_ip=False) > login_rate_limit_config()[0]:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Try again in a few minutes.",
        )
    if not user:
        # Same bcrypt cost as a wrong password, so timing names no usernames.
        burn_password_check(body.password)
    if not user or not verify_password(body.password, user.get("password_hash", "")):
        if per_ip:
            record_failed_login_host(client_host)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    clear_login_attempts(username, client_host)
    user_public = user_doc_to_public(user)
    token = create_access_token(user["id"], user["username"],
                                token_version_of(user))
    return {"access_token": token, "token_type": "bearer", "user": user_public}


@app.get("/auth/me", response_class=JSONResponse, operation_id="me", openapi_extra=mcp_policy("never"))
def api_me(current_user: dict = Depends(get_current_user), conn=Depends(conn_dependency)):
    """Return current authenticated user."""
    user = get_user_by_id(conn, current_user["id"])
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user_doc_to_public(user)


@app.get("/auth/users", response_class=JSONResponse, operation_id="list_auth_users", openapi_extra=mcp_policy("never"))
def api_list_auth_users(
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """List all users. Any authenticated user."""
    users = list_users(conn)
    return {"users": users}


@app.post("/auth/users", response_class=JSONResponse,
          operation_id="create_auth_user", openapi_extra=mcp_policy("never"))
def api_create_auth_user(
    body: CreateUserBody,
    conn=Depends(conn_dependency),
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    """Create a new user. Any authenticated user -- or, on an empty
    deployment, nobody at all.

    This is the only route with a conditional refusal, and the condition is
    narrow: no Authorization header AND a Users table with zero rows. That
    pair is the first-run bootstrap, the one moment when requiring a session
    would mean no session could ever be created. The instant one row exists
    the exception is closed, which is why every deployment that already has
    users is unaffected by it.
    """
    import logging

    bootstrap = current_user is None
    # Checked twice on purpose: once to refuse early, and once immediately
    # before the insert so a concurrent first signup narrows the window to
    # the width of a single create_user call.
    if bootstrap and not _no_users_exist(conn):
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        if bootstrap and not _no_users_exist(conn):
            raise HTTPException(status_code=401, detail="Not authenticated")
        user = create_user(conn, body.username, body.password, email=body.email)
    except ValueError as e:
        message = str(e)
        status = 409 if "already exists" in message.lower() else 400
        raise HTTPException(status_code=status, detail=message)
    if bootstrap:
        logging.getLogger("uvicorn.error").info(
            "First account created through the bootstrap route: %s",
            user.get("username"))
    return user


@app.get("/auth/users/{user_id}", response_class=JSONResponse,
         operation_id="get_auth_user", openapi_extra=mcp_policy("never"))
def api_get_auth_user(
    user_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Get user by id. Any authenticated user."""
    user = get_user_by_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user_doc_to_public(user)


# A password change is checked against the caller's own password over the
# login limiter, keyed (caller's username, PASSWORD_CHANGE_LIMITER_HOST): a
# bucket of its own, so wrong guesses here never lock the caller out of
# POST /auth/login, and keyed by account rather than address, so a stolen
# session cannot spread its guesses across client addresses.
PASSWORD_CHANGE_LIMITER_HOST = "password-change"
CURRENT_PASSWORD_REQUIRED = {
    "code": "current_password_required",
    "message": "Enter your current password to change a password.",
}
CURRENT_PASSWORD_INCORRECT = {
    "code": "current_password_incorrect",
    "message": "Your current password is incorrect.",
}


def _require_callers_password(conn, current_user: dict, password: Optional[str]) -> None:
    """Return when ``password`` is the signed-in caller's own; raise otherwise.

    403, not 401, for a missing or wrong password: the clients read a 401 as
    an expired session and sign out. 429 once the caller has used up the login
    limit's attempts in its window. The attempt is charged before bcrypt runs
    and the charge cleared on success (the verify-password pattern), so
    guesses sent together each take one slot.
    """
    import logging

    if not isinstance(password, str) or not password:
        raise HTTPException(status_code=403, detail=CURRENT_PASSWORD_REQUIRED)
    user_id = str(current_user.get("id") or "")
    username = str(current_user.get("username") or "").strip().lower()
    max_attempts, window = login_rate_limit_config()
    limited = HTTPException(
        status_code=429,
        detail="Too many password attempts. Try again in a few minutes.",
        headers={"Retry-After": str(window)},
    )
    if login_is_rate_limited(username, PASSWORD_CHANGE_LIMITER_HOST, per_ip=False):
        raise limited
    if record_failed_login(username, PASSWORD_CHANGE_LIMITER_HOST, per_ip=False) > max_attempts:
        raise limited
    caller = get_user_by_id(conn, user_id) if user_id else None
    stored = caller.get("password_hash") if isinstance(caller, dict) else None
    if isinstance(stored, str) and stored:
        ok = verify_password(password, stored)
    else:
        burn_password_check(password)
        ok = False
    if not ok:
        logging.getLogger("uvicorn.error").warning(
            "Password change refused: wrong current password for %s", username)
        raise HTTPException(status_code=403, detail=CURRENT_PASSWORD_INCORRECT)
    clear_login_attempts(username, PASSWORD_CHANGE_LIMITER_HOST)


@app.put("/auth/users/{user_id}", response_class=JSONResponse,
         operation_id="update_auth_user", openapi_extra=mcp_policy("never"))
def api_update_auth_user(
    user_id: str,
    body: UpdateUserBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Update a user's password or email. Any authenticated user.

    This deployment has one class of user, so user administration is not a
    separate privilege (operator decision 2026-09-11). Changing a password,
    your own or anyone's, needs the CALLER's current password in
    ``current_password`` (``_require_callers_password``): without it a
    stolen session could set the operator's password and then pass every
    check that asks for that password again. An email change needs none.

    A password change bumps the row's token_version in ``update_user``, so
    every token minted against the old password stops authenticating --
    including the caller's own, when they change their own. Recovery without
    any working password bypasses this route (docs/runbooks/users-and-login.md).
    """
    if body.password is not None:
        _require_callers_password(conn, current_user, body.current_password)
    try:
        user = update_user(conn, user_id, password=body.password, email=body.email)
        return user
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/auth/users/{user_id}", response_class=JSONResponse,
            operation_id="delete_auth_user", openapi_extra=mcp_policy("never"))
def api_delete_auth_user(
    user_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Delete a user. Any authenticated user.

    Two refusals, neither of them an authorization rule: both exist because
    this is the one call that can leave a deployment with no account able to
    log in. You cannot delete yourself, and nobody can delete the last
    remaining account -- the second guard is what catches the two-account
    deployment that deletes one row and then reaches for the other.
    """
    if current_user.get("id") == user_id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    if count_users(conn) <= 1:
        raise HTTPException(status_code=400,
                            detail="Cannot delete the last remaining user")
    try:
        delete_user(conn, user_id)
        return {"deleted": True, "id": user_id}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# --- Onboarding (per-user welcome flow flag) ---


@app.get("/onboarding/state", response_class=JSONResponse,
         operation_id="onboarding_state", openapi_extra=mcp_policy("read"))
def api_onboarding_state(
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return the current user's onboarding state.

    Also reports whether any models / brokerages / instances exist in the
    database — the onboarding UI uses these counts to surface existing
    resources so an already-configured user can re-onboard or top up.
    """
    user = get_user_by_id(conn, current_user["id"])
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    def _safe_count(table_name: str) -> int:
        try:
            return int(db_store.count(table_name))
        except Exception as e:
            # Missing-table is expected on a brand-new install; logging keeps
            # connection-drop failures observable instead of silently reporting
            # "0 resources" to the UI (which would force re-onboarding).
            import logging
            logging.getLogger(__name__).debug("onboarding _safe_count(%s) failed: %s", table_name, e)
            return 0

    counts = {
        "models": _safe_count("Models"),
        "brokerages": _safe_count("BrokerageAccounts"),
        "instances": _safe_count("Instances"),
    }
    public = user_doc_to_public(user) or {}
    return {
        "has_completed_onboarding": bool(public.get("has_completed_onboarding", False)),
        "counts": counts,
        "user": public,
    }


@app.post("/onboarding/complete", response_class=JSONResponse,
          operation_id="onboarding_complete", openapi_extra=mcp_policy("write"))
def api_onboarding_complete(
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Mark the current user's onboarding flow as complete."""
    try:
        user = set_onboarding_completed(conn, current_user["id"], True)
        return {"ok": True, "user": user}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/onboarding/reset", response_class=JSONResponse,
          operation_id="onboarding_reset", openapi_extra=mcp_policy("never"))
def api_onboarding_reset(
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Reset the current user's onboarding flow so it shows again on next login."""
    try:
        user = set_onboarding_completed(conn, current_user["id"], False)
        return {"ok": True, "user": user}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# --- Chatbot (integrated assistant: tool-calling LLM over the API) ---


class ChatbotCreateBody(BaseModel):
    title: Optional[str] = None
    model_id: Optional[str] = None


class ChatbotUpdateBody(BaseModel):
    title: Optional[str] = None
    model_id: Optional[str] = None
    auto_confirm_safe_tools: Optional[bool] = None


class ChatbotTurnBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=8000)


class ChatbotConfirmBody(BaseModel):
    message_id: str = Field(..., min_length=1)
    approved: bool


def _chatbot_model_name(conn, model_id: Optional[str]) -> Optional[str]:
    if not model_id:
        return None
    try:
        from chatbot.orchestration import _fetch_model_doc as _fetch
        doc = _fetch(conn, model_id)
        return (doc or {}).get("name")
    except Exception:
        return None


def _ensure_chatbot_ready(conn) -> None:
    """Lazily create the ChatbotConversations table on first use. The
    startup-hook already attempts this, but if RethinkDB was unavailable at
    boot the table is missing — recreate here so the user doesn't have to
    restart the API container."""
    try:
        from chatbot.conversations import ensure_chatbot_tables
        ensure_chatbot_tables(conn)
    except Exception as e:
        import logging
        logging.getLogger("uvicorn.error").warning(
            "ensure_chatbot_tables (lazy) failed: %s", e,
        )


@app.get("/chatbot/conversations", response_class=JSONResponse,
         operation_id="chatbot_list", openapi_extra=mcp_policy("read"))
def api_chatbot_list(
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """List the current user's chatbot conversations (most recently updated first)."""
    _ensure_chatbot_ready(conn)
    from chatbot import conversations as conv_store
    return {"conversations": conv_store.list_conversations(conn, current_user["id"])}


@app.post("/chatbot/conversations", response_class=JSONResponse,
          operation_id="chatbot_create", openapi_extra=mcp_policy("write"))
def api_chatbot_create(
    body: ChatbotCreateBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Create a new conversation. model_id is optional but required before sending the first message."""
    _ensure_chatbot_ready(conn)
    from chatbot import conversations as conv_store
    model_name = _chatbot_model_name(conn, body.model_id)
    convo = conv_store.create_conversation(
        conn,
        current_user["id"],
        model_id=body.model_id,
        model_name=model_name,
        title=body.title,
    )
    return convo


@app.get("/chatbot/conversations/{conv_id}", response_class=JSONResponse,
         operation_id="chatbot_get", openapi_extra=mcp_policy("read"))
def api_chatbot_get(
    conv_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return one of your chatbot conversations with its messages."""
    from chatbot import conversations as conv_store
    convo = conv_store.get_conversation(conn, current_user["id"], conv_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return convo


@app.patch("/chatbot/conversations/{conv_id}", response_class=JSONResponse,
           operation_id="chatbot_update", openapi_extra=mcp_policy("write"))
def api_chatbot_update(
    conv_id: str,
    body: ChatbotUpdateBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Rename a chatbot conversation or change its model or tool auto-confirm setting."""
    from chatbot import conversations as conv_store
    settings_update = None
    if body.auto_confirm_safe_tools is not None:
        settings_update = {"auto_confirm_safe_tools": bool(body.auto_confirm_safe_tools)}
    model_name = _chatbot_model_name(conn, body.model_id) if body.model_id else None
    convo = conv_store.update_conversation(
        conn,
        current_user["id"],
        conv_id,
        title=body.title,
        model_id=body.model_id,
        model_name=model_name,
        settings=settings_update,
    )
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return convo


@app.delete("/chatbot/conversations/{conv_id}", response_class=JSONResponse,
            operation_id="chatbot_delete", openapi_extra=mcp_policy("irreversible"))
def api_chatbot_delete(
    conv_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Delete a chatbot conversation and all its messages. Irreversible: the history is gone."""
    from chatbot import conversations as conv_store
    if not conv_store.delete_conversation(conn, current_user["id"], conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True, "id": conv_id}


@app.post("/chatbot/conversations/{conv_id}/clear", response_class=JSONResponse,
          operation_id="chatbot_clear", openapi_extra=mcp_policy("irreversible"))
def api_chatbot_clear(
    conv_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Erase every message in a chatbot conversation but keep it. Irreversible: the history is gone."""
    from chatbot import conversations as conv_store
    convo = conv_store.clear_messages(conn, current_user["id"], conv_id)
    if not convo:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return convo


@app.post("/chatbot/conversations/{conv_id}/turn", response_class=JSONResponse,
          operation_id="chatbot_turn", openapi_extra=mcp_policy("never"))
def api_chatbot_turn(
    conv_id: str,
    body: ChatbotTurnBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Send a user message and run the LLM↔tool loop. Returns the new
    messages appended in this turn (user echo + assistant rounds + tool
    results). May end with a pending_confirmation message awaiting
    /confirm-tool when the model wanted to call a non-safe tool."""
    from chatbot.orchestration import run_turn
    try:
        appended = run_turn(conn, current_user, conv_id, body.content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"messages": appended}


@app.post("/chatbot/conversations/{conv_id}/confirm-tool", response_class=JSONResponse,
          operation_id="chatbot_confirm_tool", openapi_extra=mcp_policy("never"))
def api_chatbot_confirm_tool(
    conv_id: str,
    body: ChatbotConfirmBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Approve or decline a pending tool call and resume the conversation."""
    from chatbot.orchestration import confirm_pending_tool
    try:
        appended = confirm_pending_tool(
            conn, current_user, conv_id, body.message_id, bool(body.approved),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"messages": appended}


@app.get("/chatbot/tools", response_class=JSONResponse, operation_id="chatbot_tools", openapi_extra=mcp_policy("read"))
def api_chatbot_tools(current_user: dict = Depends(get_current_user)):
    """Return the curated tool catalog for display in the chatbot settings."""
    from chatbot.tools import tool_catalog
    return {"tools": tool_catalog()}


# --- Claude Code CLI MCP bridge ---


class _McpToolsListBody(BaseModel):
    conversation_id: str = Field(..., min_length=1)
    user_id: Optional[str] = ""


class _McpToolCallBody(BaseModel):
    conversation_id: str = Field(..., min_length=1)
    user_id: Optional[str] = ""
    tool_name: str = Field(..., min_length=1)
    arguments: Dict[str, Any] = Field(default_factory=dict)
    confirm_wait_timeout_sec: Optional[int] = 0


class _McpConfirmBody(BaseModel):
    message_id: str = Field(..., min_length=1)
    approved: bool


def _resolve_mcp_session(request, conv_id: str):
    """Validate the inbound MCP token and return the matching live
    session. Raises 401 if unrecognised, 403 if the token doesn't own
    the supplied ``conv_id``. Lets the IntelliStock backend trust that
    only the spawned MCP server (which has the token in its env) can
    drive tool execution on this conversation."""
    token = request.headers.get("X-IntelliStock-MCP-Token") or ""
    if not token:
        raise HTTPException(status_code=401, detail="Missing X-IntelliStock-MCP-Token header.")
    from chatbot.claude_cli_provider import get_session_manager
    mgr = get_session_manager()
    sess = mgr.lookup_by_token(token)
    if sess is None:
        raise HTTPException(status_code=401, detail="MCP token not recognised.")
    if sess.conversation_id != conv_id:
        raise HTTPException(status_code=403, detail="MCP token does not own this conversation.")
    return sess


@app.post("/chatbot/internal/mcp-tools-list", response_class=JSONResponse,
          operation_id="mcp_tools_list", openapi_extra=mcp_policy("never"))
def api_mcp_tools_list(
    body: _McpToolsListBody,
    request: Request,
    conn=Depends(conn_dependency),
):
    """List the tool catalog for an MCP-driven CC session. Loopback-only, and
    auth'd by the per-session token the IntelliStock backend wrote into the
    spawned CC's ``--mcp-config`` env."""
    _require_loopback(request)
    _resolve_mcp_session(request, body.conversation_id)
    from chatbot.tools import openai_tool_definitions
    return {"tools": openai_tool_definitions()}


@app.post("/chatbot/internal/mcp-tool-call", response_class=JSONResponse,
          operation_id="mcp_tool_call", openapi_extra=mcp_policy("never"))
def api_mcp_tool_call(
    body: _McpToolCallBody,
    request: Request,
    conn=Depends(conn_dependency),
):
    """Execute one tool on behalf of an MCP-driven CC session.

    Safe / render-only tools run synchronously and the result returns
    immediately. Non-safe (write / destructive) tools instead append a
    ``pending_confirmation`` message to the conversation and return a
    ``pending`` envelope to CC so the model can acknowledge the queued
    action; the user then approves or declines via
    ``/chatbot/conversations/{id}/mcp-confirm``. Loopback-only, like the
    tools list: the MCP server calling it runs in this container.
    """
    _require_loopback(request)
    sess = _resolve_mcp_session(request, body.conversation_id)
    from chatbot.mcp_bridge import dispatch_mcp_tool_call
    return dispatch_mcp_tool_call(
        conn=conn,
        # The session's user only: the token is the sole credential here, so
        # a user id in the body is the caller's claim, not an identity.
        user_id=sess.user_id or "",
        conversation_id=body.conversation_id,
        tool_name=body.tool_name,
        arguments=body.arguments,
        mcp_token=sess.mcp_token,
    )


@app.post("/chatbot/conversations/{conv_id}/mcp-confirm", response_class=JSONResponse,
          operation_id="mcp_confirm", openapi_extra=mcp_policy("never"))
def api_mcp_confirm(
    conv_id: str,
    body: _McpConfirmBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """User-side confirm/decline for a queued MCP tool call. Executes
    the tool (on approve) or records a declined-result message (on
    decline) and returns the new messages so the frontend can render
    the outcome alongside the conversation."""
    from chatbot.mcp_bridge import resolve_mcp_pending
    try:
        appended = resolve_mcp_pending(
            conn=conn, user=current_user, conversation_id=conv_id,
            message_id=body.message_id, approved=bool(body.approved),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"messages": appended}


# --- Config & Tickers (all protected) ---


@app.get("/status", response_class=JSONResponse, operation_id="status", openapi_extra=mcp_policy("read"))
def api_status(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the service on/off flags from Config and each engine's status."""
    return _run(action_status, conn)


_HIDDEN_LLM_TEST_ERROR = (
    "LLM connectivity test failed. Details are hidden because the base URL is not on the "
    "allowlist; the API log has them."
)
_HIDDEN_SMOKE_ERROR = "Smoke generation failed. Details are hidden because the base URL is not on the allowlist."


def _llm_test_key(conn, body: LlmConfigTestBody, provider: str) -> tuple[str, str, dict | None]:
    """The key /llm/test uses, where it came from, and the saved row it read.

    Returns ``(key, source, saved_row)``; source is "caller", "saved" or "env",
    as llm_url_policy.guard_key_for_base_url reads it. When editing a saved
    model, the key field is blank or shows the masked value ("ABSK****xxxx"):
    with a model_id the stored key is reused, so the user can test without
    re-entering it. A submitted key wins only when it's a real new value; a
    masked one without a model_id is sent as typed (it is not a secret). An
    empty key falls back to the provider's environment variable.
    """
    submitted = str(body.api_key or "").strip()
    if submitted and (not _looks_masked(submitted) or not body.model_id):
        return submitted, "caller", None
    row = None
    if body.model_id:
        try:
            row = action_get_model_raw(conn, str(body.model_id))
        except Exception:
            row = None
        saved = str((row or {}).get("api_key") or "").strip()
        # A row's key belongs to that row's provider; it is never sent to
        # another provider's host because the request named a different one.
        row_provider = str((row or {}).get("provider") or "").strip().lower()
        if saved and row_provider == provider:
            return saved, "saved", row
    return resolve_api_key_for_provider(provider, ""), "env", row


@app.post("/llm/test", response_class=JSONResponse, operation_id="test_llm_config", openapi_extra=mcp_policy("never"))
def api_test_llm_config(body: LlmConfigTestBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    provider = str(body.provider or "").strip().lower()
    model = str(body.model or "").strip()
    if not provider:
        raise HTTPException(status_code=400, detail="LLM provider is required")
    if not model:
        raise HTTPException(status_code=400, detail="LLM model or deployment name is required")

    # A caller-supplied base URL must parse, and a saved or server key never
    # goes to a host llm_url_policy does not allow. Both checks run before any
    # LLM call.
    _url_field = ROW_BASE_URL_FIELD.get(provider)
    caller_url = str(getattr(body, _url_field) or "").strip() if _url_field else ""
    caller_host = ""
    if caller_url:
        try:
            caller_host = parse_base_url(caller_url)[1]
        except BaseUrlInvalid as e:
            raise HTTPException(status_code=400, detail=str(e))
    key, key_source, saved_row = _llm_test_key(conn, body, provider)
    try:
        api_key = guard_key_for_base_url(
            provider, key=key, source=key_source, caller_base_url=caller_url, saved_row=saved_row)
    except BaseUrlNotAllowed as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Error text from a host the policy does not allow could map a private
    # network, so it reaches the response only for allowed hosts.
    verbose = not caller_url or is_allowed_base_url(provider, caller_url, saved_row=saved_row)

    # Local Ollama legitimately has no api_key — only Ollama Cloud needs
    # a Bearer token. Every other provider still requires a key here.
    if not api_key and provider != "ollama":
        raise HTTPException(
            status_code=400,
            detail="No API key provided for the selected LLM provider, and no matching environment fallback was found.",
        )

    provider_config = _build_llm_test_provider_config(body)
    if provider == "ollama":
        # api_key is already resolved (and may have been withheld above), so the
        # ollama SDK must not attach OLLAMA_API_KEY on its own.
        provider_config["ollama_allow_ambient_key"] = False
    # Size the test's output budget to the EFFECTIVE reasoning effort. Reasoning
    # lives in a provider-specific field (bedrock_reasoning / ollama_think), not
    # always reasoning_effort — and reasoning models (e.g. gpt-oss) spend output
    # tokens "thinking" before any answer, so the old 64-token cap could be
    # exhausted before a reply was generated. Default floor is 256 (enough for the
    # tiny {"ok":true} object even when a model emits a few reasoning tokens).
    _raw_reasoning = (
        body.bedrock_reasoning if provider == "bedrock"
        else body.ollama_think if provider == "ollama"
        else body.reasoning_effort
    ) or body.reasoning_effort
    _reasoning_effort = normalize_reasoning_effort(_raw_reasoning)
    _test_max_tokens = {"high": 2048, "medium": 1024, "low": 256}.get(_reasoning_effort, 256)

    # Stage 1: structured connectivity check. Verifies auth + the
    # structured-output path the strategy uses for sentiment/event LLMs.
    #
    # Single-shot, fast-fail: a UI test that takes minutes is worse
    # than a clean fail in 30s. ``output_retries=0`` + ``retries=0``
    # caps the wall-clock at one attempt per provider. For codex-cli
    # this matters most — its per-call cost is ~3s app-server spawn
    # + the model's first-turn latency, and a misconfigured model
    # (e.g. an Azure deployment name accidentally pointed at codex)
    # hangs each attempt for the full timeout.
    _structured_started = time.monotonic()
    result = call_structured_llm_by_provider(
        provider,
        api_key,
        model,
        (
            "Return ok=true if this provider configuration is valid. "
            f"Set provider={provider!r} and model={model!r}."
        ),
        LlmConfigTestOutput,
        system_prompt=(
            "You are a connectivity test. Return only the requested structured object. "
            "Do not add extra text."
        ),
        max_output_tokens=_test_max_tokens,
        timeout_sec=30,
        retries=0,
        output_retries=0,
        # retries=0 alone did NOT make this single-shot: http_retries defaults
        # to 2, and a rate-limited provider backs off 60s then 120s, so this
        # "fast-fail 30s" endpoint could hold an anyio threadpool thread ~270s.
        http_retries=0,
        provider_config=provider_config,
    )
    _structured_elapsed_ms = int((time.monotonic() - _structured_started) * 1000)
    meta = get_last_structured_llm_call_metadata()
    if result is None:
        detail = str(meta.get("error") or "").strip() or "LLM connectivity test failed."
        if not verbose:
            import logging
            logging.getLogger("uvicorn.error").warning(
                "LLM test for %s at unlisted host %r failed: %r", provider, caller_host, detail)
            detail = _HIDDEN_LLM_TEST_ERROR
        raise HTTPException(status_code=400, detail=detail)
    try:
        _result_payload = result.dict() if hasattr(result, "dict") else dict(result)
    except Exception:
        _result_payload = {"_unserializable": str(result)[:512]}

    # Stage 2: real-generation smoke. The structured check above could
    # in theory be answered by a degenerate echo path; this prompt forces
    # the model to actually generate free-form text using the SAME
    # call_llm_by_provider hot path that strategies use for non-structured
    # completions. If this returns non-empty, you can be confident the
    # provider is fully usable for the strategy's runtime calls — not
    # just a canned 200 OK from a proxy.
    _smoke_prompt = (
        "In exactly one short sentence (max 20 words), name one common "
        "macroeconomic driver of equity returns. Reply with the sentence "
        "only — no preamble, no quotes, no markdown."
    )
    _smoke_started = time.monotonic()
    _smoke_text = ""
    _smoke_error = ""
    try:
        # Same fast-fail rationale as the structured probe above: one
        # attempt, 30s ceiling. Operators can re-click "Test" if they
        # want a retry rather than waiting silently for the second.
        # codex-cli used to skip this because the legacy app-server
        # spawn was ~3s and risked the proxy timeout; on the Responses
        # API path each call is ~1.5s so the smoke probe is cheap and
        # operators want to see real generated text.
        _smoke_text = call_llm_by_provider(
            provider,
            api_key,
            model,
            _smoke_prompt,
            max_output_tokens=128,
            timeout_sec=30,
            retries=0,
            provider_config=provider_config,
        ) or ""
    except Exception as _e:
        _smoke_error = str(_e)[:512]
    _smoke_elapsed_ms = int((time.monotonic() - _smoke_started) * 1000)
    _smoke_text = (_smoke_text or "").strip()
    # When the provider returned empty without raising, surface the
    # per-thread error string the dispatcher recorded — without it the
    # UI just says "smoke generation returned empty" and the operator
    # has no way to tell whether the model rejected the prompt, the
    # Responses API returned 200 with no output (common with bogus
    # model names), or the smoke prompt tripped a content filter.
    if not _smoke_text and not _smoke_error:
        try:
            _smoke_error = (get_last_plain_llm_call_error() or "")[:512]
        except Exception:
            pass
    if _smoke_error and not verbose:
        import logging
        logging.getLogger("uvicorn.error").warning(
            "LLM test smoke generation for %s at unlisted host %r failed: %r",
            provider, caller_host, _smoke_error)
        _smoke_error = _HIDDEN_SMOKE_ERROR

    # For Ollama, surface the content/thinking split from the smoke call
    # so reasoning text doesn't get mixed into the visible response. Other
    # providers leave this empty; the field is provider-agnostic on the wire.
    _smoke_thinking = ""
    _smoke_content_chars = None
    _smoke_thinking_chars = None
    if provider == "ollama":
        try:
            reasoning = get_last_ollama_reasoning() or {}
            _smoke_thinking = str(reasoning.get("thinking") or "")[:4096]
            _smoke_content_chars = reasoning.get("content_chars")
            _smoke_thinking_chars = reasoning.get("thinking_chars")
        except Exception:
            pass

    return {
        "ok": True,
        "provider": provider,
        "model": model,
        "effective_model": str(meta.get("effective_model") or model),
        "provider_meta": meta.get("provider_meta") or {},
        # Structured connectivity probe — proves auth + structured path.
        "result": _result_payload,
        "latency_ms": _structured_elapsed_ms,
        # Real-generation smoke — proves the model actually completes.
        "smoke_prompt": _smoke_prompt,
        "smoke_response": _smoke_text,
        "smoke_thinking": _smoke_thinking or None,
        "smoke_content_chars": _smoke_content_chars,
        "smoke_thinking_chars": _smoke_thinking_chars,
        "smoke_latency_ms": _smoke_elapsed_ms,
        "smoke_error": _smoke_error or None,
        "message": (
            f"{provider} connectivity test succeeded."
            if _smoke_text
            else f"{provider} structured check passed but real-generation smoke returned empty"
            + (f": {_smoke_error}" if _smoke_error else ".")
        ),
    }


@app.post("/benzinga/test", response_class=JSONResponse,
          operation_id="test_benzinga_sources", openapi_extra=mcp_policy("never"))
def api_test_benzinga_sources(body: BenzingaTestBody, current_user: dict = Depends(get_current_user)):
    """Test which Benzinga API sources are accessible with the given API key."""
    import requests as _req
    from datetime import datetime, timedelta

    api_key = (body.api_key or "").strip() or os.environ.get("BENZINGA_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="No Benzinga API key provided and no BENZINGA_API_KEY env var found.")

    today = datetime.utcnow().strftime("%Y-%m-%d")
    week_ago = (datetime.utcnow() - timedelta(days=7)).strftime("%Y-%m-%d")

    # All 10 Benzinga sources with their test endpoints
    _ALL_SOURCES = {
        "ratings": {
            "url": "https://api.benzinga.com/api/v2/calendar/ratings",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Analyst Ratings",
        },
        "insights": {
            "url": "https://api.benzinga.com/api/v2/analyst-insights",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Analyst Insights",
        },
        "insider_trades": {
            "url": "https://api.benzinga.com/api/v1/sec/insider_transactions/transactions",
            "params": {"date_from": week_ago, "date_to": today, "search_keys": "AAPL", "search_keys_type": "symbol"},
            "label": "Insider Transactions",
        },
        "gov_trades": {
            "url": "https://api.benzinga.com/api/v1/government_trades",
            "params": {"date_from": week_ago, "date_to": today, "search_keys": "AAPL", "search_keys_type": "ticker"},
            "label": "Government Trades",
        },
        "ma": {
            "url": "https://api.benzinga.com/api/v2/calendar/ma",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Mergers & Acquisitions",
        },
        "ipos": {
            "url": "https://api.benzinga.com/api/v2/calendar/ipos",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "IPOs",
        },
        "splits": {
            "url": "https://api.benzinga.com/api/v2/calendar/splits",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Stock Splits",
        },
        "earnings": {
            "url": "https://api.benzinga.com/api/v2/calendar/earnings",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Earnings Calendar",
        },
        "company_actions": {
            "url": "https://api.benzinga.com/api/v2/calendar/dividends",
            "params": {"parameters[date_from]": week_ago, "parameters[date_to]": today, "pagesize": "1"},
            "label": "Company Actions / Dividends",
        },
        "prediction_markets": {
            "url": "https://api.benzinga.com/api/v1/bulls-bears",
            "params": {"tickers": "AAPL"},
            "label": "Prediction Markets",
        },
    }

    sources_to_test = body.sources if body.sources else list(_ALL_SOURCES.keys())
    results = []
    accessible_count = 0

    for source_key in sources_to_test:
        info = _ALL_SOURCES.get(source_key)
        if not info:
            results.append({"source": source_key, "label": source_key, "ok": False, "status": 0, "error": "Unknown source"})
            continue
        params = dict(info["params"])
        params["token"] = api_key
        try:
            resp = _req.get(info["url"], params=params, timeout=10)
            ok = resp.status_code == 200
            error = ""
            if resp.status_code == 401:
                error = "Invalid API key"
            elif resp.status_code == 403:
                error = "Not included in your plan"
            elif resp.status_code == 404:
                error = "Endpoint not available"
            elif resp.status_code == 429:
                ok = True  # rate limited but accessible
                error = "Rate limited (but accessible)"
            elif resp.status_code != 200:
                error = f"HTTP {resp.status_code}"
            if ok:
                accessible_count += 1
            results.append({
                "source": source_key,
                "label": info["label"],
                "ok": ok,
                "status": resp.status_code,
                "error": error,
            })
        except Exception as e:
            results.append({
                "source": source_key,
                "label": info["label"],
                "ok": False,
                "status": 0,
                "error": str(e)[:100],
            })

    return {
        "ok": accessible_count > 0,
        "accessible": accessible_count,
        "total": len(sources_to_test),
        "results": results,
        "message": f"{accessible_count}/{len(sources_to_test)} Benzinga sources accessible.",
    }


# --- Notification preferences (per-category Discord / iOS push routing) ---


class CategoryRoute(BaseModel):
    discord: bool = True
    push: bool = False


class NotificationPrefsBody(BaseModel):
    categories: Dict[str, CategoryRoute]


@app.get("/notification-preferences", response_class=JSONResponse,
         operation_id="get_notification_prefs", openapi_extra=mcp_policy("read"))
def api_get_notification_prefs(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return your notification routing per category, plus the category list to display."""
    res = _run(action_get_notification_preferences, conn, current_user["id"])
    # Include the ordered taxonomy metadata so the clients render grouped
    # sections (headers + labels) without hardcoding the type list.
    try:
        from notification_types import public_types
        res["types"] = public_types()
    except Exception:
        res["types"] = []
    return res


@app.put("/notification-preferences", response_class=JSONResponse,
         operation_id="put_notification_prefs", openapi_extra=mcp_policy("irreversible"))
def api_put_notification_prefs(body: NotificationPrefsBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Overwrite your notification routing for the given categories. Can silence trade alerts."""
    # _validate_notification_categories raises ValueError on an unknown
    # category, which _run maps to HTTP 400.
    cats = {k: v.dict() for k, v in body.categories.items()}
    return _run(action_set_notification_preferences, conn, current_user["id"], cats)


# --- iOS push device registration (APNs tokens) ---


class PushDeviceBody(BaseModel):
    device_token: str
    platform: str = "ios"
    env: str = "prod"  # "sandbox" for debug builds, "prod" for release
    app_version: Optional[str] = None


@app.get("/push/devices", response_class=JSONResponse,
         operation_id="list_push_devices", openapi_extra=mcp_policy("never"))
def api_list_push_devices(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    devices = _run(action_list_push_devices, conn, current_user["id"])
    out = [
        {
            "device_token": d.get("device_token") or d.get("id"),
            "platform": d.get("platform"),
            "env": d.get("env"),
            "app_version": d.get("app_version"),
            "last_seen": d.get("last_seen"),
            "created_at": d.get("created_at"),
        }
        for d in (devices or [])
    ]
    return {"devices": out}


@app.post("/push/devices", response_class=JSONResponse,
          operation_id="register_push_device", openapi_extra=mcp_policy("never"))
def api_register_push_device(body: PushDeviceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    return _run(
        action_register_push_device, conn, current_user["id"],
        body.device_token, body.platform, body.env, body.app_version,
    )


@app.delete("/push/devices/{token}", response_class=JSONResponse,
            operation_id="delete_push_device", openapi_extra=mcp_policy("never"))
def api_delete_push_device(token: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    # Scope the delete to the caller so one user can't unregister another's token.
    return _run(action_delete_push_device, conn, token, current_user["id"])


# --- Send-test-notification (verify each delivery option) ---


class TestNotificationBody(BaseModel):
    channel: str  # "discord" | "push"


@app.post("/notifications/test", response_class=JSONResponse,
          operation_id="test_notification", openapi_extra=mcp_policy("never"))
def api_test_notification(body: TestNotificationBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Send a sample notification through one sink directly (bypasses category
    preferences) so the operator can confirm a delivery option works."""
    channel = (body.channel or "").strip().lower()
    if channel == "discord":
        from notifications import _discord_sink
        _discord_sink(
            "notifications",
            "🔔 IntelliStock test notification (Discord)",
            {"title": "Test notification", "color": 0x3498DB,
             "description": "If you can see this, Discord delivery works."},
        )
        return {"ok": True, "channel": "discord"}
    if channel == "push":
        from apns_sender import send_to_user
        res = send_to_user(
            current_user["id"],
            title="IntelliStock",
            body="✅ Test notification — iOS push works.",
            category="test",
            data={"category": "test"},
        )
        sent = int(res.get("sent", 0) or 0)
        return {"ok": sent > 0, "channel": "push", **res}
    raise HTTPException(status_code=400, detail=f"unknown channel: {body.channel}")


# --- iOS app over-the-air updates (/app-updates/*, public signed /ota/* links) ---
from api import app_updates  # noqa: E402

app.include_router(app_updates.build_router(get_current_user))

# --- MCP approvals (/mcp/approvals*): held MCP calls awaiting a signed decision ---
from api import mcp_routes  # noqa: E402

app.include_router(mcp_routes.build_router(get_current_user))

# --- MCP settings (/mcp/settings*): the switch, sign-in settings and actions the
# operator changes in the web and iOS apps; /internal/mcp/sync for the container ---
from api import mcp_settings_routes  # noqa: E402

app.include_router(mcp_settings_routes.build_router(get_current_user))

# --- POST /brokerages/{id}/reveal-credentials: the one route that decrypts a
# brokerage's stored key id and secret, for a human who re-enters their password.
# Class "never", out of every OpenAPI document; see api/brokerage_reveal.py ---
from api import brokerage_reveal  # noqa: E402

app.include_router(brokerage_reveal.build_router(get_current_user))

# --- /tennis/*: read-only tennis forecast pages. Prediction only: every route
# is a GET over the Tennis* tables. Off unless TENNIS_ENABLED=1 ---
from api import tennis_routes  # noqa: E402

if tennis_routes.enabled():
    app.include_router(tennis_routes.build_router(get_current_user))
    from api import tennis_trading_routes  # noqa: E402 - tennis instances (paper trading, demo exchange only)
    app.include_router(tennis_trading_routes.build_router(get_current_user))


@app.get("/tickers", response_class=JSONResponse, operation_id="tickers", openapi_extra=mcp_policy("read"))
def api_tickers(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the symbols the price service tracks."""
    return _run(action_tickers, conn)


@app.post("/tickers", response_class=JSONResponse, operation_id="add_ticker", openapi_extra=mcp_policy("write"))
def api_add_ticker(body: AddTickerBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Add symbols to the price service's tracked list (restarts the price broker)."""
    return _run(action_add_ticker, conn, body.symbols)


@app.delete("/tickers/{symbol}", response_class=JSONResponse,
            operation_id="remove_ticker", openapi_extra=mcp_policy("irreversible"))
def api_remove_ticker(symbol: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Stop tracking a symbol in the price service. Restarts the price broker; its price stops updating."""
    return _run(action_remove_ticker, conn, symbol)


@app.get("/prices", response_class=JSONResponse, operation_id="prices", openapi_extra=mcp_policy("read"))
def api_prices(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the latest price of every symbol the price service tracks."""
    return _run(action_prices, conn)


@app.get("/history", response_class=JSONResponse, operation_id="history", openapi_extra=mcp_policy("read"))
def api_history(ticker: Optional[str] = None, limit: int = 30, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return recent price history, newest first, for one ticker or all (limit capped at 500)."""
    return _run(action_history, conn, ticker, limit)


# --- Instances ---

# An agent reaches these routes as MCP tools and sees only their OpenAPI
# schema: a route's docstring, up to a form feed, is the tool's description,
# and these strings describe its arguments. Say what to pass and where to get it.
_INSTANCE_ID_ARG = "Instance id, such as f14-paper or alpaca-main. Never guess one: list_instances lists them."
_BROKERAGE_ID_ARG = ("The brokerage account's UUID, or the id of an instance linked to it (such as f14-paper). "
                     "An id that is neither is a 404.")
_BACKTEST_ID_ARG = "Integer backtest id, as create_backtest returned it or list_backtests lists it."
_HISTORY_RANGE_ARG = "History window: 1D, 1W, 1M, 3M, YTD, 1Y or ALL."


@app.get("/instances", response_class=JSONResponse,
         operation_id="list_instances", openapi_extra=mcp_policy("read", tool="list_instances"))
def api_instances(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List every instance (one deployed strategy) with its id, name, runCommand, crashed, symbols, strategy_id, brokerage_id and kind.

    Start here for an instance id. runCommand true means the instance is set
    to run; crashed means its process died. brokerage_id is the account it
    trades, and several instances can share one. kind is null for equities,
    else crypto or kalshi. For one instance in full use get_instance; for
    account values, get_account_summary.
    """
    return _run(action_instances, conn)


@app.post("/instances", response_class=JSONResponse,
          operation_id="create_instance", openapi_extra=mcp_policy("money", target={"brokerage": "brokerage_id"}))
def api_create_instance(body: CreateInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create an instance. run_command=true sets it running on the linked brokerage, which may be LIVE."""
    return _run(
        action_create_instance,
        conn,
        body.id,
        name=body.name,
        strategy_id=body.strategy_id,
        key=body.key,
        secret=body.secret,
        granularity_time_increment=body.granularity,
        run_command=body.run_command if body.run_command is not None else False,
        created_by=body.created_by or "user",
        brokerage_id=body.brokerage_id,
        max_usage=body.max_usage,
        kind=body.kind,
        crypto_config=body.crypto_config,
        stocks=body.stocks,
    )


@app.get("/instances/{instance_id}", response_class=JSONResponse,
         operation_id="get_instance", openapi_extra=mcp_policy("read", tool="get_instance"))
def api_get_instance(instance_id: str = Path(description=_INSTANCE_ID_ARG), conn=Depends(conn_dependency),
                     current_user: dict = Depends(get_current_user)):
    """One instance in full: run state, symbols, its strategy config, the brokerage account it trades (credentials masked), its backtests and uptime.

    Use it to tell whether an instance is running (runCommand, crashed,
    uptime) and how it is set up. The brokerage block names the account and
    whether it is paper or live. For what the bot is doing now use
    get_live_state; for the account's holdings, get_positions.
    """
    return _run(action_get_instance, conn, instance_id)


@app.patch("/instances/{instance_id}", response_class=JSONResponse,
           operation_id="edit_instance", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_edit_instance(instance_id: str, body: EditInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Edit an instance's brokerage, max_usage, symbols, baseline or name. Can change LIVE trading."""
    return _run(
        action_edit_instance,
        conn,
        instance_id,
        name=body.name,
        granularity_time_increment=body.granularity,
        max_usage=body.max_usage,
        brokerage_id=body.brokerage_id,
        crypto_config=body.crypto_config,
        stocks=body.stocks,
        initial_value=body.initial_value,
        clean_room_mode=body.clean_room_mode,
        market_data_stream=body.market_data_stream,
    )


@app.delete("/instances/{instance_id}", response_class=JSONResponse,
            operation_id="delete_instance", openapi_extra=mcp_policy("irreversible"))
def api_delete_instance(instance_id: str, force: bool = False, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete an instance. Irreversible; refused while it is linked to a strategy unless force=true."""
    return _run(action_delete_instance, conn, instance_id, force=force)


@app.post("/instances/{instance_id}/stocks", response_class=JSONResponse,
          operation_id="add_stock", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_add_stock(instance_id: str, body: AddStockBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Add a symbol to an instance's universe. Can change what a LIVE instance trades."""
    return _run(action_add_stock, conn, instance_id, body.symbol)


@app.delete("/instances/{instance_id}/stocks/{symbol}", response_class=JSONResponse,
            operation_id="remove_stock", openapi_extra=mcp_policy("irreversible"))
def api_remove_stock(instance_id: str, symbol: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Remove a symbol from an instance's universe. Can change what a LIVE instance trades."""
    return _run(action_remove_stock, conn, instance_id, symbol)


@app.post("/instances/{instance_id}/start", response_class=JSONResponse,
          operation_id="start_instance",
          openapi_extra=mcp_policy("money", tool="start_instance", target={"instance": "instance_id"}))
def api_start_instance(instance_id: str = Path(description=_INSTANCE_ID_ARG), conn=Depends(conn_dependency),
                       current_user: dict = Depends(get_current_user)):
    """Start an instance: its bot begins trading on the linked brokerage, with real money when that account is live.

    Use only when the operator asked for it. A live, protected or unknown
    target returns pending_approval until the operator approves on their
    phone (follow it with get_approval). A Kalshi instance is refused (409)
    while another instance runs on the same Kalshi account. Confirm with
    get_instance.
    """
    # One running instance per Kalshi brokerage: a single account can't have two
    # bots trading it at once (they'd fight over balance/positions). Block the start
    # if a sibling Kalshi instance on the same brokerage is already running.
    try:
        row = db_store.get("Instances", instance_id)
    except Exception:
        row = None
    if row and str(row.get("kind")) == "kalshi":
        bid = row.get("brokerage_id")
        # runCommand is a JSON boolean; doc->>'runCommand' renders it as the
        # text 'true'/'false', so the ReQL .default(False) == True becomes a
        # coalesce to the text 'false' compared against the text 'true'.
        others = db_store.run(db_store.filter(
            "Instances",
            _Pred.field("kind").eq("kalshi")
            & _Pred.field("brokerage_id").eq(str(bid))
            & _Pred.field("id").ne(str(instance_id))
            & _Pred.field("runCommand").default("false").eq("true")))
        if others:
            nm = others[0].get("name") or others[0].get("id")
            msg = (f"Another Kalshi instance ('{nm}') is already running on this "
                   f"brokerage. Stop it before starting this one.")
            # both keys: web reads .error, mobile's ApiError reads .detail
            return JSONResponse(status_code=409, content={"error": msg, "detail": msg})
    return _run(action_start_instance, conn, instance_id)


@app.post("/instances/{instance_id}/stop", response_class=JSONResponse,
          operation_id="stop_instance",
          openapi_extra=mcp_policy("money", tool="stop_instance", target={"instance": "instance_id"}))
def api_stop_instance(instance_id: str = Path(description=_INSTANCE_ID_ARG), conn=Depends(conn_dependency),
                      current_user: dict = Depends(get_current_user)):
    """Stop an instance: clears its run flag, so its bot stops trading, a live one included; positions stay as they are.

    Use only when the operator asked for it. A live, protected or unknown
    target returns pending_approval until the operator approves on their
    phone (follow it with get_approval). To cancel open orders as well, send
    live_command halt first.
    """
    return _run(action_stop_instance, conn, instance_id)


class ClearInstanceStateBody(BaseModel):
    # ``lookback_only``: just GraphNexusTradeContexts + GraphNexusOutcomes.
    # ``full_instance``: all per-instance tables (shared caches preserved).
    scope: str = Field(default="lookback_only", max_length=32)
    # ``apply=False`` is a dry-run (counts only). The UI calls with
    # apply=false first to render a preview, then again with apply=true
    # after the operator confirms a typed phrase.
    apply: bool = Field(default=False)
    # Typed confirmation required for apply=true. Must equal the
    # instance_id from the URL. Stops curl-fired accidental wipes.
    confirm: Optional[str] = Field(default=None, max_length=256)


@app.post("/instances/{instance_id}/clear-state", response_class=JSONResponse,
          operation_id="clear_instance_state", openapi_extra=mcp_policy("irreversible"))
def api_clear_instance_state(
    instance_id: str,
    body: ClearInstanceStateBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Wipe per-instance lookback / decision / cache state.

    Always scoped to a single instance — never touches another
    instance's rows or shared caches (article cache, sentiment cache,
    FinBERT, etc.). See backend/clear_instance_state.py docstring for
    the full preserved/cleared list.

    Operator workflow (mirrored by the InstanceDetailView modal):
      1. POST with ``apply=false`` to get per-table counts.
      2. Review the preview.
      3. POST with ``apply=true`` and ``confirm=<instance_id>`` to
         actually delete. The confirm field stops bare curl-fired wipes.
    """
    scope = (body.scope or "lookback_only").strip()
    if scope not in ("lookback_only", "strategy_cache_only", "full_instance"):
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown scope {scope!r}; use one of "
                f"'lookback_only', 'strategy_cache_only', 'full_instance'"
            ),
        )
    if body.apply:
        confirm = (body.confirm or "").strip()
        if confirm != str(instance_id).strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "destructive apply requires confirm == instance_id "
                    "(received empty or mismatched confirm)"
                ),
            )
    try:
        return _run(
            action_clear_instance_state, conn,
            str(instance_id), scope, bool(body.apply),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class ReadinessWaiverBody(BaseModel):
    # Must equal f"WAIVE LIVE GATE {instance_id}" exactly. The instance id is
    # inside the phrase so a body copy-pasted between terminals cannot waive
    # the gate on the wrong instance.
    confirm: str = Field(..., max_length=256)
    # The audit record. Short enough to type, long enough that "ok" is not a
    # justification for starting a real-money broker.
    reason: str = Field(..., max_length=2000)


READINESS_WAIVER_MIN_REASON = 20


@app.post("/instances/{instance_id}/readiness-waiver", response_class=JSONResponse,
          operation_id="readiness_waiver", openapi_extra=mcp_policy("irreversible"))
def api_readiness_waiver(
    instance_id: str,
    body: ReadinessWaiverBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Record an operator's decision to start live without the earned gate.

    ``instance.py:_assert_live_broker_start_allowed`` refuses to spawn a
    funded broker without a fingerprinted, artifact-bound readiness report
    with all six checks passed. There is deliberately no API writer for that
    report -- it is meant to be earned, not asserted.

    The operator can still decide to accept the risk, and when they do the
    realistic alternative is a hand-written JSON blob poked into the row a
    real-money launcher reads. This route is that same decision made
    auditable: it names the instance in a typed phrase, computes the artifact
    hash server-side so the waiver binds to the image on the host *now* and
    expires the moment a new one is deployed, stamps who waived it and when,
    and pages. Every check's reason begins "OPERATOR WAIVED" so nothing that
    later reads this report can mistake it for evidence.

    Any *signed-in* user may waive (operator decision 2026-09-11): the gate is
    the typed phrase and the reason, not the caller's role, and the record
    names whoever typed them. Anonymous callers are still refused.

    It does NOT go through ``assert_readiness_transition_allowed``: that
    ladder exists to stop promotion skipping states on evidence, and a waiver
    is by definition the operator overriding it. The state written is
    LIVE_ELIGIBLE, the lowest state ``assert_live_start_allowed`` accepts --
    LIVE_RUNNING still requires the separate explicit activation.
    """
    import hashlib
    import live_alerts
    from datetime import datetime, timezone
    from intellistock_logger import intellistock_logger
    from live_readiness import (LiveReadinessError, ReadinessCheck,
                                ReadinessReport, ReadinessState,
                                report_from_mapping, report_to_mapping,
                                required_live_checks)

    instance_id = str(instance_id)
    if body.confirm != f"WAIVE LIVE GATE {instance_id}":
        raise HTTPException(
            status_code=400,
            detail=(f"readiness waiver requires confirm == "
                    f"'WAIVE LIVE GATE {instance_id}' exactly"),
        )
    reason = (body.reason or "").strip()
    if len(reason) < READINESS_WAIVER_MIN_REASON:
        raise HTTPException(
            status_code=400,
            detail=(f"readiness waiver requires a reason of at least "
                    f"{READINESS_WAIVER_MIN_REASON} characters"),
        )

    instance = db_store.get("Instances", instance_id)
    if not isinstance(instance, dict) or instance.get("id") != instance_id:
        raise HTTPException(status_code=404,
                            detail=f"Instance not found: {instance_id}")

    # Server-side, never from the caller: a client-supplied hash would let a
    # waiver signed today authorize an image built tomorrow. No digest, no
    # waiver -- a report with a guessed artifact_hash would be refused by the
    # launcher anyway, and an unusable report on the row reads as an
    # authorization it is not.
    try:
        artifact_hash = deployed_artifact_digest()
    except LiveReadinessError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"deployed artifact identity is unavailable: {exc}")

    waived_at = datetime.now(timezone.utc)
    username = str(current_user.get("username") or current_user.get("id") or "?")
    waiver_reason = (f"OPERATOR WAIVED {waived_at.date().isoformat()} "
                     f"by {username}: {reason}")
    evidence_hash = hashlib.sha256(waiver_reason.encode("utf-8")).hexdigest()
    report = ReadinessReport(
        instance_id=instance_id,
        state=ReadinessState.LIVE_ELIGIBLE,
        checks=tuple(
            ReadinessCheck(name, True, waiver_reason, evidence_hash)
            for name in required_live_checks()
        ),
        artifact_hash=artifact_hash,
    )
    # One writer for the persisted shape, shared with the launcher's
    # carry-forward (live_readiness.rebind_operator_waiver) so the two can
    # never disagree about how a report is spelled or fingerprinted.
    mapping = report_to_mapping(report)
    fingerprint = mapping["fingerprint"]
    # Parse back what will be persisted before persisting it: this is the
    # exact call instance.py makes, so a report that would not launch never
    # reaches the row.
    report_from_mapping(mapping, instance_id=instance_id, verify_fingerprint=True)

    # store.update deep-merges, but every key report_from_mapping reads is
    # written here and `checks` is an array (replaced, not merged), so no
    # residue of a previous report can survive into the parsed result.
    db_store.update("Instances", instance_id, {
        "live_readiness_report": mapping,
        "live_readiness_waived_at": waived_at.isoformat(),
        "live_readiness_waived_by": username,
        # A fresh waiver starts its own carry-forward trail; the previous
        # one's re-bind stamps describe an image and a decision that are both
        # now superseded.
        "live_readiness_rebound_at": None,
        "live_readiness_rebound_from": None,
    })

    message = (f"LIVE READINESS GATE WAIVED for {instance_id} by {username} "
               f"against artifact {artifact_hash[:12]}: {reason}")
    intellistock_logger.log(message, "red", service="API")
    try:
        live_alerts.alert_strategy_error(
            instance_id=instance_id, tag="readiness-waiver", message=message)
    except Exception as exc:
        # The waiver is already on the row; a dead Discord webhook must not
        # turn it into a 500 the operator retries.
        intellistock_logger.log(
            f"readiness waiver alert failed: {type(exc).__name__}: {exc}",
            "yellow", service="API")

    return {
        "instance_id": instance_id,
        "waived": True,
        "state": report.state.value,
        "artifact_hash": artifact_hash,
        "fingerprint": fingerprint,
        "waived_at": waived_at.isoformat(),
        "waived_by": username,
    }


@app.delete("/instances/{instance_id}/readiness-waiver", response_class=JSONResponse,
            operation_id="revoke_readiness_waiver", openapi_extra=mcp_policy("irreversible"))
def api_revoke_readiness_waiver(
    instance_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """End a standing waiver: the funded broker is gated again.

    The waiver used to expire by itself, because the report binds to a Docker
    image and every deploy built a new one. It no longer does -- the launcher
    carries it forward (``live_readiness.rebind_operator_waiver``), which is
    what the operator asked for and which means the decision now has to be
    ended deliberately rather than by a build.

    This removes the report and every stamp that goes with it, so the next
    funded start refuses exactly as it would have before anyone waived
    anything. It does NOT remove an *earned* report: that is evidence, and
    deleting evidence is not what a route called "revoke waiver" should do.
    """
    import live_alerts
    from datetime import datetime, timezone
    from intellistock_logger import intellistock_logger
    from live_readiness import is_operator_waiver

    instance_id = str(instance_id)
    instance = db_store.get("Instances", instance_id)
    if not isinstance(instance, dict) or instance.get("id") != instance_id:
        raise HTTPException(status_code=404,
                            detail=f"Instance not found: {instance_id}")

    report = instance.get("live_readiness_report")
    if isinstance(report, dict) and not is_operator_waiver(report):
        raise HTTPException(
            status_code=409,
            detail=("this instance's readiness report is not an operator "
                    "waiver; earned evidence is not revoked through this "
                    "route"))

    was_waived = isinstance(report, dict)
    db_store.update("Instances", instance_id, {
        "live_readiness_report": None,
        "live_readiness_waived_at": None,
        "live_readiness_waived_by": None,
        "live_readiness_rebound_at": None,
        "live_readiness_rebound_from": None,
    })

    username = str(current_user.get("username") or current_user.get("id") or "?")
    revoked_at = datetime.now(timezone.utc).isoformat()
    message = (f"LIVE READINESS WAIVER REVOKED for {instance_id} by "
               f"{username}: a funded broker start is gated again")
    intellistock_logger.log(message, "red", service="API")
    try:
        live_alerts.alert_strategy_error(
            instance_id=instance_id, tag="readiness-waiver", message=message)
    except Exception as exc:
        intellistock_logger.log(
            f"readiness waiver revocation alert failed: "
            f"{type(exc).__name__}: {exc}", "yellow", service="API")

    return {
        "instance_id": instance_id,
        "waived": False,
        "was_waived": was_waived,
        "revoked_at": revoked_at,
        "revoked_by": username,
    }


# --- Config flags ---


@app.post("/config/terminate-price", response_class=JSONResponse,
          operation_id="terminate_price", openapi_extra=mcp_policy("irreversible"))
def api_terminate_price(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Stop the price engine process. Prices stop updating for every instance until it restarts."""
    return _run(action_terminate_price, conn)


@app.post("/config/terminate-discover", response_class=JSONResponse,
          operation_id="terminate_discover", openapi_extra=mcp_policy("write"))
def api_terminate_discover(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Stop the discover engine (stock discovery) until it is started again."""
    return _run(action_terminate_discover, conn)


@app.post("/config/start-broker", response_class=JSONResponse,
          operation_id="start_broker", openapi_extra=mcp_policy("irreversible"))
def api_start_broker(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Tell the price engine to spawn a price broker process. The price feed is shared by every instance."""
    return _run(action_start_broker, conn)


# --- Strategies ---


@app.get("/strategies/available", response_class=JSONResponse,
         operation_id="available_strategies", openapi_extra=mcp_policy("read"))
def api_available_strategies(current_user: dict = Depends(get_current_user)):
    """Return all available strategy types from backend/strategies with schema and description."""
    try:
        strategies = get_available_strategies()
        return JSONResponse(content={"strategies": strategies})
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/strategies", response_class=JSONResponse,
         operation_id="list_strategies", openapi_extra=mcp_policy("read", tool="list_strategies"))
def api_strategies(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List every strategy config: integer id, name, sub-strategies and the instances using it.

    An instance's strategy_id names its config; get_strategy reads one.
    """
    return _run(action_strategies, conn)


@app.get("/strategies/{strategy_id}", response_class=JSONResponse,
         operation_id="get_strategy", openapi_extra=mcp_policy("read", tool="get_strategy"))
def api_get_strategy(
    strategy_id: int = Path(description="Integer strategy id: an instance's strategy_id (get_instance) or one "
                                        "from list_strategies."),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """One strategy config by integer id: its name and sub-strategies, the rules and parameters an instance trades with."""
    return _run(action_get_strategy, conn, strategy_id)


@app.post("/strategies", response_class=JSONResponse, operation_id="create_strategy", openapi_extra=mcp_policy("write"))
def api_create_strategy(body: CreateStrategyBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create a strategy config from a name and its sub-strategies; returns the new integer id."""
    return _run(action_create_strategy, conn, body.name, body.strategies)


@app.put("/strategies/{strategy_id}", response_class=JSONResponse,
         operation_id="edit_strategy", openapi_extra=mcp_policy("money", target={"strategy": "strategy_id"}))
def api_edit_strategy(strategy_id: int, body: EditStrategyBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Edit a strategy config. Changes how every linked instance trades, LIVE ones included."""
    return _run(action_edit_strategy, conn, strategy_id, name=body.name, strategies=body.strategies, preserve_history=body.preserve_history)


@app.post("/strategies/{strategy_id}/config-change-preview", response_class=JSONResponse,
          operation_id="preview_strategy_config_change", openapi_extra=mcp_policy("read"))
def api_preview_strategy_config_change(strategy_id: int, body: ConfigChangePreviewBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Read-only dry-run: would saving these strategies trigger a Nexus rebuild?

    Drives the save-time "preserve history" popup. Returns ``needs_prompt`` and a
    per-linked-instance ``would_rebuild`` / ``snapshot_exists`` breakdown.
    """
    return _run(action_preview_strategy_config_change, conn, strategy_id, body.strategies)


@app.delete("/strategies/{strategy_id}", response_class=JSONResponse,
            operation_id="delete_strategy", openapi_extra=mcp_policy("irreversible"))
def api_delete_strategy(strategy_id: int, force: bool = False, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete a strategy config. Irreversible; refused while instances use it unless force=true."""
    return _run(action_delete_strategy, conn, strategy_id, force=force)


@app.post("/instances/{instance_id}/link-strategy", response_class=JSONResponse,
          operation_id="link_strategy", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_link_strategy(instance_id: str, body: LinkStrategyBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Link a strategy to an instance. Changes how the instance trades, LIVE included."""
    return _run(action_link_strategy, conn, instance_id, body.strategy_id)


@app.post("/instances/{instance_id}/unlink-strategy", response_class=JSONResponse,
          operation_id="unlink_strategy", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_unlink_strategy(instance_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Clear an instance's strategy link. Changes how the instance trades, LIVE included."""
    return _run(action_unlink_strategy, conn, instance_id)


@app.post("/instances/{instance_id}/link-brokerage", response_class=JSONResponse,
          operation_id="link_brokerage_to_instance",
          openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_link_brokerage_to_instance(instance_id: str, body: LinkBrokerageToInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Set or clear the brokerage linked to an instance."""
    return _run(action_link_brokerage_to_instance, conn, instance_id, body.brokerage_id or None)


@app.post("/instances/{instance_id}/link-data-brokerage", response_class=JSONResponse,
          operation_id="link_data_brokerage_to_instance",
          openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_link_data_brokerage_to_instance(instance_id: str, body: LinkBrokerageToInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Set or clear the market-data Alpaca brokerage for this instance.

    Separate from the trading brokerage so operators can pair a paper
    trading account with a live data-subscription account. Pass
    brokerage_id=null (or omit) to unlink; strategy then falls back to
    trading creds for data fetches.
    """
    return _run(action_link_data_brokerage_to_instance, conn, instance_id, body.brokerage_id or None)


# --- Models ---


@app.get("/models", response_class=JSONResponse, operation_id="list_models", openapi_extra=mcp_policy("read"))
def api_list_models(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return every LLM model record, API keys masked."""
    return _run(action_list_models, conn)


@app.get("/models/{model_id}", response_class=JSONResponse, operation_id="get_model", openapi_extra=mcp_policy("read"))
def api_get_model(model_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return one LLM model record, API key masked."""
    return _run(action_get_model, conn, model_id)


@app.post("/models", response_class=JSONResponse, operation_id="create_model", openapi_extra=mcp_policy("irreversible"))
def api_create_model(body: CreateModelBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create a Model record.

    The Models table is shared across all users. The cli_path allowlist
    and extra_args whitelist (see chatbot/claude_cli_provider.py) prevent
    an authenticated user from pivoting model config into RCE or
    re-enabling CC's filesystem/tool capabilities, so this endpoint is
    open to any authenticated user.
    """
    try:
        return _run(
            action_create_model, conn,
            name=body.name,
            provider=body.provider,
            model=body.model,
            api_key=body.api_key,
            openai_base_url=body.openai_base_url,
            nvidia_base_url=body.nvidia_base_url,
            azure_openai_endpoint=body.azure_openai_endpoint,
            azure_openai_api_version=body.azure_openai_api_version,
            reasoning_effort=body.reasoning_effort,
            cli_path=body.cli_path,
            extra_args=body.extra_args,
            ollama_base_url=body.ollama_base_url,
            ollama_keep_alive=body.ollama_keep_alive,
            ollama_think=body.ollama_think,
            bedrock_region=body.bedrock_region,
            bedrock_reasoning=body.bedrock_reasoning,
            openrouter_base_url=body.openrouter_base_url,
            openrouter_referer=body.openrouter_referer,
            openrouter_title=body.openrouter_title,
            model_cache_family=body.model_cache_family,
            input_cost_per_1m=body.input_cost_per_1m,
            output_cost_per_1m=body.output_cost_per_1m,
            cache_creation_cost_per_1m=body.cache_creation_cost_per_1m,
            cache_read_cost_per_1m=body.cache_read_cost_per_1m,
        )
    except ValueError as e:
        # claude-cli extra_args allowlist rejections surface here.
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/models/{model_id}", response_class=JSONResponse,
         operation_id="edit_model", openapi_extra=mcp_policy("irreversible"))
def api_edit_model(model_id: str, body: EditModelBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Edit a Model record. Open to any authenticated user; same safety
    reasoning as create (cli_path + extra_args allowlists).

    For the four pricing-override fields, an explicit ``null`` in the
    request body clears the override on the row (forces YAML fallback).
    Without this special-case, the generic ``v is not None`` filter below
    would silently drop the field, and once a user set a pricing override
    they could never remove it. We use Pydantic v2's ``model_fields_set``
    to distinguish "field was provided as null" (clear) from "field was
    omitted entirely" (leave unchanged).
    """
    _PRICING_FIELDS = (
        "input_cost_per_1m", "output_cost_per_1m",
        "cache_creation_cost_per_1m", "cache_read_cost_per_1m",
    )
    body_dict = body.dict()
    set_fields = getattr(body, "model_fields_set", None) or set(body_dict.keys())
    kwargs = {}
    for k, v in body_dict.items():
        if k in _PRICING_FIELDS:
            # If the caller explicitly sent the field (even as null), include
            # it so action_edit_model can clear the doc field.
            if k in set_fields:
                kwargs[k] = v
        elif v is not None:
            kwargs[k] = v
    try:
        return _run(action_edit_model, conn, model_id, **kwargs)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# Coarse in-process rate limit for /test-cli: each authenticated user
# spawns a real ``claude`` subprocess and burns subscription tokens, so
# we cap to roughly one probe per 5 s per user to deter spam/DoS.
_TEST_CLI_LAST_CALL: Dict[str, float] = {}
_TEST_CLI_LAST_CALL_LOCK = threading.Lock()
_TEST_CLI_MIN_INTERVAL_SEC = float(os.environ.get("CLAUDE_CLI_TEST_MIN_INTERVAL_SEC", "5"))


class OllamaListModelsBody(BaseModel):
    base_url: str = Field(..., min_length=1, max_length=512)
    api_key: Optional[str] = Field(default=None, max_length=512)


# Imported lazily so missing-module errors at boot time don't take down the
# whole API; instead the endpoint returns a 502 when the SDK isn't present.
import ollama_client  # noqa: E402


@app.post("/ollama/list-models", response_class=JSONResponse,
          operation_id="ollama_list_models", openapi_extra=mcp_policy("never"))
async def api_ollama_list_models(
    body: OllamaListModelsBody,
    current_user: dict = Depends(get_current_user),
):
    """Discovery endpoint: list models installed on an Ollama host.

    Body: ``{"base_url": str, "api_key": str | null}``. A key in the body
    goes to ``base_url`` whatever it is. Without one, the server's
    ``OLLAMA_API_KEY`` goes only to a host llm_url_policy allows for
    ollama; any other host is called with no key.

    Returns: ``{"models": [{"name", "model", "size_bytes",
    "parameter_size", "quantization_level", "context_length"}, …]}``.

    Errors carry fixed text; the API log has the upstream detail:
      * 400 if llm_url_policy.parse_base_url refuses ``base_url`` (not
        http(s), no host, credentials, or a link-local address).
      * 401 if the host rejects the key.
      * 502 if the host is unreachable or returns an upstream error.
    """
    try:
        host = parse_base_url(body.base_url)[1]
    except BaseUrlInvalid as e:
        raise HTTPException(status_code=400, detail=str(e))
    if body.api_key:
        api_key = body.api_key
    elif is_allowed_base_url("ollama", body.base_url):
        api_key = os.environ.get("OLLAMA_API_KEY")
    else:
        api_key = None
    try:
        models = await ollama_client.list_models(body.base_url, api_key)
        return {"models": models}
    except ollama_client.OllamaAuthError as e:
        failure, status, error = e, 401, "Authentication failed"
    except ollama_client.OllamaConnectionError as e:
        failure, status, error = e, 502, "Could not reach the Ollama host"
    except ollama_client.OllamaProviderError as e:
        failure, status, error = e, 502, "The Ollama host returned an error"
    import logging
    logging.getLogger("uvicorn.error").warning(
        "Ollama list-models for host %r failed: %r (cause: %r)",
        host, str(failure)[:500], repr(failure.__cause__)[:500])
    return JSONResponse(status_code=status, content={"error": error})


class BedrockListModelsBody(BaseModel):
    api_key: str = Field(..., min_length=1, max_length=4096)
    region: str = Field(..., min_length=1, max_length=32)


# Imported lazily (like ollama_client) so a missing boto3 at boot doesn't take
# down the whole API; the endpoint surfaces the error instead.
import bedrock_client  # noqa: E402


@app.post("/bedrock/list-models", response_class=JSONResponse,
          operation_id="bedrock_list_models", openapi_extra=mcp_policy("never"))
def api_bedrock_list_models(
    body: BedrockListModelsBody,
    current_user: dict = Depends(get_current_user),
):
    """Discovery endpoint: list Bedrock foundation models + cross-region
    inference profiles available to the API key in a region.

    Sync handler (boto3 is synchronous) — FastAPI runs it in a threadpool, so
    the blocking control-plane call doesn't stall the event loop.

    Body: ``{"api_key": str, "region": str}``.
    Returns: ``{"models": [{"id", "name", "provider_name", "kind",
    "supports_tools", "modalities"}, …]}``.

    Errors carry fixed text; the API log has the upstream detail:
      * 401 if the key is rejected OR lacks ``bedrock:ListFoundationModels``
        (Bedrock API keys can be narrowly scoped). The UI treats this as
        "discovery unavailable" and falls back to manual model-id entry.
      * 502 if the region endpoint is unreachable or returns an upstream error.
    """
    try:
        models = bedrock_client.list_models(body.api_key, body.region)
        return {"models": models}
    except bedrock_client.BedrockAuthError as e:
        failure, status = e, 401
        error = "Authentication failed (the key may lack bedrock:ListFoundationModels)"
    except bedrock_client.BedrockConnectionError as e:
        failure, status, error = e, 502, f"Could not reach Bedrock in {body.region}"
    except bedrock_client.BedrockProviderError as e:
        failure, status, error = e, 502, "Bedrock returned an error"
    import logging
    logging.getLogger("uvicorn.error").warning(
        "Bedrock list-models in region %r failed: %r", body.region, str(failure))
    return JSONResponse(status_code=status, content={"error": error})


class OpenRouterListModelsBody(BaseModel):
    base_url: Optional[str] = Field(default=None, max_length=512)


# Imported lazily (like ollama_client / bedrock_client) so a missing dep at boot
# never takes down the API; the endpoint surfaces errors as an empty list.
import openrouter_client  # noqa: E402


@app.post("/openrouter/list-models", response_class=JSONResponse,
          operation_id="openrouter_list_models", openapi_extra=mcp_policy("never"))
def api_openrouter_list_models(
    body: OpenRouterListModelsBody,
    current_user: dict = Depends(get_current_user),
):
    """Discovery endpoint: list the OpenRouter model catalog.

    Body: ``{"base_url": str | null}`` (defaults to the public OpenRouter API).
    No API key required — the catalog is public.

    Returns: ``{"models": [{"id", "name", "context_length", "pricing"}, …],
    "error": str | null}``. ``pricing`` is the raw OpenRouter object (USD per
    token, string values) so the UI can auto-fill the per-row cost overrides.
    On any failure ``models`` is ``[]`` and the UI falls back to manual entry,
    except that a non-blank ``base_url`` llm_url_policy.parse_base_url refuses
    is a 400.
    """
    if (body.base_url or "").strip():
        try:
            parse_base_url(body.base_url)
        except BaseUrlInvalid as e:
            raise HTTPException(status_code=400, detail=str(e))
    base_url = str((body.base_url or openrouter_client.DEFAULT_BASE_URL)).strip()
    models = openrouter_client.list_models(base_url)
    return {"models": models, "error": None if models else "No models returned (discovery unavailable)"}


@app.post("/models/{model_id}/test-cli", response_class=JSONResponse,
          operation_id="test_claude_cli", openapi_extra=mcp_policy("never"))
async def api_test_claude_cli(
    model_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Test the Claude Code CLI for a specific model: checks the binary is
    installed, the host is logged in, and the chosen model alias resolves.
    Returns {ok, version, logged_in, model_response, error, elapsed_ms}.

    Open to any authenticated user. Per-user rate-limited (default 5 s
    between probes; override with ``CLAUDE_CLI_TEST_MIN_INTERVAL_SEC``)
    to deter quota burn and global-semaphore starvation.
    """
    now_mono = time.monotonic()
    uid = str(current_user.get("id") or "?")
    with _TEST_CLI_LAST_CALL_LOCK:
        prev = _TEST_CLI_LAST_CALL.get(uid, 0.0)
        if now_mono - prev < _TEST_CLI_MIN_INTERVAL_SEC:
            remaining = int(_TEST_CLI_MIN_INTERVAL_SEC - (now_mono - prev)) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Test endpoint is rate-limited; retry in ~{remaining}s.",
            )
        _TEST_CLI_LAST_CALL[uid] = now_mono

    # Resolve the model doc *now*, then re-fetch under the same call so
    # we don't run the test against a stale/edited record (TOCTOU).
    doc = _run(action_resolve_model_for_runtime, conn, model_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Model {model_id} not found")
    provider = (doc.get("provider") or "").strip().lower()
    if provider != "claude-cli":
        raise HTTPException(
            status_code=400,
            detail=f"Test endpoint only valid for provider='claude-cli'; this model uses {provider!r}.",
        )
    cli_path = (doc.get("cli_path") or "claude").strip() or "claude"
    model = (doc.get("model") or "claude-haiku-4-5").strip() or "claude-haiku-4-5"

    # ``test_claude_cli`` spawns subprocesses and waits up to ~30 s. Run
    # it off the event loop so the FastAPI threadpool slot isn't blocked.
    from chatbot.claude_cli_provider import test_claude_cli
    return await asyncio.to_thread(test_claude_cli, cli_path=cli_path, model=model)


# ── Codex CLI: install + auth from the web UI ─────────────────────────────
# These endpoints power the ModelsView "Install Codex" / "Sign in with
# OpenAI" flow. They are intentionally minimal-state: install jobs and
# login jobs live in-process and reap themselves after 30 min. The
# heavy-lifting is in chatbot/codex_cli_provider.py — these handlers
# just expose it over HTTP with auth + rate limits matching test-cli.

_CODEX_OP_LAST_CALL: Dict[str, float] = {}
_CODEX_OP_LAST_CALL_LOCK = threading.Lock()
_CODEX_OP_MIN_INTERVAL_SEC = float(os.environ.get("CODEX_CLI_OP_MIN_INTERVAL_SEC", "2"))


def _codex_op_rate_limit(uid: str, op: str) -> None:
    now_mono = time.monotonic()
    key = f"{uid}:{op}"
    with _CODEX_OP_LAST_CALL_LOCK:
        prev = _CODEX_OP_LAST_CALL.get(key, 0.0)
        if now_mono - prev < _CODEX_OP_MIN_INTERVAL_SEC:
            remaining = int(_CODEX_OP_MIN_INTERVAL_SEC - (now_mono - prev)) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Codex {op} endpoint is rate-limited; retry in ~{remaining}s.",
            )
        _CODEX_OP_LAST_CALL[key] = now_mono


class CodexInstallBody(BaseModel):
    # Optional explicit method. If omitted, the server auto-detects
    # (brew on macOS, else npm).
    method: Optional[str] = Field(default=None, max_length=16)


@app.get("/codex/status", response_class=JSONResponse, operation_id="codex_status", openapi_extra=mcp_policy("never"))
def api_codex_status(current_user: dict = Depends(get_current_user)):
    """Report whether the codex CLI is installed, its version, whether the
    host is authenticated against OpenAI, and which install method (npm/
    brew) is available. Cheap probe — no subprocess unless cache is cold.

    Open to any authenticated user. The codex CLI auth state is shared
    across the deployment (a named Docker volume holds the OAuth tokens),
    so any user picking codex-cli in /models needs full visibility into
    install + auth state to drive the setup flow.
    """
    try:
        from chatbot.codex_cli_provider import (
            detect_install_method,
            get_version,
            is_authenticated,
            is_installed,
        )
    except Exception as e:
        return {
            "installed": False,
            "version": None,
            "authenticated": False,
            "auth_message": "codex provider module not importable",
            "install_method": "unknown",
            "error": str(e)[:200],
        }
    installed = is_installed()
    version = get_version() if installed else None
    auth_ok, auth_msg = (False, "not installed")
    if installed:
        auth_ok, auth_msg = is_authenticated()
    method, _ = detect_install_method()
    return {
        "installed": bool(installed),
        "version": version,
        "authenticated": bool(auth_ok),
        "auth_message": auth_msg,
        "install_method": method,
    }


@app.post("/codex/install", response_class=JSONResponse,
          operation_id="codex_install_start", openapi_extra=mcp_policy("never"))
def api_codex_install_start(
    body: CodexInstallBody,
    current_user: dict = Depends(get_current_user),
):
    """Kick off ``npm install -g @openai/codex`` (or brew). Returns a
    job_id the frontend polls via ``GET /codex/install/{job_id}``.

    Open to any authenticated user — the codex CLI is intentionally a
    shared deployment-level dependency. A class-level install semaphore
    + per-user rate limit prevents this from being a DoS vector even
    without an admin gate.
    """
    uid = str(current_user.get("id") or "?")
    _codex_op_rate_limit(uid, "install")
    try:
        from chatbot.codex_cli_provider import CodexInstaller, CodexCliError
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    try:
        job = CodexInstaller.start(method=body.method)
    except CodexCliError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"job_id": job.job_id, "state": job.state}


@app.get("/codex/install/{job_id}", response_class=JSONResponse,
         operation_id="codex_install_status", openapi_extra=mcp_policy("never"))
def api_codex_install_status(
    job_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Poll the install job. Returns state ∈ {running, success, failed},
    exit_code, last 50 log lines, and a high-level error message on
    failure. Open to any authenticated user — they need to see the
    install progress they kicked off."""
    try:
        from chatbot.codex_cli_provider import CodexInstaller
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    snap = CodexInstaller.status(job_id)
    if snap is None:
        raise HTTPException(status_code=404, detail=f"Install job {job_id} not found")
    return snap


class CodexLoginStartBody(BaseModel):
    # Optional override for the cli_path (otherwise resolves "codex" on PATH).
    cli_path: Optional[str] = Field(default=None, max_length=256)


@app.post("/codex/login/start", response_class=JSONResponse,
          operation_id="codex_login_start", openapi_extra=mcp_policy("never"))
def api_codex_login_start(
    body: CodexLoginStartBody,
    current_user: dict = Depends(get_current_user),
):
    """Spawn ``codex login --no-browser``, capture the OpenAI pairing URL
    + code, and return them so the frontend can display them. Returns
    immediately once the parse completes (or the spawn fails).

    Open to any authenticated user — the codex auth lives in a shared
    Docker volume and any user picking codex-cli in /models needs to
    drive this flow when the deployment isn't already authenticated.
    A hard cap on concurrent live login jobs + per-user rate limit
    keeps this from being a DoS vector.
    """
    uid = str(current_user.get("id") or "?")
    _codex_op_rate_limit(uid, "login")
    try:
        from chatbot.codex_cli_provider import (
            CodexCliError,
            CodexCliNotInstalledError,
            CodexDeviceCodeLogin,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    cli_path = (body.cli_path or "codex").strip() or "codex"
    try:
        job = CodexDeviceCodeLogin.start(cli_path=cli_path)
    except CodexCliNotInstalledError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except CodexCliError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "job_id": job.job_id,
        "state": job.state,
        "pairing_url": job.pairing_url,
        "pairing_code": job.pairing_code,
        "error": job.error,
    }


@app.get("/codex/login/{job_id}/status", response_class=JSONResponse,
         operation_id="codex_login_status", openapi_extra=mcp_policy("never"))
def api_codex_login_status(
    job_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Poll the device-code login job. State transitions:
    pending → parsed → success | failed | expired | cancelled.
    """
    try:
        from chatbot.codex_cli_provider import CodexDeviceCodeLogin
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    snap = CodexDeviceCodeLogin.status(job_id)
    if snap is None:
        raise HTTPException(status_code=404, detail=f"Login job {job_id} not found")
    return snap


@app.post("/codex/login/{job_id}/cancel", response_class=JSONResponse,
          operation_id="codex_login_cancel", openapi_extra=mcp_policy("never"))
def api_codex_login_cancel(
    job_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Cancel an in-flight device-code login. Kills the subprocess if
    still alive. Idempotent — returns ok even if the job already finished."""
    try:
        from chatbot.codex_cli_provider import CodexDeviceCodeLogin
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    ok = CodexDeviceCodeLogin.cancel(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Login job {job_id} not found")
    return {"ok": True}


@app.post("/codex/logout", response_class=JSONResponse, operation_id="codex_logout", openapi_extra=mcp_policy("never"))
def api_codex_logout(current_user: dict = Depends(get_current_user)):
    """Run ``codex logout`` to drop the stored OpenAI credentials.
    Open to any authenticated user — affects the shared deployment-wide
    auth, so any user who signed in should be able to sign out."""
    try:
        from chatbot.codex_cli_provider import logout as _codex_logout
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"codex provider unavailable: {e}") from e
    ok, msg = _codex_logout()
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}


# ── Claude Code CLI: subscription re-auth from the web/mobile UI ───────────
# Mirrors the codex flow but Claude's OAuth needs the authorization code
# pasted BACK into the CLI, so it's a two-step flow: start (returns the
# claude.ai login URL) → submit (the operator pastes the code). The
# heavy-lifting lives in chatbot/claude_cli_provider.py.

_CLAUDE_OP_LAST_CALL: Dict[str, float] = {}
_CLAUDE_OP_LAST_CALL_LOCK = threading.Lock()
_CLAUDE_OP_MIN_INTERVAL_SEC = float(os.environ.get("CLAUDE_CLI_OP_MIN_INTERVAL_SEC", "2"))


def _claude_op_rate_limit(uid: str, op: str) -> None:
    now_mono = time.monotonic()
    key = f"{uid}:{op}"
    with _CLAUDE_OP_LAST_CALL_LOCK:
        prev = _CLAUDE_OP_LAST_CALL.get(key, 0.0)
        if now_mono - prev < _CLAUDE_OP_MIN_INTERVAL_SEC:
            remaining = int(_CLAUDE_OP_MIN_INTERVAL_SEC - (now_mono - prev)) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Claude {op} endpoint is rate-limited; retry in ~{remaining}s.",
            )
        _CLAUDE_OP_LAST_CALL[key] = now_mono


class ClaudeLoginStartBody(BaseModel):
    cli_path: Optional[str] = Field(default=None, max_length=256)


class ClaudeLoginSubmitBody(BaseModel):
    code: str = Field(min_length=6, max_length=1024)


@app.get("/claude/auth/status", response_class=JSONResponse,
         operation_id="claude_auth_status", openapi_extra=mcp_policy("never"))
def api_claude_auth_status(
    cli_path: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Report whether the Claude Code CLI is installed and the deployment's
    Claude subscription is authenticated. Cheap read-only probe. Open to any
    authenticated user — claude-cli auth is shared deployment-wide, so any
    user picking claude-cli in /models needs visibility to drive re-auth."""
    try:
        from chatbot.claude_cli_provider import claude_auth_status
    except Exception as e:
        return {
            "installed": False, "version": None, "authenticated": False,
            "account": None, "auth_message": f"claude provider unavailable: {e}",
        }
    return claude_auth_status((cli_path or "claude").strip() or "claude")


@app.post("/claude/login/start", response_class=JSONResponse,
          operation_id="claude_login_start", openapi_extra=mcp_policy("never"))
async def api_claude_login_start(
    body: ClaudeLoginStartBody,
    current_user: dict = Depends(get_current_user),
):
    """Spawn ``claude auth login --claudeai`` under a PTY, capture the
    claude.ai authorization URL, and return it so the UI can display it.
    The operator opens the URL, signs in, copies the code, then calls
    ``/claude/login/{job_id}/submit``.

    Open to any authenticated user — claude-cli auth lives in the shared
    operator HOME. A hard cap on live login jobs + per-user rate limit
    keeps this from being a DoS vector."""
    uid = str(current_user.get("id") or "?")
    _claude_op_rate_limit(uid, "login")
    try:
        from chatbot.claude_cli_provider import ClaudeCliLogin, ClaudeCliError
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"claude provider unavailable: {e}") from e
    cli_path = (body.cli_path or "claude").strip() or "claude"
    try:
        job = await asyncio.to_thread(ClaudeCliLogin.start, cli_path=cli_path)
    except ClaudeCliError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "job_id": job.job_id,
        "state": job.state,
        "login_url": job.login_url,
        "error": job.error,
    }


@app.post("/claude/login/{job_id}/submit", response_class=JSONResponse,
          operation_id="claude_login_submit", openapi_extra=mcp_policy("never"))
async def api_claude_login_submit(
    job_id: str,
    body: ClaudeLoginSubmitBody,
    current_user: dict = Depends(get_current_user),
):
    """Deliver the operator-pasted authorization code to the waiting
    ``claude auth login`` process and wait for it to exchange the code +
    persist credentials. Returns the final job state."""
    uid = str(current_user.get("id") or "?")
    _claude_op_rate_limit(uid, "submit")
    try:
        from chatbot.claude_cli_provider import ClaudeCliLogin
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"claude provider unavailable: {e}") from e
    snap = await asyncio.to_thread(ClaudeCliLogin.submit_code, job_id, body.code)
    if snap is None:
        raise HTTPException(status_code=404, detail=f"Login job {job_id} not found")
    return snap


@app.get("/claude/login/{job_id}/status", response_class=JSONResponse,
         operation_id="claude_login_status", openapi_extra=mcp_policy("never"))
def api_claude_login_status(
    job_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Poll the login job. State transitions:
    pending → parsed → awaiting_code → success | failed | expired | cancelled."""
    try:
        from chatbot.claude_cli_provider import ClaudeCliLogin
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"claude provider unavailable: {e}") from e
    snap = ClaudeCliLogin.status(job_id)
    if snap is None:
        raise HTTPException(status_code=404, detail=f"Login job {job_id} not found")
    return snap


@app.post("/claude/login/{job_id}/cancel", response_class=JSONResponse,
          operation_id="claude_login_cancel", openapi_extra=mcp_policy("never"))
def api_claude_login_cancel(
    job_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Cancel an in-flight login. Kills the subprocess if still alive.
    Idempotent for already-finished jobs."""
    try:
        from chatbot.claude_cli_provider import ClaudeCliLogin
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"claude provider unavailable: {e}") from e
    ok = ClaudeCliLogin.cancel(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Login job {job_id} not found")
    return {"ok": True}


@app.get("/claude/models", response_class=JSONResponse, operation_id="claude_models", openapi_extra=mcp_policy("never"))
def api_claude_models(
    cli_path: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """List the Claude subscription models selectable for a claude-cli model
    (the /models form dropdown). Merges a curated base set with the account-
    specific options the CLI caches in ~/.claude.json. Each entry flags
    ``requires_credits`` for the 1M-context ``[1m]`` variants."""
    try:
        from chatbot.claude_cli_provider import list_available_models
    except Exception as e:
        return {"models": [], "error": f"claude provider unavailable: {e}"}
    return list_available_models((cli_path or "claude").strip() or "claude")


@app.post("/claude/logout", response_class=JSONResponse,
          operation_id="claude_logout", openapi_extra=mcp_policy("never"))
async def api_claude_logout(current_user: dict = Depends(get_current_user)):
    """Run ``claude auth logout`` to drop the deployment's Claude
    subscription credentials. Affects shared deployment-wide auth."""
    try:
        from chatbot.claude_cli_provider import claude_logout as _claude_logout
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"claude provider unavailable: {e}") from e
    ok, msg = await asyncio.to_thread(_claude_logout, "claude")
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}


@app.delete("/models/{model_id}", response_class=JSONResponse,
            operation_id="delete_model", openapi_extra=mcp_policy("irreversible"))
def api_delete_model(model_id: str, force: bool = False, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete an LLM model record. Irreversible; refused while a strategy references it."""
    return _run(action_delete_model, conn, model_id, force=force)


@app.get("/models/{model_id}/strategies", response_class=JSONResponse,
         operation_id="model_strategies", openapi_extra=mcp_policy("read"))
def api_model_strategies(model_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the strategies (id and name) that reference this model."""
    return _run(action_model_strategies, conn, model_id)


# --- Backtests ---


@app.get("/backtests", response_class=JSONResponse,
         operation_id="list_backtests", openapi_extra=mcp_policy("read", tool="list_backtests"))
def api_list_backtests(
    instance_id: Optional[str] = Query(None, description="Only this instance's backtests (an instance id); omit "
                                                         "for all."),
    page: int = Query(1, description="Page number, from 1."),
    per_page: int = Query(20, description="Backtests per page."),
    sort_by: str = Query("completed_at", description="completed_at, pnl or pnl_percent."),
    sort_order: str = Query("desc", description="desc (newest or best first) or asc."),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """List backtests, newest first by default, optionally for one instance: id, instance, symbols, dates, granularity, status and P&L.

    Paged: the answer carries total and total_pages. Read one run's results
    with get_backtest_summary.
    """
    return _run(
        action_list_backtests,
        conn,
        instance_id=instance_id,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@app.get("/instances/{instance_id}/backtests", response_class=JSONResponse,
         operation_id="list_instance_backtests", openapi_extra=mcp_policy("read"))
def api_list_instance_backtests(
    instance_id: str,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "completed_at",
    sort_order: str = "desc",
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return this instance's backtests, paged and sorted by completed_at, pnl or pnl_percent."""
    return _run(
        action_list_backtests,
        conn,
        instance_id=instance_id,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@app.post("/backtests", response_class=JSONResponse,
          operation_id="create_backtest", openapi_extra=mcp_policy("write", tool="create_backtest", cost=True))
def api_create_backtest(body: CreateBacktestBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Queue a backtest of an instance's strategy over a past window; it spends real money on LLM and data calls and runs for minutes to hours.

    Run one at a time: wait until get_backtest_status says the last one has
    finished before queueing the next. Pass granularity "900" (seconds, so
    15-minute steps) unless the operator asked otherwise. Returns the new
    backtest's integer id; poll get_backtest_status, then read the results
    with get_backtest_summary.
    """
    gran_sec = parse_granularity_to_seconds(body.granularity) if body.granularity else 60
    return _run(
        action_create_backtest,
        conn,
        body.instance_id,
        body.stocks,
        body.start_date,
        body.end_date,
        granularity_sec=gran_sec,
        key=body.key,
        secret=body.secret,
        initial_cash=body.initial_cash,
        emulate_fee_venue=body.emulate_fee_venue,
        evidence_options={
            "evidence_mode": body.evidence_mode,
            "fixture_build_id": body.fixture_build_id,
            "replay_fixture_id": body.replay_fixture_id,
            "matrix_manifest_id": body.matrix_manifest_id,
            "matrix_arm_id": body.matrix_arm_id,
            "cost_scenario_id": body.cost_scenario_id,
            "equity_total_cost_bps": body.equity_total_cost_bps,
            "equity_cost_tiers": body.equity_cost_tiers,
            "fixture_ordinal": body.fixture_ordinal,
            "pit_mode": body.pit_mode,
            "nexus_candidate_overrides": body.nexus_candidate_overrides,
        },
    )


class MigrateCredentialsBody(BaseModel):
    apply: bool = False
    # Scrubbing inline Strategies secrets DELETES them; encryption is
    # reversible. Opt in separately so an irreversible cleanup is never a
    # side effect of fixing a credential.
    scrub_strategies: bool = False


@app.post("/admin/credentials/migrate", response_class=JSONResponse,
          operation_id="migrate_credentials", openapi_extra=mcp_policy("never"))
def api_migrate_credentials(
    body: MigrateCredentialsBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Encrypt legacy plaintext credential fields in place.

    Rows written before the encrypted-at-rest boundary still hold plaintext,
    and strict decryption correctly refuses them — which is what took the
    dashboard down and what stops a backtest resolving its LLM key. Editing a
    row through the UI only re-encrypts the fields actually re-entered, so an
    untouched key stays legacy forever; this closes that gap directly.

    Dry-run by default: returns counts and hashed row IDs only. Never returns,
    logs, or echoes a credential value.
    """
    from credential_audit import SECRET_FIELDS_BY_TABLE, AUDITED_TABLES, scan_secret_fields
    from scripts.migrate_encrypted_credentials import (
        build_encrypted_patch,
        build_strategy_scrub_patch,
        verify_patch,
    )
    available = set(db_store.table_list())
    rows = {t: (db_store.run(t) if t in available else [])
            for t in AUDITED_TABLES}

    findings = scan_secret_fields(rows)
    plaintext = [f for f in findings if not f.encrypted]
    report = {
        "mode": "apply" if body.apply else "dry-run",
        "credential_fields": len(findings),
        "plaintext_fields": len(plaintext),
        "encrypted_fields": len(findings) - len(plaintext),
        "plaintext_by_table": {
            t: sum(1 for f in plaintext if f.table == t)
            for t in sorted({f.table for f in plaintext})
        },
    }
    if not body.apply:
        return report

    switched = 0
    try:
        for table, fields in SECRET_FIELDS_BY_TABLE.items():
            for row in rows.get(table, ()):
                patch = build_encrypted_patch(row, fields=fields)
                verify_patch(patch, fields=fields)   # must decrypt back cleanly
                if patch:
                    db_store.update(table, row.get("id"), patch)
                    switched += 1
        if body.scrub_strategies:
            for row in rows.get("Strategies", ()):
                patch = build_strategy_scrub_patch(row)
                if patch:
                    db_store.update("Strategies", row.get("id"), patch)
                    switched += 1
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"migration aborted: {exc}")
    report["rows_switched"] = switched
    report["strategies_scrubbed"] = bool(body.scrub_strategies)
    return report


@app.get("/backtest-evidence/source-identity", response_class=JSONResponse,
         operation_id="evidence_source_identity", openapi_extra=mcp_policy("read"))
def api_evidence_source_identity(current_user: dict = Depends(get_current_user)):
    """The executing source digest of THIS deployment.

    Preregistration has to name the source that will actually run, and that is
    the container's code, not the operator's checkout. Without this the two are
    only equal by luck, and every receipt fails its source check. Read-only:
    a content digest and the interpreter version, no paths and no secrets.
    """
    import sys as _sys

    from backtest_evidence_options import source_tree_digest

    return {
        "source_tree_hash": source_tree_digest(),
        "python_version": _sys.version.split()[0],
    }


class PublishEvidenceMatrixBody(BaseModel):
    matrix: Dict[str, Any] = Field(default_factory=dict)


@app.post("/backtest-evidence/matrices", response_class=JSONResponse,
          operation_id="publish_evidence_matrix", openapi_extra=mcp_policy("write"))
def api_publish_evidence_matrix(
    body: PublishEvidenceMatrixBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Publish one immutable experiment matrix manifest.

    Preregistration only: this queues nothing and starts no instance. The
    manifest must exist before the first backtest of a matrix is POSTed, so
    arms cannot be added or reworded after seeing results.
    """
    from backtest_evidence_runtime import default_replay_store
    from backtest_replay import ExperimentMatrixManifest

    try:
        matrix = ExperimentMatrixManifest.from_doc(body.matrix)
        default_replay_store().publish_matrix(matrix)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "matrix_id": matrix.matrix_id,
        "arm_ids": dict(matrix.arm_ids),
        "cost_scenario_hashes": dict(matrix.cost_scenario_hashes),
        "fixture_count": matrix.fixture_count,
        "trial_count": matrix.trial_count,
    }


@app.delete("/backtests/{backtest_id}", response_class=JSONResponse,
            operation_id="delete_backtest", openapi_extra=mcp_policy("irreversible"))
def api_delete_backtest(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete a backtest's queue row and every stored result row. Irreversible."""
    return _run(action_delete_backtest, conn, backtest_id)


@app.post("/backtests/stop-all", response_class=JSONResponse,
          operation_id="stop_all_backtests", openapi_extra=mcp_policy("irreversible"))
def api_stop_all_backtests(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Stop all running backtests and clear the queue."""
    return _run(action_stop_all_backtests, conn)


@app.post("/backtests/{backtest_id}/stop", response_class=JSONResponse,
          operation_id="stop_backtest", openapi_extra=mcp_policy("write", tool="stop_backtest"))
def api_stop_backtest(backtest_id: int = Path(description=_BACKTEST_ID_ARG), conn=Depends(conn_dependency),
                      current_user: dict = Depends(get_current_user)):
    """Stop a running backtest and mark its result stopped; refused (400) unless it is running.

    Use only when the operator asked for it, or to stop a run this session
    started by mistake.
    """
    return _run(action_stop_backtest, conn, backtest_id)


@app.post("/backtests/{backtest_id}/pause", response_class=JSONResponse,
          operation_id="pause_backtest", openapi_extra=mcp_policy("write"))
def api_pause_backtest(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Pause a backtest: the engine stops advancing until it is resumed."""
    return _run(action_pause_backtest, conn, backtest_id)


@app.post("/backtests/{backtest_id}/resume", response_class=JSONResponse,
          operation_id="resume_backtest", openapi_extra=mcp_policy("write", cost=True))
def api_resume_backtest(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Resume a paused backtest, so the engine continues its run and its LLM spend."""
    return _run(action_resume_backtest, conn, backtest_id)


@app.get("/backtests/{backtest_id}/status", response_class=JSONResponse,
         operation_id="get_backtest_status", openapi_extra=mcp_policy("read", tool="get_backtest_status"))
def api_backtest_status(backtest_id: int = Path(description=_BACKTEST_ID_ARG), conn=Depends(conn_dependency),
                        current_user: dict = Depends(get_current_user)):
    """A backtest's status (such as queued, running, completed, failed or stopped) and progress.

    Poll it after create_backtest, every few minutes rather than seconds;
    when it has finished, read the results with get_backtest_summary.
    \f
    Read from BacktestResults, or from the queue row before the run starts.
    """
    return _run(action_get_backtest_status, conn, backtest_id)


@app.get("/backtests/{backtest_id}/summary", response_class=JSONResponse,
         operation_id="get_backtest_summary", openapi_extra=mcp_policy("read", tool="get_backtest_summary"))
def api_summarize_backtest(backtest_id: int = Path(description=_BACKTEST_ID_ARG), conn=Depends(conn_dependency),
                           current_user: dict = Depends(get_current_user)):
    """A backtest's results: status, dates, tickers, P&L overall and per stock, fees and elapsed time.

    Read it once get_backtest_status says the run has finished.
    """
    return _run(action_summarize_backtest, conn, backtest_id)


@app.get("/backtests/{backtest_id}/logs", response_class=JSONResponse,
         operation_id="backtest_logs", openapi_extra=mcp_policy("read"))
def api_backtest_logs(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return a backtest's log lines, from the persisted log file when there is one."""
    return _run(action_backtest_logs, conn, backtest_id)


# --- TR (deep-research trend picker) server jobs ---
#
# The news/theme/macro/filings backfills and the research-ledger build run in
# a detached tr-job-* container launched from here (trend_research/jobs.py);
# the job id is "tr-job|<utc iso>|<kind>" (URL-encode the "|" and ":").


class TrendResearchJobBody(BaseModel):
    kind: str = Field(..., min_length=1)
    params: Dict[str, Any] = Field(default_factory=dict)


@app.post("/trend-research/jobs", response_class=JSONResponse,
          operation_id="tr_job_submit", openapi_extra=mcp_policy("write", cost=True))
def api_tr_job_submit(body: TrendResearchJobBody, current_user: dict = Depends(get_current_user)):
    """Launch a paid trend-research job (an ingest or a ledger build); one TR job runs at a time."""
    from trend_research import jobs as tr_jobs
    try:
        return {"id": tr_jobs.submit(body.kind, body.params)}
    except tr_jobs.JobConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except tr_jobs.JobLaunchError as e:
        raise HTTPException(status_code=503, detail={"id": e.job_id, "error": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/trend-research/jobs/{job_id}", response_class=JSONResponse,
         operation_id="tr_job_status", openapi_extra=mcp_policy("read"))
def api_tr_job_status(job_id: str, current_user: dict = Depends(get_current_user)):
    """Return a trend-research job's state, progress, timestamps and error."""
    from trend_research import jobs as tr_jobs
    try:
        return tr_jobs.status(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="TR job not found")


@app.post("/trend-research/jobs/{job_id}/stop", response_class=JSONResponse,
          operation_id="tr_job_stop", openapi_extra=mcp_policy("write"))
def api_tr_job_stop(job_id: str, current_user: dict = Depends(get_current_user)):
    """Stop a trend-research job's container and mark it stopped if it is still queued or running."""
    from trend_research import jobs as tr_jobs
    try:
        return tr_jobs.stop(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="TR job not found")


# --- Nexus graph builds (history + log files) ---
#
# ROUTE-ORDER GUARD: literal /nexus-graph-builds/latest routes MUST be declared
# before /nexus-graph-builds/{build_id}. FastAPI matches in declaration order,
# so a later {build_id} route would otherwise capture "latest" and route all
# /latest traffic into the generic by-id handlers. Keep the order below intact.

@app.get("/nexus-graph-builds", response_class=JSONResponse,
         operation_id="list_nexus_graph_builds", openapi_extra=mcp_policy("read"))
def api_list_nexus_graph_builds(limit: int = 50, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List recent nexus_graph_engine builds (newest first)."""
    return _run(action_list_nexus_graph_builds, conn, limit)


@app.get("/nexus-graph-builds/latest", response_class=JSONResponse,
         operation_id="get_latest_nexus_graph_build", openapi_extra=mcp_policy("read"))
def api_get_latest_nexus_graph_build(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the most recent build's full document (shortcut for id=latest)."""
    return _run(action_get_nexus_graph_build, conn, "latest")


@app.get("/nexus-graph-builds/latest/logs", response_class=JSONResponse,
         operation_id="get_latest_nexus_graph_build_logs", openapi_extra=mcp_policy("read"))
def api_get_latest_nexus_graph_build_logs(since_line: int = 0, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the most recent build's log (shortcut for id=latest).

    Pass since_line=N to fetch only lines with 0-based index >= N. The response
    includes next_line which the client should echo on the next poll to tail
    efficiently. since_line=0 (default) returns the full log.
    """
    return _run(action_nexus_graph_build_logs, conn, "latest", since_line)


@app.get("/nexus-graph-builds/{build_id}", response_class=JSONResponse,
         operation_id="get_nexus_graph_build", openapi_extra=mcp_policy("read"))
def api_get_nexus_graph_build(build_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return full build document. Pass build_id=latest to resolve to the newest build."""
    return _run(action_get_nexus_graph_build, conn, build_id)


@app.get("/nexus-graph-builds/{build_id}/logs", response_class=JSONResponse,
         operation_id="get_nexus_graph_build_logs", openapi_extra=mcp_policy("read"))
def api_get_nexus_graph_build_logs(build_id: str, since_line: int = 0, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return log file for a build. Pass build_id=latest to resolve to the newest build.

    Pass since_line=N to fetch only lines with 0-based index >= N. The response
    includes next_line which the client should echo on the next poll to tail
    efficiently. since_line=0 (default) returns the full log.
    """
    return _run(action_nexus_graph_build_logs, conn, build_id, since_line)


# --- Live trading state, commands, logs ---
#
# GET  /instances/{id}/live-state     — UI poll every 2s while active, 10s idle
# GET  /instances/{id}/live-logs      — since_line cursor tailing (same contract as nexus)
# POST /instances/{id}/live-command   — halt / close_position / submit_order
# GET  /live-commands/{command_id}    — UI polls command status until terminal
#
# The POST is open to any authenticated user; the destructive commands (halt,
# close_position, submit_order) can move real money, so the UI typed-confirm
# modals provide the safety gate. Reads are authenticated too.

class LiveCommandBody(BaseModel):
    """A command for an instance's running bot."""
    type: str = Field(pattern="^(halt|close_position|submit_order)$",
                      description="halt, close_position or submit_order.")
    payload: Optional[dict] = Field(
        None, description="halt: {} or omitted. close_position: {symbol, qty (optional, default the whole "
                          "position)}. submit_order: {symbol, side: buy|sell, qty or notional (dollars), "
                          "order_type: market|limit, limit_price (limit orders), tif: day|gtc|ioc|fok, "
                          "extended_hours (limit + day only)}.")


@app.get("/instances/{instance_id}/live-state", response_class=JSONResponse,
         operation_id="get_live_state", openapi_extra=mcp_policy("read", tool="get_live_state"))
def api_get_live_state(instance_id: str = Path(description=_INSTANCE_ID_ARG), conn=Depends(conn_dependency),
                       current_user: dict = Depends(get_current_user)):
    """What an instance's bot is doing now: status, trading_active, cash, equity, positions, recent_trades and lookback, read from its broker.

    Use it, with the get_live_trading_logs operation (through call_endpoint),
    to explain why an instance did or did not trade. A set broker_fetch_error
    means the broker could not be read and the numbers are the bot's last
    report. 404 when the instance has never started a bot or has been shut
    down (no live state).
    """
    return _run(action_get_live_state, conn, instance_id)


# --- benchmark-alpha audit reads (Task 8): authenticated, index-scoped, ---
# --- bounded; storage failure surfaces explicitly, never as empty data. ---


def _alpha_store():
    from benchmark_alpha.pg_store import AlphaPostgresStore

    # No connection factory: the store takes its own pooled connection per
    # operation, so an audit read is never tied to the request-scoped one.
    return AlphaPostgresStore()


def _alpha_page(table, instance_id, origin, run_id, limit, cursor):
    from benchmark_alpha.api_reads import read_alpha_records
    from benchmark_alpha.pg_store import AlphaUnavailableError
    store = _alpha_store()
    try:
        rows, next_cursor = read_alpha_records(
            store._backend, table, instance_id=instance_id, origin=origin,
            run_id=run_id, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except AlphaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=f"audit store unavailable: {exc}")
    return {"rows": rows, "next_cursor": next_cursor}


@app.get("/instances/{instance_id}/alpha/predictions", response_class=JSONResponse,
         operation_id="alpha_predictions", openapi_extra=mcp_policy("read"))
def api_alpha_predictions(instance_id: str, origin: str = None, run_id: str = None,
                          limit: int = None, cursor: str = None,
                          current_user: dict = Depends(get_current_user)):
    """Return a page of this instance's benchmark-alpha prediction audit rows (cursor paging)."""
    return _alpha_page("AlphaPredictions", instance_id, origin, run_id, limit, cursor)


@app.get("/instances/{instance_id}/alpha/allocations", response_class=JSONResponse,
         operation_id="alpha_allocations", openapi_extra=mcp_policy("read"))
def api_alpha_allocations(instance_id: str, origin: str = None, run_id: str = None,
                          limit: int = None, cursor: str = None,
                          current_user: dict = Depends(get_current_user)):
    """Return a page of this instance's benchmark-alpha allocation audit rows (cursor paging)."""
    return _alpha_page("AlphaAllocations", instance_id, origin, run_id, limit, cursor)


@app.get("/instances/{instance_id}/alpha/performance", response_class=JSONResponse,
         operation_id="alpha_performance", openapi_extra=mcp_policy("read"))
def api_alpha_performance(instance_id: str, origin: str = None, run_id: str = None,
                          current_user: dict = Depends(get_current_user)):
    """Return the alpha audit store's health and this instance's risk and inception state."""
    from benchmark_alpha.pg_store import AlphaUnavailableError
    store = _alpha_store()
    health = store.health()
    payload = {"audit_store_health": {"available": health.available,
                                      "error": health.error},
               "risk": None, "inception": None,
               "benchmark_metrics": None}  # Task 9 fills benchmark metrics
    if health.available:
        try:
            risk = store.get_state(f"risk:{instance_id}")
            payload["risk"] = risk.payload if risk else None
            inception = store.get_state(f"inception:{instance_id}")
            payload["inception"] = inception.payload if inception else None
        except AlphaUnavailableError as exc:
            payload["audit_store_health"] = {"available": False,
                                             "error": str(exc)}
    return payload


@app.get("/instances/{instance_id}/alpha/readiness", response_class=JSONResponse,
         operation_id="alpha_readiness", openapi_extra=mcp_policy("read"))
def api_alpha_readiness(instance_id: str,
                        current_user: dict = Depends(get_current_user)):
    """Return this instance's live-readiness checks, state and the reasons it is not ready."""
    from live_readiness import (LiveReadinessError, ReadinessCheck, ReadinessReport,
                                ReadinessState, assert_live_start_allowed, report_from_mapping)
    from benchmark_alpha.pg_store import AlphaUnavailableError
    store = _alpha_store()
    health = store.health()
    reasons = []
    containment = None
    latest_promotion = None
    if not health.available:
        reasons.append(f"audit store unavailable: {health.error}")
    else:
        try:
            record = store.get_state(f"containment:{instance_id}")
            containment = record.payload if record else None
        except AlphaUnavailableError as exc:
            reasons.append(f"containment state unreadable: {exc}")
        try:
            backend = getattr(store, "_backend", None)
            if backend is not None:
                promotion_rows = backend.list_records(
                    "AlphaPromotions",
                    {"instance_id": str(instance_id)},
                    "approved_at",
                )
                if promotion_rows:
                    latest_promotion = dict(promotion_rows[-1])
        except Exception:
            # A missing/unreadable promotion ledger never grants readiness;
            # the strict containment report below remains authoritative.
            latest_promotion = None
    if not containment:
        reasons.append("containment state not persisted (Task 0 pending)")
    raw_report = containment.get("readiness_report") if isinstance(containment, dict) else None
    if raw_report:
        try:
            report = report_from_mapping(raw_report, instance_id=instance_id)
        except LiveReadinessError as exc:
            reasons.append(str(exc))
            raw_report = None
            readiness_ok = False
        except Exception:
            reasons.append("readiness report is unavailable or malformed")
            raw_report = None
            readiness_ok = False
        else:
            try:
                assert_live_start_allowed(
                    report,
                    deployed_artifact_hash=os.environ.get("INTELLISTOCK_DEPLOYED_ARTIFACT_SHA256"),
                )
                readiness_ok = True
            except LiveReadinessError as exc:
                reasons.append(str(exc))
                readiness_ok = False
    if not raw_report:
        report = ReadinessReport(
            instance_id=instance_id,
            state=ReadinessState.RESEARCH,
            checks=(
                ReadinessCheck("audit store", health.available,
                               "available" if health.available else "unavailable", ""),
                ReadinessCheck("containment", False,
                               "not persisted" if not containment else "unreadable", ""),
                ReadinessCheck("promotion gates", False,
                               "not evaluated", ""),
            ),
            artifact_hash="",
        )
    failures = [check.reason for check in report.checks if not check.passed]
    reasons.extend(failures)
    if not raw_report:
        readiness_ok = False
    return {
        "audit_store_health": {"available": health.available,
                               "error": health.error},
        "containment": containment,
        "latest_promotion": latest_promotion,
        "state": report.state.value,
        "checks": [
            {"name": check.name, "passed": check.passed, "reason": check.reason,
             "evidence_hash": check.evidence_hash}
            for check in report.checks
        ],
        "artifact_hash": report.artifact_hash,
        "readiness_ok": readiness_ok,
        "reasons": reasons,
    }


# --- iOS widget: one-call payload so the widget can self-refresh w/o the app ---


def _widget_iso_to_epoch(ts):
    if ts is None:
        return None
    try:
        if isinstance(ts, (int, float)):
            return int(ts)
        import datetime as _dt
        d = _dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return int(d.timestamp())
    except Exception:
        return None


def _widget_brokerage_id(inst):
    return (((inst or {}).get("brokerage", {}) or {}).get("brokerage_id")
            or (inst or {}).get("brokerage_id")
            or ((inst or {}).get("brokerage", {}) or {}).get("id"))


def _widget_positions_from_live_state(ls):
    out = []
    if not isinstance(ls, dict):
        return out
    for p in (ls.get("positions") or []):
        out.append({
            "symbol": (p or {}).get("symbol") or "",
            "unrealizedPnlPct": float((p or {}).get("unrealized_pnl_pct") or 0.0),
            "marketValue": float((p or {}).get("market_value") or 0.0),
        })
    return out


def _widget_account(inst, hist, positions):
    """Assemble one widget account from the (dense, persistent) Alpaca portfolio
    history + live-state positions. The history is the chart source so the curve
    survives broker restarts and includes the overnight session."""
    ts = (hist or {}).get("timestamps") or []
    vals = (hist or {}).get("values") or []
    n = min(len(ts), len(vals))
    pts = []
    for i in range(n):
        try:
            pts.append({"t": int(ts[i]) // 1000, "v": float(vals[i])})  # ms -> epoch s
        except Exception:
            continue
    current = (hist or {}).get("current_value")
    if current is None:
        current = vals[-1] if vals else 0.0
    return {
        "id": str((inst or {}).get("id") or ""),
        "label": (inst or {}).get("name") or str((inst or {}).get("id") or ""),
        "accountValue": float(current or 0.0),
        "dayPnlAbs": float((hist or {}).get("change_abs") or 0.0),
        "dayPnlPct": float((hist or {}).get("change_pct") or 0.0),
        "intradayPoints": pts,
        "positions": positions,
    }


def _instance_brokerage_id(conn, inst):
    """The brokerage an instance row from action_instances is linked to.

    action_instances already carries brokerage_id, which is all
    _widget_brokerage_id reads off the full instance (no BrokerageAccounts row
    has a brokerage_id of its own), so the full instance -- its strategy, its
    brokerage row and every backtest it ever ran -- is read only for a row
    without that key. Reading it for every instance was one of the N+1 reads
    that made /widget/accounts take 26 s.
    """
    if isinstance(inst, dict) and "brokerage_id" in inst:
        return _widget_brokerage_id(inst)
    full = inst
    try:
        full = action_get_instance(conn, str((inst or {}).get("id") or "")) or inst
    except Exception:
        pass
    return _widget_brokerage_id(full)


def _reads_brokerage_account(inst) -> bool:
    """Whether an instance's broker live state is its brokerage's own account.

    An equity instance always trades with its linked brokerage's credentials
    (stock_credential_boundary), so every equity instance on one brokerage
    reads the same account and one read answers for all of them. Another kind
    (crypto, kalshi) can carry credentials of its own, so it is read for itself.
    """
    from stock_credential_boundary import is_equity_stock_instance
    return is_equity_stock_instance(inst if isinstance(inst, dict) else {})


class _BrokerUnread(Exception):
    """An instance's live state came back without its broker (broker_fetch_error)."""


class _NoHistory(Exception):
    """The portfolio-history read answered something other than a history."""


def _widget_read(key):
    """One read for /widget/accounts, on a pool worker. ("history", brokerage_id)
    is the brokerage's 1D portfolio history; ("holdings", brokerage_id,
    instance_id) its positions in widget shape, read through that instance's
    broker live state. Raises when the read fails, so a failure is never cached.
    No connection is passed: the store takes its own per operation."""
    if key[0] == "history":
        hist = action_get_portfolio_history(None, key[1], "1D")
        if not isinstance(hist, dict):
            raise _NoHistory()
        return hist
    ls = action_get_live_state(None, key[2])
    if isinstance(ls, dict) and ls.get("broker_fetch_error"):
        raise _BrokerUnread()
    return _widget_positions_from_live_state(ls)


_widget_reads_cache = None
_widget_reads_lock = threading.Lock()


def _widget_reads():
    """The process's /widget/accounts read cache (account_snapshots.SnapshotCache)."""
    global _widget_reads_cache
    with _widget_reads_lock:
        if _widget_reads_cache is None:
            import account_snapshots
            _widget_reads_cache = account_snapshots.SnapshotCache(_widget_read, pool=account_snapshots.pool())
        return _widget_reads_cache


def _widget_unread_reason(outcome) -> str:
    """Why a brokerage's history could not be had, as the unavailable list words it."""
    import account_snapshots
    if isinstance(outcome, account_snapshots.Late):
        return "the broker did not answer within %g s; try again shortly" % outcome.deadline_s
    if isinstance(outcome, _NoHistory):
        return "no portfolio history"
    # A ValueError carries this API's own message (unsupported type, unknown
    # account); anything else is named by type only.
    return str(outcome) if isinstance(outcome, ValueError) else type(outcome).__name__


def _widget_positions_fallback(instance_id):
    """An instance's positions as its own bot last reported them (its LiveState
    row): what its live state carries when the broker cannot be read."""
    try:
        import live_state as _ls_mod
        return _widget_positions_from_live_state(_ls_mod.get_live_state(None, None, instance_id))
    except Exception:
        return []


@app.get("/widget/accounts", response_class=JSONResponse,
         operation_id="get_account_summary", openapi_extra=mcp_policy("read", tool="get_account_summary"))
def api_widget_accounts(
    fresh: bool = Query(False, description="true reads every broker now instead of answering from reads up to "
                                           "15 seconds old. Slower; only for a decision that needs this second's "
                                           "numbers."),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Every account at a glance: value, today's P&L, intraday curve and holdings for each instance whose account can be read.

    Use it for "what do I hold" or "what is everything worth". Each account's
    id is the instance id and brokerage_id the account it trades; instances
    that share a brokerage repeat its numbers, so count each brokerage_id once.
    Fields: label, accountValue and dayPnlAbs (dollars), dayPnlPct (percent),
    intradayPoints ({t: epoch seconds, v: dollars}), positions (symbol,
    marketValue, unrealizedPnlPct) and as_of (epoch seconds of the broker
    read: up to 15 s old unless fresh is true). unavailable lists the instances
    whose account could not be read, with the reason (a broker slower than
    the deadline included): report those as unknown, never as empty. For one
    account's full, current positions use get_positions.
    \f
    One authenticated call, so the iOS widget can fetch fresh data on its own
    timeline reloads instead of going stale when the app is shut. Curve and
    value come from the broker's portfolio history (dense, persistent and
    continuous overnight); positions from a broker live state, or the bot's
    own LiveState row when the broker cannot be read.

    Each distinct brokerage is read once (history, plus holdings through the
    first equity instance linked to it; another kind is read for itself),
    every brokerage at the same time, within
    account_snapshots.DEADLINE_S (0.8 s): a brokerage whose history misses it
    is unavailable for this call, one whose holdings miss it shows the bot's
    LiveState positions, and the late read still lands in the cache. Reads are
    reused for 15 s and refreshed in the background after 5 s
    (account_snapshots.SnapshotCache).
    """
    import time as _time
    import account_snapshots
    out = []
    unavailable = []
    try:
        res = action_instances(conn)
        inst_list = res.get("instances", []) if isinstance(res, dict) else (res or [])
    except Exception:
        inst_list = []
    # An instance with no brokerage is not an account.
    linked = []
    for inst in (inst_list or []):
        iid = str((inst or {}).get("id") or "")
        if not iid:
            continue
        bid = _instance_brokerage_id(conn, inst)
        if bid:
            linked.append((iid, inst, bid))
    # Holdings are read once per brokerage, through its first equity instance;
    # an instance of another kind is read for itself.
    holder = {}
    for iid, inst, bid in linked:
        if _reads_brokerage_account(inst):
            holder.setdefault(bid, iid)
    holdings_key = {iid: ("holdings", bid, holder[bid] if _reads_brokerage_account(inst) else iid)
                    for iid, inst, bid in linked}
    keys = []
    for iid, _inst, bid in linked:
        keys += [("history", bid), holdings_key[iid]]
    reads = _widget_reads().get_many(keys, fresh=bool(fresh))
    for iid, inst, bid in linked:
        hist = reads.get(("history", bid))
        if not isinstance(hist, account_snapshots.Snapshot):
            # One whose account cannot be read is named, so a reader never
            # takes it for empty.
            unavailable.append({"instance_id": iid, "brokerage_id": str(bid),
                                "reason": _widget_unread_reason(hist)[:200]})
            continue
        held = reads.get(holdings_key[iid])
        if isinstance(held, account_snapshots.Snapshot):
            positions, as_of = held.value, min(hist.as_of, held.as_of)
        else:
            positions, as_of = _widget_positions_fallback(iid), hist.as_of
        try:
            acct = _widget_account(inst, hist.value, positions)
            acct["brokerage_id"] = str(bid)
            acct["as_of"] = int(as_of)
            if acct["accountValue"] > 0 or acct["intradayPoints"]:
                out.append(acct)
        except Exception as exc:
            unavailable.append({"instance_id": iid, "brokerage_id": str(bid), "reason": type(exc).__name__})
            continue
    return {"accounts": out, "unavailable": unavailable, "synced_at": int(_time.time())}


@app.get("/instances/{instance_id}/live-logs", response_class=JSONResponse,
         operation_id="get_live_trading_logs", openapi_extra=mcp_policy("read"))
def api_get_live_trading_logs(
    instance_id: str = Path(description=_INSTANCE_ID_ARG),
    since_line: int = Query(0, description="Return lines from this line number on; pass the previous answer's "
                                           "next_line to read only what is new."),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """The tail of an instance bot's log: logs (lines), next_line, total_lines and final_status.

    Use it with get_live_state to see why the bot did or did not trade.
    \f
    The since_line cursor mirrors /nexus-graph-builds/{id}/logs exactly, so
    the frontend reuses the same polling logic with a different endpoint.
    """
    return _run(action_live_trading_logs, conn, instance_id, since_line)


@app.post("/instances/{instance_id}/live-command", response_class=JSONResponse,
          operation_id="live_command",
          openapi_extra=mcp_policy("money", tool="live_command", target={"instance": "instance_id"}))
def api_submit_live_command(instance_id: Annotated[str, Path(description=_INSTANCE_ID_ARG)], body: LiveCommandBody,
                            conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Send a command to an instance's running bot: halt (cancel its open orders and stop trading), close_position or submit_order. These place or cancel REAL orders on a live account.

    Use only when the operator asked for it. A live, protected or unknown
    target returns pending_approval until the operator approves on their
    phone (follow it with get_approval). The bot must be running, except to
    halt. Returns {command_id, status}; the bot picks the command up within
    about a second, and the get_live_command operation (through
    call_endpoint) reports its result.
    \f
    Any authenticated user can halt, close a position or submit a manual
    order: the UI's typed-confirm modals are the safety gate there.
    """
    return _run(
        action_submit_live_command, conn, instance_id, body.type, body.payload or {},
        current_user.get("id") or current_user.get("username"),
    )


@app.get("/live-commands/{command_id}", response_class=JSONResponse,
         operation_id="get_live_command", openapi_extra=mcp_policy("read"))
def api_get_live_command(command_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the status and result of a previously-submitted live command.
    UI polls this until `status` ∈ {completed, failed}."""
    return _run(action_get_live_command, conn, command_id)


# --- swing-trader port (plan B Task 21; interfaces §8, §9) ---
#
# GET  /instances/{id}/swing/signals?status=     — review queue (web + iOS)
# POST /instances/{id}/swing/signals/{sid}/decision — approve / approve_half / reject
# POST /instances/{id}/swing/signals/{sid}/resend   — re-queue a stuck approval
# POST /instances/{id}/swing/signals/{sid}/dismiss  — hide an approval that was not placed
# GET  /instances/{id}/wheel                     — open puts, collateral, recent scans
# GET  /instances/{id}/swing/calibration         — score buckets vs outcomes


class SwingDecisionBody(BaseModel):
    decision: str = Field(pattern="^(approve|approve_half|reject)$")
    reason: Optional[str] = None      # both UIs omit it when blank
    # The card's regrade.count (0 when never regraded) as the client rendered
    # it. An approval that no longer matches is a 412. Absent: no check.
    expect_regrade_count: Optional[int] = Field(default=None, ge=0)


@app.get("/instances/{instance_id}/swing/signals", response_class=JSONResponse,
         operation_id="list_swing_signals", openapi_extra=mcp_policy("read", tool="list_swing_signals"))
def api_swing_list_signals(instance_id: str = Path(description="A swing-trader instance's id (list_instances)."),
                           status: Optional[str] = Query(None, description="Only signals in this status, such as "
                                                                           "pending; omit for all."),
                           limit: int = Query(100, description="At most this many signals."),
                           conn=Depends(conn_dependency),
                           current_user: dict = Depends(get_current_user)):
    """A swing-trader instance's signals (trade ideas with their score, size and status), newest first.

    status pending lists the ones waiting for the operator's decision. Each
    signal's `order` is the broker status of its approval (state such as
    sending, working, filled or rejected, with the reason in plain words), or
    null when it has none.
    """
    return _run(action_swing_list_signals, conn, instance_id, status, limit)


@app.get("/instances/{instance_id}/swing/signals/{signal_id}", response_class=JSONResponse,
         operation_id="get_swing_signal", openapi_extra=mcp_policy("read"))
def api_swing_get_signal(instance_id: str = Path(description="A swing-trader instance's id (list_instances)."),
                         signal_id: str = Path(description="The signal's id (list_swing_signals)."),
                         conn=Depends(conn_dependency),
                         current_user: dict = Depends(get_current_user)):
    """One swing-trader signal with the broker status of its approval.

    `order.state` reads sending while the broker has not placed it, then the
    broker's answer: working, partially_filled, filled, canceled, expired or
    rejected, or failed / not_sent when it never reached the broker, with
    `order.reason` in plain words. `order.waiting` is true until the broker
    has answered. 404: unknown, or another instance's.
    """
    return _run(action_swing_get_signal, conn, instance_id, signal_id)


@app.post("/instances/{instance_id}/swing/signals/{signal_id}/decision", response_class=JSONResponse,
          operation_id="swing_decide_signal", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_swing_decide_signal(instance_id: str, signal_id: str, body: SwingDecisionBody,
                            conn=Depends(conn_dependency),
                            current_user: dict = Depends(get_current_user)):
    """Decide a pending signal. An approval queues a submit_order LiveCommand
    that the broker rebuilds at the live price.

    - 200: recorded (and, for an approval, queued). The body's `order` (also
      on `signal.order`) is the approval's broker status, state sending
      until the broker answers; poll get_swing_signal for the outcome. Null
      for a rejection.
    - 202: the approval is recorded, but the queue write raised and the
      re-read shows the command queued, the signal already moved on, or
      nothing readable. The order may be in flight: the body carries
      {"uncertain": true, "detail"}; check the signal status and open orders.
    - 400: the signal is no longer pending. 404: unknown, or another
      instance's. 409: a concurrent click won. 422: a malformed body.
    - 412: an approval sent `expect_regrade_count` and the card has been
      regraded since (new strike, size and score): re-read it and approve
      again. Never for a rejection, nor when the field is absent.
    - 503: the approval provably did not reach the broker (the instance is
      not running or has crashed, or the command was not queued and the
      signal was put back to pending): try again.
    """
    try:
        out = _run(action_swing_decide_signal, conn, instance_id, signal_id,
                   body.decision, body.reason,
                   str(current_user.get("username") or current_user.get("id")
                       or "operator"),
                   expect_regrade_count=body.expect_regrade_count)
    except SwingRegradeMismatchError as exc:
        raise HTTPException(status_code=412, detail=str(exc))
    except SwingDecisionRaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SwingBrokerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if isinstance(out, dict) and out.get("uncertain"):
        return JSONResponse(status_code=202, content=jsonable_encoder(out))
    return out


@app.post("/instances/{instance_id}/swing/signals/{signal_id}/resend", response_class=JSONResponse,
          operation_id="swing_resend_signal", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_swing_resend_signal(instance_id: str, signal_id: str,
                            conn=Depends(conn_dependency),
                            current_user: dict = Depends(get_current_user)):
    """Re-send a stuck approval: queue the approval's submit_order payload
    again for a signal that reads approved or approved_half with no pending
    or running command. The broker claims approved -> submitted before it
    sends anything, so a duplicate copy places nothing.

    - 200: queued, {"signal", "command_id"}.
    - 202: the queue write raised but may have landed; the same
      {"uncertain": true, "detail"} body as the decision route.
    - 404: unknown, or another instance's. 409: not approved, approved on a
      day other than today's New York date (decided_at), or a command for it
      is still pending or running.
    - 503: the instance is not running or has crashed, the queue could not be
      read, or the command provably was not queued: try again.
    """
    try:
        out = _run(action_swing_resend_signal, conn, instance_id, signal_id,
                   str(current_user.get("username") or current_user.get("id")
                       or "operator"))
    except SwingResendConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SwingBrokerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if isinstance(out, dict) and out.get("uncertain"):
        return JSONResponse(status_code=202, content=jsonable_encoder(out))
    return out


@app.post("/instances/{instance_id}/swing/signals/{signal_id}/dismiss", response_class=JSONResponse,
          operation_id="swing_dismiss_signal", openapi_extra=mcp_policy("write"))
def api_swing_dismiss_signal(instance_id: str, signal_id: str,
                             conn=Depends(conn_dependency),
                             current_user: dict = Depends(get_current_user)):
    """Dismiss an approved card whose order was not placed (rejected,
    failed, never picked up, canceled or expired unfilled). It stamps
    dismissed_at / dismissed_by on the signal, which is kept for history, and
    the signal lists leave it out from then on. It never touches the broker.

    - 200: {"signal"} with dismissed_at; already dismissed answers the same.
    - 404: unknown, or another instance's.
    - 409: not an approved card, or its order is working, partly or fully
      filled at the broker (a live order's card is never hidden).
    """
    try:
        return _run(action_swing_dismiss_signal, conn, instance_id, signal_id,
                    str(current_user.get("username") or current_user.get("id")
                        or "operator"))
    except SwingDismissConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/instances/{instance_id}/wheel", response_class=JSONResponse,
         operation_id="wheel_overview", openapi_extra=mcp_policy("read"))
def api_wheel_overview(instance_id: str, conn=Depends(conn_dependency),
                       current_user: dict = Depends(get_current_user)):
    """Return the wheel book: open short puts from the broker, ITM %, collateral, cash, recent scans."""
    try:
        return _run(action_wheel_overview, conn, instance_id)
    except SwingBrokerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/instances/{instance_id}/swing/signals/{signal_id}/regrade", response_class=JSONResponse,
          operation_id="swing_regrade_signal", openapi_extra=mcp_policy("write", cost=True))
def api_swing_regrade_signal(instance_id: str, signal_id: str,
                             conn=Depends(conn_dependency),
                             current_user: dict = Depends(get_current_user)):
    """Re-score one pending wheel signal at today's prices. Returns at once
    with the signal's `regrade` block set to queued; the instance finishes in
    about a minute and the signal list then carries the new score, strike and
    `regrade.status` done or failed. The signal stays pending.

    - 400: not a pending wheel signal, or the instance's strategy has no
      enabled wheel lane. 404: unknown, or another instance's.
    - 409: a regrade of this signal is already under way.
    - 503: the instance is not running, or the request could not be queued.
    """
    try:
        return _run(action_swing_regrade_signal, conn, instance_id, signal_id,
                    str(current_user.get("username") or current_user.get("id")
                        or "operator"))
    except SwingDecisionRaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SwingBrokerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/instances/{instance_id}/wheel/scan", response_class=JSONResponse,
          operation_id="wheel_manual_scan", openapi_extra=mcp_policy("write", cost=True))
def api_wheel_manual_scan(instance_id: str, conn=Depends(conn_dependency),
                          current_user: dict = Depends(get_current_user)):
    """Run the wheel scan now. Review only: it adds pending cards and never
    places an order. 400 when the instance's strategy has no enabled wheel
    lane; 409 while a run is under way; 503 when the instance is not running
    or the request could not be queued. On the weekly scan's day (and its
    fallback day) before that week's scan has completed, the instance refuses
    the run: the run row reads failed with the reason."""
    try:
        return _run(action_wheel_manual_scan, conn, instance_id,
                    str(current_user.get("username") or current_user.get("id")
                        or "operator"))
    except SwingDecisionRaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SwingBrokerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/instances/{instance_id}/wheel/scan", response_class=JSONResponse,
         operation_id="wheel_manual_scan_status", openapi_extra=mcp_policy("read"))
def api_wheel_manual_scan_status(instance_id: str, conn=Depends(conn_dependency),
                                 current_user: dict = Depends(get_current_user)):
    """The newest manual wheel run and whether it is still going."""
    return _run(action_wheel_manual_scan_status, conn, instance_id)


@app.get("/instances/{instance_id}/swing/calibration", response_class=JSONResponse,
         operation_id="swing_calibration", openapi_extra=mcp_policy("read"))
def api_swing_calibration(instance_id: str, conn=Depends(conn_dependency),
                          current_user: dict = Depends(get_current_user)):
    """Return the swing and wheel calibration report and whether the closed-trade gate is met."""
    return _run(action_swing_calibration, conn, instance_id)


@app.get("/backtests/{backtest_id}/graph-data", response_class=JSONResponse,
         operation_id="graph_backtest_data", openapi_extra=mcp_policy("read"))
def api_graph_backtest_data(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return a backtest's portfolio value history, trades, prices and decisions for charting."""
    return _run(action_graph_backtest_data, conn, backtest_id)


@app.get("/backtests/{backtest_id}/playback-data", response_class=JSONResponse,
         operation_id="backtest_playback_data", openapi_extra=mcp_policy("read"))
def api_backtest_playback_data(backtest_id: int, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return time-ordered event stream for the backtest playback UI."""
    return _run(action_get_backtest_playback_data, conn, backtest_id)


@app.get("/backtests/best-per-strategy", response_class=JSONResponse,
         operation_id="backtest_best_per_strategy", openapi_extra=mcp_policy("read"))
def api_backtest_best_per_strategy(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the best completed backtest by pnl for each strategy id."""
    return _run(action_backtest_best_per_strategy, conn)


# --- AI Backtesting Agent ---


@app.get("/agent/control", response_class=JSONResponse,
         operation_id="agent_control_get", openapi_extra=mcp_policy("read"))
def api_agent_control_get(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get agent status: running, last_run_date, count_today."""
    return _run(action_agent_control_get, conn)


@app.post("/agent/control", response_class=JSONResponse,
          operation_id="agent_control_set", openapi_extra=mcp_policy("write", cost=True))
def api_agent_control_set(body: AgentControlBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Start, stop, or pause/resume the AI backtesting agent. Send running and/or paused (omit to leave unchanged). Optional special_request: instruction for strategy generation (e.g. include a specific strategy in each)."""
    return _run(action_agent_control_set, conn, body.running, body.paused, body.special_request)


@app.post("/agent/resume-timer", response_class=JSONResponse,
          operation_id="resume_timer", openapi_extra=mcp_policy("write", cost=True))
def api_resume_timer(body: ResumeTimerBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Schedule agent to resume after specified time. All time fields optional (default 0)."""
    return _run(action_resume_timer, conn, body.days or 0, body.hours or 0, body.minutes or 0, body.seconds or 0)


@app.post("/agent/restart", response_class=JSONResponse,
          operation_id="agent_restart", openapi_extra=mcp_policy("write", cost=True))
def api_agent_restart(body: AgentRestartBody = AgentRestartBody(), conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Restart the AI backtesting agent: stop, wait a few seconds, then start. Optional special_request for strategy generation."""
    return _run(action_agent_restart, conn, body.special_request)


@app.post("/agent/increment-count", response_class=JSONResponse,
          operation_id="agent_increment_count", openapi_extra=mcp_policy("never"))
def api_agent_increment_count(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Increment today's backtest count (used by agent when it queues a backtest)."""
    count = action_agent_increment_backtest_count(conn)
    return {"count_today": count}


@app.get("/agent/results", response_class=JSONResponse,
         operation_id="agent_results", openapi_extra=mcp_policy("read"))
def api_agent_results(conn=Depends(conn_dependency), limit: int = 100, current_user: dict = Depends(get_current_user)):
    """List AI backtesting results (profitable strategies)."""
    return _run(action_list_ai_backtest_results, conn, limit)


@app.post("/agent/results", response_class=JSONResponse,
          operation_id="agent_results_post", openapi_extra=mcp_policy("never"))
def api_agent_results_post(body: AgentResultBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Record an AI backtest result (used by the agent service)."""
    return _run(
        action_insert_ai_backtest_result,
        conn,
        strategy_snapshot=body.strategy_snapshot,
        backtest_id=body.backtest_id,
        instance_id=body.instance_id,
        strategy_id=body.strategy_id,
        overall_profit=body.overall_profit,
        pnl_percent=body.pnl_percent,
        pnl_per_stock=body.pnl_per_stock,
        pnl_percent_per_stock=body.pnl_percent_per_stock,
        stock_price_change=body.stock_price_change,
        start_date=body.start_date,
        end_date=body.end_date,
        stocks_used=body.stocks_used,
        status=body.status,
        agent_notes=body.agent_notes,
    )


@app.get("/agent/best", response_class=JSONResponse,
         operation_id="agent_best", openapi_extra=mcp_policy("read"))
def api_agent_best(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get the current best strategy (tag Best in Strategies table). Returns null if none set."""
    best = action_agent_get_best(conn)
    return {"best": best}


@app.post("/agent/best", response_class=JSONResponse,
          operation_id="agent_set_best_post", openapi_extra=mcp_policy("never"))
def api_agent_set_best_post(body: AgentSetBestBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Set or update the best strategy if this result outperforms current best. Persists in Strategies with tag Best."""
    return _run(
        action_agent_set_best,
        conn,
        strategy_snapshot=body.strategy_snapshot,
        overall_profit=body.overall_profit,
        pnl_percent=body.pnl_percent,
        results_summary=body.results_summary,
    )


@app.get("/agent/top5", response_class=JSONResponse,
         operation_id="agent_top5_get", openapi_extra=mcp_policy("read"))
def api_agent_top5_get(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get the current top-5 best strategies ranked by P&L%."""
    return _run(action_agent_get_top5, conn)


@app.post("/agent/top5", response_class=JSONResponse,
          operation_id="agent_top5_update", openapi_extra=mcp_policy("never"))
def api_agent_top5_update(body: AgentUpdateTop5Body, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Submit a candidate strategy to the top-5 list. Replaces worst entry if candidate qualifies."""
    return _run(
        action_agent_update_top5, conn,
        strategy_snapshot=body.strategy_snapshot,
        overall_profit=body.overall_profit,
        pnl_percent=body.pnl_percent,
        strategy_id=body.strategy_id,
        backtest_id=body.backtest_id,
        results_summary=body.results_summary,
    )


@app.post("/agent/cycle-log", response_class=JSONResponse,
          operation_id="agent_cycle_log_create", openapi_extra=mcp_policy("never"))
def api_agent_cycle_log_create(body: AgentCycleLogCreateBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create a new agent cycle log entry (called by the agent at strategy start)."""
    return _run(action_agent_cycle_log_create, conn, body.cycle_id, body.name)


@app.post("/agent/cycle-log/{log_id}/update", response_class=JSONResponse,
          operation_id="agent_cycle_log_update", openapi_extra=mcp_policy("never"))
def api_agent_cycle_log_update(log_id: str, body: AgentCycleLogUpdateBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Update an agent cycle log entry with stage progress or final status."""
    return _run(action_agent_cycle_log_update, conn, log_id, body.status, body.stages, body.final_result)


@app.get("/agent/runs", response_class=JSONResponse,
         operation_id="agent_runs", openapi_extra=mcp_policy("read"))
def api_agent_runs(page: int = 1, per_page: int = 20, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List agent strategy attempts (cycle log) with pagination."""
    return _run(action_list_agent_runs, conn, page, per_page)


@app.get("/learning/overview", response_class=JSONResponse,
         operation_id="learning_overview", openapi_extra=mcp_policy("read"))
def api_learning_overview(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Headline counters for the Learning tab. `acts_autonomously` is false
    while the subsystem is in observe mode — the UI must not imply otherwise."""
    return _run(action_learning_overview, conn)


@app.get("/learning/findings", response_class=JSONResponse,
         operation_id="learning_findings", openapi_extra=mcp_policy("read"))
def api_learning_findings(limit: int = 100, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Findings raised by the self-learning guards, newest first."""
    return _run(action_learning_findings, conn, limit)


@app.get("/learning/funnels", response_class=JSONResponse,
         operation_id="learning_funnels", openapi_extra=mcp_policy("read"))
def api_learning_funnels(limit: int = 100, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Per-run decided / executed / refused counts."""
    return _run(action_learning_funnels, conn, limit)


@app.get("/learning/observations/{run_id}", response_class=JSONResponse,
         operation_id="learning_observations", openapi_extra=mcp_policy("read"))
def api_learning_observations(run_id: str, limit: int = 500, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Decision-level observations for one run, including the refusals."""
    return _run(action_learning_observations, conn, run_id, limit)


@app.post("/learning/purge", response_class=JSONResponse,
          operation_id="learning_purge", openapi_extra=mcp_policy("irreversible"))
def api_learning_purge(body: LearningPurgeBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete derived learning data so the subsystem re-observes from scratch.
    Settings and the four configured role models are kept."""
    return _run(action_learning_purge, conn, body.confirm)


@app.get("/learning/engine-status", response_class=JSONResponse,
         operation_id="learning_engine_status", openapi_extra=mcp_policy("read"))
def api_learning_engine_status(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """What the engine container reports about its own code and last turn."""
    return _run(action_learning_engine_status, conn)


@app.get("/learning/activity", response_class=JSONResponse,
         operation_id="learning_activity", openapi_extra=mcp_policy("read"))
def api_learning_activity(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """In-flight LLM role calls, for the live spinner."""
    return _run(action_learning_activity, conn)


@app.get("/learning/intents", response_class=JSONResponse,
         operation_id="learning_intents", openapi_extra=mcp_policy("read"))
def api_learning_intents(limit: int = 200, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """What the loop decided each turn, and why — blocked decisions included."""
    return _run(action_learning_intents, conn, limit)


@app.get("/learning/llm-usage", response_class=JSONResponse,
         operation_id="learning_llm_usage", openapi_extra=mcp_policy("read"))
def api_learning_llm_usage(limit: int = 500, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Tokens and cost of the subsystem's own LLM calls, by role."""
    return _run(action_learning_llm_usage, conn, limit)


@app.get("/learning/budget", response_class=JSONResponse,
         operation_id="learning_budget", openapi_extra=mcp_policy("read"))
def api_learning_budget(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The spend ceiling and what remains of it."""
    return _run(action_learning_budget, conn)


@app.get("/learning/targets", response_class=JSONResponse,
         operation_id="learning_targets", openapi_extra=mcp_policy("read"))
def api_learning_targets(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Strategy documents and instances to pick from, with the live ones flagged."""
    return _run(action_learning_targets, conn)


@app.get("/learning/permissions", response_class=JSONResponse,
         operation_id="learning_permissions", openapi_extra=mcp_policy("read"))
def api_learning_permissions(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The action-class x rung permission matrix and the document allowlist."""
    return _run(action_learning_permissions, conn)


@app.get("/learning/hypotheses", response_class=JSONResponse,
         operation_id="learning_hypotheses", openapi_extra=mcp_policy("read"))
def api_learning_hypotheses(limit: int = 200, target: str = None, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The hypothesis ledger, rejections included."""
    return _run(action_learning_hypotheses, conn, limit, target)


@app.get("/learning/approvals", response_class=JSONResponse,
         operation_id="learning_approvals", openapi_extra=mcp_policy("read"))
def api_learning_approvals(limit: int = 200, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The approval queue; live-rung proposals are pinned first."""
    return _run(action_learning_approvals, conn, limit)


@app.post("/learning/approvals/{approval_id}", response_class=JSONResponse,
          operation_id="learning_decide_approval", openapi_extra=mcp_policy("irreversible"))
def api_learning_decide_approval(approval_id: str, body: LearningApprovalBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Approve or reject a pending proposal."""
    return _run(action_learning_decide_approval, conn, approval_id, body.decision, body.reason or "", str(current_user.get("username") or "operator"))


@app.get("/learning/roles", response_class=JSONResponse,
         operation_id="learning_roles", openapi_extra=mcp_policy("read"))
def api_learning_roles(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Which AI roles are configured and with which model."""
    return _run(action_learning_roles, conn)


@app.get("/learning/reports", response_class=JSONResponse,
         operation_id="learning_reports", openapi_extra=mcp_policy("read"))
def api_learning_reports(limit: int = 50, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Analyst narrative reports."""
    return _run(action_learning_reports, conn, limit)


@app.get("/learning/noise-floors", response_class=JSONResponse,
         operation_id="learning_noise_floors", openapi_extra=mcp_policy("read"))
def api_learning_noise_floors(limit: int = 200, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Measured dispersion per target. No floor means nothing is promotable."""
    return _run(action_learning_noise_floors, conn, limit)


@app.get("/learning/experiments", response_class=JSONResponse,
         operation_id="learning_experiments", openapi_extra=mcp_policy("read"))
def api_learning_experiments(limit: int = 100, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The pre-registration ledger, refused and failed specs included."""
    return _run(action_learning_experiments, conn, limit)


@app.get("/learning/outcomes/{run_id}", response_class=JSONResponse,
         operation_id="learning_outcomes", openapi_extra=mcp_policy("read"))
def api_learning_outcomes(run_id: str, limit: int = 2000, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Forward outcomes for one run, including the refusals."""
    return _run(action_learning_outcomes, conn, run_id, limit)


@app.get("/learning/levers", response_class=JSONResponse,
         operation_id="learning_levers", openapi_extra=mcp_policy("read"))
def api_learning_levers(strategy_id: str = None, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The tunable surface derived from every strategy's declared schema."""
    return _run(action_learning_levers, conn, strategy_id)


@app.post("/learning/findings/{finding_id}/status", response_class=JSONResponse,
          operation_id="learning_acknowledge", openapi_extra=mcp_policy("write"))
def api_learning_acknowledge(finding_id: str, body: LearningStatusBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Acknowledge or resolve a finding so the open counter can decrease."""
    return _run(action_learning_acknowledge, conn, finding_id, body.status)


@app.get("/learning/control", response_class=JSONResponse,
         operation_id="learning_get_control", openapi_extra=mcp_policy("read"))
def api_learning_get_control(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Engine on/off plus the operator-settable learning config."""
    return _run(action_learning_get_control, conn)


@app.post("/learning/control", response_class=JSONResponse,
          operation_id="learning_set_control", openapi_extra=mcp_policy("irreversible", cost=True))
def api_learning_set_control(body: LearningControlBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Start/stop the self-learning engine and patch its config."""
    return _run(action_learning_set_control, conn, body.running, body.config)


@app.post("/agent/runs/{log_id}/force-stop", response_class=JSONResponse,
          operation_id="agent_run_force_stop", openapi_extra=mcp_policy("write"))
def api_agent_run_force_stop(log_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Manually mark a stale 'running' agent cycle log entry as stopped."""
    return _run(action_agent_run_force_stop, conn, log_id)


# --- Daily Digest Engine ---


@app.get("/digest/control", response_class=JSONResponse,
         operation_id="digest_control_get", openapi_extra=mcp_policy("read"))
def api_digest_control_get(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get daily digest engine status: running, send_now, last_sent_at, last_morning_at, last_evening_at."""
    return _run(action_digest_control_get, conn)


@app.post("/digest/control", response_class=JSONResponse,
          operation_id="digest_control_set", openapi_extra=mcp_policy("write", cost=True))
def api_digest_control_set(body: DigestControlBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Start or stop the digest engine (running), or set send_now to trigger an immediate send."""
    return _run(action_digest_control_set, conn, body.running, body.send_now)


@app.post("/digest/send-now", response_class=JSONResponse,
          operation_id="digest_send_now", openapi_extra=mcp_policy("write", cost=True))
def api_digest_send_now(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Trigger the digest engine to send a brief immediately (morning-style summary to #briefs)."""
    return _run(action_digest_trigger_send_now, conn)


# --- Discover Engine ---


@app.get("/discover/control", response_class=JSONResponse,
         operation_id="discover_control_get", openapi_extra=mcp_policy("read"))
def api_discover_control_get(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get discover engine status: running and terminate."""
    return _run(action_discover_control_get, conn)


@app.post("/discover/control", response_class=JSONResponse,
          operation_id="discover_control_set", openapi_extra=mcp_policy("write", cost=True))
def api_discover_control_set(body: DiscoverControlBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Start or stop the discover engine."""
    return _run(action_discover_control_set, conn, body.running)


# --- Graph Nexus (server-controlled subprocess) ---


@app.get("/nexus/control", response_class=JSONResponse,
         operation_id="nexus_control_get", openapi_extra=mcp_policy("read"))
def api_nexus_control_get(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get Graph Nexus service control state (running)."""
    return _run(action_nexus_control_get, conn)


@app.post("/nexus/control", response_class=JSONResponse,
          operation_id="nexus_control_set", openapi_extra=mcp_policy("irreversible", cost=True))
def api_nexus_control_set(body: NexusControlBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Start or stop the Graph Nexus service. Optional phase selectors accept execution-order 1-14 or labels like 2B / 6B.
    force_bootstrap_rebuild or a new historical_start_date resets the bootstrap state, as POST /nexus/rebuild does."""
    return _run(
        action_nexus_control_set,
        conn,
        body.running,
        body.start_phase,
        body.end_phase,
        body.force_bootstrap_rebuild,
        body.auto_update_enabled,
        body.auto_update_interval_hours,
        body.auto_update_start_phase,
        body.auto_update_end_phase,
        body.phase7_history_quarters,
        body.historical_mode_enabled,
        body.historical_start_date,
        body.selected_phases,
    )


@app.get("/nexus/status", response_class=JSONResponse,
         operation_id="nexus_status", openapi_extra=mcp_policy("read"))
def api_nexus_status(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Comprehensive Graph Nexus status: control, graph build progress, SEC EDGAR scraper progress, graph_built."""
    return _run(action_nexus_status, conn)


@app.get("/nexus/cache", response_class=JSONResponse,
         operation_id="nexus_cache", openapi_extra=mcp_policy("never"))
def api_nexus_cache(current_user: dict = Depends(get_current_user)):
    """List top-level cache entries from the mounted Nexus cache root or the running Nexus container."""
    return action_nexus_cache_entries()


@app.post("/nexus/rebuild", response_class=JSONResponse,
          operation_id="nexus_rebuild", openapi_extra=mcp_policy("irreversible", cost=True))
def api_nexus_rebuild(body: NexusRebuildBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Queue a Nexus rebuild. Optionally select destructive mode and/or delete selected cache entries from the mounted cache root or the running Nexus container before restart."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Send {\"confirm\": true} to confirm rebuild.")
    return _run(
        action_nexus_rebuild,
        conn,
        delete_cache_paths=body.delete_cache_paths,
        destructive=body.destructive,
        force_bootstrap_rebuild=body.force_bootstrap_rebuild,
    )


@app.post("/nexus/delete-edges", response_class=JSONResponse,
          operation_id="nexus_delete_edges", openapi_extra=mcp_policy("irreversible"))
def api_nexus_delete_edges(body: NexusDeleteBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete selected Nexus graph phase outputs and track live progress through the Nexus control document."""
    return _run(action_nexus_delete_edges, conn, body.selected_phases)


# ── Market Trends ─────────────────────────────────────────────────────────────

@app.get("/trends", response_class=JSONResponse,
         operation_id="list_trends", openapi_extra=mcp_policy("read"))
def api_list_trends(instance_id: Optional[str] = None, status: Optional[str] = "active", conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List market trends tracked by the nexus strategy. Filter by instance_id and/or status."""
    return _run(action_list_trends, conn, instance_id=instance_id, status=status)


@app.get("/trends/{trend_id}", response_class=JSONResponse,
         operation_id="get_trend", openapi_extra=mcp_policy("read"))
def api_get_trend(trend_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get a single trend by its ID."""
    return _run(action_get_trend, conn, trend_id)


@app.post("/trends/{trend_id}/end", response_class=JSONResponse,
          operation_id="end_trend", openapi_extra=mcp_policy("irreversible"))
def api_end_trend(trend_id: str, body: EndTrendBody = EndTrendBody(), conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """End an active trend. Optionally provide a reason."""
    return _run(action_end_trend, conn, trend_id, reason=body.reason)


@app.delete("/trends/{trend_id}", response_class=JSONResponse,
            operation_id="delete_trend", openapi_extra=mcp_policy("irreversible"))
def api_delete_trend(trend_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete a trend by its ID."""
    return _run(action_delete_trend, conn, trend_id)


# ── Discovered Stocks ──────────────────────────────────────────────────────────

@app.get("/discovered", response_class=JSONResponse,
         operation_id="list_discovered", openapi_extra=mcp_policy("read"))
def api_list_discovered(instance_id: Optional[str] = None, status: Optional[str] = "active", conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List stocks discovered by the nexus trend tracking engine. Filter by instance_id and/or status."""
    return _run(action_list_discovered_stocks, conn, instance_id=instance_id, status=status)


@app.delete("/discovered/{instance_id}/{ticker}", response_class=JSONResponse,
            operation_id="remove_discovered", openapi_extra=mcp_policy("irreversible"))
def api_remove_discovered(instance_id: str, ticker: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Remove a discovered stock from an instance (marks it as removed)."""
    return _run(action_remove_discovered_stock, conn, instance_id, ticker)


# ── Nexus Trend/Discovery Config ───────────────────────────────────────────────

@app.get("/nexus/config/{instance_id}", response_class=JSONResponse,
         operation_id="nexus_config_get", openapi_extra=mcp_policy("read"))
def api_nexus_config_get(instance_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Get nexus trend tracking and stock discovery configuration for an instance."""
    return _run(action_nexus_config_get, conn, instance_id)


@app.patch("/nexus/config/{instance_id}", response_class=JSONResponse,
           operation_id="nexus_config_set", openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_nexus_config_set(instance_id: str, body: NexusConfigUpdateBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Update nexus trend tracking and stock discovery configuration for an instance."""
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update.")
    return _run(action_nexus_config_set, conn, instance_id, updates)


# ── Brokerage Accounts ─────────────────────────────────────────────────────────

@app.get("/brokerages", response_class=JSONResponse,
         operation_id="list_brokerages", openapi_extra=mcp_policy("read"))
def api_list_brokerages(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """List all linked brokerage accounts (credentials masked)."""
    return _run(action_list_brokerages, conn)


@app.post("/brokerages", response_class=JSONResponse,
          operation_id="link_brokerage", openapi_extra=mcp_policy("irreversible"))
def api_link_brokerage(body: LinkBrokerageBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Link a supported brokerage account after validating its credentials."""
    if body.brokerage_type == "alpaca":
        if not body.key or not body.secret:
            raise HTTPException(status_code=400, detail="key and secret are required for Alpaca")
        return _run(
            action_link_alpaca, conn, body.account_name, body.key, body.secret,
            body.paper if body.paper is not None else True,
            (body.alpaca_data_feed or "iex"),
        )
    elif body.brokerage_type == "kalshi":
        if not body.kalshi_key_id or not body.kalshi_private_key:
            raise HTTPException(status_code=400, detail="kalshi_key_id and kalshi_private_key are required for Kalshi")
        import uuid as _uuid
        from secret_store import encrypt as _encrypt
        from kalshi.signing import load_private_key as _load_pk
        # Validate the PEM parses as an RSA private key before persisting it.
        try:
            _load_pk(body.kalshi_private_key)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"invalid Kalshi RSA private key: {e}")
        bid = str(_uuid.uuid4())
        row = {
            "id": bid,
            "brokerage_type": "kalshi",
            "account_name": body.account_name,
            "kalshi_key_id": body.kalshi_key_id.strip(),
            "kalshi_private_key": _encrypt(body.kalshi_private_key),  # Fernet at rest
            "kalshi_environment": (body.kalshi_environment or "demo"),
            "created_at": _store_now(),
        }
        db_store.insert("BrokerageAccounts", row)
        try:
            from kalshi.db import ensure_tables as _ensure_kalshi_tables
            _ensure_kalshi_tables(conn)
        except Exception:
            pass
        return {"ok": True, "id": bid, "brokerage_type": "kalshi", "environment": row["kalshi_environment"]}
    elif body.brokerage_type == "binanceus":
        if not body.key or not body.secret:
            raise HTTPException(status_code=400, detail="key and secret are required for Binance.US")
        import uuid as _uuid
        from secret_store import encrypt as _encrypt
        bid = str(_uuid.uuid4())
        row = {
            "id": bid,
            "brokerage_type": "binanceus",
            "account_name": body.account_name,
            "binanceus_key": _encrypt(body.key.strip()),      # Fernet at rest
            "binanceus_secret": _encrypt(body.secret.strip()),
            # Reuse the row-level paper flag broker.py reads (alpaca_paper);
            # Binance.US has no native sandbox so paper == platform-simulated.
            "alpaca_paper": (body.paper if body.paper is not None else True),
            "created_at": _store_now(),
        }
        db_store.insert("BrokerageAccounts", row)
        return {"ok": True, "id": bid, "brokerage_type": "binanceus", "paper": row["alpaca_paper"]}
    raise HTTPException(status_code=400, detail="unsupported brokerage type")


@app.put("/brokerages/{brokerage_id}", response_class=JSONResponse,
         operation_id="update_brokerage", openapi_extra=mcp_policy("irreversible"))
def api_update_brokerage(brokerage_id: str, body: UpdateBrokerageBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Update a linked brokerage account's name and/or credentials."""
    return _run(action_update_brokerage, conn, brokerage_id,
                account_name=body.account_name, key=body.key, secret=body.secret, paper=body.paper,
                alpaca_data_feed=body.alpaca_data_feed)


@app.delete("/brokerages/{brokerage_id}", response_class=JSONResponse,
            operation_id="delete_brokerage", openapi_extra=mcp_policy("irreversible"))
def api_delete_brokerage(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Remove a linked brokerage account."""
    return _run(action_delete_brokerage, conn, brokerage_id)


class TestAlpacaBody(BaseModel):
    # R16 phase-3: key/secret are now optional. The endpoint accepts EITHER
    # raw creds (add-mode flow, before save) OR a brokerage_id (edit-mode
    # flow, where the form intentionally hides the stored secret). When
    # brokerage_id is provided and key/secret are blank, the endpoint
    # decrypts the stored creds from RethinkDB and tests those instead.
    # paper / alpaca_data_feed remain user-overridable so an operator can
    # test "what would happen if I switched feed=sip" without writing to DB.
    key: Optional[str] = ""
    secret: Optional[str] = ""
    brokerage_id: Optional[str] = None
    paper: Optional[bool] = None
    alpaca_data_feed: Optional[str] = Field(default=None, pattern="^(iex|sip)$")


@app.post("/brokerages/test-alpaca", response_class=JSONResponse,
          operation_id="test_alpaca_brokerage", openapi_extra=mcp_policy("never"))
def api_test_alpaca_brokerage(
    body: TestAlpacaBody,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """R16 (2026-04-25): Diagnostic test suite for Alpaca creds.

    Runs 5 endpoints (account, clock, bars, latest_quote, news) against the
    supplied key/secret and returns per-test PASS/FAIL plus aggregated hints.
    Used by the brokerage add/edit popup so the user can see at config time
    whether the creds will actually work for the bars/news/account paths the
    runtime broker needs. Probe-only — does NOT save anything.

    Two cred-source paths:
      1. Raw key+secret in body (add-mode / "test the creds I'm about to save").
      2. brokerage_id in body, no key/secret (edit-mode / "test the creds
         already stored for this brokerage"). Falls back to row's
         stored ``alpaca_paper`` and ``alpaca_data_feed`` when not overridden.
    """
    key = (body.key or "").strip()
    secret = (body.secret or "").strip()
    paper = body.paper
    feed = (body.alpaca_data_feed or "").strip().lower() or None

    # R16 phase-3: edit-mode path — pull stored creds when caller didn't pass them.
    if (not key or not secret) and body.brokerage_id:
        try:
            from stock_credential_boundary import (
                StockCredentialError,
                resolve_alpaca_brokerage_credentials,
            )
            row = db_store.get("BrokerageAccounts", str(body.brokerage_id))
            if not row:
                raise HTTPException(status_code=404, detail=f"Brokerage {body.brokerage_id!r} not found")
            if str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
                raise HTTPException(
                    status_code=400,
                    detail=f"Brokerage {body.brokerage_id!r} is not an Alpaca account",
                )
            try:
                stored_creds = resolve_alpaca_brokerage_credentials(
                    row,
                    expected_brokerage_id=str(body.brokerage_id),
                )
                key = stored_creds.key
                secret = stored_creds.secret
            except StockCredentialError:
                raise HTTPException(
                    status_code=500,
                    detail="Stored Alpaca credentials are unavailable",
                )
            if paper is None:
                paper = stored_creds.paper
            if feed is None:
                feed = stored_creds.data_feed
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Could not load brokerage {body.brokerage_id!r}: {type(e).__name__}: {e}",
            )

    if not key or not secret:
        raise HTTPException(
            status_code=400,
            detail="Provide either key+secret or brokerage_id of an existing Alpaca brokerage",
        )

    try:
        return alpaca_run_diagnostic_suite(
            key=key,
            secret=secret,
            feed=feed or "iex",
            paper=bool(paper) if paper is not None else True,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Alpaca test suite error: {type(e).__name__}: {e}")


@app.post("/brokerages/ensure-ai-alpaca", response_class=JSONResponse,
          operation_id="ensure_ai_alpaca", openapi_extra=mcp_policy("irreversible"))
def api_ensure_ai_alpaca(conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create (or find) an Alpaca brokerage for the AI engine using env vars. Returns brokerage_id."""
    brokerage_id = action_ensure_ai_alpaca_brokerage(conn)
    return {"brokerage_id": brokerage_id}


@app.get("/brokerages/{brokerage_id}/portfolio-history", response_class=JSONResponse,
         operation_id="portfolio_history", openapi_extra=mcp_policy("read"))
def api_portfolio_history(
    brokerage_id: str,
    range: Optional[str] = "1M",
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """
    Fetch portfolio equity history for a linked brokerage account.
    range: 1D | 1W | 1M | 3M | YTD | 1Y | ALL
    Returns timestamps (ms epoch), values, current_value, change_abs, change_pct.
    """
    return _run(action_get_portfolio_history, conn, brokerage_id, range)


def normalize_alpaca_positions(raw_positions) -> list[dict]:
    """Map Alpaca's direct positions payload to the mobile holdings contract."""
    def number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    positions = []
    for raw in raw_positions or []:
        raw = raw or {}
        symbol = str(raw.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        fraction = number(raw.get("unrealized_plpc"))
        day_fraction = number(raw.get("unrealized_intraday_plpc"))
        positions.append({
            "symbol": symbol,
            "qty": number(raw.get("qty")) or 0.0,
            "avgEntryPrice": number(raw.get("avg_entry_price")),
            "lastPrice": number(raw.get("current_price")),
            "marketValue": number(raw.get("market_value")) or 0.0,
            "unrealizedPnl": number(raw.get("unrealized_pl")) or 0.0,
            "unrealizedPnlPct": round(fraction * 100, 4) if fraction is not None else 0.0,
            "dayPnl": number(raw.get("unrealized_intraday_pl")),
            "dayPnlPct": round(day_fraction * 100, 4) if day_fraction is not None else None,
        })
    return sorted(positions, key=lambda position: position["marketValue"], reverse=True)


def _fetch_direct_alpaca_positions(brokerage_id: str) -> tuple[float | None, list[dict]]:
    """Fetch account holdings even when no strategy instance is running."""
    from stock_credential_boundary import resolve_alpaca_brokerage_credentials
    import requests as _requests

    row = db_store.get("BrokerageAccounts", str(brokerage_id))
    if not row or str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
        return None, []
    creds = resolve_alpaca_brokerage_credentials(
        row,
        expected_brokerage_id=str(brokerage_id),
    )
    base_url = str(row.get("alpaca_base_url") or "https://paper-api.alpaca.markets").rstrip("/")
    headers = {
        "APCA-API-KEY-ID": creds.key,
        "APCA-API-SECRET-KEY": creds.secret,
    }
    account = _requests.get(f"{base_url}/v2/account", headers=headers, timeout=10)
    positions = _requests.get(f"{base_url}/v2/positions", headers=headers, timeout=10)
    account.raise_for_status()
    positions.raise_for_status()
    cash = None
    try:
        cash = float((account.json() or {}).get("cash"))
    except (TypeError, ValueError):
        pass
    return cash, normalize_alpaca_positions(positions.json())


def _resolve_brokerage_ref(ref: str) -> tuple[str, "str | None", dict]:
    """(brokerage_id, instance_id, brokerage row) for a brokerage UUID or an instance id.

    The brokerage read routes take either, because an agent asked for the
    positions of "f14-paper" (an instance id), got a 200 with no positions,
    and told the operator the account was empty. A brokerage UUID resolves to
    itself (instance_id None); an instance id to the brokerage it is linked
    to. Anything else is a 404, never an empty account.
    """
    ref = str(ref or "").strip()
    row = db_store.get("BrokerageAccounts", ref) if ref else None
    if row:
        return ref, None, row
    inst = db_store.get("Instances", ref) if ref else None
    if not inst:
        raise HTTPException(status_code=404, detail=f"no brokerage or instance with id {ref!r}")
    instance_id = str(inst.get("id") or ref)
    bid = str(inst.get("brokerage_id") or "").strip()
    row = db_store.get("BrokerageAccounts", bid) if bid else None
    if not row:
        raise HTTPException(status_code=404, detail=f"instance {instance_id!r} has no linked brokerage")
    return bid, instance_id, row


def _linked_live_state(conn, instance_id, broker_unread):
    """The live state of an instance on the brokerage a positions or orders read
    is for, or None.

    Read through action_get_live_state (broker first, the bot's LiveState row
    as the fallback) until an equity instance on the brokerage has failed to
    read the broker (broker_unread): the next equity instances read the same
    account, so only their own LiveState row is read, marked the way
    action_get_live_state marks a broker it could not reach. Another broker
    attempt per instance is what let a failing account take seconds.
    """
    if not broker_unread:
        try:
            return action_get_live_state(conn, instance_id)
        except Exception:
            return None
    try:
        import live_state as _ls_mod
        row = _ls_mod.get_live_state(None, conn, instance_id)
    except Exception:
        return None
    if not isinstance(row, dict):
        return None
    state = dict(row)
    state["broker_fetch_error"] = "broker not read again: it failed for another instance on this brokerage"
    return state


@app.get("/brokerages/{brokerage_id}/positions", response_class=JSONResponse,
         operation_id="get_positions", openapi_extra=mcp_policy("read", tool="get_positions"))
def api_brokerage_positions(
    brokerage_id: str = Path(description=_BROKERAGE_ID_ARG),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Open positions and uninvested cash of one brokerage account, largest market value first.

    Pass the account's UUID or the id of an instance linked to it (such as
    f14-paper); the answer names both (brokerage_id, instance_id). Holdings
    belong to the whole account, shared by every instance on it. Each
    position: symbol, qty, avgEntryPrice, lastPrice, marketValue,
    unrealizedPnl, unrealizedPnlPct, dayPnl, dayPnlPct (dollars, and percent
    for the Pct fields). An unknown id is a 404 and an unreadable account an
    error, so an empty list is a truly empty account. Read from the broker on
    every call, never from a cache, so it is current enough to act on. For
    every account at once use get_account_summary.
    \f
    Read from the broker-direct live state of the first instance on the
    brokerage (sorted by market value); a clean read is the account's answer,
    holdings or none. When no instance's live state could read the broker it
    falls back to Alpaca directly, so the dashboard stays an account view with
    no instance running. With neither source answering it is an error, not an
    empty book: a 502 when the Alpaca read fails, a 409 for another broker
    type.
    """
    brokerage_id, instance_id, brokerage_row = _resolve_brokerage_ref(brokerage_id)
    ls = None
    try:
        res = action_instances(conn)
        inst_list = res.get("instances", []) if isinstance(res, dict) else (res or [])
    except Exception:
        inst_list = []
    broker_unread = False  # an equity instance on the brokerage could not read its account
    account_read = False   # one could, and it holds nothing
    for inst in (inst_list or []):
        iid = str((inst or {}).get("id") or "")
        if not iid:
            continue
        if _instance_brokerage_id(conn, inst) != brokerage_id:
            continue
        shared = _reads_brokerage_account(inst)
        cand = _linked_live_state(conn, iid, broker_unread and shared)
        clean = isinstance(cand, dict) and not cand.get("broker_fetch_error")
        if shared and not clean:
            broker_unread = True
        if isinstance(cand, dict):
            ls = cand
            if cand.get("positions"):
                break  # found an instance with live holdings
            if shared and clean:
                # Read from the broker, and the account holds nothing: every
                # other equity instance on it reads this same account.
                account_read = True
                break

    def _f(v):
        try:
            return float(v)
        except Exception:
            return None

    positions = []
    cash = None
    if isinstance(ls, dict):
        cash = _f(ls.get("cash"))
        for p in (ls.get("positions") or []):
            p = p or {}
            positions.append({
                "symbol": (p.get("symbol") or "").upper(),
                "qty": _f(p.get("qty")) or 0.0,
                "avgEntryPrice": _f(p.get("avg_entry_price")),
                "lastPrice": _f(p.get("last_price")),
                "marketValue": _f(p.get("market_value")) or 0.0,
                "unrealizedPnl": _f(p.get("unrealized_pnl")) or 0.0,
                "unrealizedPnlPct": _f(p.get("unrealized_pnl_pct")) or 0.0,
                # Today's P&L from the broker; null when it does not report one.
                "dayPnl": _f(p.get("day_pnl")),
                "dayPnlPct": _f(p.get("day_pnl_pct")),
            })
    # A brokerage account may be linked but have no running strategy instance.
    # Fall back to Alpaca directly so the dashboard remains an account view.
    if not positions:
        # A live state that read its broker cleanly is a real answer, holdings
        # or none; one carrying broker_fetch_error is the bot's last report.
        live_state_read = isinstance(ls, dict) and not ls.get("broker_fetch_error")
        btype = str(brokerage_row.get("brokerage_type") or "").strip().lower()
        if account_read:
            pass  # the broker was just read for this account: no holdings is the answer
        elif btype == "alpaca":
            try:
                direct_cash, direct_positions = _fetch_direct_alpaca_positions(brokerage_id)
            except Exception as exc:
                if not live_state_read:
                    import logging
                    logging.getLogger("uvicorn.error").warning(
                        "positions: Alpaca read failed for %s: %s", brokerage_id, type(exc).__name__)
                    raise HTTPException(status_code=502, detail="Couldn't load positions from Alpaca")
            else:
                if direct_cash is not None:
                    cash = direct_cash
                positions = direct_positions
        elif not live_state_read:
            raise HTTPException(status_code=409, detail=(
                f"no running instance reports the positions of brokerage {brokerage_id!r}, and a "
                f"{btype or 'non-Alpaca'} account is not read directly"))
    positions.sort(key=lambda x: x.get("marketValue") or 0.0, reverse=True)
    return {"brokerage_id": brokerage_id, "instance_id": instance_id, "cash": cash, "positions": positions}


# Acquisition-date cache: brokerage_id -> (expiry_epoch, {symbol: opened_at_iso}).
# Open dates change only when a position opens, so a coarse TTL keeps the broker
# order-history fetch off the hot path (positions poll every 15s).
_HOLDING_OPENS_CACHE: dict = {}
_HOLDING_OPENS_TTL = 600.0  # seconds


@app.get("/brokerages/{brokerage_id}/holding-opens", response_class=JSONResponse,
         operation_id="brokerage_holding_opens", openapi_extra=mcp_policy("read"))
def api_brokerage_holding_opens(
    brokerage_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Acquisition date per currently-held symbol — when the current open
    position started — derived from the account's filled order history. The
    Holdings "Total" sparkline uses it to clip to the holding period instead of
    the stock's whole history. Alpaca-only, read-only, cached; ``{}`` on any
    failure (the app then falls back to the full series)."""
    import logging
    import time as _time
    now = _time.time()
    cached = _HOLDING_OPENS_CACHE.get(str(brokerage_id))
    if cached and cached[0] > now:
        return {"opens": cached[1]}

    _log = logging.getLogger("uvicorn.error")
    _log.info("holding-opens b=%s start", brokerage_id)

    opens: dict = {}
    meta: dict = {}
    try:
        from stock_credential_boundary import resolve_alpaca_brokerage_credentials
        row = db_store.get("BrokerageAccounts", str(brokerage_id))
        btype = str((row or {}).get("brokerage_type") or "").strip().lower()
        if not row or btype != "alpaca":
            _log.info("holding-opens b=%s skip: brokerage_type=%r", brokerage_id, btype)
            return {"opens": {}, "_meta": {"reason": "not-alpaca", "btype": btype}}
        stored_creds = resolve_alpaca_brokerage_credentials(
            row,
            expected_brokerage_id=str(brokerage_id),
        )
        key = stored_creds.key
        secret = stored_creds.secret
        paper = stored_creds.paper

        from alpaca.trading.client import TradingClient
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus

        # The stored alpaca_paper flag can be wrong/unset; if positions fail on
        # the chosen endpoint, retry on the opposite one (paper↔live) so a flag
        # mismatch doesn't silently yield no data.
        client = None
        positions = []
        for attempt_paper in (paper, not paper):
            try:
                client = TradingClient(api_key=key, secret_key=secret, paper=attempt_paper)
                positions = client.get_all_positions() or []
                paper = attempt_paper
                break
            except Exception as _pe:
                _log.warning("holding-opens b=%s positions failed paper=%s: %s: %s",
                             brokerage_id, attempt_paper, type(_pe).__name__, _pe)
                positions = []
                client = None

        held: dict = {}
        for p in positions:
            sym = str(getattr(p, "symbol", "") or "").upper()
            if sym:
                held[sym] = float(getattr(p, "qty", 0.0) or 0.0)

        if held and client is not None:
            from holding_opens import derive_open_dates
            # Page CLOSED orders **filtered to the held symbols** (so 500/page
            # reaches back per-name instead of being drowned out by churn in
            # other tickers), oldest-cursor on submitted_at, dedup by id. Stop
            # once every symbol's open episode is reconstructable, or after a
            # few pages.
            fills: list = []
            seen_ids: set = set()
            until = None
            n_pages = 0
            n_pos = sum(1 for q in held.values() if q > 0)
            for _page in range(4):
                n_pages += 1
                kwargs = dict(
                    status=QueryOrderStatus.CLOSED,
                    limit=500,
                    symbols=list(held.keys()),
                )  # default sort is newest-first → page backward via `until`
                if until is not None:
                    kwargs["until"] = until
                try:
                    batch = client.get_orders(filter=GetOrdersRequest(**kwargs)) or []
                except Exception:
                    break
                if not batch:
                    break
                oldest = None
                for o in batch:
                    oid = str(getattr(o, "id", "") or "")
                    sub = getattr(o, "submitted_at", None)
                    if sub is not None and (oldest is None or sub < oldest):
                        oldest = sub
                    if oid and oid in seen_ids:
                        continue
                    if oid:
                        seen_ids.add(oid)
                    if str(getattr(o.status, "value", o.status) or "").lower() != "filled":
                        continue
                    ts = getattr(o, "filled_at", None) or getattr(o, "submitted_at", None)
                    ts_iso = ts.isoformat() if hasattr(ts, "isoformat") else (str(ts) if ts else "")
                    if not ts_iso:
                        continue
                    side = str(getattr(o.side, "value", o.side) or "").lower()
                    fills.append({
                        "symbol": str(getattr(o, "symbol", "") or "").upper(),
                        "side": "buy" if side == "buy" else "sell",
                        "qty": float(getattr(o, "filled_qty", 0.0) or 0.0),
                        "ts_iso": ts_iso,
                        "ts_sort": ts_iso,
                    })
                # Early stop: every held symbol now reconstructs precisely.
                if len(derive_open_dates(fills, held)) >= n_pos:
                    break
                if len(batch) < 500 or oldest is None:
                    break  # no older page to fetch
                until = oldest
            # Best-effort: precise where possible, otherwise a reasonable date
            # (so the Total spark clips to the holding period rather than the
            # stock's whole history).
            precise = derive_open_dates(fills, held)
            opens = derive_open_dates(fills, held, allow_approx=True)
            meta = {
                "held": n_pos,
                "fills": len(fills),
                "pages": n_pages,
                "precise": len(precise),
                "returned": len(opens),
            }
            try:
                logging.getLogger("uvicorn.error").info(
                    "holding-opens b=%s held=%s fills=%s pages=%s precise=%s returned=%s",
                    brokerage_id, n_pos, len(fills), n_pages, len(precise), len(opens),
                )
            except Exception:
                pass
    except Exception as _e:
        opens = {}
        meta = {"error": f"{type(_e).__name__}: {_e}"}
        try:
            _log.warning("holding-opens b=%s ERROR %s: %s",
                         brokerage_id, type(_e).__name__, _e)
        except Exception:
            pass

    # Cache real results for the full TTL; cache empties only briefly so a
    # transient failure doesn't stick (and retries can recover).
    ttl = _HOLDING_OPENS_TTL if opens else 60.0
    _HOLDING_OPENS_CACHE[str(brokerage_id)] = (now + ttl, opens)
    return {"opens": opens, "_meta": meta}


@app.get("/brokerages/{brokerage_id}/orders", response_class=JSONResponse,
         operation_id="get_orders", openapi_extra=mcp_policy("read", tool="get_orders"))
def api_brokerage_orders(
    brokerage_id: str = Path(description=_BROKERAGE_ID_ARG),
    symbol: str = Query("", description="Only this ticker, such as TQQQ; omit for all."),
    limit: int = Query(50, description="At most this many fills, newest first."),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Recent fills on one brokerage account as its bot recorded them, newest first, optionally for one symbol.

    Pass the account's UUID or the id of an instance linked to it (such as
    f14-paper); the answer names both (brokerage_id, instance_id). Each order:
    ts, symbol, side, qty, price, order_id. Only fills an instance on the
    account reports are here; for the account's open orders and full order
    history from the broker, use the brokerage_order_book operation through
    call_endpoint. An unknown id is a 404, and an account no instance reports
    on is an error, never an empty list. Read from the broker on every call,
    never from a cache.
    \f
    Sourced from the broker-direct live-state `recent_trades` of an instance
    using this brokerage: the same resolution path as the positions route.
    """
    brokerage_id, instance_id, _row = _resolve_brokerage_ref(brokerage_id)
    trades = []
    linked = 0  # instances on this brokerage
    answered = False  # one of them gave a live state that can be trusted
    try:
        res = action_instances(conn)
        inst_list = res.get("instances", []) if isinstance(res, dict) else (res or [])
    except Exception:
        raise HTTPException(status_code=502, detail="Couldn't list the instances to read fills from")
    broker_unread = False  # an equity instance on the brokerage could not read its account
    for inst in (inst_list or []):
        iid = str((inst or {}).get("id") or "")
        if not iid:
            continue
        if _instance_brokerage_id(conn, inst) != brokerage_id:
            continue
        linked += 1
        shared = _reads_brokerage_account(inst)
        ls = _linked_live_state(conn, iid, broker_unread and shared)
        clean = isinstance(ls, dict) and not ls.get("broker_fetch_error")
        if shared and not clean:
            broker_unread = True
        if isinstance(ls, dict) and ls.get("recent_trades"):
            trades = ls.get("recent_trades") or []
            answered = True
            break
        if clean:
            answered = True  # read cleanly: no fills is a real answer
            if shared:
                break  # every other equity instance on the brokerage reads this same account
    if not answered:
        if linked:
            raise HTTPException(status_code=502, detail="Couldn't read fills from any instance on this brokerage")
        raise HTTPException(status_code=409, detail=(
            f"no instance on brokerage {brokerage_id!r} reports fills; the brokerage_order_book operation reads "
            f"the account's orders from the broker"))

    want = (symbol or "").strip().upper()
    out = []
    for t in (trades or []):
        t = t or {}
        sym = (t.get("symbol") or "").upper()
        if want and sym != want:
            continue
        out.append({
            "ts": t.get("ts"),
            "symbol": sym,
            "side": str(t.get("side") or "").lower(),
            "qty": t.get("qty") or 0.0,
            "price": t.get("price") or 0.0,
            "order_id": t.get("order_id"),
        })
    try:
        lim = max(1, int(limit))
    except Exception:
        lim = 50
    return {"brokerage_id": brokerage_id, "instance_id": instance_id, "symbol": want or None, "orders": out[:lim]}


def normalize_alpaca_orders(raw_orders) -> list[dict]:
    """Map Alpaca's /v2/orders payload to the dashboard order contract.

    Numbers arrive as strings; qty is null for notional (dollar) orders.
    """
    def number(value):
        if value is None or value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    out = []
    for o in (raw_orders or []):
        if not isinstance(o, dict) or not o.get("id"):
            continue
        out.append({
            "id": str(o.get("id")),
            "symbol": str(o.get("symbol") or "").upper(),
            "side": str(o.get("side") or "").lower(),
            "type": str(o.get("type") or o.get("order_type") or "").lower(),
            "status": str(o.get("status") or "").lower(),
            "qty": number(o.get("qty")),
            "notional": number(o.get("notional")),
            "filled_qty": number(o.get("filled_qty")) or 0.0,
            "filled_avg_price": number(o.get("filled_avg_price")),
            "limit_price": number(o.get("limit_price")),
            "stop_price": number(o.get("stop_price")),
            "time_in_force": str(o.get("time_in_force") or "").lower() or None,
            "submitted_at": o.get("submitted_at") or o.get("created_at"),
            "filled_at": o.get("filled_at"),
            "canceled_at": o.get("canceled_at"),
            "asset_class": o.get("asset_class"),
        })
    return out


# The dashboard polls this from web and iOS; a short cache keeps several open
# clients from multiplying the Alpaca calls.
_ORDER_BOOK_CACHE: dict = {}
_ORDER_BOOK_TTL = 10.0  # seconds


def _fetch_alpaca_order_book(row: dict, recent_limit: int) -> tuple[list[dict], list[dict]]:
    """Open orders and the most recent closed orders, straight from Alpaca.

    Read-only: two GETs on /v2/orders. "replaced" orders are dropped from the
    history because their replacement appears as its own order.
    """
    from stock_credential_boundary import resolve_alpaca_brokerage_credentials
    import requests as _requests

    brokerage_id = str(row.get("id") or "")
    creds = resolve_alpaca_brokerage_credentials(row, expected_brokerage_id=brokerage_id)
    base_url = str(row.get("alpaca_base_url") or "https://paper-api.alpaca.markets").rstrip("/")
    headers = {"APCA-API-KEY-ID": creds.key, "APCA-API-SECRET-KEY": creds.secret}
    open_res = _requests.get(
        f"{base_url}/v2/orders", headers=headers, timeout=10,
        params={"status": "open", "limit": 100, "direction": "desc"},
    )
    closed_res = _requests.get(
        f"{base_url}/v2/orders", headers=headers, timeout=10,
        params={"status": "closed", "limit": min(500, recent_limit + 20), "direction": "desc"},
    )
    open_res.raise_for_status()
    closed_res.raise_for_status()
    open_orders = normalize_alpaca_orders(open_res.json())
    recent = [o for o in normalize_alpaca_orders(closed_res.json()) if o["status"] != "replaced"]
    return open_orders, recent[:recent_limit]


@app.get("/brokerages/{brokerage_id}/order-book", response_class=JSONResponse,
         operation_id="brokerage_order_book", openapi_extra=mcp_policy("read"))
def api_brokerage_order_book(
    brokerage_id: str = Path(description=_BROKERAGE_ID_ARG),
    recent_limit: int = Query(25, description="At most this many closed orders (1-100), newest first."),
    current_user: dict = Depends(get_current_user),
):
    """Open orders and recent order history of one brokerage account, read straight from the broker.

    Covers every order on the account, the bot's and manual ones, whether or
    not an instance is running. Pass the account's UUID or the id of an
    instance linked to it. Only Alpaca is supported; other brokerages answer
    `supported: false`.
    """
    try:
        lim = max(1, min(100, int(recent_limit)))
    except (TypeError, ValueError):
        lim = 25
    brokerage_id, instance_id, row = _resolve_brokerage_ref(brokerage_id)
    if str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
        return {"brokerage_id": brokerage_id, "instance_id": instance_id, "supported": False, "open": [],
                "recent": []}

    key = (str(brokerage_id), lim)
    now = time.time()
    hit = _ORDER_BOOK_CACHE.get(key)
    if hit and hit[0] > now:
        return {**hit[1], "instance_id": instance_id}
    try:
        open_orders, recent = _fetch_alpaca_order_book(row, lim)
    except Exception as e:
        import logging
        logging.getLogger("uvicorn.error").warning(
            "order-book: Alpaca read failed for %s: %s", brokerage_id, type(e).__name__)
        raise HTTPException(status_code=502, detail="Couldn't load orders from Alpaca")
    body = {"brokerage_id": brokerage_id, "supported": True, "open": open_orders, "recent": recent}
    _ORDER_BOOK_CACHE[key] = (now + _ORDER_BOOK_TTL, body)
    return {**body, "instance_id": instance_id}


# ── Trade detail: tap an order row, see the whole trade ──────────────────────
# Pairing and maths live in trade_detail.py (pure); this route resolves the
# account, reads Alpaca with GETs only, and keeps each answer briefly.
_TRADE_DETAIL_CACHE: dict = {}
_TRADE_DETAIL_TTL_SETTLED = 600.0  # a closed trade, or an order that has ended
_TRADE_DETAIL_TTL_OPEN = 30.0


def _trade_detail_decisions(brokerage_id, instance_id):
    """Reader of the bot's decisions on one symbol of this account, for the reasoning section."""
    def read(symbol):
        iid = instance_id
        if iid is None:
            try:
                iid = _resolve_instance_for_brokerage(None, brokerage_id)
            except Exception:
                iid = None
        res = action_list_bot_trade_decisions(None, brokerage_id, symbol, 1, 500, iid)
        return (res or {}).get("events") or []
    return read


@app.get("/brokerages/{brokerage_id}/trades/{order_id}", response_class=JSONResponse,
         operation_id="brokerage_trade_detail", openapi_extra=mcp_policy("read"))
def api_brokerage_trade_detail(
    brokerage_id: str = Path(description=_BROKERAGE_ID_ARG),
    order_id: str = Path(description="Alpaca id of any order on the account, open or in history."),
    current_user: dict = Depends(get_current_user),
):
    """The whole trade one order belongs to: its legs, profit, price chart series and the bot's reasoning.

    Options pair from open to flat per contract, expiries and assignments
    included; stocks match shares first in, first out. An order that never
    filled opens the trade that was open when it was sent, or answers
    `kind: "unfilled_order"`. Read-only: every Alpaca call is a GET. Only
    Alpaca is supported; other brokerages answer `supported: false`.
    """
    import trade_detail
    from stock_credential_boundary import resolve_alpaca_brokerage_credentials

    brokerage_id, instance_id, row = _resolve_brokerage_ref(brokerage_id)
    if str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
        return {"brokerage_id": brokerage_id, "supported": False, "kind": None, "trade": None}
    oid = str(order_id or "").strip()
    if not _ALPACA_ORDER_ID_RE.match(oid):
        raise HTTPException(status_code=404, detail="order not found")

    key = (str(brokerage_id), oid)
    now = time.time()
    hit = _TRADE_DETAIL_CACHE.get(key)
    if hit and hit[0] > now:
        return hit[1]
    try:
        creds = resolve_alpaca_brokerage_credentials(row, expected_brokerage_id=brokerage_id)
        reads = trade_detail.AlpacaReads(
            key=creds.key, secret=creds.secret, base_url=row.get("alpaca_base_url"),
            data_feed=getattr(creds, "data_feed", "iex"),
            decisions=_trade_detail_decisions(brokerage_id, instance_id),
        )
        result = trade_detail.build_trade_detail(oid, reads)
    except trade_detail.OrderNotFound:
        raise HTTPException(status_code=404, detail="order not found")
    except Exception as e:
        import logging
        logging.getLogger("uvicorn.error").warning(
            "trade-detail: Alpaca read failed for %s: %s", brokerage_id, type(e).__name__)
        raise HTTPException(status_code=502, detail="Couldn't load the trade from Alpaca")
    body = {"brokerage_id": brokerage_id, "supported": True, "kind": result["kind"], "trade": result["trade"]}
    trade = result["trade"]
    settled = trade["status"] == "closed" or (
        trade["status"] == "unfilled" and all(a["ended_at"] for a in trade["attempts"] if a["tapped"]))
    if len(_TRADE_DETAIL_CACHE) > 500:
        # A sync route runs on the threadpool: iterate a copy, since another
        # request may insert while this one sweeps.
        for stale in [k for k, (until, _) in list(_TRADE_DETAIL_CACHE.items()) if until <= now]:
            _TRADE_DETAIL_CACHE.pop(stale, None)
    _TRADE_DETAIL_CACHE[key] = (now + (_TRADE_DETAIL_TTL_SETTLED if settled else _TRADE_DETAIL_TTL_OPEN), body)
    return body


# ── Manual orders (web and iOS position controls) ─────────────────────────────
# The operator's own buy/sell from the stock page. Equities only, Alpaca only.
# Validation is a pure function so it can be tested without HTTP.

_MANUAL_ORDER_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_MANUAL_CLIENT_ORDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
_ALPACA_ORDER_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
# Alpaca books fractional shares to 9 decimals (a dollar order fills that
# way), so "Sell all" must be able to send the held quantity exactly.
_MANUAL_QTY_MAX_DECIMALS = 9
_ALPACA_UNREACHABLE = "Couldn't reach Alpaca. The order was not confirmed — check Orders before trying again"


class ManualOrderError(ValueError):
    """A manual order the server refuses before it reaches the broker."""


def _manual_order_decimal(value, field: str):
    """A finite Decimal from a JSON number (or numeric string); None when absent."""
    if value is None:
        return None
    from decimal import Decimal, InvalidOperation
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        if isinstance(value, (int, float)):
            number = Decimal(str(value))
        elif isinstance(value, str) and value.strip():
            number = Decimal(value.strip())
        else:
            raise InvalidOperation
    except InvalidOperation:
        raise ManualOrderError(f"{field} must be a number") from None
    if not number.is_finite():
        raise ManualOrderError(f"{field} must be a number")
    return number


def _decimal_places(number) -> int:
    exponent = number.normalize().as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def _decimal_text(number) -> str:
    return format(number.normalize(), "f")


def build_manual_order(payload) -> dict:
    """Validate a manual order request and return the Alpaca /v2/orders body.

    Pure: no I/O. Raises ManualOrderError with a plain sentence the clients
    show as-is. Exactly one of qty (shares) or notional (dollars).
    """
    import uuid as _uuid

    if not isinstance(payload, dict):
        raise ManualOrderError("Send the order as a JSON object")

    raw_symbol = payload.get("symbol")
    symbol = raw_symbol.strip().upper() if isinstance(raw_symbol, str) else ""
    if not symbol:
        raise ManualOrderError("Enter a stock symbol")
    if not _MANUAL_ORDER_SYMBOL_RE.match(symbol):
        raise ManualOrderError("Enter a stock symbol like AAPL. Options and crypto aren't supported here")

    side = payload.get("side")
    side = side.strip().lower() if isinstance(side, str) else side
    if side not in ("buy", "sell"):
        raise ManualOrderError("Choose buy or sell")

    order_type = payload.get("type")
    order_type = "market" if order_type is None else (order_type.strip().lower() if isinstance(order_type, str) else order_type)
    if order_type not in ("market", "limit"):
        raise ManualOrderError("Order type must be market or limit")

    tif = payload.get("time_in_force")
    tif = "day" if tif is None else (tif.strip().lower() if isinstance(tif, str) else tif)
    if tif not in ("day", "gtc"):
        raise ManualOrderError("Time in force must be day or gtc")

    extended = payload.get("extended_hours", False)
    if extended is None:
        extended = False
    if not isinstance(extended, bool):
        raise ManualOrderError("extended_hours must be true or false")

    qty = _manual_order_decimal(payload.get("qty"), "Shares")
    notional = _manual_order_decimal(payload.get("notional"), "Dollar amount")
    if qty is not None and notional is not None:
        raise ManualOrderError("Enter shares or a dollar amount, not both")
    if qty is None and notional is None:
        raise ManualOrderError("Enter a number of shares or a dollar amount")
    if qty is not None:
        if qty <= 0:
            raise ManualOrderError("Shares must be more than zero")
        if _decimal_places(qty) > _MANUAL_QTY_MAX_DECIMALS:
            raise ManualOrderError(f"Shares can have at most {_MANUAL_QTY_MAX_DECIMALS} decimal places")
    if notional is not None:
        if notional <= 0:
            raise ManualOrderError("The dollar amount must be more than zero")
        if _decimal_places(notional) > 2:
            raise ManualOrderError("The dollar amount can't go past cents")
        if order_type != "market":
            raise ManualOrderError("Dollar amounts work with market orders only")
        if tif != "day":
            raise ManualOrderError("Dollar amounts are day orders only")
    if qty is not None and qty != qty.to_integral_value() and tif != "day":
        raise ManualOrderError("Fractional shares are day orders only")

    limit = _manual_order_decimal(payload.get("limit_price"), "Limit price")
    if order_type == "limit":
        if limit is None or limit <= 0:
            raise ManualOrderError("Enter a limit price above zero")
        if limit >= 1 and _decimal_places(limit) > 2:
            raise ManualOrderError("Limit prices of $1 or more go to the cent")
        if limit < 1 and _decimal_places(limit) > 4:
            raise ManualOrderError("Limit prices under $1 go to 4 decimal places at most")
    elif limit is not None:
        raise ManualOrderError("A market order doesn't take a limit price")

    if extended and (order_type != "limit" or tif != "day"):
        raise ManualOrderError("Extended hours needs a limit order for the day")

    client_order_id = payload.get("client_order_id")
    if client_order_id is None or client_order_id == "":
        client_order_id = f"app-{_uuid.uuid4().hex}"
    elif not isinstance(client_order_id, str) or not _MANUAL_CLIENT_ORDER_ID_RE.match(client_order_id):
        raise ManualOrderError("client_order_id must be up to 48 letters, digits, - or _")

    order = {
        "symbol": symbol,
        "side": side,
        "type": order_type,
        "time_in_force": tif,
        "client_order_id": client_order_id,
    }
    if qty is not None:
        order["qty"] = _decimal_text(qty)
    else:
        order["notional"] = _decimal_text(notional)
    if limit is not None:
        order["limit_price"] = _decimal_text(limit)
    if extended:
        order["extended_hours"] = True
    return order


def _alpaca_trading_target(row: dict) -> tuple[str, dict]:
    """(base URL, auth headers) for one Alpaca brokerage row, for writes.

    The base URL follows the row's paper flag, which is what the review
    screen shows as "Paper" or "Live money"; a stored URL that disagrees with
    that flag is refused rather than trusted.
    """
    from urllib.parse import urlsplit
    from stock_credential_boundary import resolve_alpaca_brokerage_credentials

    brokerage_id = str(row.get("id") or "")
    try:
        creds = resolve_alpaca_brokerage_credentials(row, expected_brokerage_id=brokerage_id)
    except StockCredentialError:
        raise HTTPException(status_code=400, detail="Couldn't read this account's Alpaca keys. Check it on Brokerages")
    host = "paper-api.alpaca.markets" if row.get("alpaca_paper") is True else "api.alpaca.markets"
    stored = row.get("alpaca_base_url")
    if stored:
        parts = urlsplit(str(stored).strip())
        if parts.scheme != "https" or parts.hostname != host or parts.path not in ("", "/"):
            raise HTTPException(
                status_code=400,
                detail="This account's Alpaca address doesn't match its paper or live setting. Check it on Brokerages",
            )
    headers = {"APCA-API-KEY-ID": creds.key, "APCA-API-SECRET-KEY": creds.secret}
    return f"https://{host}", headers


def _alpaca_error_message(res) -> str:
    """Alpaca's own words for a refusal ({"code", "message"}), else the status."""
    try:
        data = res.json()
        if isinstance(data, dict) and str(data.get("message") or "").strip():
            return str(data["message"]).strip()[:300]
    except Exception:
        pass
    text = str(getattr(res, "text", "") or "").strip()
    return text[:300] if text else f"HTTP {res.status_code}"


def _clear_order_book_cache(brokerage_id: str) -> None:
    for key in [k for k in _ORDER_BOOK_CACHE if k and k[0] == str(brokerage_id)]:
        _ORDER_BOOK_CACHE.pop(key, None)


def _manual_order_brokerage(brokerage_id: str) -> dict:
    row = db_store.get("BrokerageAccounts", str(brokerage_id))
    if not row:
        raise HTTPException(status_code=404, detail="Brokerage not found")
    if str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
        raise HTTPException(status_code=400, detail="Trading from the app supports Alpaca accounts only")
    return row


@app.post("/brokerages/{brokerage_id}/orders", response_class=JSONResponse,
          operation_id="brokerage_place_order",
          openapi_extra=mcp_policy("money", target={"brokerage": "brokerage_id"}))
def api_brokerage_place_order(
    brokerage_id: str,
    body: Any = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    """Place the operator's own order on a linked Alpaca account.

    Validated by build_manual_order, sent once to Alpaca's /v2/orders (never
    retried), and answered with the order in the order-book shape.
    """
    import logging
    import requests as _requests

    log = logging.getLogger("uvicorn.error")
    row = _manual_order_brokerage(brokerage_id)
    try:
        order = build_manual_order(body)
    except ManualOrderError as e:
        raise HTTPException(status_code=400, detail=str(e))
    base_url, headers = _alpaca_trading_target(row)

    try:
        res = _requests.post(f"{base_url}/v2/orders", json=order, headers=headers, timeout=15)
    except Exception as e:
        _clear_order_book_cache(brokerage_id)
        log.warning("manual-order: Alpaca unreachable for %s %s brokerage=%s: %s",
                    order["side"], order["symbol"], brokerage_id, type(e).__name__)
        raise HTTPException(status_code=502, detail=_ALPACA_UNREACHABLE)

    if res.status_code >= 500:
        _clear_order_book_cache(brokerage_id)
        log.warning("manual-order: Alpaca %s for %s %s brokerage=%s",
                    res.status_code, order["side"], order["symbol"], brokerage_id)
        raise HTTPException(status_code=502, detail=_ALPACA_UNREACHABLE)
    if res.status_code >= 400:
        message = _alpaca_error_message(res)
        log.info("manual-order: Alpaca refused %s %s brokerage=%s status=%s: %s",
                 order["side"], order["symbol"], brokerage_id, res.status_code, message)
        raise HTTPException(status_code=400, detail=f"Alpaca rejected the order: {message}")

    try:
        placed = normalize_alpaca_orders([res.json()])
    except Exception:
        placed = []
    _clear_order_book_cache(brokerage_id)
    if not placed:
        log.warning("manual-order: Alpaca answered %s without an order for %s %s brokerage=%s",
                    res.status_code, order["side"], order["symbol"], brokerage_id)
        raise HTTPException(status_code=502, detail=_ALPACA_UNREACHABLE)
    log.info("manual-order: %s %s qty=%s notional=%s type=%s brokerage=%s alpaca_order=%s",
             order["side"], order["symbol"], order.get("qty"), order.get("notional"),
             order["type"], brokerage_id, placed[0]["id"])
    return {"brokerage_id": brokerage_id, "order": placed[0]}


@app.delete("/brokerages/{brokerage_id}/orders/{order_id}", response_class=JSONResponse,
            operation_id="brokerage_cancel_order", openapi_extra=mcp_policy("irreversible"))
def api_brokerage_cancel_order(
    brokerage_id: str,
    order_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Cancel one open order on a linked Alpaca account (Alpaca answers 204)."""
    import logging
    import requests as _requests

    log = logging.getLogger("uvicorn.error")
    row = _manual_order_brokerage(brokerage_id)
    if not _ALPACA_ORDER_ID_RE.match(order_id or ""):
        raise HTTPException(status_code=400, detail="That isn't an Alpaca order id")
    base_url, headers = _alpaca_trading_target(row)

    try:
        res = _requests.delete(f"{base_url}/v2/orders/{order_id}", headers=headers, timeout=15)
    except Exception as e:
        _clear_order_book_cache(brokerage_id)
        log.warning("cancel-order: Alpaca unreachable for %s brokerage=%s: %s",
                    order_id, brokerage_id, type(e).__name__)
        raise HTTPException(status_code=502, detail="Couldn't reach Alpaca. The cancel was not confirmed — check Orders")
    _clear_order_book_cache(brokerage_id)
    if res.status_code >= 500:
        log.warning("cancel-order: Alpaca %s for %s brokerage=%s", res.status_code, order_id, brokerage_id)
        raise HTTPException(status_code=502, detail="Couldn't reach Alpaca. The cancel was not confirmed — check Orders")
    if res.status_code >= 400:
        message = _alpaca_error_message(res)
        log.info("cancel-order: Alpaca refused %s brokerage=%s status=%s: %s",
                 order_id, brokerage_id, res.status_code, message)
        raise HTTPException(status_code=400, detail=f"Alpaca couldn't cancel this order: {message}")
    log.info("cancel-order: canceled %s brokerage=%s", order_id, brokerage_id)
    return {"brokerage_id": brokerage_id, "order_id": order_id, "canceled": True}


@app.get("/brokerages/{brokerage_id}/bot-activity", response_class=JSONResponse,
         operation_id="brokerage_bot_activity", openapi_extra=mcp_policy("read"))
def api_brokerage_bot_activity(
    brokerage_id: str,
    symbol: str = "",
    per_page: int = 20,
    page: int = 1,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """The bot's own buy/sell decisions (with reasoning) for a linked brokerage,
    optionally filtered to one symbol — newest first. Read from the
    BotTradeDecisions table that live instances write on each confirmed trade.
    Complements /orders (the fills) with the *why* behind them."""
    try:
        instance_id = _resolve_instance_for_brokerage(conn, brokerage_id)
    except Exception:
        instance_id = None
    return _run(
        action_list_bot_trade_decisions,
        conn, brokerage_id, (symbol or "").strip() or None, page, per_page,
        instance_id,
    )


# Short-TTL cache for brokerage -> instance resolution. A single dashboard load
# fires ~10 per-brokerage read endpoints (positions, nexus-momentum, trends,
# discovered, backfill-queue, …), and each previously re-scanned every instance
# (action_instances + action_get_instance per instance). The link rarely
# changes, so cache the resolution briefly to collapse that to one scan.
_BROKERAGE_INSTANCE_CACHE: dict = {}
_BROKERAGE_INSTANCE_TTL = 60.0  # seconds


def _resolve_instance_for_brokerage(conn, brokerage_id):
    """Id of an instance whose live brokerage == brokerage_id (or None). Same
    resolution used by /orders and /bot-activity, so per-account views line up.
    Cached for _BROKERAGE_INSTANCE_TTL seconds (hits AND misses) to avoid
    re-scanning every instance on each per-brokerage request."""
    import time as _time
    now = _time.monotonic()
    cached = _BROKERAGE_INSTANCE_CACHE.get(brokerage_id)
    if cached is not None and cached[1] > now:
        return cached[0]
    fetch_ok = True
    try:
        res = action_instances(conn)
        inst_list = res.get("instances", []) if isinstance(res, dict) else (res or [])
    except Exception:
        fetch_ok = False
        inst_list = []
    resolved = None
    for inst in (inst_list or []):
        iid = str((inst or {}).get("id") or "")
        if not iid:
            continue
        full = inst
        try:
            full = action_get_instance(conn, iid) or inst
        except Exception:
            pass
        if _widget_brokerage_id(full) == brokerage_id:
            resolved = iid
            break
    # Only cache a definitive result. NEVER cache a transient instances-fetch
    # failure — doing so would wrongly blank out every per-brokerage view
    # (positions, sector, strategy, …) for the whole TTL.
    if fetch_ok:
        _BROKERAGE_INSTANCE_CACHE[brokerage_id] = (resolved, now + _BROKERAGE_INSTANCE_TTL)
    return resolved


@app.get("/brokerages/{brokerage_id}/discovered", response_class=JSONResponse,
         operation_id="brokerage_discovered", openapi_extra=mcp_policy("read"))
def api_brokerage_discovered(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Discover-engine opportunities for the instance behind this account
    (active only, newest first). Empty when no instance is linked."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"stocks": [], "count": 0}
    return _run(action_list_discovered_stocks, conn, iid, "active", True)


@app.get("/brokerages/{brokerage_id}/trends", response_class=JSONResponse,
         operation_id="brokerage_trends", openapi_extra=mcp_policy("read"))
def api_brokerage_trends(brokerage_id: str, status: str = "active", limit: int = 50, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Detected market trends for the instance behind this account. `status` is
    one of active|weakening|ended (default active). Empty when no instance is
    linked. Read-only."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"trends": [], "count": 0}
    res = _run(action_list_trends, conn, iid, status, True)
    trends = (res or {}).get("trends") or []
    n = max(1, min(int(limit or 50), 100))
    trends = trends[:n]
    return {"trends": trends, "count": len(trends)}


# ---------------------------------------------------------------------------
# Kalshi prediction-markets read endpoints (brokerage-scoped, read-only).
# The lean Kalshi instance engine populates kalshi_* tables; these surface them
# to the web Kalshi tab, the dashboard card, and the mobile Kalshi screen. Live
# balance/positions/fills come straight off the Kalshi API; edges/clv/budget
# come from the DB. Every path degrades to an empty shape on error (mirrors the
# nexus endpoints) so the UI never hard-fails.
# ---------------------------------------------------------------------------

def _kalshi_brokerage_row(conn, brokerage_id: str) -> dict:
    row = db_store.get("BrokerageAccounts", str(brokerage_id))
    if not row:
        raise HTTPException(status_code=404, detail=f"Brokerage {brokerage_id!r} not found")
    if str(row.get("brokerage_type") or "").strip().lower() != "kalshi":
        raise HTTPException(status_code=400, detail=f"Brokerage {brokerage_id!r} is not a Kalshi account")
    return row


def _kalshi_client_from_row(row: dict):
    from secret_store import decrypt as _decrypt
    from kalshi.client import KalshiClient
    return KalshiClient(
        key_id=(row.get("kalshi_key_id") or "").strip(),
        private_key_pem=_decrypt(row.get("kalshi_private_key")) or "",
        environment=(row.get("kalshi_environment") or "demo"),
    )


def _kalshi_rows(conn, table: str, brokerage_id: str) -> list:
    try:
        return db_store.run(db_store.filter(table, {"brokerage_id": brokerage_id}))
    except Exception:
        return []  # table may not exist yet / transient outage -> empty


@app.get("/brokerages/{brokerage_id}/kalshi/portfolio", response_class=JSONResponse,
         operation_id="kalshi_portfolio", openapi_extra=mcp_policy("read"))
def api_kalshi_portfolio(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Account value + equity curve for a Kalshi brokerage. Live balance + DB
    snapshot series. Read-only."""
    from kalshi.api_payloads import portfolio_payload
    row = _kalshi_brokerage_row(conn, brokerage_id)
    value_cents = cash_cents = 0
    try:
        bal = _kalshi_client_from_row(row).get_balance()
        value_cents, cash_cents = bal.portfolio_value_cents, bal.cash_cents
    except Exception:
        pass
    snaps = sorted(_kalshi_rows(conn, "kalshi_portfolio_snapshots", brokerage_id), key=lambda s: s.get("ts", ""))
    # Baseline for a true "day change": value of the latest snapshot at or
    # before 24h ago (falls back to the window delta inside portfolio_payload
    # when there's no older snapshot).
    import datetime as _dt
    cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=24)).isoformat()
    prev_value_cents = None
    for s in snaps:
        if s.get("ts", "") <= cutoff:
            prev_value_cents = int(s.get("value_cents", 0)) + int(s.get("cash_cents", 0))
    # Headline PORTFOLIO VALUE = TOTAL equity (positions + cash), matching the curve.
    return portfolio_payload(snaps, value_cents=value_cents + cash_cents, cash_cents=cash_cents,
                             prev_value_cents=prev_value_cents,
                             show_paper=_kalshi_brokerage_show_paper(conn, brokerage_id))


@app.get("/brokerages/{brokerage_id}/kalshi/positions", response_class=JSONResponse,
         operation_id="kalshi_positions", openapi_extra=mcp_policy("read"))
def api_kalshi_positions(brokerage_id: str, request: Request, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi account's open positions with cost, value, odds and readable match names."""
    from kalshi.api_payloads import positions_payload
    from kalshi.data.ticker_names import parse_market_ticker
    row = _kalshi_brokerage_row(conn, brokerage_id)
    try:
        positions = [p.__dict__ for p in _kalshi_client_from_row(row).get_positions()]
    except Exception:
        positions = _kalshi_rows(conn, "kalshi_positions", brokerage_id)
    # Readable names + crests: prefer the names/logos the engine stamped on decision
    # rows (any league/club); fall back to the ticker parser (national-team flags).
    names = {}
    try:
        for r in db_store.run(db_store.filter(
                "kalshi_decisions", {"brokerage_id": str(brokerage_id)})):
            mt = r.get("market_ticker")
            if mt and (r.get("home") or r.get("away")):
                pk = parse_market_ticker(mt, r.get("side"))
                names[mt] = {"match": f"{r.get('home')} vs {r.get('away')}",
                             "pick_label": pk["pick_label"],
                             "pick_logo": (r.get("home_logo") if pk["pick"] == "home" else r.get("away_logo")) or pk.get("pick_flag", "")}
    except Exception:
        pass

    def _pinfo(mt):
        if mt in names:
            return names[mt]
        p = parse_market_ticker(mt or "")
        return {"match": p["match"], "pick_label": p["pick_label"], "pick_logo": p["pick_flag"]}

    return _proxy_logos(positions_payload(positions, info_fn=_pinfo), _public_base_url(request))


@app.get("/brokerages/{brokerage_id}/kalshi/edges", response_class=JSONResponse,
         operation_id="kalshi_edges", openapi_extra=mcp_policy("read"))
def api_kalshi_edges(brokerage_id: str, limit: int = 10, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi account's top mispriced contracts (Edge Radar), strongest edge first."""
    from kalshi.api_payloads import edges_payload
    _kalshi_brokerage_row(conn, brokerage_id)
    return edges_payload(_kalshi_rows(conn, "kalshi_edges", brokerage_id), limit=max(1, min(int(limit or 10), 50)))


@app.get("/brokerages/{brokerage_id}/kalshi/clv", response_class=JSONResponse,
         operation_id="kalshi_clv", openapi_extra=mcp_policy("read"))
def api_kalshi_clv(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi account's closing-line value, overall and per league."""
    from kalshi.api_payloads import clv_payload
    _kalshi_brokerage_row(conn, brokerage_id)
    return clv_payload(_kalshi_rows(conn, "kalshi_clv_log", brokerage_id))


@app.get("/brokerages/{brokerage_id}/kalshi/settlement", response_class=JSONResponse,
         operation_id="kalshi_settlement", openapi_extra=mcp_policy("read"))
def api_kalshi_settlement(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi account's open positions with cost basis and max settlement payout."""
    from kalshi.api_payloads import positions_payload
    row = _kalshi_brokerage_row(conn, brokerage_id)
    try:
        positions = [p.__dict__ for p in _kalshi_client_from_row(row).get_positions()]
    except Exception:
        positions = _kalshi_rows(conn, "kalshi_positions", brokerage_id)
    return positions_payload(positions)


@app.get("/brokerages/{brokerage_id}/kalshi/fills", response_class=JSONResponse,
         operation_id="kalshi_fills", openapi_extra=mcp_policy("read"))
def api_kalshi_fills(brokerage_id: str, limit: int = 50, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi account's recent fills from the live API (up to 200; empty on error)."""
    row = _kalshi_brokerage_row(conn, brokerage_id)
    try:
        fills = [f.__dict__ for f in _kalshi_client_from_row(row).get_fills(limit=max(1, min(int(limit or 50), 200)))]
    except Exception:
        fills = []
    return {"fills": fills, "count": len(fills)}


@app.get("/brokerages/{brokerage_id}/kalshi/scan-budget", response_class=JSONResponse,
         operation_id="kalshi_scan_budget", openapi_extra=mcp_policy("read"))
def api_kalshi_scan_budget(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return this month's Kalshi fixture-scan budget: used, limit, remaining and fixtures per day."""
    import datetime, calendar
    from kalshi.api_payloads import scan_budget_payload
    from kalshi.db import scan_budget_window
    _kalshi_brokerage_row(conn, brokerage_id)
    now = datetime.datetime.now(datetime.timezone.utc)
    window = scan_budget_window(now.isoformat())
    used = 0
    try:
        r0 = db_store.get("kalshi_scan_budget", window)
        used = int((r0 or {}).get("used", 0))
    except Exception:
        pass
    days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    return scan_budget_payload(used, days_left_in_month=days_left)


@app.get("/brokerages/{brokerage_id}/kalshi/instances/{instance_id}/model", response_class=JSONResponse,
         operation_id="kalshi_instance_model", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_model(brokerage_id: str, instance_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Champion calibrator for an instance (self-improving training loop): method,
    sample count, held-out raw-vs-calibrated log-loss/Brier, and reliability points
    (predicted vs actual). {champion: null} until the loop produces one."""
    _kalshi_brokerage_row(conn, brokerage_id)
    # Cross-instance guard: the path instance_id must belong to this brokerage, else
    # any authenticated user could read another instance's calibrator metrics.
    try:
        _inst = db_store.get("Instances", instance_id) or {}
    except Exception:
        _inst = {}
    if _inst.get("kind") != "kalshi" or _inst.get("brokerage_id") != brokerage_id:
        return {"champion": None, "model": None}
    from kalshi.db import get_champion
    champ = get_champion(conn, instance_id, "calibrator")
    model = get_champion(conn, instance_id, "model")   # SP2: physical/learned/ensemble
    model_out = None
    if model:
        model_out = {"champion": model.get("champion"), "ranked": model.get("ranked", []),
                     "metrics": model.get("metrics", {}), "n_train": model.get("n_train"),
                     "n_test": model.get("n_test"), "created_at": model.get("created_at")}
    calib = None
    if champ:
        calib = {"id": champ.get("id"), "method": champ.get("method"),
                 "n_samples": champ.get("n_samples"), "created_at": champ.get("created_at"),
                 "metrics": champ.get("metrics", {}), "reliability": champ.get("reliability", [])}
    return {"champion": calib, "model": model_out}


@app.post("/brokerages/{brokerage_id}/kalshi/kill", response_class=JSONResponse,
          operation_id="kalshi_kill", openapi_extra=mcp_policy("money", target={"brokerage": "brokerage_id"}))
def api_kalshi_kill(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """KILL: stop the instance bound to this Kalshi account and cancel its
    resting orders. Scoped to the linked instance (fail-safe). If no instance is
    linked, cancel resting orders on THIS account only — never touch others."""
    row = _kalshi_brokerage_row(conn, brokerage_id)
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if iid:
        from live_kill_switch import halt_live_trading
        summary = halt_live_trading(reason="manual kalshi kill (UI)", cancel_open_orders=True, instance_id=iid)
        return {"ok": True, "summary": summary}
    # No linked instance: cancel resting orders on this Kalshi account only.
    try:
        canceled = _kalshi_client_from_row(row).cancel_all_open_orders()
        return {"ok": True, "summary": {"orders_canceled": canceled, "instances_halted": 0, "scope": brokerage_id}}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# --- Kalshi instances (a Kalshi bot = an Instances row kind='kalshi') ---

class CreateKalshiInstanceBody(BaseModel):
    name: str = Field(..., min_length=1)
    leagues: Optional[list[str]] = None
    edge_threshold: Optional[float] = 0.04
    kelly_fraction: Optional[float] = 0.125
    max_contracts_per_market: Optional[int] = 50
    max_open_exposure_frac: Optional[float] = 0.15
    per_league_cap_frac: Optional[float] = 0.25
    # Price band + draw gate (favorite-longshot guard) — operator-tunable.
    min_price_cents: Optional[int] = 15
    max_price_cents: Optional[int] = 90
    draw_min_edge: Optional[float] = 0.10
    # Model-only guardrails (validated tuning). None on no_sharp -> tier default.
    no_sharp_edge_threshold: Optional[float] = None   # bigger edge bar when no sharp line
    market_shrink: Optional[float] = 0.4              # shrink model toward de-vig'd market when no sharp
    one_bet_per_fixture: Optional[bool] = True        # never hold >1 side of a match
    # Order-size RANGE ($/trade): bot sizes within [min,max] by edge conviction.
    # None (omitted) -> the tier's suggested range; an explicit 0 stays auto (Kelly).
    order_size_min_dollars: Optional[float] = None
    order_size_max_dollars: Optional[float] = None
    daily_loss_cap_dollars: Optional[float] = 0
    bankroll_dollars: Optional[float] = 0
    poll_seconds: Optional[int] = 60
    bankroll_usage_pct: Optional[int] = 50
    tier: Optional[str] = "medium"
    model: Optional[str] = None          # LLM model id for the analyst panel
    # Live in-match monitoring (two-way in-play; Kalshi-price-only). Defaults OFF —
    # only the pregame strategy is backtest-validated; in-play is opt-in.
    live_monitoring: Optional[bool] = False
    live_poll_seconds: Optional[int] = 30
    inplay_exposure_frac: Optional[float] = 0.15
    max_adds_per_match: Optional[int] = 2
    no_add_after_min: Optional[float] = 75.0
    stop_loss_frac: Optional[float] = 0.35
    # Sharp-odds anchor (fair value from de-vig'd bookmaker odds; edge vs Kalshi).
    odds_api_key: Optional[str] = None        # The-Odds-API key — LIVE sharp odds
    oddspapi_api_key: Optional[str] = None    # OddsPapi key — backtest historical odds
    sharp_weight: Optional[float] = 0.85
    devig_method: Optional[str] = "power"
    odds_refresh_secs: Optional[int] = 3600
    odds_regions: Optional[str] = "eu,uk,us"
    # HARD dry-run: read real prices, place NO real orders. None = safe default
    # (paper for a live brokerage, off for demo). Set False on a live account to
    # place REAL orders.
    paper_mode: Optional[bool] = None


class UpdateKalshiInstanceBody(CreateKalshiInstanceBody):
    """Same fields as create; edits an existing instance's name + kalshi_config."""
    pass


@app.get("/brokerages/{brokerage_id}/kalshi/instances", response_class=JSONResponse,
         operation_id="kalshi_list_instances", openapi_extra=mcp_policy("read"))
def api_kalshi_list_instances(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Kalshi bots bound to this brokerage (kind='kalshi'). Powers the Kalshi
    tab's instance-awareness: no rows -> prompt to create one."""
    _kalshi_brokerage_row(conn, brokerage_id)
    try:
        rows = db_store.run(db_store.filter(
            "Instances", {"brokerage_id": brokerage_id, "kind": "kalshi"}))
    except Exception:
        rows = []
    out = [
        {
            "id": r0.get("id"),
            "name": r0.get("name"),
            "running": bool(r0.get("runCommand", False)),
            "live_enabled": bool((r0.get("kalshi_config") or {}).get("live_enabled", False)),
            "config": _kalshi_config_for(current_user, r0.get("kalshi_config") or {}),
        }
        for r0 in rows
    ]
    return {"instances": out, "count": len(out)}


@app.post("/brokerages/{brokerage_id}/kalshi/instances", response_class=JSONResponse,
          operation_id="kalshi_create_instance",
          openapi_extra=mcp_policy("money", target={"brokerage": "brokerage_id"}))
def api_kalshi_create_instance(brokerage_id: str, body: CreateKalshiInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Create a Kalshi trading instance bound to this brokerage. live execution
    is ON at creation when the brokerage is a LIVE account (user choice)."""
    row = _kalshi_brokerage_row(conn, brokerage_id)
    import uuid as _uuid
    from kalshi.instance_config import normalize_config, build_kalshi_instance_doc
    from kalshi.db import ensure_tables as _ensure_kalshi_tables

    live = (row.get("kalshi_environment") or "demo") == "live"
    raw = body.model_dump()
    # SAFETY: a LIVE (funded) brokerage defaults to PAPER mode (dry-run, no real
    # orders). Real execution requires explicitly setting paper_mode=False.
    paper = bool(raw.get("paper_mode")) if raw.get("paper_mode") is not None else live
    live_enabled = live and not paper
    config = normalize_config({**raw, "paper_mode": paper}, live_enabled=live_enabled)
    iid = str(_uuid.uuid4())
    doc = build_kalshi_instance_doc(iid, brokerage_id=brokerage_id, name=body.name.strip(), config=config)
    db_store.insert("Instances", doc, conflict="replace")
    try:
        _ensure_kalshi_tables(conn)
    except Exception:
        pass
    return {"ok": True, "id": iid, "name": doc["name"], "live_enabled": live_enabled, "paper_mode": paper, "running": False}


@app.patch("/instances/{instance_id}/kalshi/config", response_class=JSONResponse,
           operation_id="kalshi_update_instance",
           openapi_extra=mcp_policy("money", target={"instance": "instance_id"}))
def api_kalshi_update_instance(instance_id: str, body: UpdateKalshiInstanceBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Edit a Kalshi instance's name + config (risk tier, leagues, caps, model).
    live_enabled is re-derived from the linked brokerage's environment."""
    from kalshi.instance_config import normalize_config
    row = _kalshi_instance_row(conn, instance_id)
    bid = row.get("brokerage_id")
    live = False
    bk = {}
    try:
        bk = db_store.get("BrokerageAccounts", bid) or {}
        live = (bk.get("kalshi_environment") or "demo") == "live"
    except Exception:
        pass
    raw = body.model_dump()
    prev = (row.get("kalshi_config") or {})
    # paper_mode is the settings toggle: when None keep the instance's current setting
    # (live brokerages default to paper). Turning it OFF on a live brokerage enables
    # REAL orders (live_enabled True); ON keeps it dry-run.
    paper = bool(raw.get("paper_mode")) if raw.get("paper_mode") is not None else bool(prev.get("paper_mode", live))
    live_enabled = live and not paper
    config = normalize_config({**raw, "paper_mode": paper}, live_enabled=live_enabled)
    # The MCP principal is shown these keys as "[redacted]" (_kalshi_config_for):
    # neither that text nor a field it left out replaces the stored key.
    if current_user.get("via") == "mcp":
        for _key in ("odds_api_key", "oddspapi_api_key"):
            if config.get(_key) in ("", "[redacted]"):
                config[_key] = str(prev.get(_key) or "")
    # SAFETY: turning real money OFF (live→paper) must not leave resting REAL orders that
    # could still fill after the switch. Cancel them (best-effort) before persisting the
    # flip; the engine restart (server.py, triggered by this config write) then re-boots
    # in paper mode. Open real POSITIONS are left on the broker (never auto-sold).
    from kalshi.mode import is_real_mode
    _env = "live" if live else "demo"
    canceled_orders = 0
    if (is_real_mode(_env, bool(prev.get("live_enabled")), bool(prev.get("paper_mode")))
            and not is_real_mode(_env, live_enabled, paper)):
        try:
            canceled_orders = int(_kalshi_client_from_row(bk).cancel_all_open_orders() or 0)
        except Exception:
            canceled_orders = 0
    db_store.update("Instances", str(instance_id),
                    {"name": body.name.strip(), "kalshi_config": config})
    return {"ok": True, "id": instance_id, "name": body.name.strip(),
            "config": _kalshi_config_for(current_user, config), "canceled_orders": canceled_orders}


# --- Kalshi backtests -----------------------------------------------------

@app.post("/brokerages/{brokerage_id}/kalshi/backtests", response_class=JSONResponse,
          operation_id="kalshi_create_backtest", openapi_extra=mcp_policy("write", cost=True))
def api_kalshi_create_backtest(brokerage_id: str, body: KalshiBacktestBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Enqueue a Kalshi soccer backtest over the chosen leagues/date range with
    the given tuning config. A background worker picks up the pending row."""
    _kalshi_brokerage_row(conn, brokerage_id)
    import uuid as _uuid, datetime as _dt
    from kalshi import db as kdb
    try:
        kdb.ensure_tables(conn)
    except Exception:
        pass
    # Merge the tuning knobs with leagues/date-range/bankroll into one config the
    # replay reads via kalshi.backtest.config_from_body.
    cfg = dict(body.config or {})
    cfg["leagues"] = list(body.leagues or [])
    cfg["start_date"] = body.start_date
    cfg["end_date"] = body.end_date
    if body.bankroll_cents:
        cfg["bankroll_cents"] = int(body.bankroll_cents)
    if body.bankroll_dollars is not None:
        cfg["bankroll_dollars"] = float(body.bankroll_dollars)
    # Inherit odds keys (sharp line) from the linked instance's config if given.
    via_mcp = current_user.get("via") == "mcp"
    if body.instance_id:
        try:
            inst = _kalshi_instance_row(conn, body.instance_id)
            icfg = inst.get("kalshi_config") or {}
            for k in ("oddspapi_api_key", "odds_api_key"):
                # The MCP principal is shown these keys as "[redacted]" (_kalshi_config_for).
                if via_mcp and cfg.get(k) == "[redacted]":
                    cfg.pop(k)
                if not cfg.get(k) and icfg.get(k):
                    cfg[k] = icfg.get(k)
            # Persist a newly-entered OddsPapi key onto the instance so it's saved
            # once and prefilled on subsequent backtests (deep-merged into config).
            # Not for the MCP principal: the instance may be a live bot, whose
            # engine falls back to this key for live odds, and this route runs
            # unapproved.
            new_key = cfg.get("oddspapi_api_key")
            if not via_mcp and new_key and new_key != icfg.get("oddspapi_api_key"):
                db_store.update("Instances", str(body.instance_id),
                                {"kalshi_config": {"oddspapi_api_key": new_key}})
        except Exception:
            pass
    jid = str(_uuid.uuid4())
    doc = kdb.backtest_job_doc(
        id=jid, brokerage_id=brokerage_id, instance_id=body.instance_id,
        name=(body.name or "").strip(), config=cfg, leagues=list(body.leagues or []),
        start_date=body.start_date, end_date=body.end_date,
        bankroll_cents=int(cfg.get("bankroll_cents", 0) or 0),
        created_at=_dt.datetime.utcnow().isoformat() + "Z",
    )
    kdb.create_backtest_job(conn, doc)
    return {"ok": True, "id": jid}


@app.get("/brokerages/{brokerage_id}/kalshi/backtests", response_class=JSONResponse,
         operation_id="kalshi_list_backtests", openapi_extra=mcp_policy("read"))
def api_kalshi_list_backtests(brokerage_id: str, limit: int = 100, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return the Kalshi backtests run for this brokerage, up to 500."""
    _kalshi_brokerage_row(conn, brokerage_id)
    from kalshi import db as kdb
    rows = kdb.list_backtests(conn, brokerage_id, limit=max(1, min(int(limit or 100), 500)))
    # A job's config carries the odds-provider keys it inherited from its
    # instance: the MCP principal gets them withheld, as on .../kalshi/detail.
    if current_user.get("via") == "mcp":
        rows = [{**r, "config": _kalshi_config_for(current_user, r.get("config") or {})} for r in rows]
    return {"backtests": rows}


@app.get("/kalshi/backtests/{backtest_id}/status", response_class=JSONResponse,
         operation_id="kalshi_backtest_status", openapi_extra=mcp_policy("read"))
def api_kalshi_backtest_status(backtest_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return a Kalshi backtest's status, progress, summary, error, leagues and date range."""
    from kalshi import db as kdb
    row = kdb.get_backtest(conn, backtest_id)
    if not row:
        raise HTTPException(status_code=404, detail="backtest not found")
    return {
        "id": backtest_id, "name": row.get("name"), "status": row.get("status"),
        "progress": row.get("progress"), "summary": row.get("summary") or {},
        "error": row.get("error"), "leagues": row.get("leagues"),
        "start_date": row.get("start_date"), "end_date": row.get("end_date"),
        "created_at": row.get("created_at"),
    }


@app.get("/kalshi/backtests/{backtest_id}/results", response_class=JSONResponse,
         operation_id="kalshi_backtest_results", openapi_extra=mcp_policy("read"))
def api_kalshi_backtest_results(backtest_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Return a Kalshi backtest's status, summary, timings and its stored result."""
    from kalshi import db as kdb
    row = kdb.get_backtest(conn, backtest_id)
    if not row:
        raise HTTPException(status_code=404, detail="backtest not found")
    return {"status": row.get("status"), "summary": row.get("summary") or {},
            "error": row.get("error"), "progress": row.get("progress"),
            "created_at": row.get("created_at"), "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"),
            "result": kdb.get_backtest_result(conn, backtest_id)}


@app.post("/kalshi/backtests/{backtest_id}/stop", response_class=JSONResponse,
          operation_id="kalshi_backtest_stop", openapi_extra=mcp_policy("write"))
def api_kalshi_backtest_stop(backtest_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Stop a Kalshi backtest by clearing its run flag."""
    from kalshi import db as kdb
    if not kdb.get_backtest(conn, backtest_id):
        raise HTTPException(status_code=404, detail="backtest not found")
    kdb.set_backtest_run(conn, backtest_id, False)
    return {"ok": True, "id": backtest_id}


@app.delete("/kalshi/backtests/{backtest_id}", response_class=JSONResponse,
            operation_id="kalshi_backtest_delete", openapi_extra=mcp_policy("irreversible"))
def api_kalshi_backtest_delete(backtest_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Delete a Kalshi backtest and its stored results. Irreversible."""
    from kalshi import db as kdb
    kdb.delete_backtest(conn, backtest_id)
    return {"ok": True, "id": backtest_id}


@app.on_event("startup")
def _startup_kalshi_backtest_worker():
    """Start the in-process Kalshi backtest worker (drains pending rows + watches
    the changefeed). Never blocks API startup."""
    import logging as _logging
    _wlog = _logging.getLogger("uvicorn.error")
    try:
        from kalshi.backtest_worker import start_worker

        # R27: the changefeed runner's get_conn is pool.listen_connection.
        start_worker(db_pool.listen_connection)
    except Exception:
        _wlog.exception("kalshi backtest worker failed to start")


def _kalshi_config_for(current_user: dict, cfg: dict) -> dict:
    """An instance's kalshi_config as this caller may see it. The operator's
    own session gets it whole (the edit form prefills from it); the MCP
    principal gets the odds-provider keys withheld."""
    if not isinstance(current_user, dict) or current_user.get("via") != "mcp":
        return cfg
    return {k: ("[redacted]" if v and str(k).lower().endswith("api_key") else v) for k, v in cfg.items()}


def _kalshi_instance_row(conn, instance_id: str) -> dict:
    row = db_store.get("Instances", str(instance_id))
    if not row or row.get("kind") != "kalshi":
        raise HTTPException(status_code=404, detail=f"Kalshi instance {instance_id!r} not found")
    return row


def _kalshi_show_paper(conn, instance_row: dict) -> bool:
    """Whether this instance should surface PAPER (MOCK) data — i.e. it is NOT placing
    real orders (mirrors the engine's `dry` state). A live account with the gate on is
    the only real-money state that hides paper; paper_mode and demo both show it. Paper
    rows are never deleted — this only decides which mode's data the read surfaces."""
    from kalshi.mode import is_real_mode
    cfg = instance_row.get("kalshi_config") or {}
    env = "demo"
    try:
        bk = db_store.get("BrokerageAccounts", instance_row.get("brokerage_id")) or {}
        env = bk.get("kalshi_environment") or "demo"
    except Exception:
        pass
    return not is_real_mode(env, bool(cfg.get("live_enabled")), bool(cfg.get("paper_mode")))


def _kalshi_brokerage_show_paper(conn, brokerage_id: str) -> bool:
    """Whether a brokerage's portfolio chart should show PAPER P&L — False if ANY of its
    kalshi instances is placing REAL orders, so a real-money account never surfaces
    leftover paper snapshots (the MOCK P&L card). Mirrors per-instance _kalshi_show_paper."""
    from kalshi.mode import is_real_mode
    env = "demo"
    try:
        bk = db_store.get("BrokerageAccounts", brokerage_id) or {}
        env = bk.get("kalshi_environment") or "demo"
    except Exception:
        pass
    try:
        insts = db_store.run(db_store.filter(
            "Instances", {"brokerage_id": str(brokerage_id), "kind": "kalshi"}))
    except Exception:
        insts = []
    for i in insts:
        cfg = i.get("kalshi_config") or {}
        if is_real_mode(env, bool(cfg.get("live_enabled")), bool(cfg.get("paper_mode"))):
            return False
    return True


@app.get("/instances/{instance_id}/kalshi/detail", response_class=JSONResponse,
         operation_id="kalshi_instance_detail", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_detail(instance_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Kalshi instance summary: config, run state, linked brokerage env."""
    row = _kalshi_instance_row(conn, instance_id)
    bid = row.get("brokerage_id")
    env = "demo"
    try:
        bk = db_store.get("BrokerageAccounts", bid) or {}
        env = bk.get("kalshi_environment") or "demo"
    except Exception:
        pass
    from kalshi.mode import is_real_mode
    cfg = row.get("kalshi_config") or {}
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "running": bool(row.get("runCommand", False)),
        "brokerage_id": bid,
        "environment": env,
        "config": _kalshi_config_for(current_user, cfg),
        # Authoritative paper-vs-real discriminator (mirrors the engine's dry state and
        # the API's data scoping) so web/mobile gate paper UI on the SAME signal the
        # API filters data by — no client-side re-derivation to drift out of sync.
        "show_paper": not is_real_mode(env, bool(cfg.get("live_enabled")), bool(cfg.get("paper_mode"))),
    }


@app.get("/instances/{instance_id}/kalshi/decisions", response_class=JSONResponse,
         operation_id="kalshi_instance_decisions", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_decisions(instance_id: str, request: Request, limit: int = 100, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The LLM-reasoned decision log for this instance (newest first), enriched
    with readable team names + crests (league-agnostic)."""
    from kalshi.decisions import summarize_decisions
    from kalshi.mode import scope_decisions
    from kalshi.data.ticker_names import parse_market_ticker
    row = _kalshi_instance_row(conn, instance_id)
    rows = []
    try:
        rows = db_store.run(db_store.filter(
            "kalshi_decisions", {"instance_id": str(instance_id)}))
    except Exception:
        rows = []
    # Scope to the ACTIVE mode: a real-money instance never surfaces paper rows (and a
    # paper/demo instance never surfaces real rows). Paper rows stay in the DB — they're
    # just filtered out of this view, so the board, summary counts, and the paper block
    # (all derived from `rows`) reflect only the current mode.
    show_paper = _kalshi_show_paper(conn, row)
    rows = scope_decisions(rows, show_paper)
    rows.sort(key=lambda d: d.get("ts", ""), reverse=True)
    n = max(1, min(int(limit or 100), 500))
    out = rows[:n]
    for r in out:
        pk = parse_market_ticker(r.get("market_ticker", ""), r.get("side"))
        r["match"] = (f"{r.get('home')} vs {r.get('away')}" if (r.get("home") or r.get("away")) else pk["match"])
        r["pick_label"] = pk["pick_label"]
        # Crest with a country-flag fallback (flagcdn by code) so EVERY row shows an
        # image — incl. games ESPN doesn't list yet and draws (no single team -> use
        # whichever crest/flag is available).
        if pk["pick"] == "home":
            r["pick_logo"] = r.get("home_logo") or pk.get("home_flag", "")
        elif pk["pick"] == "away":
            r["pick_logo"] = r.get("away_logo") or pk.get("away_flag", "")
        else:
            r["pick_logo"] = (r.get("home_logo") or r.get("away_logo")
                              or pk.get("home_flag", "") or pk.get("away_flag", ""))
    # Paper (MOCK) summary: would-be trades + the hypothetical realized P&L, so the
    # UI can show "what your profit would have been" while live_enabled stays off.
    _open_paper = [r for r in rows if r.get("paper") and r.get("decision") == "placed" and r.get("outcome") is None]
    paper = {
        "trades": sum(1 for r in rows if r.get("paper") and r.get("decision") == "placed"),
        "graded": sum(1 for r in rows if r.get("paper") and r.get("realized_pnl_cents") is not None),
        "realized_pnl_cents": sum(int(r.get("realized_pnl_cents") or 0) for r in rows if r.get("paper")),
        # live mark-to-market on still-open paper positions (engine-stamped each tick).
        "open_positions": len(_open_paper),
        "unrealized_pnl_cents": sum(int(r.get("unrealized_pnl_cents") or 0) for r in _open_paper),
    }
    # Per-side edge sparkline series (instance|market_ticker -> [{ts, edge}, ...]).
    hist_by_ticker: dict = {}
    try:
        for h in db_store.run(db_store.filter(
                "kalshi_edge_history", {"instance_id": str(instance_id)})):
            hist_by_ticker[h.get("market_ticker")] = h.get("history") or []
    except Exception:
        hist_by_ticker = {}
    for r in out:
        r["edge_history"] = hist_by_ticker.get(r.get("market_ticker"), [])
    return _proxy_logos({"decisions": out, "summary": summarize_decisions(rows),
                         "paper": paper, "count": len(rows)}, _public_base_url(request))


_IMG_PROXY_HOSTS = ("flagcdn.com", "a.espncdn.com", "a1.espncdn.com", "a2.espncdn.com",
                    "a3.espncdn.com", "a4.espncdn.com", "secure.espncdn.com")


_IMG_PROXY_MAX_BYTES = 5 * 1024 * 1024  # 5 MB cap — these are tiny crests/flags


@app.get("/kalshi/img", operation_id="kalshi_img_proxy", openapi_extra=mcp_policy("never"))
def api_kalshi_img_proxy(u: str):
    """Server-side image proxy for team crests/flags so the CLIENT never hits an
    external host directly — everything routes through IntelliStock (works abroad,
    one origin). Restricted to an allowlist of image CDNs.

    Deliberately UNAUTHENTICATED: <img>/Image.network can't attach the JWT. Safe
    because it is hardened against being an open proxy / SSRF / abuse relay:
      - host allowlist (parsed .hostname, not substring),
      - redirects DISABLED + re-validated (a CDN 3xx can't escape the allowlist),
      - response forced to image/* (no HTML/SVG served from our origin),
      - hard size cap (no OOM relay)."""
    from urllib.parse import urlparse
    try:
        p = urlparse(u or "")
        if p.scheme not in ("http", "https") or p.hostname not in _IMG_PROXY_HOSTS:
            raise HTTPException(status_code=400, detail="host not allowed")
        import requests as _rq
        # allow_redirects=False: the allowlist only vetted THIS url; following a
        # 3xx (which the CDN controls) could land on 169.254.169.254 / a LAN host.
        r = _rq.get(u, timeout=8, stream=True, allow_redirects=False,
                    headers={"User-Agent": "IntelliStock/1.0"})
        if r.status_code in (301, 302, 303, 307, 308):
            raise HTTPException(status_code=502, detail="image fetch failed")
        r.raise_for_status()
        # Only ever serve an image — never text/html or svg (active content) from
        # our own origin (would be stored XSS + a poisoned shared cache).
        ct = r.headers.get("Content-Type", "image/png").split(";")[0].strip().lower()
        if not ct.startswith("image/") or ct == "image/svg+xml":
            raise HTTPException(status_code=502, detail="not an image")
        body = r.raw.read(_IMG_PROXY_MAX_BYTES + 1, decode_content=True)
        if len(body) > _IMG_PROXY_MAX_BYTES:
            raise HTTPException(status_code=502, detail="image too large")
        return Response(content=body, media_type=ct,
                        headers={"Cache-Control": "public, max-age=86400",
                                 "X-Content-Type-Options": "nosniff"})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="image fetch failed")


def _public_base_url(request: Request) -> str:
    """request.base_url, but honoring the reverse proxy's X-Forwarded-Proto so the
    rewritten image URLs come back as https:// (uvicorn behind TLS-terminating
    nginx otherwise reports http://, and an https/iOS-ATS client mixed-content
    blocks every logo). Ends with '/'."""
    base = str(request.base_url)
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if proto == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    return base


def _proxy_logos(obj, base_url: str):
    """Rewrite crest/flag URL fields to route through /kalshi/img (so the client
    loads them from IntelliStock, not the CDN). Mutates dicts in place, recursing
    into lists/dicts. base_url is _public_base_url(request) (ends with '/')."""
    from urllib.parse import quote
    keys = ("pick_logo", "home_logo", "away_logo")
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            # Skip already-proxied URLs so a re-serve can't double-wrap (which would
            # point the proxy at its own host -> not in the allowlist -> 400).
            if (k in keys and isinstance(v, str) and v.startswith("http")
                    and "/kalshi/img?u=" not in v):
                obj[k] = f"{base_url}kalshi/img?u={quote(v, safe='')}"
            else:
                _proxy_logos(v, base_url)
    elif isinstance(obj, list):
        for it in obj:
            _proxy_logos(it, base_url)
    return obj


@app.get("/instances/{instance_id}/kalshi/live", response_class=JSONResponse,
         operation_id="kalshi_instance_live", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_live(instance_id: str, request: Request, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Live in-match cards for this instance — current score (when matchable),
    market-implied probabilities, the latest detected event, a news snippet, and the
    monitor's recent in-play decisions. Empty when no matches are live."""
    _kalshi_instance_row(conn, instance_id)
    rows = []
    try:
        rows = db_store.run(db_store.filter(
            "kalshi_live", {"instance_id": str(instance_id)}))
    except Exception:
        rows = []
    rows.sort(key=lambda d: d.get("updated_at", ""), reverse=True)
    # Refresh score/clock/flags from ESPN at read time so the live card stays live
    # (every poll) regardless of the engine tick cadence or whether it's running.
    try:
        board = _espn_live_board()
        if board:
            from kalshi.live import scoreboard as _sb
            fresh = []
            for r in rows:
                sc = _sb.match_score(board, r.get("home", ""), r.get("away", ""))
                if sc:
                    # Only a match ESPN says is actually in-play stays. "post" (ended)
                    # AND "pre" (scheduled, hasn't kicked off) are both dropped — a
                    # future game on today's date is NOT live.
                    if (sc.get("state") or "") in ("post", "pre"):
                        continue
                    r["score"] = {"home": sc.get("home_score"), "away": sc.get("away_score"),
                                  "clock": sc.get("clock"), "detail": sc.get("detail"),
                                  "state": sc.get("state")}
                    if sc.get("home_logo"):
                        r["home_logo"] = sc["home_logo"]
                    if sc.get("away_logo"):
                        r["away_logo"] = sc["away_logo"]
                fresh.append(r)
            rows = fresh
    except Exception:
        pass
    return _proxy_logos({"matches": rows, "count": len(rows)}, _public_base_url(request))


_ESPN_BOARD_CACHE = {"ts": 0.0, "board": []}


def _espn_live_board():
    """Process-wide ESPN scoreboard cache (~15s) so live-card reads stay fresh
    without hammering ESPN per request. Uses the full DEFAULT_SCOREBOARD_LEAGUES
    list so all active competitions are reflected, not just the World Cup."""
    import time as _t
    now = _t.time()
    if now - _ESPN_BOARD_CACHE["ts"] > 15:
        try:
            from kalshi.live import scoreboard as _sb
            _ESPN_BOARD_CACHE["board"] = _sb.fetch_scoreboard(_sb.DEFAULT_SCOREBOARD_LEAGUES)
        except Exception:
            pass
        _ESPN_BOARD_CACHE["ts"] = now
    return _ESPN_BOARD_CACHE["board"]


@app.get("/instances/{instance_id}/kalshi/orders", response_class=JSONResponse,
         operation_id="kalshi_instance_orders", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_orders(instance_id: str, request: Request, limit: int = 50, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Orders for this instance — placed/pending (from the decision log) + filled
    (from the broker). Drives the pending/past-orders cards."""
    from kalshi.data.ticker_names import parse_market_ticker
    row = _kalshi_instance_row(conn, instance_id)
    show_paper = _kalshi_show_paper(conn, row)
    n = max(1, min(int(limit or 50), 200))

    # Lookup: market_ticker -> readable info stamped on the decision rows (real team
    # NAMES + crests from the engine, league-agnostic). Parser is only a fallback.
    info_by_ticker: dict = {}
    edge_by_ticker: dict = {}
    try:
        for r in db_store.run(db_store.filter(
                "kalshi_decisions", {"instance_id": str(instance_id)})):
            mt = r.get("market_ticker")
            if not mt:
                continue
            if r.get("home") or r.get("away"):
                pk = parse_market_ticker(mt, r.get("side"))
                info_by_ticker[mt] = {
                    "match": f"{r.get('home')} vs {r.get('away')}",
                    "home": r.get("home", ""), "away": r.get("away", ""),
                    "home_logo": r.get("home_logo", "") or pk.get("home_flag", ""),
                    "away_logo": r.get("away_logo", "") or pk.get("away_flag", ""),
                    "pick_label": pk["pick_label"],
                    "pick_logo": (r.get("home_logo") if pk["pick"] == "home" else r.get("away_logo")) or pk.get("pick_flag", ""),
                }
            if r.get("edge") is not None and r.get("decision") == "placed":
                edge_by_ticker[mt] = r.get("edge")
    except Exception:
        pass

    def _info(ticker, side=None):
        i = info_by_ticker.get(ticker)
        if i:
            return i
        p = parse_market_ticker(ticker or "", side)
        return {"match": p["match"], "home": p["home"], "away": p["away"],
                "home_logo": p["home_flag"], "away_logo": p["away_flag"],
                "pick_label": p["pick_label"], "pick_logo": p["pick_flag"]}

    bk = db_store.get("BrokerageAccounts", row.get("brokerage_id")) or {}
    client = None
    try:
        client = _kalshi_client_from_row(bk)
    except Exception:
        client = None

    # PENDING = the broker's truly-resting orders (empty when everything filled),
    # NOT the bot's placed decisions (which fill instantly and would double-show).
    pending = []
    if client is not None:
        try:
            for o in client.get_resting_orders():
                inf = _info(o.get("market_ticker"), o.get("side"))
                pending.append({**o, **inf, "edge": edge_by_ticker.get(o.get("market_ticker"))})
        except Exception:
            pending = []

    fills = []
    if client is not None:
        try:
            for f in client.get_fills(limit=n):
                inf = _info(f.market_ticker)
                fills.append({"market_ticker": f.market_ticker, "side": f.side, "action": f.action,
                              "contracts": f.contracts, "price_cents": f.price_cents, "ts": f.ts, **inf})
        except Exception:
            fills = []

    # MOCK (paper) trades — OPEN positions (live mark-to-market, shown in Orders with a
    # MOCK tag + unrealized P&L) and SETTLED/EXPIRED ones (realized P&L), which go into the
    # filled-orders HISTORY (also MOCK-tagged) so completed paper trades don't disappear.
    mock: dict = {}
    mock_history: list = []
    # PAPER (MOCK) trades only surface in paper/demo mode — a real-money instance hides
    # them (rows stay in the DB, just filtered out of this view).
    _paper_placed = []
    if show_paper:
        try:
            _paper_placed = db_store.run(db_store.filter(
                "kalshi_decisions",
                {"instance_id": str(instance_id), "decision": "placed", "paper": True}))
        except Exception:
            _paper_placed = []
    try:
        for r in _paper_placed:
            mt = r.get("market_ticker")
            size = int(r.get("size") or 0)
            entry = r.get("entry_avg_cents")
            if not mt or not size or entry is None:
                continue
            if r.get("outcome") is None:
                # still open -> live mark-to-market position
                cur = mock.get(mt)
                if cur and r.get("ts", "") < cur.get("_ts", ""):
                    continue
                mock[mt] = {"_ts": r.get("ts", ""), "market_ticker": mt, "side": r.get("side"),
                            "contracts": size, "entry_cents": int(entry), "entry_edge": r.get("entry_edge"),
                            "mark_cents": r.get("mark_cents"), "unrealized_pnl_cents": r.get("unrealized_pnl_cents"),
                            "ts": r.get("mark_ts") or r.get("ts"), "paper": True, **_info(mt, r.get("side"))}
            else:
                # settled (win/loss) or expired -> realized P&L, into filled-orders history
                mock_history.append({"market_ticker": mt, "side": r.get("side"), "action": "buy",
                                     "contracts": size, "price_cents": int(entry),
                                     "outcome": r.get("outcome"), "realized_pnl_cents": r.get("realized_pnl_cents"),
                                     "clv": r.get("clv"), "ts": r.get("mark_ts") or r.get("ts"),
                                     "paper": True, **_info(mt, r.get("side"))})
    except Exception:
        mock = {}
        mock_history = []
    mock_list = [{k: v for k, v in m.items() if k != "_ts"} for m in mock.values()]
    mock_history.sort(key=lambda m: m.get("ts", ""), reverse=True)
    return _proxy_logos({"placed": pending[:n], "fills": fills[:n], "mock": mock_list,
                         "mock_history": mock_history[:n]}, _public_base_url(request))


@app.get("/instances/{instance_id}/kalshi/equity", response_class=JSONResponse,
         operation_id="kalshi_instance_equity", openapi_extra=mcp_policy("read"))
def api_kalshi_instance_equity(instance_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Equity curve for the instance's brokerage (reuses portfolio snapshots)."""
    from kalshi.api_payloads import portfolio_payload
    row = _kalshi_instance_row(conn, instance_id)
    bid = row.get("brokerage_id")
    value_cents = cash_cents = 0
    try:
        bk = db_store.get("BrokerageAccounts", bid) or {}
        bal = _kalshi_client_from_row(bk).get_balance()
        value_cents, cash_cents = bal.portfolio_value_cents, bal.cash_cents
    except Exception:
        pass
    snaps = sorted(_kalshi_rows(conn, "kalshi_portfolio_snapshots", bid), key=lambda s: s.get("ts", ""))
    # Headline = TOTAL equity (positions + cash), matching the curve.
    return portfolio_payload(snaps, value_cents=value_cents + cash_cents, cash_cents=cash_cents,
                             show_paper=_kalshi_show_paper(conn, row))


class TestKalshiBody(BaseModel):
    kalshi_key_id: Optional[str] = ""
    kalshi_private_key: Optional[str] = ""
    kalshi_environment: Optional[str] = Field(default="demo", pattern="^(demo|live)$")
    brokerage_id: Optional[str] = None


@app.post("/brokerages/test-kalshi", response_class=JSONResponse,
          operation_id="test_kalshi_brokerage", openapi_extra=mcp_policy("never"))
def api_test_kalshi_brokerage(body: TestKalshiBody, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Probe Kalshi creds against /portfolio/balance. Accepts raw creds (add
    mode) or a brokerage_id (edit mode, decrypts stored creds). Saves nothing."""
    from kalshi.client import KalshiClient
    key_id = (body.kalshi_key_id or "").strip()
    pem = body.kalshi_private_key or ""
    env = body.kalshi_environment or "demo"
    if (not key_id or not pem) and body.brokerage_id:
        row = _kalshi_brokerage_row(conn, body.brokerage_id)
        from secret_store import decrypt as _decrypt
        key_id = (row.get("kalshi_key_id") or "").strip()
        pem = _decrypt(row.get("kalshi_private_key")) or ""
        env = row.get("kalshi_environment") or "demo"
    if not key_id or not pem:
        raise HTTPException(status_code=400, detail="kalshi_key_id and kalshi_private_key are required")
    try:
        bal = KalshiClient(key_id=key_id, private_key_pem=pem, environment=env).get_balance()
        return {"ok": True, "environment": env, "balance_cents": bal.cash_cents}
    except Exception as e:
        return {"ok": False, "environment": env, "error": f"{type(e).__name__}: {e}"}


@app.get("/market/news", response_class=JSONResponse,
         operation_id="get_market_news", openapi_extra=mcp_policy("read", tool="get_market_news"))
def api_market_news(limit: int = Query(20, description="At most this many headlines (1-40)."),
                    current_user: dict = Depends(get_current_user)):
    """Recent general market and business headlines from Google News: title, source, url and published_at (ISO 8601).

    Best effort: an empty list can mean the feed failed, not that there is no
    news. Not about any one holding.
    """
    n = max(1, min(int(limit or 20), 40))
    arts = []
    try:
        from strategies.google_news import fetch_google_news_by_topic
        arts = fetch_google_news_by_topic(topics=["BUSINESS"], max_total=n)
        if not arts:
            arts = fetch_google_news_by_topic(topics=None, max_total=n)
    except Exception:
        arts = []
    out = []
    for a in (arts or [])[:n]:
        title = (a.get("title") or a.get("headline") or "").strip()
        if not title:
            continue
        pub = a.get("published_date")
        out.append({
            "title": title,
            "source": a.get("source") or "",
            "url": a.get("url") or "",
            "published_at": pub.isoformat() if hasattr(pub, "isoformat") else None,
        })
    return {"articles": out}


@app.get("/brokerages/{brokerage_id}/movers", response_class=JSONResponse,
         operation_id="brokerage_movers", openapi_extra=mcp_policy("read"))
def api_brokerage_movers(brokerage_id: str, top: int = 6, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Market gainers/losers from the account's Alpaca market-data screener.
    Empty on any failure or a non-Alpaca account. Read-only."""
    empty = {"gainers": [], "losers": []}
    try:
        from stock_credential_boundary import resolve_alpaca_brokerage_credentials
        row = db_store.get("BrokerageAccounts", str(brokerage_id))
        if not row or str(row.get("brokerage_type") or "").strip().lower() != "alpaca":
            return empty
        stored_creds = resolve_alpaca_brokerage_credentials(
            row,
            expected_brokerage_id=str(brokerage_id),
        )
        key = stored_creds.key
        secret = stored_creds.secret
        import requests as _req
        n = max(1, min(int(top or 6), 20))
        rsp = _req.get(
            "https://data.alpaca.markets/v1beta1/screener/stocks/movers",
            params={"top": n},
            headers={
                "APCA-API-KEY-ID": key,
                "APCA-API-SECRET-KEY": secret,
                "accept": "application/json",
            },
            timeout=12,
        )
        if not rsp.ok:
            return empty

        def _norm(items):
            out = []
            for it in (items or []):
                sym = str((it or {}).get("symbol") or "").upper()
                if not sym:
                    continue
                pc = it.get("percent_change")
                pr = it.get("price")
                out.append({
                    "symbol": sym,
                    "pct": float(pc) if pc is not None else None,
                    "price": float(pr) if pr is not None else None,
                })
            return out

        data = rsp.json() or {}
        return {"gainers": _norm(data.get("gainers")), "losers": _norm(data.get("losers"))}
    except Exception:
        return empty


@app.get("/brokerages/{brokerage_id}/nexus-momentum", response_class=JSONResponse,
         operation_id="brokerage_nexus_momentum", openapi_extra=mcp_policy("read"))
def api_brokerage_nexus_momentum(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The nexus strategy's current top ranked momentum names for the instance
    behind this account. Empty unless that instance runs graph_nexus_analysis
    with momentum_watchlist_enabled. Read-only (reads the persisted cache)."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"momentum": []}
    try:
        from strategy_cache_persistence import load_strategy_cache_from_db
        cache = load_strategy_cache_from_db(conn, None, iid, "graph_nexus_analysis")
        ranked = (cache or {}).get("_momentum_ranked_top") or []
        out = []
        for t in ranked:
            if isinstance(t, (list, tuple)) and len(t) >= 2:
                out.append({"symbol": str(t[0]).upper(), "score": float(t[1])})
        return {"momentum": out}
    except Exception:
        return {"momentum": []}


@app.get("/brokerages/{brokerage_id}/backfill-queue", response_class=JSONResponse,
         operation_id="brokerage_backfill_queue", openapi_extra=mcp_policy("read"))
def api_brokerage_backfill_queue(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Pending buy candidates queued by the nexus strategy (read-only cache).
    Empty unless the instance runs graph_nexus_analysis."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"queue": [], "count": 0}
    try:
        from strategy_cache_persistence import load_strategy_cache_from_db
        from nexus_telemetry import normalize_backfill_item
        cache = load_strategy_cache_from_db(conn, None, iid, "graph_nexus_analysis")
        raw = (cache or {}).get("_backfill_queue") or []
        items = [normalize_backfill_item(q) for q in raw if isinstance(q, dict)]
        items = [q for q in items if q["ticker"]]
        return {"queue": items, "count": len(items)}
    except Exception:
        return {"queue": [], "count": 0}


@app.get("/brokerages/{brokerage_id}/momentum-watchlist", response_class=JSONResponse,
         operation_id="brokerage_momentum_watchlist", openapi_extra=mcp_policy("read"))
def api_brokerage_momentum_watchlist(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Count + newest names in the nexus momentum watchlist (read-only cache).
    Count saturates at the persist cap (500). Empty unless momentum_watchlist_enabled."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"count": 0, "newest": []}
    try:
        from strategy_cache_persistence import load_strategy_cache_from_db
        from nexus_telemetry import newest_watchlist
        cache = load_strategy_cache_from_db(conn, None, iid, "graph_nexus_analysis")
        wl = (cache or {}).get("_momentum_watchlist") or {}
        return {"count": len(wl), "newest": newest_watchlist(wl, limit=12)}
    except Exception:
        return {"count": 0, "newest": []}


@app.get("/brokerages/{brokerage_id}/trade-contexts", response_class=JSONResponse,
         operation_id="brokerage_trade_contexts", openapi_extra=mcp_policy("read"))
def api_brokerage_trade_contexts(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Latest per-symbol bot rationale for the instance behind this account.
    Empty when no instance is linked. Read-only."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"contexts": []}
    return _run(action_nexus_trade_contexts, conn, iid, 40)


@app.get("/brokerages/{brokerage_id}/nexus-outcomes", response_class=JSONResponse,
         operation_id="brokerage_nexus_outcomes", openapi_extra=mcp_policy("read"))
def api_brokerage_nexus_outcomes(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """Signal->outcome scorecard (hit-rate) for the instance behind this account.
    Empty when no instance is linked. Read-only."""
    iid = _resolve_instance_for_brokerage(conn, brokerage_id)
    if not iid:
        return {"hit_rate": 0.0, "n": 0, "n_correct": 0, "avg_return": 0.0, "recent": []}
    return _run(action_nexus_outcome_stats, conn, iid)


# ── Instance-scoped portfolio history (proxies to broker's own API) ───────────
#
# Used by LiveTradingView so the frontend never has to learn the brokerage_id
# and never reads from the in-container snapshot writer (which samples sparsely
# at the strategy tick cadence). Always pulls from Alpaca's authoritative
# /v2/account/portfolio/history endpoint.

@app.get("/instances/{instance_id}/portfolio-history", response_class=JSONResponse,
         operation_id="get_instance_portfolio_history",
         openapi_extra=mcp_policy("read", tool="get_instance_portfolio_history"))
def api_instance_portfolio_history(
    instance_id: str = Path(description=_INSTANCE_ID_ARG),
    range: Optional[str] = Query("1D", description=_HISTORY_RANGE_ARG),
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """The value history of the brokerage account an instance trades: timestamps (ms since epoch), values (dollars), current_value, change_abs and change_pct over the range.

    The curve is the whole account, shared by every instance on it. Alpaca
    accounts only; 400 when the instance has no linked brokerage.
    """
    try:
        inst = action_get_instance(conn, instance_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Instance not found: {e}")
    brk = (inst or {}).get("brokerage") or {}
    bid = brk.get("brokerage_id") or (inst or {}).get("brokerage_id")
    # Some action_get_instance shapes nest the id under brokerage.id; try that too.
    if not bid:
        bid = brk.get("id")
    if not bid:
        raise HTTPException(status_code=400, detail="Instance has no brokerage linked")
    return _run(action_get_portfolio_history, conn, bid, range)


# ── Per-symbol historicals ────────────────────────────────────────────────────

_SYMBOL_HISTORICALS_CACHE: dict = {}
_SYMBOL_HISTORICALS_TTL_SEC = 60.0

_MARKET_HISTORY_RANGE_MAP = {
    "1D": ("1d", "5m"),
    "1W": ("7d", "15m"),
    "1M": ("1mo", "1h"),
    "3M": ("3mo", "1d"),
    "YTD": ("ytd", "1d"),
    "1Y": ("1y", "1d"),
    "ALL": ("5y", "1wk"),
}


def _yfinance_symbol_history(symbols: list[str], range_name: str) -> dict:
    """Fetch close-price history through the project's generic data provider."""
    import yfinance as yf

    period, interval = _MARKET_HISTORY_RANGE_MAP[range_name]
    out: dict[str, list[dict]] = {symbol: [] for symbol in symbols}
    for symbol in symbols:
        history = yf.Ticker(symbol).history(
            period=period,
            interval=interval,
            auto_adjust=False,
        )
        points = []
        if history is not None and not history.empty and "Close" in history:
            for timestamp, close in history["Close"].items():
                try:
                    if close is None or close != close:
                        continue
                    ts = (
                        timestamp.isoformat()
                        if hasattr(timestamp, "isoformat")
                        else str(timestamp)
                    )
                    points.append({"ts": ts, "value": float(close)})
                except (TypeError, ValueError):
                    continue
        out[symbol] = points
    return out


# A session's previous close never changes, so it is kept per (symbol, session).
_PREVIOUS_CLOSE_CACHE: dict = {}


def _session_date(points) -> str | None:
    """The exchange-local date (YYYY-MM-DD) of a series' first bar."""
    if not points or not isinstance(points[0], dict):
        return None
    day = str(points[0].get("ts") or "")[:10]
    return day if len(day) == 10 else None


def _previous_close_before(daily_closes: list, session: str) -> float | None:
    """The last daily close dated before ``session``: (YYYY-MM-DD, close) pairs."""
    earlier = [(day, close) for day, close in daily_closes if day < session and close > 0]
    return max(earlier)[1] if earlier else None


def _yfinance_previous_closes(results: dict) -> dict:
    """Each symbol's close on the session before the one its 1D bars cover."""
    import yfinance as yf

    out: dict[str, float] = {}
    for symbol, points in results.items():
        session = _session_date(points)
        if not session:
            continue
        key = (symbol, session)
        if key in _PREVIOUS_CLOSE_CACHE:
            out[symbol] = _PREVIOUS_CLOSE_CACHE[key]
            continue
        try:
            daily = yf.Ticker(symbol).history(period="5d", interval="1d", auto_adjust=False)
            closes = []
            if daily is not None and not daily.empty and "Close" in daily:
                for timestamp, close in daily["Close"].items():
                    if close is None or close != close:
                        continue
                    closes.append((timestamp.isoformat()[:10], float(close)))
            previous = _previous_close_before(closes, session)
        except Exception:
            previous = None
        if previous is None:
            continue
        if len(_PREVIOUS_CLOSE_CACHE) > 5000:
            _PREVIOUS_CLOSE_CACHE.clear()
        previous = round(previous, 4)
        _PREVIOUS_CLOSE_CACHE[key] = previous
        out[symbol] = previous
    return out


def _symbol_history_response(rng: str, results: dict, previous_close) -> dict:
    response = {"range": rng, "results": results}
    if previous_close is not None:
        response["previous_close"] = previous_close
    return response


def fetch_symbol_historicals(
    symbols: str,
    range_str: str = "1D",
    *,
    history_provider=None,
    previous_close_provider=None,
) -> dict:
    """Return close-price history using an injectable market-data provider.

    A 1D response also carries ``previous_close`` per symbol: a day's change is
    measured from the prior session's close, not from the first bar (the open).
    """
    import time as _time

    rng = (range_str or "1D").strip().upper()
    if rng not in _MARKET_HISTORY_RANGE_MAP:
        allowed = ", ".join(_MARKET_HISTORY_RANGE_MAP)
        raise ValueError(f"Invalid range: {rng}. Must be one of: {allowed}")

    syms = [s.strip().upper().replace(".", "-") for s in (symbols or "").split(",") if s.strip()]
    if not syms:
        return {"range": rng, "results": {}}
    if len(syms) > 75:
        syms = syms[:75]

    cache_key = (rng, ",".join(sorted(set(syms))))
    now = _time.time()
    if history_provider is None:
        cached = _SYMBOL_HISTORICALS_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _SYMBOL_HISTORICALS_TTL_SEC:
            return _symbol_history_response(rng, cached[1], cached[2])
    provider = history_provider or _yfinance_symbol_history
    try:
        out = provider(syms, rng)
        if not isinstance(out, dict):
            raise TypeError("market-data provider returned an invalid result")
    except Exception as e:
        return {
            "range": rng,
            "results": {symbol: [] for symbol in syms},
            "error": str(e),
        }

    previous_close = None
    if rng == "1D" and (previous_close_provider is not None or history_provider is None):
        try:
            previous_close = (previous_close_provider or _yfinance_previous_closes)(out)
        except Exception:
            # The series still draws; clients fall back to its first bar.
            previous_close = {}

    if history_provider is None:
        _SYMBOL_HISTORICALS_CACHE[cache_key] = (now, out, previous_close)
    return _symbol_history_response(rng, out, previous_close)


_SEARCHABLE_QUOTE_TYPES = {
    "EQUITY": "Stock",
    "ETF": "ETF",
    "CRYPTOCURRENCY": "Crypto",
}


def _yahoo_symbol_search(query: str) -> dict:
    """Fetch Yahoo's compact symbol search response for an authenticated UI."""
    import requests

    response = requests.get(
        "https://query1.finance.yahoo.com/v1/finance/search",
        params={"q": query, "quotesCount": 12, "newsCount": 0},
        headers={"user-agent": "IntelliStock/1.0"},
        timeout=4,
    )
    response.raise_for_status()
    return response.json()


def search_symbol_instruments(query: str, *, provider=None) -> list[dict]:
    """Return stock, ETF, and crypto search results in the mobile UI shape."""
    text = (query or "").strip()
    if not text:
        return []
    payload = (provider or _yahoo_symbol_search)(text)
    if not isinstance(payload, dict):
        return []
    results = []
    seen = set()
    for quote in payload.get("quotes") or []:
        if not isinstance(quote, dict):
            continue
        ticker = str(quote.get("symbol") or "").strip().upper()
        result_type = _SEARCHABLE_QUOTE_TYPES.get(
            str(quote.get("quoteType") or "").strip().upper()
        )
        if not ticker or not result_type or ticker in seen:
            continue
        name = str(
            quote.get("longname")
            or quote.get("shortname")
            or quote.get("displayName")
            or ticker
        ).strip()
        seen.add(ticker)
        results.append({"symbol": ticker, "name": name, "type": result_type})
    return results


@app.get("/symbols/search", response_class=JSONResponse,
         operation_id="symbol_search", openapi_extra=mcp_policy("read"))
def api_symbol_search(q: str, current_user: dict = Depends(get_current_user)):
    """Search tradable stocks, ETFs, and cryptocurrencies by name or ticker."""
    try:
        return {"results": search_symbol_instruments(q)}
    except Exception:
        # Search must stay optional: a provider outage should not break a user
        # already viewing the dashboard or a stock detail screen.
        return {"results": []}


@app.get("/symbols/{symbol}/info", response_class=JSONResponse,
         operation_id="get_symbol_info", openapi_extra=mcp_policy("read", tool="get_symbol_info"))
def api_symbol_info(symbol: str = Path(description="Ticker, such as AAPL or TQQQ."),
                    current_user: dict = Depends(get_current_user)):
    """Facts about one stock or ETF from Yahoo Finance: name, sector, market cap, P/E, dividend yield, 52-week range, day stats, analyst view and business summary.

    Fields are best effort (null when unavailable); an answer holding only
    the symbol means the lookup failed.
    """
    try:
        from fundamentals_util import get_stock_info
        return get_stock_info(symbol)
    except Exception:
        return {"symbol": (symbol or "").upper()}


@app.get("/symbol-historicals", response_class=JSONResponse,
         operation_id="get_symbol_historicals", openapi_extra=mcp_policy("read", tool="get_symbol_historicals"))
def api_symbol_historicals(
    symbols: str = Query(description="Comma-separated tickers, such as AAPL,MSFT,GOOG (at most 75)."),
    range: str = Query("1D", description=_HISTORY_RANGE_ARG),
    current_user: dict = Depends(get_current_user),
):
    """Close-price history for one or more symbols: {range, results: {SYMBOL: [{ts, value}]}}.

    Range 1D also returns previous_close per symbol, the base of the day's
    change. For a holding's value use get_positions instead.
    \f
    From the configured market-data provider; at most 75 symbols, the RH
    batch limit.
    """
    try:
        return fetch_symbol_historicals(symbols, range)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Why-it-moved analysis ─────────────────────────────────────────────────────
# Design: docs/superpowers/specs/2026-11-14-why-it-moved-design.md. Read-only
# with respect to trading: nothing in the order path reads these tables.


class MoveAnalysisSettingsBody(BaseModel):
    model_id: Optional[str] = None
    sigma: Optional[float] = None
    min_move_pct: Optional[float] = None


class MoveExplainBody(BaseModel):
    symbol: str
    range: str = "3M"
    dates: Optional[List[str]] = None
    force: bool = False
    brokerage_id: Optional[str] = None


def _move_analysis_call(fn, *args, **kwargs):
    """Map the service's errors: unknown symbol 404, bad input 400, price
    provider down 503."""
    from move_analysis import service as _svc
    try:
        return fn(*args, **kwargs)
    except _svc.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except _svc.Unavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/analysis/settings", response_class=JSONResponse,
         operation_id="move_analysis_settings", openapi_extra=mcp_policy("read"))
def api_move_analysis_settings(current_user: dict = Depends(get_current_user)):
    """Return the move-analysis settings (model, sigma, minimum move) and the models to choose from."""
    from move_analysis import service as _svc
    return _move_analysis_call(_svc.get_settings, db_store)


@app.put("/analysis/settings", response_class=JSONResponse,
         operation_id="move_analysis_put_settings", openapi_extra=mcp_policy("write"))
def api_move_analysis_put_settings(body: MoveAnalysisSettingsBody, current_user: dict = Depends(get_current_user)):
    """Only the fields the client sent are changed, so a null model_id clears
    the model while an absent one leaves it alone."""
    from move_analysis import service as _svc
    try:
        sent = body.model_dump(exclude_unset=True)
    except AttributeError:
        sent = body.dict(exclude_unset=True)
    return _move_analysis_call(_svc.put_settings, db_store, sent)


@app.get("/analysis/moves", response_class=JSONResponse,
         operation_id="move_analysis_moves", openapi_extra=mcp_policy("read"))
def api_move_analysis_moves(symbol: str, range: str = "3M", current_user: dict = Depends(get_current_user)):
    """Daily bars split into market, sector and stock-specific parts, and the
    flagged days with whatever explanation is stored for them."""
    from move_analysis import service as _svc
    return _move_analysis_call(_svc.moves_payload, db_store, symbol, range)


@app.post("/analysis/moves/explain", response_class=JSONResponse,
          operation_id="move_analysis_explain", openapi_extra=mcp_policy("write", cost=True))
def api_move_analysis_explain(body: MoveExplainBody, current_user: dict = Depends(get_current_user)):
    """Queue explanations for a symbol's flagged days. Returns at once; the
    model runs in a background thread and clients poll /analysis/moves."""
    from move_analysis import service as _svc
    return _move_analysis_call(
        _svc.queue_explain, db_store, body.symbol, body.range, body.dates,
        bool(body.force), brokerage_id=body.brokerage_id)


@app.get("/analysis/portfolio", response_class=JSONResponse,
         operation_id="move_analysis_portfolio", openapi_extra=mcp_policy("read"))
def api_move_analysis_portfolio(brokerage_id: str, conn=Depends(conn_dependency), current_user: dict = Depends(get_current_user)):
    """The last finished session's move per holding of one account, as
    contributions split into market, sector and stock-specific parts."""
    from move_analysis import service as _svc
    held = api_brokerage_positions(brokerage_id, conn=conn, current_user=current_user) or {}
    return _move_analysis_call(
        _svc.portfolio_payload, db_store, held.get("positions") or [], held.get("cash"))


# ── LLM Output Logs ────────────────────────────────────────────────────────────

_LLM_OUTPUT_LOG_DIR = os.path.join(os.environ.get("BACKTEST_LOG_DIR", "/app/backtest_logs"), "llm_outputs")


class LLMOutputBody(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    prompt_hash: Optional[str] = None
    raw_output: str
    logged_at: Optional[str] = None


#: Ceiling on one stored raw-output log. Unbounded writes on an unauthenticated
#: endpoint are a disk-fill primitive.
_LLM_OUTPUT_MAX_CHARS = int(os.environ.get("LLM_OUTPUT_MAX_CHARS", "200000") or 200000)


@app.post("/llm/outputs", response_class=JSONResponse,
          operation_id="llm_output_save", openapi_extra=mcp_policy("never"))
def api_llm_output_save(body: LLMOutputBody, request: Request):
    """Save a raw LLM output log. Loopback-only: llm_utils posts to it from
    inside the container. It had no auth and no size cap, so anything that
    could reach the port could fill the disk."""
    _require_loopback(request)
    import uuid as _uuid
    output_id = _uuid.uuid4().hex
    os.makedirs(_LLM_OUTPUT_LOG_DIR, exist_ok=True)
    path = os.path.join(_LLM_OUTPUT_LOG_DIR, f"{output_id}.txt")
    lines = []
    if body.logged_at:
        lines.append(f"logged_at: {body.logged_at}")
    if body.provider:
        lines.append(f"provider: {body.provider}")
    if body.model:
        lines.append(f"model: {body.model}")
    if body.prompt_hash:
        lines.append(f"prompt_hash: {body.prompt_hash}")
    lines.append("")
    _raw = body.raw_output or ""
    if len(_raw) > _LLM_OUTPUT_MAX_CHARS:
        _raw = _raw[:_LLM_OUTPUT_MAX_CHARS] + f"\n...[truncated at {_LLM_OUTPUT_MAX_CHARS} chars]"
    lines.append(_raw)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return {"id": output_id}


@app.get("/llm/outputs/{output_id}", response_class=JSONResponse,
         operation_id="llm_output_get", openapi_extra=mcp_policy("read"))
def api_llm_output_get(output_id: str, current_user: dict = Depends(get_current_user)):
    """Retrieve a raw LLM output log by ID. Authenticated: these files hold raw
    model output, which can contain prompt content."""
    import re as _re
    if not _re.match(r"^[a-f0-9]{32}$", output_id):
        raise HTTPException(status_code=400, detail="Invalid output ID")
    path = os.path.join(_LLM_OUTPUT_LOG_DIR, f"{output_id}.txt")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="LLM output log not found")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    # Parse header lines (key: value) and JSON body into structured response
    result: dict = {"id": output_id}
    lines = content.split("\n")
    json_lines = []
    in_body = False
    for line in lines:
        if in_body:
            json_lines.append(line)
        elif line.strip() == "":
            in_body = True
        elif ": " in line:
            k, _, v = line.partition(": ")
            result[k.strip()] = v.strip()
    raw_json = "\n".join(json_lines).strip()
    if raw_json:
        try:
            result["output"] = json.loads(raw_json)
        except Exception:
            result["output"] = raw_json
    return result


# -- LLM Usage telemetry endpoints --------------------------------------------


@app.get("/llm-usage/summary", response_class=JSONResponse,
         operation_id="llm_usage_summary", openapi_extra=mcp_policy("read"))
def api_llm_usage_summary(
    range: str = "24h",
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return LLM calls, tokens and cost over a range, totalled and per provider and model."""
    return _llm_usage_summary(range_str=range, conn=conn)


@app.get("/llm-usage/timeseries", response_class=JSONResponse,
         operation_id="llm_usage_timeseries", openapi_extra=mcp_policy("read"))
def api_llm_usage_timeseries(
    range: str = "24h",
    bucket: str = "hour",
    provider: str = "",
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return LLM usage and cost over a range in time buckets, optionally for one provider."""
    return _llm_usage_timeseries(
        range_str=range, bucket=bucket, provider=provider or None, conn=conn,
    )


@app.get("/llm-usage/top-spenders", response_class=JSONResponse,
         operation_id="llm_usage_top_spenders", openapi_extra=mcp_policy("read"))
def api_llm_usage_top_spenders(
    range: str = "24h",
    group_by: str = "model",
    limit: int = 10,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return the top LLM spenders over a range, grouped by model, strategy, call site or provider."""
    return _llm_usage_top_spenders(
        range_str=range, group_by=group_by, limit=limit, conn=conn,
    )


@app.get("/llm-usage/by-backtest", response_class=JSONResponse,
         operation_id="llm_usage_by_backtest", openapi_extra=mcp_policy("read"))
def api_llm_usage_by_backtest(
    range: str = "30d",
    limit: int = 100,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Per-backtest aggregated LLM usage rows for the cost-screen table.

    Returns one row per ``backtest_id`` (untagged calls are excluded —
    they have no backtest to attribute cost to). Sorted by descending
    total cost so the most expensive runs surface first.
    """
    return _llm_usage_by_backtest(range_str=range, limit=limit, conn=conn)


@app.get("/backtests/{backtest_id}/llm-cost", response_class=JSONResponse,
         operation_id="backtest_llm_cost", openapi_extra=mcp_policy("read"))
def api_backtest_llm_cost(
    backtest_id: str,
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Full LLM cost / token breakdown for one backtest.

    Drives the AI-credits card on the backtest detail view. Returns
    totals + per-model + per-call_site (strategy stage) + per-strategy
    sub-aggregates so the operator can see where the cost came from.
    """
    return _llm_usage_for_backtest(backtest_id=str(backtest_id), conn=conn)


@app.get("/llm-usage/calls", response_class=JSONResponse,
         operation_id="llm_usage_calls", openapi_extra=mcp_policy("read"))
def api_llm_usage_calls(
    limit: int = 50,
    offset: int = 0,
    range: str = "now",
    provider: str = "",
    model: str = "",
    backtest_id: str = "",
    strategy: str = "",
    conn=Depends(conn_dependency),
    current_user: dict = Depends(get_current_user),
):
    """Return recent LLM calls, filterable by range, provider, model, backtest and strategy."""
    import llm_telemetry
    if (
        range == "now"
        and offset == 0
        and not provider
        and not model
        and not backtest_id
        and not strategy
    ):
        # Multi-process fix: the API process ring buffer only sees calls made
        # in this process. Merge persisted rows so active backtests show up
        # after their worker flushes.
        fast_rows = llm_telemetry.get_recent_calls(limit)
        db_rows = _llm_usage_calls_db(
            limit=max(50, int(limit) * 2),
            offset=0,
            range_str="now",
            provider=None,
            model=None,
            backtest_id=None,
            strategy=None,
            conn=conn,
        )
        return _merge_recent_usage_rows(
            limit=limit,
            in_memory_rows=fast_rows,
            db_rows=db_rows,
        )
    return _llm_usage_calls_db(
        limit=limit,
        offset=offset,
        range_str=range,
        provider=provider or None,
        model=model or None,
        backtest_id=backtest_id or None,
        strategy=strategy or None,
        conn=conn,
    )


@app.get("/llm-usage/health", response_class=JSONResponse,
         operation_id="llm_usage_health", openapi_extra=mcp_policy("read"))
def api_llm_usage_health(current_user: dict = Depends(get_current_user)):
    """Return LLM telemetry health: buffer depth, last flush time and write errors in 24h."""
    import llm_telemetry
    return {
        "buffer_depth": llm_telemetry.get_buffer_depth(),
        "last_flush_ts": llm_telemetry._state.get("last_flush_ts", 0),
        "write_errors_24h": llm_telemetry._state.get("write_errors_24h", 0),
    }


def _range_to_ms_window(range_str: str) -> tuple:
    now_ms = int(time.time() * 1000)
    if range_str == "24h":
        return now_ms - 24 * 3600 * 1000, now_ms
    if range_str == "7d":
        return now_ms - 7 * 24 * 3600 * 1000, now_ms
    if range_str == "30d":
        return now_ms - 30 * 24 * 3600 * 1000, now_ms
    return now_ms - 24 * 3600 * 1000, now_ms


# The Token Usage page used to pull whole LLMUsage documents and add them up in
# Python: a 30-day window moved 122MB and built 182k dicts, an all-time one
# 199MB and 300k, and the page issues several of these at once. The aggregates
# below push the arithmetic into SQL, so the same window returns a few dozen
# rows. The `ts` index still drives the range; only the SUM moved.
_LLM_TOKENS_SQL = ("coalesce((doc->>'input_tokens')::numeric, 0) "
                   "+ coalesce((doc->>'output_tokens')::numeric, 0)")
_LLM_COST_SQL = "coalesce((doc->>'total_cost_usd')::numeric, 0)"
_LLM_WINDOW_SQL = 'FROM "LLMUsage" WHERE ts >= %(start)s AND ts < %(end)s'


def _llm_usage_summary(*, range_str: str, conn) -> dict:
    import llm_telemetry
    start, end = _range_to_ms_window(range_str)
    by_key: dict = {}
    total_calls = 0
    total_tokens = 0
    total_cost = 0.0
    cli_cost_for_max_est = 0.0
    try:
        agg = db_store.sql(
            "SELECT provider, model, count(*) AS calls,"
            " sum(%s) AS tokens, sum(%s) AS cost_usd "
            "%s GROUP BY provider, model"
            % (_LLM_TOKENS_SQL, _LLM_COST_SQL, _LLM_WINDOW_SQL),
            {"start": _ts_key(start), "end": _ts_key(end)})
    except Exception:
        agg = []
    for r in agg:
        tk = int(r["tokens"] or 0)
        c = float(r["cost_usd"] or 0.0)
        by_key[(r["provider"], r["model"])] = {
            "provider": r["provider"], "model": r["model"],
            "calls": int(r["calls"] or 0), "tokens": tk, "cost_usd": c,
        }
        total_calls += int(r["calls"] or 0)
        total_tokens += tk
        total_cost += c
        if r["provider"] in ("claude-cli", "claude-cli-chat"):
            cli_cost_for_max_est += c

    cli_usage_file = llm_telemetry.probe_local_cli_usage_file()
    last_flush_ts = llm_telemetry._state.get("last_flush_ts", 0)
    last_flush_age_s = max(0, int((int(time.time() * 1000) - last_flush_ts) / 1000)) if last_flush_ts else 0
    return {
        "period_start": start,
        "period_end": end,
        "total_calls": total_calls,
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 6),
        "by_provider": list(by_key.values()),
        "max_plan_estimate_usd": round(cli_cost_for_max_est, 6) if cli_cost_for_max_est else None,
        "cli_usage_file": cli_usage_file,
        "telemetry_health": {
            "buffer_depth": llm_telemetry.get_buffer_depth(),
            "last_flush_age_s": last_flush_age_s,
            "write_errors_24h": llm_telemetry._state.get("write_errors_24h", 0),
        },
    }


def _llm_usage_timeseries(*, range_str, bucket, provider, conn) -> list:
    start, end = _range_to_ms_window(range_str)
    bucket_ms = 3600_000 if bucket == "hour" else 86400_000
    params = {"start": _ts_key(start), "end": _ts_key(end), "b": bucket_ms}
    where = _LLM_WINDOW_SQL
    if provider:
        where += " AND doc->>'provider' = %(provider)s"
        params["provider"] = provider
    try:
        agg = db_store.sql(
            "SELECT ((doc->>'ts')::bigint / %%(b)s) * %%(b)s AS bucket_start_ts,"
            " provider, model, sum(%s) AS tokens, sum(%s) AS cost_usd "
            "%s GROUP BY 1, 2, 3 ORDER BY 1"
            % (_LLM_TOKENS_SQL, _LLM_COST_SQL, where), params)
    except Exception:
        agg = []
    return [{"bucket_start_ts": int(r["bucket_start_ts"] or 0),
             "provider": r["provider"], "model": r["model"],
             "tokens": int(r["tokens"] or 0),
             "cost_usd": float(r["cost_usd"] or 0.0)} for r in agg]


def _llm_usage_top_spenders(*, range_str, group_by, limit, conn) -> list:
    start, end = _range_to_ms_window(range_str)
    key_field = group_by if group_by in ("model", "strategy", "call_site", "provider") else "model"
    try:
        agg = db_store.sql(
            "SELECT coalesce(nullif(doc->>'%s', ''), '(unset)') AS key,"
            " count(*) AS calls, sum(%s) AS tokens, sum(%s) AS cost_usd "
            "%s GROUP BY 1 ORDER BY 4 DESC LIMIT %%(lim)s"
            % (key_field, _LLM_TOKENS_SQL, _LLM_COST_SQL, _LLM_WINDOW_SQL),
            {"start": _ts_key(start), "end": _ts_key(end),
             "lim": max(1, int(limit))})
    except Exception:
        agg = []
    return [{"key": r["key"], "calls": int(r["calls"] or 0),
             "tokens": int(r["tokens"] or 0),
             "cost_usd": float(r["cost_usd"] or 0.0)} for r in agg]


def _llm_usage_by_backtest(*, range_str: str, limit: int, conn) -> list:
    """Aggregate LLMUsage rows within ``range_str`` into per-run buckets.

    Rows with a non-empty ``backtest_id`` group by ``backtest_id`` and emit
    ``kind="backtest"`` (``display_label="Backtest #<id>"``). Rows with a null
    or empty ``backtest_id`` group by ``instance_id`` and emit ``kind="live"``
    (``display_label="Live: <instance_id>"``). Truly-untagged rows (no
    backtest AND no instance) are dropped so the table doesn't sprout
    an "(unset)" pseudo-row.

    Implementation: scan the time-bounded window via the ``ts`` index,
    group in-memory, sort by cost desc, cap at ``limit``.
    """
    start, end = _range_to_ms_window(range_str)
    try:
        rows = db_store.run(db_store.between(
            "LLMUsage", _ts_key(start), _ts_key(end), index="ts"))
    except Exception:
        rows = []

    buckets: dict = {}

    def _get_bucket(kind: str, key: str, instance_id):
        bk = (kind, key)
        if bk not in buckets:
            label = f"Backtest #{key}" if kind == "backtest" else f"Live: {key}"
            buckets[bk] = {
                "kind": kind,
                "key": key,
                # back-compat with prior shape: backtest rows still have
                # `backtest_id`; live rows have it as None.
                "backtest_id": key if kind == "backtest" else None,
                "instance_id": instance_id,
                "display_label": label,
                "calls": 0,
                "tokens": 0,
                "cost_usd": 0.0,
                "first_ts": None,
                "last_ts": None,
                "ok_calls": 0,
                "failed_calls": 0,
            }
        return buckets[bk]

    for row in rows:
        bt_id = row.get("backtest_id")
        inst_id = row.get("instance_id")
        if bt_id is None or bt_id == "":
            # Live mode — bucket by instance_id. Rows with no instance
            # either (e.g. /llm/test smoke probes outside any run) are
            # dropped to avoid an "(unset)" pseudo-row.
            if inst_id is None or inst_id == "":
                continue
            b = _get_bucket("live", str(inst_id), str(inst_id))
        else:
            b = _get_bucket("backtest", str(bt_id), str(inst_id) if inst_id else None)

        b["calls"] += 1
        b["tokens"] += int(row.get("input_tokens", 0) or 0) + int(row.get("output_tokens", 0) or 0)
        b["cost_usd"] += float(row.get("total_cost_usd", 0.0) or 0.0)
        ts = int(row.get("ts", 0) or 0)
        if b["first_ts"] is None or ts < b["first_ts"]:
            b["first_ts"] = ts
        if b["last_ts"] is None or ts > b["last_ts"]:
            b["last_ts"] = ts
        if row.get("ok"):
            b["ok_calls"] += 1
        else:
            b["failed_calls"] += 1
        # Prefer non-empty instance_id from any row in the group.
        if not b.get("instance_id") and inst_id:
            b["instance_id"] = str(inst_id)

    out = sorted(buckets.values(), key=lambda x: x["cost_usd"], reverse=True)
    return out[: max(1, int(limit or 100))]


def _llm_usage_for_backtest(*, backtest_id: str, conn) -> dict:
    """Per-backtest cost detail. Uses the ``backtest_id`` secondary index
    so this stays O(rows-for-this-backtest), not full table scan."""
    rows: list = []
    try:
        rows = db_store.get_all("LLMUsage", backtest_id, index="backtest_id")
    except Exception:
        rows = []
    total_calls = len(rows)
    total_tokens = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_reasoning_tokens = 0
    total_cache_read_tokens = 0
    total_cost = 0.0
    first_ts: Optional[int] = None
    last_ts: Optional[int] = None
    ok_calls = 0
    failed_calls = 0
    by_model: dict = {}
    by_call_site: dict = {}
    by_strategy: dict = {}
    by_provider: dict = {}
    for row in rows:
        in_t = int(row.get("input_tokens", 0) or 0)
        out_t = int(row.get("output_tokens", 0) or 0)
        reason_t = int(row.get("reasoning_tokens", 0) or 0)
        cache_t = int(row.get("cache_read_input_tokens", 0) or 0)
        cost = float(row.get("total_cost_usd", 0.0) or 0.0)
        total_input_tokens += in_t
        total_output_tokens += out_t
        total_reasoning_tokens += reason_t
        total_cache_read_tokens += cache_t
        total_tokens += in_t + out_t
        total_cost += cost
        ts = int(row.get("ts", 0) or 0)
        if first_ts is None or ts < first_ts:
            first_ts = ts
        if last_ts is None or ts > last_ts:
            last_ts = ts
        if row.get("ok"):
            ok_calls += 1
        else:
            failed_calls += 1

        def _bump(bucket: dict, key: Any) -> None:
            k = str(key or "(unset)")
            b = bucket.setdefault(k, {"key": k, "calls": 0, "tokens": 0, "cost_usd": 0.0})
            b["calls"] += 1
            b["tokens"] += in_t + out_t
            b["cost_usd"] += cost

        _bump(by_model, row.get("model"))
        _bump(by_call_site, row.get("call_site"))
        _bump(by_strategy, row.get("strategy"))
        _bump(by_provider, row.get("provider"))

    def _sort(bucket: dict) -> list:
        return sorted(bucket.values(), key=lambda x: x["cost_usd"], reverse=True)

    return {
        "backtest_id": str(backtest_id),
        "total_calls": total_calls,
        "ok_calls": ok_calls,
        "failed_calls": failed_calls,
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_reasoning_tokens": total_reasoning_tokens,
        "total_cache_read_tokens": total_cache_read_tokens,
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 6),
        "first_ts": first_ts,
        "last_ts": last_ts,
        "by_provider": _sort(by_provider),
        "by_model": _sort(by_model),
        "by_call_site": _sort(by_call_site),
        "by_strategy": _sort(by_strategy),
    }


def _merge_recent_usage_rows(*, limit, in_memory_rows, db_rows) -> list:
    merged: dict = {}
    for row in list(in_memory_rows or []) + list(db_rows or []):
        if not isinstance(row, dict):
            continue
        row_id = row.get("id") or (
            f"{row.get('ts')}:{row.get('provider')}:{row.get('model')}:"
            f"{row.get('strategy')}:{row.get('call_site')}"
        )
        existing = merged.get(row_id)
        if existing is None or int(row.get("ts", 0) or 0) > int(existing.get("ts", 0) or 0):
            merged[row_id] = row
    out = sorted(
        merged.values(),
        key=lambda item: int(item.get("ts", 0) or 0),
        reverse=True,
    )
    return out[: max(0, int(limit))]


def _llm_usage_calls_db(*, limit, offset, range_str, provider, model,
                        backtest_id, strategy, conn) -> list:
    start, end = _range_to_ms_window(range_str if range_str != "now" else "24h")
    try:
        # Push the time-range + filters + ordering INTO the query so we
        # never materialize the whole window. between(index="ts") uses the
        # secondary index; order_by(index=r.desc("ts")) reverses the scan.
        sel = db_store.between("LLMUsage", _ts_key(start), _ts_key(end), index="ts")
        for _field, _value in (("provider", provider), ("model", model),
                               ("backtest_id", backtest_id), ("strategy", strategy)):
            if _value:
                _frag, _params = _Pred.field(_field).eq(_value).to_sql()
                sel = sel.where(_frag, _params)
        sel = db_store.order_by(sel, index="ts", desc=True)
        # ReQL .skip(n).limit(m) is SQL OFFSET n LIMIT m -- store.slice(a, b).
        rows = db_store.run(db_store.slice(sel, int(offset), int(offset) + int(limit)))
    except Exception:
        rows = []
    return rows


# Host/port from env (used when running this module; uvicorn CLI can override with --host/--port)
API_HOST = os.environ.get("API_HOST", "0.0.0.0")
API_PORT = int(os.environ.get("API_PORT", "8000"))
# Full URL for other services (e.g. frontend, backtest engine) to call the API. Set in .env.
API_URL = os.environ.get("API_URL", "").strip() or ("http://%s:%d" % (API_HOST if API_HOST != "0.0.0.0" else "localhost", API_PORT))


if __name__ == "__main__":
    from api.server_config import build_uvicorn_config, serve

    # serve() runs the MCP-only listener on MCP_API_PORT while MCP is on (the
    # switch in the app's MCP settings, MCP_ENABLED until one is saved).
    serve(app, build_uvicorn_config(app, host=API_HOST, port=API_PORT, proxy_headers=True))
