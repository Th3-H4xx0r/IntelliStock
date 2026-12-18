"""
Shared logic for CLI and REST API: RethinkDB operations and pure actions.
No input() or pretty-print; all functions return JSON-serializable data or raise ValueError.
"""

import json
import os
import random
import re
import shutil
import sys
import threading
import datetime
import time
from contextlib import suppress

_backend_dir = os.path.dirname(os.path.abspath(__file__))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

from db import schema
from db import pool as _dbpool
from db import store
from db import watch  # noqa: F401  (re-exported for callers that watch rows)
from strategy_secret_boundary import scrub_inline_strategy_secrets

DB_NAME = "IntelliStock"

# Used by the agent-cycle-log actions and never defined — a latent NameError
# that predates the Postgres port. The table is "AgentCycleLog" (it is in
# db.schema's registry and carried 255 rows through the migration).
AGENT_CYCLE_LOG_TABLE = "AgentCycleLog"

# The pluck list the backtest-queue page returns. It was inline in the ReQL
# chain; the store plucks after the read, so it needs a name.
_QUEUE_FIELDS = (
    "id", "instance", "stocks", "start-date", "end-date", "status",
    "paused", "created_at", "timestamp", "completed_at",
    "time_elapsed_seconds",
)


def get_conn(host=None, port=None):
    """R26: the store pools its own connection per operation, so there is
    nothing to hand out. Kept because ~200 call sites take `conn` as their
    first argument and pass it on to helpers that now ignore it."""
    return _dbpool.STORE_CONN


def _resolve_instance_doc(conn, instance_id):
    """Return instance document by id (string or int). Returns None if not found."""
    doc = store.get("Instances", instance_id)
    if doc is not None:
        return doc
    try:
        doc = store.get("Instances", int(instance_id))
        return doc
    except (TypeError, ValueError):
        return None


# --- Table ensure ---


def ensure_live_prices_stocks_table(conn):
    schema.ensure_schema(tables=["LivePricesStocks"])


def ensure_instances_table(conn):
    schema.ensure_schema(tables=["Instances"])


def ensure_stocks_table(conn):
    schema.ensure_schema(tables=["Stocks"])


def ensure_strategies_table(conn):
    schema.ensure_schema(tables=["Strategies"])


# Strategy difficulty (1-10) from strategies/*.py, for Discord backtest embeds. Lazy-loaded.
# Use same canonical normalization as backtest_engine so DB "TieredRisk" / "Tiered Risk" match file "TieredRisk".
_strategy_difficulty_cache = None
DEFAULT_DIFFICULTY = 3.0
HIGH_DIFFICULTY_THRESHOLD = 8.0


def _normalize_strategy_id(name):
    """Canonical form for strategy names (CamelCase -> snake_case, lower, spaces -> underscore)."""
    if not name or not isinstance(name, str):
        return ""
    s = name.strip().replace(" ", "_")
    s = re.sub(r"(?<!^)(?=[A-Z])", "_", s).lower()
    s = re.sub(r"_+", "_", s).strip("_")
    return s or ""


_available_strategy_meta_cache = None


def _load_available_strategy_meta():
    """Return ({alias -> meta}, {canonical_id -> meta}) for discovered strategies."""
    global _available_strategy_meta_cache
    if _available_strategy_meta_cache is not None:
        return _available_strategy_meta_cache
    try:
        from strategies_meta import get_available_strategies
        items = get_available_strategies() or []
    except Exception:
        items = []
    by_alias = {}
    by_canonical = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        schema = item.get("schema") if isinstance(item.get("schema"), dict) else {}
        canonical_id = _normalize_strategy_id(
            schema.get("strategy") or item.get("id") or item.get("name") or ""
        )
        if not canonical_id:
            continue
        meta = {
            "id": item.get("id"),
            "name": item.get("name"),
            "schema": schema,
            "description": item.get("description") or "",
        }
        by_canonical[canonical_id] = meta
        aliases = {
            canonical_id,
            _normalize_strategy_id(item.get("id") or ""),
            _normalize_strategy_id(item.get("name") or ""),
            _normalize_strategy_id(schema.get("strategy") or ""),
        }
        for alias in aliases:
            if alias:
                by_alias[alias] = meta
    _available_strategy_meta_cache = (by_alias, by_canonical)
    return _available_strategy_meta_cache


def _resolve_strategy_meta(strategy_name):
    alias = _normalize_strategy_id(strategy_name or "")
    if not alias:
        return None
    by_alias, _by_canonical = _load_available_strategy_meta()
    return by_alias.get(alias)


def _merge_strategy_config_conditions(config, conditions):
    """Treat config as canonical, but preserve legacy condition keys as config fallbacks."""
    merged = {}
    if isinstance(conditions, dict):
        merged.update(conditions)
    if isinstance(config, dict):
        merged.update(config)
    return merged


def _apply_strategy_config_aliases(strategy_name, config):
    """Promote legacy config aliases into their canonical names."""
    normalized = dict(config or {})
    strategy_id = _normalize_strategy_id(strategy_name or "")
    if strategy_id == "graph_nexus_analysis":
        if normalized.get("max_daily_alpaca_articles") is None and normalized.get("num_articles") is not None:
            normalized["max_daily_alpaca_articles"] = normalized.get("num_articles")
        normalized.pop("num_articles", None)
        if normalized.get("max_daily_google_news_articles") is None and normalized.get("google_news_max_articles") is not None:
            normalized["max_daily_google_news_articles"] = normalized.get("google_news_max_articles")
        normalized.pop("google_news_max_articles", None)
    return normalized


def _normalize_strategy_payload_item(strategy_doc, strict=True):
    """Normalize a strategy payload item from UI/API/agent into runtime-safe canonical form."""
    if not isinstance(strategy_doc, dict):
        return None
    raw_strategy = str(strategy_doc.get("strategy", "")).strip()
    if not raw_strategy:
        if strict:
            raise ValueError("Each sub-strategy must have a 'strategy' type")
        return None

    meta = _resolve_strategy_meta(raw_strategy)
    if meta is None and strict:
        raise ValueError("Unknown sub-strategy type: %s" % raw_strategy)

    schema = meta.get("schema") if isinstance(meta, dict) else {}
    canonical_strategy = (
        (schema.get("strategy") if isinstance(schema, dict) else None)
        or (meta.get("id") if isinstance(meta, dict) else None)
        or _normalize_strategy_id(raw_strategy)
        or raw_strategy
    )

    phase_default = str((schema.get("decision_phase") if isinstance(schema, dict) else "pre") or "pre").strip().lower() or "pre"
    scope_default = str((schema.get("execution_scope") if isinstance(schema, dict) else "per_symbol") or "per_symbol").strip().lower() or "per_symbol"

    decision_phase = str(strategy_doc.get("decision_phase", phase_default)).strip().lower() or phase_default
    if phase_default == "post":
        decision_phase = "post"
    elif decision_phase != "post":
        decision_phase = "pre"

    execution_scope = str(strategy_doc.get("execution_scope", scope_default)).strip().lower() or scope_default
    if scope_default == "run_once":
        execution_scope = "run_once"
    elif execution_scope not in {"per_symbol", "run_once"}:
        execution_scope = "per_symbol"

    try:
        weight = float(strategy_doc.get("weight", 0.5))
    except (TypeError, ValueError):
        if strict:
            raise
        weight = 0.5

    try:
        execution_position = int(strategy_doc.get("execution_position", 0))
    except (TypeError, ValueError):
        if strict:
            raise
        execution_position = 0

    merged_config = _merge_strategy_config_conditions(
        strategy_doc.get("config") if isinstance(strategy_doc.get("config"), dict) else {},
        strategy_doc.get("conditions") if isinstance(strategy_doc.get("conditions"), dict) else {},
    )
    merged_config = _apply_strategy_config_aliases(canonical_strategy, merged_config)
    merged_config = scrub_inline_strategy_secrets(
        merged_config,
        reject_material=bool(strict),
    )

    return {
        "strategy": canonical_strategy,
        "weight": weight,
        "execution_position": execution_position,
        "decision_phase": decision_phase,
        "execution_scope": execution_scope,
        # Conditions are promoted into config for editing/storage; broker/runtime still supports legacy reads.
        "conditions": {},
        "config": merged_config,
    }


def _load_strategy_difficulties():
    """Scan backend/strategies/*.py for # DIFFICULTY and # INTELLISTOCK_SCHEMA; cache result."""
    global _strategy_difficulty_cache
    if _strategy_difficulty_cache is not None:
        return
    strategies_dir = os.path.join(_backend_dir, "strategies")
    loaded = {}
    if os.path.isdir(strategies_dir):
        for fname in os.listdir(strategies_dir):
            if not fname.endswith(".py") or fname.startswith("_"):
                continue
            fpath = os.path.join(strategies_dir, fname)
            strategy_id = None
            difficulty = None
            try:
                with open(fpath, encoding="utf-8") as f:
                    for i, line in enumerate(f):
                        if i > 10:
                            break
                        line = line.strip()
                        if line.startswith("# INTELLISTOCK_SCHEMA:"):
                            try:
                                schema_json = line[len("# INTELLISTOCK_SCHEMA:"):].strip()
                                schema = json.loads(schema_json)
                                raw_id = (schema.get("strategy") or "").strip()
                                if raw_id:
                                    strategy_id = _normalize_strategy_id(raw_id)
                            except Exception:
                                pass
                        elif line.startswith("# DIFFICULTY:"):
                            try:
                                difficulty = float(line[len("# DIFFICULTY:"):].strip())
                            except Exception:
                                pass
            except Exception:
                continue
            if strategy_id and difficulty is not None:
                loaded[strategy_id] = difficulty
    _strategy_difficulty_cache = loaded


def get_instance_avg_difficulty(conn, instance_id):
    """Return average difficulty (1-10) for the instance's strategy. Uses DEFAULT_DIFFICULTY if unknown."""
    _load_strategy_difficulties()
    if not instance_id:
        return DEFAULT_DIFFICULTY
    try:
        inst = _resolve_instance_doc(conn, instance_id)
        if not inst:
            return DEFAULT_DIFFICULTY
        strategy_id = inst.get("strategy_id")
        if strategy_id is None:
            return DEFAULT_DIFFICULTY
        strat_doc = store.get("Strategies", strategy_id)
        if not strat_doc:
            return DEFAULT_DIFFICULTY
        subs = strat_doc.get("strategies") or []
        if not subs:
            return DEFAULT_DIFFICULTY
        total = 0.0
        for sub in subs:
            sid = _normalize_strategy_id(sub.get("strategy") or "")
            total += _strategy_difficulty_cache.get(sid, DEFAULT_DIFFICULTY)
        return total / len(subs)
    except Exception:
        return DEFAULT_DIFFICULTY


def get_instance_high_usage(conn, instance_id):
    """True if the instance's strategy has any substrategy with difficulty >= HIGH_DIFFICULTY_THRESHOLD."""
    _load_strategy_difficulties()
    if not instance_id:
        return False
    try:
        inst = _resolve_instance_doc(conn, instance_id)
        if not inst:
            return False
        strategy_id = inst.get("strategy_id")
        if strategy_id is None:
            return False
        strat_doc = store.get("Strategies", strategy_id)
        if not strat_doc:
            return False
        for sub in (strat_doc.get("strategies") or []):
            sid = _normalize_strategy_id(sub.get("strategy") or "")
            if not sid:
                continue
            d = _strategy_difficulty_cache.get(sid)
            if d is not None and d >= HIGH_DIFFICULTY_THRESHOLD:
                return True
        return False
    except Exception:
        return False


def ensure_backtest_instances_table(conn):
    schema.ensure_schema(tables=["BacktestInstances"])
    # 2026-04-26 perf: secondary indexes on instance lookups so the list
    # endpoint can use .get_all(instance, index=...) instead of full-table
    # .filter() scans. With ~1000 BacktestResults rows and growing, every
    # backtest-list page load was scanning the entire table; the index
    # collapses that to a sub-ms range read.
    try:
        existing = set(store.index_list("BacktestInstances"))
        if "instance" not in existing:
            # R25: the index set is declared in db.schema; CREATE INDEX is
            # synchronous, so there is nothing to wait for.
            schema.ensure_schema(tables=["BacktestInstances"])
    except Exception:
        pass
    # BacktestResults' own indexes (instance_or_instance_id, list_ts,
    # instance_ts, status_norm) are declared in db/schema.py and created by
    # db.schema.ensure_schema(), so there is nothing to ensure here.


def ensure_discord_outbox_table(conn):
    """Table for other services to enqueue Discord messages. Bot (engines/discord_bot.py) polls and sends."""
    schema.ensure_schema(tables=["DiscordOutbox"])


def ensure_discord_message_ids_table(conn):
    """Table for bot to store Discord message IDs by (channel, message_key) so messages can be edited later."""
    schema.ensure_schema(tables=["DiscordMessageIds"])


def action_enqueue_discord_message(conn, channel, content, embed=None, guild_id=None, message_key=None, notif_key=None):
    """
    Enqueue a message for the Discord bot to send. Bot polls DiscordOutbox and sends to the given channel.
    channel: one of cli, notifications, trades, briefs, backtests (short names) or full names with emoji.
    content: text (optional if embed provided).
    embed: optional dict with title, description, color, fields (list of {name, value, inline}), etc.
    guild_id: optional Discord guild ID; if omitted bot uses first guild.
    message_key: optional string; if set, bot will store the sent message's Discord ID under this key for later edits.
    notif_key: optional explicit notification-type key (from notify()); else the message is classified by content.
    Returns: { "id": "<uuid>", "channel": "...", "status": "pending" }.

    Routing: EVERY message is classified into a notification type and routed to
    Discord and/or iOS push per the operator's prefs. Fail-open — any routing
    error falls back to a normal Discord enqueue (current behavior).
    """
    ensure_discord_outbox_table(conn)
    import uuid
    from datetime import datetime, timezone
    doc = {
        "id": str(uuid.uuid4()),
        "channel": str(channel).strip(),
        "content": str(content).strip() if content else "",
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat() + "Z",
    }
    if embed is not None and isinstance(embed, dict):
        doc["embed"] = embed
    if guild_id is not None:
        doc["guild_id"] = str(guild_id)
    if message_key is not None and str(message_key).strip():
        doc["message_key"] = str(message_key).strip()

    # --- per-type routing (Discord and/or push) ---
    try:
        from notifications import resolve_routing
        routing = resolve_routing(conn, doc["channel"], doc["content"], embed, notif_key)
        if not routing.get("discord", True) and not routing.get("push", False):
            # Both sinks off for this type → nothing to enqueue.
            return {"id": None, "channel": doc["channel"], "status": "skipped"}
        doc["notif_key"] = routing.get("notif_key")
        if not routing.get("discord", True):
            doc["route_discord"] = False
        if routing.get("push"):
            doc["want_push"] = True
            doc["push_user_id"] = routing.get("push_user_id")
            doc["push_title"] = routing.get("push_title")
            doc["push_body"] = routing.get("push_body")
            doc["push_data"] = routing.get("push_data") or {}
    except Exception:
        # Fail-open: a routing failure must never drop a Discord message.
        pass

    store.insert("DiscordOutbox", doc)
    return {"id": doc["id"], "channel": doc["channel"], "status": "pending"}


def action_enqueue_discord_edit(conn, channel, message_key, content=None, embed=None, guild_id=None):
    """
    Enqueue an edit of an existing Discord message. Bot will look up the message by (channel, message_key)
    and call edit_message with the new content/embed.
    message_key: must match the message_key used when the message was first sent.
    """
    ensure_discord_outbox_table(conn)
    import uuid
    from datetime import datetime, timezone
    doc = {
        "id": str(uuid.uuid4()),
        "channel": str(channel).strip(),
        "content": (str(content).strip() if content else "") or "",
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat() + "Z",
        "edit_key": str(message_key).strip(),
    }
    if embed is not None and isinstance(embed, dict):
        doc["embed"] = embed
    if guild_id is not None:
        doc["guild_id"] = str(guild_id)
    store.insert("DiscordOutbox", doc)
    return {"id": doc["id"], "channel": doc["channel"], "status": "pending"}


def action_enqueue_discord_delete(conn, channel, message_key, guild_id=None):
    """
    Enqueue a delete of an existing Discord message. Bot will look up the message by (channel, message_key),
    delete it, and mark the outbox item done. Use to remove strategy slot messages when agent stops mid-cycle.
    """
    ensure_discord_outbox_table(conn)
    import uuid
    from datetime import datetime, timezone
    doc = {
        "id": str(uuid.uuid4()),
        "channel": str(channel).strip(),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat() + "Z",
        "delete_key": str(message_key).strip(),
    }
    if guild_id is not None:
        doc["guild_id"] = str(guild_id)
    store.insert("DiscordOutbox", doc)
    return {"id": doc["id"], "channel": doc["channel"], "status": "pending"}


def action_store_discord_message_id(conn, channel, message_key, message_id, guild_id=None):
    """Store Discord message ID for (channel, message_key) so the bot can edit it later."""
    ensure_discord_message_ids_table(conn)
    key = "%s:%s" % (str(channel).strip(), str(message_key).strip())
    store.insert("DiscordMessageIds", {
        "id": key,
        "channel": str(channel).strip(),
        "message_key": str(message_key).strip(),
        "message_id": str(message_id),
        "guild_id": str(guild_id) if guild_id else None,
    }, conflict="replace")


def action_get_discord_message_id(conn, channel, message_key):
    """Return {"message_id": "...", "guild_id": "..."} or None if not found."""
    ensure_discord_message_ids_table(conn)
    key = "%s:%s" % (str(channel).strip(), str(message_key).strip())
    doc = store.get("DiscordMessageIds", key)
    if doc is None:
        return None
    return {"message_id": doc.get("message_id"), "guild_id": doc.get("guild_id")}


# 2026-06-10 outbox hardening: retry transient send failures with backoff
# instead of dropping a message on its first failure (a silent way fill
# notifications went missing). Pure decision so it's unit-testable.
RETRY_MAX_ATTEMPTS = 5


def discord_retry_decision(attempts, now_ts):
    """Given the current attempt count, decide whether to requeue (with a
    backoff timestamp) or give up.

    Returns ``(status, next_retry_at, new_attempts)``:
      - status == "pending" and next_retry_at is a future epoch-seconds float
        while attempts < RETRY_MAX_ATTEMPTS,
      - status == "failed" and next_retry_at is None at/after the cap.
    """
    attempts = int(attempts or 0)
    if attempts >= RETRY_MAX_ATTEMPTS:
        return ("failed", None, attempts)
    backoff = min(300, 5 * (2 ** attempts))  # 5,10,20,40,80 … capped at 300s
    return ("pending", float(now_ts) + backoff, attempts + 1)


def action_get_pending_discord_messages(conn, limit=50):
    """Get sendable pending messages from DiscordOutbox for the bot.

    Skips rows whose ``next_retry_at`` is still in the future so a backed-off
    message isn't retried before its window.
    """
    ensure_discord_outbox_table(conn)
    now_epoch = datetime.datetime.now(datetime.timezone.utc).timestamp()
    cursor = (
        store.run(store.limit(store.order_by(store.filter(
            "DiscordOutbox",
            store.P.field("status").eq("pending")
            & (store.P.field("next_retry_at").is_null()
               | store.P.field("next_retry_at").le(now_epoch))),
            index="created_at"), limit))
    )
    return list(cursor)


def action_requeue_or_fail_discord_message(conn, msg_id, error):
    """On send failure, requeue with backoff (or mark failed at the cap).

    Reads the current ``attempts``, applies ``discord_retry_decision`` and
    writes ``status``/``attempts``/``next_retry_at``/``error``.
    """
    ensure_discord_outbox_table(conn)
    import time as _time
    from datetime import datetime, timezone
    doc = store.get("DiscordOutbox", msg_id)
    attempts = int((doc or {}).get("attempts", 0) or 0)
    status, next_at, new_attempts = discord_retry_decision(attempts, _time.time())
    update = {
        "status": status,
        "attempts": new_attempts,
        "error": str(error)[:500],
        "updated_at": datetime.now(timezone.utc).isoformat() + "Z",
        "next_retry_at": next_at,  # float epoch seconds, or None when failed
    }
    store.update("DiscordOutbox", msg_id, update)
    return {"status": status, "attempts": new_attempts}


def action_mark_discord_message_sent(conn, msg_id):
    """Mark a DiscordOutbox message as sent."""
    ensure_discord_outbox_table(conn)
    from datetime import datetime, timezone
    store.update("DiscordOutbox", msg_id, {"status": "sent", "updated_at": datetime.now(timezone.utc).isoformat() + "Z"})


def action_mark_discord_message_failed(conn, msg_id, error):
    """Mark a DiscordOutbox message as failed."""
    ensure_discord_outbox_table(conn)
    from datetime import datetime, timezone
    store.update("DiscordOutbox", msg_id, {"status": "failed", "error": str(error)[:500], "updated_at": datetime.now(timezone.utc).isoformat() + "Z"})


# ----------------------------------------------------------------------------
# Per-category notification preferences (Discord and/or iOS push routing).
# One doc per user (id == user_id), categories nested as a map so a single
# read serves notify() and a single write serves a settings save.
# ----------------------------------------------------------------------------

# The full notification taxonomy — single source of truth in notification_types.py.
# Covers the live-alert categories plus broker health, backtests, agent runs,
# briefs, infra, etc. Defaults preserve today's behavior (every type's Discord
# ON, push off / opt-in).
from notification_types import NOTIFICATION_TYPE_KEYS as NOTIFICATION_CATEGORIES
from notification_types import default_routing as _default_notification_categories
from notification_types import locked_route as _locked_route


def _coerce_route(v):
    if not isinstance(v, dict):
        return {"discord": True, "push": False}
    return {"discord": bool(v.get("discord", True)), "push": bool(v.get("push", False))}


def _merge_notification_categories(stored):
    """Fill a full 9-category matrix from a (possibly partial) stored map,
    ignoring any unknown stored keys."""
    cats = _default_notification_categories()
    if isinstance(stored, dict):
        for c, v in stored.items():
            if c in cats:
                cats[c] = _locked_route(c) or _coerce_route(v)
    return cats


def _validate_notification_categories(categories):
    """Return a full cleaned matrix; raise ValueError on any unknown category."""
    cats = _default_notification_categories()
    for c, v in (categories or {}).items():
        if c not in cats:
            raise ValueError(f"unknown notification category: {c}")
        cats[c] = _locked_route(c) or _coerce_route(v)
    return cats


def _validate_provided_categories(categories):
    """Return cleaned routes for ONLY the provided keys; raise on unknown.

    Unlike _validate_notification_categories this does NOT fill omitted
    categories with defaults — callers overlay it onto the stored matrix so an
    omitted category keeps its stored value (a save from a client that doesn't
    know about a future category can't silently reset it)."""
    out = {}
    for c, v in (categories or {}).items():
        if c not in NOTIFICATION_CATEGORIES:
            raise ValueError(f"unknown notification category: {c}")
        # A locked type (MCP security, finding G-17) keeps its fixed route whatever a session sends.
        out[c] = _locked_route(c) or _coerce_route(v)
    return out


def ensure_notification_preferences_table(conn):
    schema.ensure_schema(tables=["NotificationPreferences"])


def action_get_notification_preferences(conn, user_id):
    """Return ``{"user_id", "categories"}`` with all 9 categories filled in
    (defaults where unset)."""
    ensure_notification_preferences_table(conn)
    doc = store.get("NotificationPreferences", str(user_id))
    stored = doc.get("categories") if isinstance(doc, dict) else None
    return {"user_id": str(user_id), "categories": _merge_notification_categories(stored)}


def action_set_notification_preferences(conn, user_id, categories):
    """Validate + persist preferences. Provided categories are OVERLAID onto the
    stored matrix (omitted categories keep their stored value), so a save from a
    client that doesn't know a future category can't silently reset it. Raises
    ValueError on an unknown category."""
    from datetime import datetime, timezone
    ensure_notification_preferences_table(conn)
    provided = _validate_provided_categories(categories)  # raises on unknown
    existing_doc = store.get("NotificationPreferences", str(user_id))
    stored = existing_doc.get("categories") if isinstance(existing_doc, dict) else None
    merged = _merge_notification_categories(stored)  # full 9, stored values kept
    merged.update(provided)
    doc = {
        "id": str(user_id),
        "user_id": str(user_id),
        "categories": merged,
        "updated_at": datetime.now(timezone.utc).isoformat() + "Z",
    }
    store.insert("NotificationPreferences", doc, conflict="replace")
    return {"user_id": str(user_id), "categories": merged}


# ----------------------------------------------------------------------------
# iOS push device registry (APNs device tokens). One row per device token
# (id == token) so register is idempotent — re-register rewrites the row
# (refreshing last_seen + app_version).
# ----------------------------------------------------------------------------

def _push_device_doc(user_id, token, platform="ios", env="prod", app_version=None, now_iso=None):
    from datetime import datetime, timezone
    now_iso = now_iso or (datetime.now(timezone.utc).isoformat() + "Z")
    return {
        "id": str(token),
        "user_id": str(user_id),
        "device_token": str(token),
        "platform": str(platform or "ios"),
        "env": str(env or "prod"),
        "app_version": app_version,
        "created_at": now_iso,
        "last_seen": now_iso,
    }


def ensure_push_devices_table(conn):
    schema.ensure_schema(tables=["PushDevices"])


def action_register_push_device(conn, user_id, token, platform="ios", env="prod", app_version=None):
    """Idempotently register/refresh an APNs device token (id == token)."""
    ensure_push_devices_table(conn)
    doc = _push_device_doc(user_id, token, platform=platform, env=env, app_version=app_version)
    store.insert("PushDevices", doc, conflict="replace")
    return doc


def action_list_push_devices(conn, user_id, env=None):
    """Return a user's registered devices, optionally filtered by env."""
    ensure_push_devices_table(conn)
    pred = store.P.field("user_id").eq(str(user_id))
    if env:
        pred = pred & store.P.field("env").eq(str(env))
    return list(store.run(store.filter("PushDevices", pred)))


def action_push_device_user_ids(conn):
    """Distinct user_ids that have at least one registered push device.
    Used to resolve the operator for the live-alert push path (single-operator)."""
    ensure_push_devices_table(conn)
    rows = store.pluck(store.run("PushDevices"), "user_id")
    return sorted({row.get("user_id") for row in rows if isinstance(row, dict) and row.get("user_id")})


def action_set_push_device_env(conn, token, env):
    """Correct a device's stored APNs env (e.g. after a fallback-host send
    succeeds), so future sends hit the right host first."""
    ensure_push_devices_table(conn)
    store.update("PushDevices", str(token), {"env": str(env)})
    return {"token": str(token), "env": str(env)}


def action_delete_push_device(conn, token, user_id=None):
    """Remove a device token (logout / APNs 410 prune).

    When ``user_id`` is provided the delete is scoped to that owner (a user
    can't delete another user's token). The internal 410-prune path calls
    without a user_id since it has no user context."""
    ensure_push_devices_table(conn)
    if user_id is not None:
        doc = store.get("PushDevices", str(token))
        if doc and doc.get("user_id") != str(user_id):
            return {"deleted": None, "reason": "not_owner"}
    store.delete("PushDevices", str(token))
    return {"deleted": str(token)}


def next_strategy_id(conn):
    """Return next available integer id for Strategies table."""
    cursor = store.run("Strategies")
    rows = list(cursor)
    if not rows:
        return 1
    ids = [x.get("id") for x in rows if isinstance(x.get("id"), (int, float))]
    if not ids:
        return 1
    return int(max(ids)) + 1


def parse_granularity_to_seconds(s, default_seconds=60):
    """Convert granularity string to seconds (e.g. 1m -> 60, 1h -> 3600)."""
    if s is None:
        return default_seconds
    s = str(s).strip().lower()
    if not s:
        return default_seconds
    if s.isdigit():
        return max(1, int(s))
    num_str = ""
    for c in s:
        if c in "0123456789.":
            num_str += c
        else:
            break
    try:
        num = float(num_str) if num_str else 1.0
    except ValueError:
        return default_seconds
    unit = s[len(num_str) :].strip() or "s"
    if unit.startswith("y"):
        return max(1, int(num * 365 * 24 * 3600))
    if unit.startswith("d"):
        return max(1, int(num * 24 * 3600))
    if unit.startswith("h"):
        return max(1, int(num * 3600))
    if unit.startswith("m"):
        return max(1, int(num * 60))
    if unit.startswith("s"):
        return max(1, int(num))
    return default_seconds


def random_backtest_id():
    return random.randint(100000, 999999)


def insert_backtest_with_unique_id(conn, doc, max_attempts=10):
    for _ in range(max_attempts):
        doc = dict(doc)
        doc["id"] = random_backtest_id()
        try:
            store.insert("BacktestInstances", doc)
            return doc["id"]
        except Exception as e:
            if "Duplicate" in str(e) or "duplicate" in str(e).lower() or "primary key" in str(e).lower():
                continue
            raise
    raise RuntimeError("Could not generate unique backtest id after %d attempts" % max_attempts)


def round_trip_stats(trades):
    """From list of trade dicts, return total_trades, total_buys, total_sells, cycle_pnls, winning, losing, breakeven."""
    if not trades:
        return 0, 0, 0, [], 0, 0, 0
    total_buys = sum(1 for t in trades if (t.get("action") or "").lower() == "buy")
    total_sells = sum(1 for t in trades if (t.get("action") or "").lower() == "sell")

    def ts_key(t):
        ts = t.get("timestamp")
        if ts is None:
            return ""
        return ts.isoformat() if hasattr(ts, "isoformat") else str(ts)

    sorted_trades = sorted(trades, key=ts_key)
    position = {}
    cost_basis = {}
    cycle_pnl_accum = {}
    cycle_pnls = []

    def parse_float(x):
        try:
            return float(x) if x is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    for t in sorted_trades:
        action = (t.get("action") or "").strip().lower()
        ticker = (t.get("ticker") or "").strip().upper()
        if not ticker or action not in ("buy", "sell"):
            continue
        shares = parse_float(t.get("shares"))
        total = parse_float(t.get("total"))
        if ticker not in position:
            position[ticker] = 0.0
            cost_basis[ticker] = 0.0
            cycle_pnl_accum[ticker] = 0.0
        if action == "buy":
            position[ticker] += shares
            cost_basis[ticker] += total
        else:
            if shares <= 0 or position[ticker] <= 0:
                continue
            sell_shares = min(shares, position[ticker])
            cost_sold = cost_basis[ticker] * (sell_shares / position[ticker]) if position[ticker] > 0 else 0.0
            proceeds = total * (sell_shares / shares) if shares else 0.0
            position[ticker] -= sell_shares
            cost_basis[ticker] -= cost_sold
            cycle_pnl_accum[ticker] += proceeds - cost_sold
            if position[ticker] == 0:
                cycle_pnls.append(cycle_pnl_accum[ticker])
                cycle_pnl_accum[ticker] = 0.0
    winning = sum(1 for p in cycle_pnls if p > 0)
    losing = sum(1 for p in cycle_pnls if p < 0)
    breakeven = sum(1 for p in cycle_pnls if p == 0)
    return len(trades), total_buys, total_sells, cycle_pnls, winning, losing, breakeven


# --- Actions (return JSON-serializable data; raise ValueError on error) ---

# Display names for engines (for status table)
ENGINE_DISPLAY_NAMES = {
    "backtest_engine": "Backtest Engine",
    "daily_digest_engine": "Daily Digest Engine",
    "discord_bot": "Discord Bot",
    "nexus_graph_engine": "Nexus Graph Engine",
    "price_engine": "Price Engine",
    "ai_backtest_engine": "AI Backtest Engine",
    "discover_engine": "Discover Engine",
}


def action_engines_status(conn):
    """Return status for all engines from EngineControl. List of { id, name, status, details }."""
    try:
        from engine_control import ALL_ENGINE_IDS, get_engine_doc, ensure_engine_control_table
    except ImportError:
        return {"engines": []}
    ensure_engine_control_table(conn)
    engines = []
    for eid in ALL_ENGINE_IDS:
        doc = get_engine_doc(conn, eid)
        name = ENGINE_DISPLAY_NAMES.get(eid, eid.replace("_", " ").title())
        running = bool(doc.get("running", False) if doc else False)
        terminate = bool(doc.get("terminate", False) if doc else False)
        details_parts = []
        if eid == "price_engine":
            if terminate:
                status = "Stopped (terminate)"
            else:
                status = "Running" if running else "Stopped"
            if doc and doc.get("run_price_service"):
                details_parts.append("broker on")
        elif eid == "discover_engine":
            if terminate:
                status = "Stopped (terminate)"
            else:
                status = "Running" if running else "Stopped"
        elif eid == "ai_backtest_engine":
            if doc and doc.get("paused"):
                status = "Paused"
                details_parts.append("paused")
            else:
                status = "Running" if running else "Stopped"
            if doc:
                if doc.get("resume_at"):
                    details_parts.append("resume @ " + str(doc.get("resume_at", ""))[:19])
                c = doc.get("count_today")
                if c is not None:
                    details_parts.append("today: %d" % int(c))
        elif eid == "daily_digest_engine":
            status = "Running" if running else "Stopped"
            if doc and doc.get("send_now"):
                details_parts.append("send_now")
            last = (doc or {}).get("last_sent_at") or (doc or {}).get("last_morning_at")
            if last:
                details_parts.append("last: " + str(last)[:16])
        elif eid == "nexus_graph_engine":
            status = "Running" if running else "Stopped"
            try:
                nexus_out = action_nexus_status(conn)
                gb = (nexus_out.get("graph_build") or {})
                pct = gb.get("progress_pct")
                if pct is not None:
                    details_parts.append("build %.0f%%" % float(pct))
                phase = (gb.get("stages") or [{}])[-1] if (gb.get("stages")) else {}
                if phase.get("message"):
                    details_parts.append(phase.get("message", "")[:30])
            except Exception:
                pass
        else:
            status = "Running" if running else "Stopped"
        details_str = " · ".join(details_parts) if details_parts else ""
        engines.append({
            "id": eid,
            "name": name,
            "status": status,
            "details": details_str,
        })
    return {"engines": engines}


def action_status(conn):
    tables = store.table_list()
    if "Config" not in tables:
        return {"config": None, "error": "Config table not found", "engines": []}
    config = store.get("Config", "Config")
    config_out = None
    if config is not None:
        keys = ["runPriceService", "terminatePriceService", "terminatePriceBroker", "terminateDiscoverService"]
        config_out = {k: config.get(k) for k in keys}
    engines_out = action_engines_status(conn).get("engines", [])
    return {"config": config_out, "engines": engines_out}


def action_tickers(conn):
    tables = store.table_list()
    if "LivePricesStocks" not in tables:
        return {"tickers": [], "count": 0}
    cursor = store.run("LivePricesStocks")
    rows = list(cursor)
    tickers = [str(row.get("ticker", row.get("id", ""))) for row in rows]
    return {"tickers": tickers, "count": len(tickers)}


def action_add_ticker(conn, symbols):
    if not symbols:
        raise ValueError("At least one symbol required")
    ensure_live_prices_stocks_table(conn)
    added = []
    for sym in symbols:
        ticker = sym.upper().strip()
        if not ticker:
            continue
        store.insert("LivePricesStocks", {"id": ticker, "ticker": ticker}, conflict="replace")
        added.append(ticker)
    return {"added": added}


def action_remove_ticker(conn, symbol):
    if not symbol or not str(symbol).strip():
        raise ValueError("Symbol required")
    ticker = str(symbol).upper().strip()
    result = store.delete("LivePricesStocks", ticker)
    deleted = result.get("deleted", 0)
    return {"removed": deleted > 0, "ticker": ticker}


def action_prices(conn):
    tables = store.table_list()
    if "LivePrices" not in tables:
        return {"prices": []}
    cursor = store.run("LivePrices")
    rows = list(cursor)
    rows_sorted = sorted(rows, key=lambda x: str(x.get("ticker", "")))
    prices = [
        {"ticker": row.get("ticker", row.get("id")), "price": row.get("price")}
        for row in rows_sorted
    ]
    return {"prices": prices, "count": len(prices)}


def action_history(conn, ticker=None, limit=30):
    tables = store.table_list()
    if "PriceHistory" not in tables:
        return {"history": []}
    q = "PriceHistory"
    if ticker:
        sym = ticker.upper().strip()
        if not sym.startswith("T."):
            sym = "T." + sym
        q = store.filter("PriceHistory", {"ticker": sym})
    rows = list(store.run(store.limit(
        store.order_by(q, index="timestamp", desc=True),
        min(int(limit) if limit else 30, 500))))
    history = [
        {
            "ticker": row.get("ticker"),
            "price": row.get("price"),
            "timestamp": row.get("timestamp"),
            "type": row.get("type"),
        }
        for row in rows
    ]
    return {"history": history, "count": len(history)}


def action_instances(conn):
    ensure_instances_table(conn)
    cursor = (
        store.pluck(
            store.run("Instances"),
            "id",
            "name",
            "runCommand",
            "stocks",
            "strategy_id",
            "created_by",
            "brokerage_id",
            "max_usage",
            "kind",
            "crypto_config",
            "crashed",
        )
    )
    rows = list(cursor)
    instances = []
    for row in rows:
        instances.append({
            "id": row.get("id"),
            "name": row.get("name"),
            "runCommand": row.get("runCommand", False),
            "stocks": row.get("stocks") or [],
            "strategy_id": row.get("strategy_id"),
            "created_by": row.get("created_by", "user"),
            "brokerage_id": row.get("brokerage_id"),
            "max_usage": row.get("max_usage"),
            # Additive: lets the equities Instances UI filter out kind='kalshi'
            # bots (which have their own Kalshi-tab workflow). Stock instances
            # have no 'kind', so this is None for them.
            "kind": row.get("kind"),
            # Crypto instances carry a crypto_config blob (band + per-coin fixed
            # allocations). Additive: exposed so the Crypto tab can render the
            # allocation summary + prefill the edit modal without a second fetch.
            # Non-crypto instances have no such key, so this is None for them.
            "crypto_config": row.get("crypto_config"),
            # True when the instance process died (not an operator Stop) and is
            # being held open for log capture — the UI shows a 'crashed' badge.
            "crashed": bool(row.get("crashed", False)),
        })
    return {"instances": instances}


# A ticker is spliced into the child process argv at instance.py:588-594
# (['python', 'broker.py', id, 'live', 'NULL', 'NULL', incr, *symbols]), so an
# unvalidated "symbol" is an argument to the process that trades real money.
# Letters, digits, dot and dash, and it MUST start with a letter -- which is
# what rules out "--initial-cash" and every other flag.
#
# The optional "/QUOTE" tail is the crypto pair form ("BTC/USD"): the same
# stocks list carries a crypto instance's fixed universe. The quote leg is
# letters and digits only, so the slash can never begin a path segment and
# "A/../../ET" is still refused.
TICKER_PATTERN = r"^[A-Z][A-Z0-9.\-]{0,9}(/[A-Z0-9]{1,10})?$"
_TICKER_RE = re.compile(TICKER_PATTERN)


def validate_ticker(symbol):
    """Return the upper-cased ticker, or raise ValueError.

    Upper-casing first is deliberate: the rest of the system stores tickers
    upper-case, so validating the lower-cased input would let a symbol through
    in one form and store it in another.
    """
    sym = str(symbol or "").strip().upper()
    if not _TICKER_RE.match(sym):
        raise ValueError(
            "Invalid ticker symbol: %r (letters, digits, '.' and '-', starting "
            "with a letter, max 10 characters, with an optional '/QUOTE' pair "
            "leg)" % (symbol,)
        )
    return sym


def validate_tickers(symbols):
    """Validate a whole symbol list, preserving order and dropping blanks."""
    out = []
    for raw in symbols or []:
        if not str(raw or "").strip():
            continue
        out.append(validate_ticker(raw))
    return out


class InstanceExistsError(ValueError):
    """POST /instances named an id that is already taken.

    A ValueError subclass so any existing caller that catches ValueError still
    catches it; the API boundary maps it to 409 before the 400 branch.
    """


def action_create_instance(
    conn,
    instance_id,
    name=None,
    strategy_id=None,
    key=None,
    secret=None,
    granularity_time_increment=60,
    run_command=False,
    created_by="user",
    brokerage_id=None,
    max_usage=None,
    kind=None,
    crypto_config=None,
    stocks=None,
):
    if not instance_id or not str(instance_id).strip():
        raise ValueError("Instance ID required")
    instance_id = str(instance_id).strip()
    ensure_instances_table(conn)
    granularity_sec = (
        parse_granularity_to_seconds(granularity_time_increment)
        if granularity_time_increment is not None
        else 60
    )
    kind_normalized = str(kind or "").strip().lower()
    non_equity_compatibility = kind_normalized in {"crypto", "kalshi"}
    key_val = (key or "").strip()
    secret_val = (secret or "").strip()
    if not non_equity_compatibility and (key_val or secret_val):
        raise ValueError(
            "Stock credentials cannot be stored on an instance; use a linked Alpaca brokerage"
        )
    # Preserve the existing non-equity compatibility path. Equity instances
    # never copy credentials from arguments or process environment.
    if non_equity_compatibility:
        if not key_val:
            key_val = (os.environ.get("APCA_API_KEY_ID") or os.environ.get("KEY") or "").strip()
        if not secret_val:
            secret_val = (os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("SECRET") or "").strip()
    # Create means create — checked after the cheap argument validation, so a
    # malformed request never costs a database round trip.
    if store.get("Instances", instance_id) is not None:
        raise InstanceExistsError("Instance already exists: %s" % instance_id)
    doc = {
        "id": instance_id,
        "runCommand": bool(run_command),
        "stocks": [],
        "granularity_time_increment": granularity_sec,
        "created_by": created_by if created_by in ("ai", "user") else "user",
    }
    if non_equity_compatibility:
        doc["key"] = key_val
        doc["secret"] = secret_val
    if name:
        doc["name"] = name
    if brokerage_id:
        doc["brokerage_id"] = str(brokerage_id)
    if max_usage is not None:
        try:
            doc["max_usage"] = float(max_usage)
        except (TypeError, ValueError):
            pass
    if strategy_id is not None:
        try:
            doc["strategy_id"] = int(strategy_id)
        except (TypeError, ValueError):
            pass
    # Crypto instances (kind="crypto") run through the SAME broker with kind-gated
    # branches. Carry the crypto_config (band + risk knobs) and an optional fixed
    # symbol universe; empty/omitted stocks ⇒ the strategy auto-discovers coins.
    if stocks:
        doc["stocks"] = validate_tickers(stocks)
    if kind:
        doc["kind"] = str(kind).strip()
    if crypto_config is not None:
        try:
            doc["crypto_config"] = dict(crypto_config)
        except (TypeError, ValueError):
            doc["crypto_config"] = {}
    # Create means create. This used to be conflict="replace", so re-posting an
    # existing id silently replaced the whole row -- linked brokerage, strategy
    # id, symbol list and run flag of a live instance, gone, with a 200. The
    # existence check answers the common case with a clean 409; conflict="error"
    # closes the race between the check and the write.
    res = store.insert("Instances", doc, conflict="error")
    if res.get("errors"):
        first = str(res.get("first_error") or "")
        if "duplicate" in first.lower() or "unique" in first.lower() or "conflict" in first.lower():
            raise InstanceExistsError("Instance already exists: %s" % instance_id)
        raise ValueError(first or "Could not create instance")
    return {"id": instance_id, "name": name, "strategy_id": doc.get("strategy_id")}


def action_edit_instance(
    conn,
    instance_id,
    name=None,
    granularity_time_increment=None,
    max_usage=None,
    brokerage_id=None,
    crypto_config=None,
    stocks=None,
    initial_value=None,
    clean_room_mode=None,
    market_data_stream=None,
):
    if not instance_id or not str(instance_id).strip():
        raise ValueError("Instance ID required")
    instance_id = str(instance_id).strip()

    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)

    instance_id_actual = doc.get("id", instance_id)
    updates = {}

    if name is not None:
        n = str(name).strip()
        updates["name"] = n if n else None

    if granularity_time_increment is not None:
        updates["granularity_time_increment"] = parse_granularity_to_seconds(granularity_time_increment)

    if max_usage is not None:
        try:
            updates["max_usage"] = float(max_usage)
        except (TypeError, ValueError):
            raise ValueError("max_usage must be a number")

    if brokerage_id is not None:
        bid = str(brokerage_id).strip()
        if bid:
            _ensure_brokerage_accounts_table(conn)
            brok = store.get(BROKERAGE_ACCOUNTS_TABLE, bid)
            if brok is None:
                raise ValueError("Brokerage account not found: %s" % bid)
            updates["brokerage_id"] = bid
        else:
            updates["brokerage_id"] = None

    # Crypto instances: allow editing the allocation config + fixed universe.
    if crypto_config is not None:
        try:
            updates["crypto_config"] = dict(crypto_config)
        except (TypeError, ValueError):
            raise ValueError("crypto_config must be an object")
    if stocks is not None:
        updates["stocks"] = validate_tickers(stocks)

    # The clean-room baseline (instance.py:_assert_clean_room_initial_value,
    # broker.py's adapter build). `None` means "not supplied" and must leave
    # the stored value alone -- renaming an instance cannot be allowed to
    # erase the reference its drawdown circuit is measured against.
    if initial_value is not None:
        try:
            baseline = float(initial_value)
        except (TypeError, ValueError):
            raise ValueError("initial_value must be a number")
        # `not > 0` and not `<= 0`: it also rejects NaN, which compares false
        # against everything and would otherwise be stored as a baseline.
        if not baseline > 0:
            raise ValueError("initial_value must be greater than 0")
        updates["initial_value"] = baseline

    if clean_room_mode is not None:
        updates["clean_room_mode"] = bool(clean_room_mode)

    # broker.py reads this at live boot (_market_data_stream_enabled).
    if market_data_stream is not None:
        updates["market_data_stream"] = bool(market_data_stream)

    if not updates:
        raise ValueError("No editable fields provided")

    store.update("Instances", instance_id_actual, updates)
    return action_get_instance(conn, instance_id_actual)


def action_delete_instance(conn, instance_id, force=False):
    if not instance_id or not str(instance_id).strip():
        raise ValueError("Instance ID required")
    instance_id = instance_id.strip()
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        return {"deleted": False, "id": instance_id}
    instance_id_actual = doc.get("id", instance_id)
    strategy_id = doc.get("strategy_id")
    if strategy_id is not None and not force:
        instances_using = list(
            store.run(store.filter("Instances", {"strategy_id": strategy_id}))
        )
        if any(str(i.get("id")) == str(instance_id_actual) for i in instances_using):
            strat_doc = store.get("Strategies", strategy_id)
            strat_name = strat_doc.get("name", strategy_id) if strat_doc else strategy_id
            raise ValueError(
                "Instance is linked to strategy id=%s '%s'. Use force=true to delete anyway."
                % (strategy_id, strat_name)
            )
    store.delete("Instances", instance_id_actual)
    return {"deleted": True, "id": instance_id_actual}


def action_add_stock(conn, instance_id, symbol):
    if not instance_id or not symbol:
        raise ValueError("Instance ID and symbol required")
    instance_id = instance_id.strip()
    # Re-validated here, not only at the API body: the CLI and the chatbot
    # reach this action without passing through a Pydantic model.
    symbol = validate_ticker(symbol)
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    stocks = list(doc.get("stocks") or [])
    if symbol in stocks:
        return {"added": False, "message": "Symbol already in instance", "stocks_count": len(stocks)}
    stocks.append(symbol)
    store.update("Instances", instance_id_actual, {"stocks": stocks})
    ensure_live_prices_stocks_table(conn)
    if store.get("LivePricesStocks", symbol) is None:
        store.insert("LivePricesStocks", {"id": symbol, "ticker": symbol})
    return {"added": True, "symbol": symbol, "stocks_count": len(stocks)}


def action_remove_stock(conn, instance_id, symbol):
    if not instance_id or not symbol:
        raise ValueError("Instance ID and symbol required")
    instance_id = instance_id.strip()
    symbol = symbol.strip().upper()
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    stocks = list(doc.get("stocks") or [])
    if symbol not in stocks:
        return {"removed": False, "message": "Symbol not in instance", "stocks_count": len(stocks)}
    stocks = [s for s in stocks if str(s).strip().upper() != symbol]
    store.update("Instances", instance_id_actual, {"stocks": stocks})
    return {"removed": True, "symbol": symbol, "stocks_count": len(stocks)}


def action_start_instance(conn, instance_id):
    if not instance_id or not str(instance_id).strip():
        raise ValueError("Instance ID required")
    instance_id = instance_id.strip()
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    import datetime
    store.update("Instances", instance_id_actual, {
        "runCommand": True,
        "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
    })
    return {"started": True, "id": instance_id_actual}


def action_stop_instance(conn, instance_id):
    if not instance_id or not str(instance_id).strip():
        raise ValueError("Instance ID required")
    instance_id = instance_id.strip()
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    store.update("Instances", instance_id_actual, {
        "runCommand": False,
        "started_at": None,
    })
    return {"stopped": True, "id": instance_id_actual}


def action_get_instance(conn, instance_id):
    """Return full instance detail: strategy, brokerage, backtests, uptime."""
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)

    # Strategy details
    strategy = None
    sid = doc.get("strategy_id")
    if sid is not None:
        try:
            strategy = action_get_strategy(conn, sid)
        except Exception:
            pass

    # Brokerage details
    brokerage = None
    bid = doc.get("brokerage_id")
    if bid:
        try:
            _ensure_brokerage_accounts_table(conn)
            brok_doc = store.get(BROKERAGE_ACCOUNTS_TABLE, bid)
            if brok_doc:
                brokerage = _mask_brokerage_doc(brok_doc)
        except Exception:
            pass

    # Optional market-data brokerage (separate Alpaca row for bars/news fetches).
    data_brokerage = None
    data_bid = doc.get("alpaca_data_brokerage_id")
    if data_bid:
        try:
            _ensure_brokerage_accounts_table(conn)
            data_doc = store.get(BROKERAGE_ACCOUNTS_TABLE, data_bid)
            if data_doc:
                data_brokerage = _mask_brokerage_doc(data_doc)
        except Exception:
            pass

    # Backtests for this instance
    backtests = []
    try:
        ensure_backtest_instances_table(conn)
        tables = store.table_list()
        # Use the "instance" secondary index when present — same
        # optimisation as action_list_backtests. Falls back to filter()
        # when the index isn't ready (e.g. first deploy of that index).
        # Without this, the instance detail page scanned the entire
        # BacktestInstances table on every load, which gets slow once
        # an instance has dozens of historical backtests.
        _bt_instance_filter = str(doc.get("id", instance_id))
        try:
            _bt_idx = set(store.index_list("BacktestInstances"))
        except Exception:
            _bt_idx = set()
        if "instance" in _bt_idx:
            bt_rows = list(
                store.get_all("BacktestInstances", _bt_instance_filter,
                              index="instance")
            )
        else:
            bt_rows = list(
                store.run(store.filter(
                    "BacktestInstances",
                    {"instance": _bt_instance_filter}))
            )
        from db import store as _store
        import backtest_result_store as _brs
        # BacktestResults lives in Postgres now; the ReQL table_list above
        # only answers for BacktestInstances.
        has_results = "BacktestResults" in _store.table_list()
        for row in bt_rows:
            rid = row.get("id")
            result_doc = None
            if has_results:
                # status, pnl, pnl_percent and progress only: the metadata row
                # carries pnl, the hot row carries status and progress, and no
                # step row is fetched for any of them.
                result_doc = _store.get("BacktestResults", rid)
                if result_doc is not None:
                    result_doc = dict(result_doc)
                    result_doc.update(_brs.read_progress(rid) or {})
            status = str(row.get("status", "queued"))
            pnl = pnl_pct = progress = None
            if result_doc:
                status = str(result_doc.get("status") or status)
                pnl = result_doc.get("pnl")
                pnl_pct = result_doc.get("pnl_percent")
                progress = result_doc.get("progress")
            backtests.append({
                "id": rid,
                "stocks": row.get("stocks") or [],
                "start_date": str(row.get("start-date", ""))[:10],
                "end_date": str(row.get("end-date", ""))[:10],
                "granularity": row.get("granularity_sec"),
                "initial_cash": row.get("initial_cash"),
                "status": status,
                "pnl": pnl,
                "pnl_percent": pnl_pct,
                "progress": progress,
            })
        backtests.sort(key=lambda x: x.get("id") or 0, reverse=True)
    except Exception:
        pass

    # Uptime
    started_at = doc.get("started_at")
    uptime_seconds = None
    if doc.get("runCommand"):
        try:
            import datetime as _dt

            dt = None
            if started_at:
                sa = started_at if isinstance(started_at, str) else str(started_at)
                dt = _dt.datetime.fromisoformat(sa.replace("Z", "+00:00"))
            else:
                # Legacy fallback from instance.py (`r.now()` stored in `uptimeStart`)
                uptime_start = doc.get("uptimeStart")
                if isinstance(uptime_start, dict):
                    epoch = uptime_start.get("epoch_time")
                    if epoch is not None:
                        dt = _dt.datetime.fromtimestamp(float(epoch), tz=_dt.timezone.utc)
                elif isinstance(uptime_start, str) and uptime_start.strip():
                    dt = _dt.datetime.fromisoformat(uptime_start.replace("Z", "+00:00"))

            if dt is not None:
                # Treat naive timestamps as UTC (how `started_at` is currently written).
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=_dt.timezone.utc)
                now = _dt.datetime.now(_dt.timezone.utc)
                uptime_seconds = max(0, int((now - dt).total_seconds()))
        except Exception:
            pass

    return {
        "id": doc.get("id"),
        "name": doc.get("name"),
        "runCommand": doc.get("runCommand", False),
        # True when the process died (not an operator Stop) and is held open for
        # log capture; the UI shows a 'crashed' badge.
        "crashed": bool(doc.get("crashed", False)),
        "stocks": doc.get("stocks") or [],
        "strategy_id": sid,
        "strategy": strategy,
        # Crypto instances: return kind + crypto_config so the detail view / edit
        # modal can read the band + strategy + allocations back after a save
        # WITHOUT a separate list-endpoint backfill (the list endpoint also
        # includes these). Absent for equity instances.
        "kind": doc.get("kind"),
        "crypto_config": doc.get("crypto_config") or None,
        "brokerage_id": bid,
        "brokerage": brokerage,
        "alpaca_data_brokerage_id": data_bid,
        "alpaca_data_brokerage": data_brokerage,
        "max_usage": doc.get("max_usage"),
        "granularity_time_increment": doc.get("granularity_time_increment"),
        "created_by": doc.get("created_by", "user"),
        # The live-start surface. PATCH /instances writes the clean-room
        # baseline and POST /instances/{id}/readiness-waiver writes the
        # report, but this projection is a whitelist -- so neither was
        # readable, and an operator could only see what they had just set by
        # querying the database directly. The keys are always present (null
        # when unset) so a client can tell "no report on this instance" from
        # "an API build too old to say". Environment overrides
        # (LIVE_CLEAN_ROOM_MODE / LIVE_INITIAL_VALUE) still beat the row at
        # launch; these are the stored values, not the effective ones.
        "initial_value": doc.get("initial_value"),
        "clean_room_mode": bool(doc.get("clean_room_mode", False)),
        "live_readiness_report": doc.get("live_readiness_report") or None,
        "live_readiness_waived_at": doc.get("live_readiness_waived_at"),
        "live_readiness_waived_by": doc.get("live_readiness_waived_by"),
        # When the launcher last carried the standing waiver forward onto a
        # newly deployed image, and which image it came from. Null on an
        # instance whose waiver has never outlived a deploy.
        "live_readiness_rebound_at": doc.get("live_readiness_rebound_at"),
        "live_readiness_rebound_from": doc.get("live_readiness_rebound_from"),
        "started_at": started_at,
        "uptime_seconds": uptime_seconds,
        "backtests": backtests,
    }


def action_ensure_ai_alpaca_brokerage(conn):
    """Create (or find existing) Alpaca brokerage for the AI engine using env vars. Returns brokerage ID or None."""
    key = (os.environ.get("APCA_API_KEY_ID") or os.environ.get("KEY") or "").strip()
    secret = (os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("SECRET") or "").strip()
    if not key or not secret:
        return None
    _ensure_brokerage_accounts_table(conn)
    existing = list(store.run(store.filter(
        BROKERAGE_ACCOUNTS_TABLE, {"account_name": "AI Engine (Alpaca)"})))
    if existing:
        return existing[0].get("id")
    try:
        result = action_link_alpaca(conn, "AI Engine (Alpaca)", key, secret, paper=True)
        return (result.get("account") or {}).get("id")
    except Exception:
        return None


def action_terminate_price(conn):
    """Set EngineControl.price_engine.terminate=True so price engine exits. Keeps Config in sync for backward compat."""
    try:
        from engine_control import ENGINE_ID_PRICE, ensure_engine_control_table, update_engine_doc
        ensure_engine_control_table(conn)
        update_engine_doc(conn, ENGINE_ID_PRICE, {"terminate": True})
    except Exception:
        pass
    store.update("Config", "Config", {"terminatePriceService": True})
    return {"ok": True}


def action_terminate_discover(conn):
    """Set EngineControl.discover_engine.terminate=True so discover engine exits."""
    try:
        from engine_control import ENGINE_ID_DISCOVER, ensure_engine_control_table, update_engine_doc
        ensure_engine_control_table(conn)
        update_engine_doc(conn, ENGINE_ID_DISCOVER, {"terminate": True, "running": False})
    except Exception:
        pass
    store.update("Config", "Config", {"terminateDiscoverService": True})
    return {"ok": True}


def action_start_broker(conn):
    """Set EngineControl.price_engine.run_price_service=True so price engine starts broker."""
    try:
        from engine_control import ENGINE_ID_PRICE, ensure_engine_control_table, update_engine_doc
        ensure_engine_control_table(conn)
        update_engine_doc(conn, ENGINE_ID_PRICE, {"run_price_service": True})
    except Exception:
        pass
    store.update("Config", "Config", {"runPriceService": True})
    return {"ok": True}


# --- Discover Engine (EngineControl.discover_engine) ---

try:
    from engine_control import ENGINE_ID_DISCOVER as DISCOVER_ENGINE_ID
except ImportError:
    DISCOVER_ENGINE_ID = "discover_engine"


def ensure_discover_control_table(conn):
    ensure_engine_control_table(conn)


def action_discover_control_get(conn):
    ensure_discover_control_table(conn)
    doc = get_engine_doc(conn, DISCOVER_ENGINE_ID)
    if doc is None:
        return {"running": False, "terminate": False}
    return {
        "running": bool(doc.get("running", False)),
        "terminate": bool(doc.get("terminate", False)),
    }


def action_discover_control_set(conn, running=None):
    """Start or stop the discover engine. Normal stop clears terminate."""
    ensure_discover_control_table(conn)
    update = {}
    if running is not None:
        update["running"] = bool(running)
        update["terminate"] = False
        try:
            store.update("Config", "Config", {"terminateDiscoverService": False})
        except Exception:
            pass
    if update:
        update_engine_doc(conn, DISCOVER_ENGINE_ID, update)
    return action_discover_control_get(conn)


# --- AI Backtesting Agent (EngineControl.ai_backtest_engine) ---

try:
    from engine_control import (
        ENGINE_ID_AI_BACKTEST as AGENT_ENGINE_ID,
        ensure_engine_control_table,
        get_engine_doc,
        update_engine_doc,
    )
except ImportError:
    AGENT_ENGINE_ID = "ai_backtest_engine"
    def ensure_engine_control_table(conn): pass
    def get_engine_doc(conn, eid): return None
    def update_engine_doc(conn, eid, update): pass


def ensure_agent_control_table(conn):
    ensure_engine_control_table(conn)


def ensure_ai_backtesting_results_table(conn):
    schema.ensure_schema(tables=["AIBacktestingResults"])


def action_agent_control_get(conn):
    ensure_agent_control_table(conn)
    doc = get_engine_doc(conn, AGENT_ENGINE_ID)
    if doc is None:
        return {"running": False, "last_run_date": None, "count_today": 0, "resume_at": None}
    return {
        "running": bool(doc.get("running")),
        "paused": bool(doc.get("paused")),
        "last_run_date": doc.get("last_run_date"),
        "count_today": int(doc.get("count_today") or 0),
        "resume_at": doc.get("resume_at"),
        "special_request": (doc.get("special_request") or "").strip() or None,
    }


def action_agent_control_set(conn, running=None, paused=None, special_request=None):
    """Update running and/or paused. Pass None to leave unchanged.
    special_request: optional instruction for strategy generation (e.g. "include nexus in each"); set when starting agent, cleared when stopping.
    When paused=True is set, ensures running=True (agent stays alive while paused).
    When resume_at is set, running is preserved as True.
    When paused=True, running cannot be set to False."""
    ensure_agent_control_table(conn)
    update = {}
    
    # Get current state to check resume_at and paused
    current = get_engine_doc(conn, AGENT_ENGINE_ID)
    has_resume_at = current and current.get("resume_at")
    is_paused = current and current.get("paused", False)
    resume_at_cleared_at_str = current and current.get("resume_at_cleared_at")
    
    # Check if resume_at was recently cleared (within last 60 seconds) - prevent running=False during this window
    resume_at_recently_cleared = False
    if resume_at_cleared_at_str:
        try:
            from datetime import datetime, timedelta, timezone
            cleared_at = datetime.fromisoformat(resume_at_cleared_at_str.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc).replace(tzinfo=cleared_at.tzinfo) if cleared_at.tzinfo else datetime.now(timezone.utc)
            if (now - cleared_at).total_seconds() < 60:  # Within 60 seconds
                resume_at_recently_cleared = True
        except Exception:
            pass
    
    if running is not None:
        if not running:
            # Explicit stop always wins — clear paused and resume_at too so the
            # agent process and watcher both see a clean stopped state.
            update["running"] = False
            update["paused"] = False
            update["resume_at"] = None
        else:
            update["running"] = True
            # If setting running=True, clear resume_at (no longer needed)
            update["resume_at"] = None

    if paused is not None:
        update["paused"] = bool(paused)
        # When setting paused=True, ensure running=True (agent stays alive while paused)
        if paused is True:
            update["running"] = True

    if special_request is not None:
        update["special_request"] = (special_request or "").strip() or None
    if update.get("running") is False:
        # When stopping agent, clear special_request so next start is fresh
        update["special_request"] = None

    if update:
        update_engine_doc(conn, AGENT_ENGINE_ID, update)

    # When agent is stopped, clean up all stale running state
    if update.get("running") is False:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat() + "Z"
        # Mark stale running cycle log entries as stopped
        try:
            ensure_agent_cycle_log_table(conn)
            store.update(AGENT_CYCLE_LOG_TABLE,
                         store.filter(AGENT_CYCLE_LOG_TABLE,
                                      {"status": "running"}),
                         {"status": "stopped", "updated_at": now})
        except Exception:
            pass
        # Stop all running backtests and mark BacktestResults as stopped
        try:
            action_stop_all_backtests(conn)
        except Exception:
            pass

    return action_agent_control_get(conn)


def action_resume_timer(conn, days=0, hours=0, minutes=0, seconds=0):
    """Schedule agent to resume after specified time. Returns updated control state.
    Sets running=True so container stays alive; agent will check resume_at and wait."""
    from datetime import datetime, timedelta, timezone
    ensure_agent_control_table(conn)
    total_seconds = (days * 86400) + (hours * 3600) + (minutes * 60) + seconds
    if total_seconds <= 0:
        raise ValueError("Total time must be greater than 0")
    resume_at = datetime.now(timezone.utc) + timedelta(seconds=total_seconds)
    update_engine_doc(conn, AGENT_ENGINE_ID, {
        "resume_at": resume_at.isoformat() + "Z",
        "running": True,
        "paused": False,
    })
    return action_agent_control_get(conn)


def action_agent_restart(conn, special_request=None, delay_seconds=5):
    """Restart the agent: stop, wait, then start (with optional special_request).
    Returns dict with status info. The actual container stop/start is handled by the changefeed in server.py."""
    import time as _time
    ensure_agent_control_table(conn)
    # Stop
    action_agent_control_set(conn, running=False)
    # Wait for container to stop
    _time.sleep(delay_seconds)
    # Start with optional special_request
    action_agent_control_set(conn, running=True, special_request=special_request)
    result = action_agent_control_get(conn)
    result["restarted"] = True
    result["delay_seconds"] = delay_seconds
    return result


def action_agent_increment_backtest_count(conn):
    """Increment count_today; if last_run_date is not today (UTC), reset count_today to 0 first. Returns new count_today."""
    from datetime import datetime, timezone
    ensure_agent_control_table(conn)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    doc = get_engine_doc(conn, AGENT_ENGINE_ID)
    if not doc:
        return 0
    last = doc.get("last_run_date")
    count = int(doc.get("count_today") or 0)
    if last != today:
        count = 0
    count += 1
    update_engine_doc(conn, AGENT_ENGINE_ID, {"count_today": count, "last_run_date": today})
    return count


def action_list_ai_backtest_results(conn, limit=100):
    ensure_ai_backtesting_results_table(conn)
    cursor = store.run(store.limit(store.order_by(
        "AIBacktestingResults", index="created_at", desc=True), limit))
    rows = list(cursor)
    return {"results": rows}


def action_list_ai_backtest_results_since(conn, since_iso: str, limit=200):
    """List AI backtest results with created_at >= since_iso (ISO string). For digest summaries."""
    ensure_ai_backtesting_results_table(conn)
    cursor = store.run(store.limit(store.order_by(store.filter(
        "AIBacktestingResults",
        store.P.field("created_at").ge(since_iso)),
        index="created_at", desc=True), limit))
    rows = list(cursor)
    return {"results": rows}


def action_insert_ai_backtest_result(
    conn,
    strategy_snapshot,
    backtest_id,
    instance_id,
    strategy_id,
    overall_profit,
    pnl_percent,
    pnl_per_stock,
    pnl_percent_per_stock,
    stock_price_change,
    start_date,
    end_date,
    stocks_used,
    status="passed",
    agent_notes=None,
):
    ensure_ai_backtesting_results_table(conn)
    import uuid
    from datetime import datetime, timezone
    doc = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat() + "Z",
        "strategy_snapshot": strategy_snapshot,
        "backtest_id": backtest_id,
        "instance_id": instance_id,
        "strategy_id": strategy_id,
        "overall_profit": overall_profit,
        "pnl_percent": pnl_percent,
        "pnl_per_stock": pnl_per_stock or {},
        "pnl_percent_per_stock": pnl_percent_per_stock or {},
        "stock_price_change": stock_price_change or {},
        "start_date": start_date,
        "end_date": end_date,
        "stocks_used": stocks_used or [],
        "status": status,
        "agent_notes": agent_notes,
    }
    store.insert("AIBacktestingResults", doc)
    return doc


AGENT_BEST_ID = "best"
AGENT_TOP5_ID = "top5"
AGENT_TOP5_SIZE = 5


def ensure_agent_best_table(conn):
    schema.ensure_schema(tables=["AgentBest"])


def _normalize_snapshot_to_strategies(strategy_snapshot):
    """Convert agent strategy_snapshot (name, strategies) to Strategies table format (list of sub-strategy dicts)."""
    raw = (strategy_snapshot or {}).get("strategies") or []
    normalized = []
    for s in raw:
        item = _normalize_strategy_payload_item(s, strict=True)
        if item is not None:
            normalized.append(item)
    return normalized


def action_agent_get_best(conn):
    """Return the current best strategy (from Strategies table with tag Best). Returns None if no best set."""
    ensure_agent_best_table(conn)
    ensure_strategies_table(conn)
    best_doc = store.get("AgentBest", AGENT_BEST_ID)
    if not best_doc:
        return None
    sid = best_doc.get("strategy_id")
    if sid is None:
        return None
    strat = store.get("Strategies", sid)
    if not strat:
        return None
    normalized_array = []
    for strategy_doc in (strat.get("strategies") or []):
        normalized_item = _normalize_strategy_payload_item(strategy_doc, strict=False)
        if normalized_item is not None:
            normalized_array.append(normalized_item)
    return {
        "id": strat.get("id"),
        "name": strat.get("name"),
        "strategies": normalized_array,
        "tags": strat.get("tags") or [],
        "strategy_snapshot": best_doc.get("strategy_snapshot"),
        "overall_profit": best_doc.get("overall_profit"),
        "pnl_percent": best_doc.get("pnl_percent"),
        "updated_at": best_doc.get("updated_at"),
        "results_summary": best_doc.get("results_summary"),
    }


def action_agent_set_best(conn, strategy_snapshot, overall_profit, pnl_percent, results_summary=None):
    """Persist strategy as best in Strategies with tag Best and update AgentBest. Caller decides when to set (e.g. after LLM best-selection)."""
    from datetime import datetime, timezone
    ensure_agent_best_table(conn)
    ensure_strategies_table(conn)
    overall_profit = float(overall_profit) if overall_profit is not None else 0.0
    pnl_percent = float(pnl_percent) if pnl_percent is not None else 0.0
    strategies_list = _normalize_snapshot_to_strategies(strategy_snapshot)
    if not strategies_list:
        return {"set": False, "reason": "invalid strategy_snapshot"}
    # Clear Best tag from any strategy that has it
    for row in store.run("Strategies"):
        tags = row.get("tags") or []
        if isinstance(tags, list) and "Best" in tags:
            store.update("Strategies", row["id"], {"tags": []})
    # Find or create "Agent Best" strategy
    agent_best_row = None
    for row in store.run("Strategies"):
        if (row.get("name") or "").strip() == "Agent Best":
            agent_best_row = row
            break
    now = datetime.now(timezone.utc).isoformat() + "Z"
    if agent_best_row:
        sid = agent_best_row["id"]
        store.update("Strategies", sid, {
            "strategies": strategies_list,
            "tags": ["Best"],
        })
    else:
        next_id = next_strategy_id(conn)
        store.insert("Strategies", {
            "id": next_id,
            "name": "Agent Best",
            "strategies": strategies_list,
            "tags": ["Best"],
        })
        sid = next_id
    doc = {
        "id": AGENT_BEST_ID,
        "strategy_id": sid,
        "strategy_snapshot": strategy_snapshot,
        "overall_profit": overall_profit,
        "pnl_percent": pnl_percent,
        "updated_at": now,
    }
    if results_summary is not None:
        doc["results_summary"] = results_summary
    store.insert("AgentBest", doc, conflict="replace")
    return {"set": True, "strategy_id": sid, "overall_profit": overall_profit, "pnl_percent": pnl_percent}


# --- Agent Top-5 ---

def ensure_agent_top5_table(conn):
    schema.ensure_schema(tables=["AgentTop5"])


def action_agent_get_top5(conn):
    """Return the current top-5 strategies, sorted rank 1 (best) to 5 (worst).
    Auto-seeds from AIBacktestingResults if the table is empty."""
    from datetime import datetime, timezone

    ensure_agent_top5_table(conn)
    doc = store.get("AgentTop5", AGENT_TOP5_ID)
    entries = list(doc.get("entries") or []) if doc else []

    # Auto-seed from existing results if empty
    if not entries:
        ensure_ai_backtesting_results_table(conn)
        cursor = (
            store.run(store.limit(store.order_by(
                "AIBacktestingResults", index="pnl_percent", desc=True),
                AGENT_TOP5_SIZE))
        )
        rows = list(cursor)
        if rows:
            now = datetime.now(timezone.utc).isoformat() + "Z"
            entries = []
            for i, row in enumerate(rows):
                snap = row.get("strategy_snapshot") or {}
                entries.append({
                    "strategy_snapshot": snap,
                    "overall_profit": row.get("overall_profit"),
                    "pnl_percent": row.get("pnl_percent"),
                    "strategy_id": row.get("strategy_id"),
                    "backtest_id": row.get("backtest_id"),
                    "results_summary": row.get("results_summary"),
                    "updated_at": row.get("created_at") or now,
                    "rank": i + 1,
                })
            store.insert("AgentTop5", {"id": AGENT_TOP5_ID, "entries": entries, "updated_at": now},
                conflict="replace",)

    return {"top5": entries}


def action_agent_update_top5(
    conn,
    strategy_snapshot,
    overall_profit,
    pnl_percent,
    strategy_id=None,
    backtest_id=None,
    results_summary=None,
):
    """
    Compare candidate against current top-5 (ranked by pnl_percent desc).
    If candidate qualifies, insert it, re-sort, keep best AGENT_TOP5_SIZE.
    Returns: {"entered": bool, "rank": int|None, "dethroned": str|None, "top5": [...]}
    """
    from datetime import datetime, timezone

    ensure_agent_top5_table(conn)
    overall_profit = float(overall_profit) if overall_profit is not None else 0.0
    pnl_percent    = float(pnl_percent)    if pnl_percent    is not None else 0.0

    doc = store.get("AgentTop5", AGENT_TOP5_ID)
    entries = list(doc.get("entries") or []) if doc else []

    # Check if candidate qualifies (better than worst, or list not full)
    worst_pct = min(float(e.get("pnl_percent") or 0) for e in entries) if entries else None
    if len(entries) >= AGENT_TOP5_SIZE and (worst_pct is not None and pnl_percent <= worst_pct):
        return {"entered": False, "rank": None, "dethroned": None, "top5": entries}

    # Find entry that will be dethroned (the current worst)
    dethroned_name = None
    if len(entries) >= AGENT_TOP5_SIZE:
        worst_entry = min(entries, key=lambda e: float(e.get("pnl_percent") or 0))
        dethroned_name = (worst_entry.get("strategy_snapshot") or {}).get("name") or "Strategy #%s" % worst_entry.get("strategy_id", "?")
        entries = [e for e in entries if e is not worst_entry]

    now = datetime.now(timezone.utc).isoformat() + "Z"
    new_entry = {
        "strategy_snapshot": strategy_snapshot,
        "overall_profit": overall_profit,
        "pnl_percent": pnl_percent,
        "strategy_id": strategy_id,
        "backtest_id": backtest_id,
        "results_summary": results_summary,
        "updated_at": now,
    }
    entries.append(new_entry)
    # Sort by pnl_percent desc, assign ranks
    entries.sort(key=lambda e: float(e.get("pnl_percent") or 0), reverse=True)
    for i, e in enumerate(entries):
        e["rank"] = i + 1

    new_rank = next(i + 1 for i, e in enumerate(entries) if e is new_entry)

    store.insert("AgentTop5", {"id": AGENT_TOP5_ID, "entries": entries, "updated_at": now},
        conflict="replace",)
    return {"entered": True, "rank": new_rank, "dethroned": dethroned_name, "top5": entries}


# --- Daily Digest Engine (EngineControl.daily_digest_engine) ---

try:
    from engine_control import ENGINE_ID_DAILY_DIGEST as DIGEST_ENGINE_ID
except ImportError:
    DIGEST_ENGINE_ID = "daily_digest_engine"

DIGEST_CONTROL_ID = DIGEST_ENGINE_ID  # alias for callers that use this name


def ensure_digest_control_table(conn):
    ensure_engine_control_table(conn)


def action_digest_control_get(conn):
    ensure_digest_control_table(conn)
    doc = get_engine_doc(conn, DIGEST_ENGINE_ID)
    if doc is None:
        return {"running": True, "send_now": False, "last_sent_at": None}
    return {
        "running": bool(doc.get("running", True)),
        "send_now": bool(doc.get("send_now", False)),
        "last_sent_at": doc.get("last_sent_at"),
        "last_morning_at": doc.get("last_morning_at"),
        "last_evening_at": doc.get("last_evening_at"),
    }


def action_digest_control_set(conn, running=None, send_now=None):
    """Update digest engine control. Pass None to leave unchanged. Returns current state."""
    ensure_digest_control_table(conn)
    update = {}
    if running is not None:
        update["running"] = bool(running)
    if send_now is not None:
        update["send_now"] = bool(send_now)
    if update:
        update_engine_doc(conn, DIGEST_ENGINE_ID, update)
    return action_digest_control_get(conn)


def action_digest_trigger_send_now(conn):
    """Set send_now=True and running=True so the digest engine sends a summary. Ensures digest container is started if not running."""
    return action_digest_control_set(conn, send_now=True, running=True)


def action_digest_mark_sent(conn, kind="morning"):
    """Called by digest engine after sending; clears send_now and sets last_sent_at, last_morning_at or last_evening_at."""
    from datetime import datetime, timezone
    ensure_digest_control_table(conn)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    update = {"send_now": False, "last_sent_at": now}
    if kind == "morning":
        update["last_morning_at"] = now
    elif kind == "evening":
        update["last_evening_at"] = now
    update_engine_doc(conn, DIGEST_ENGINE_ID, update)
    return action_digest_control_get(conn)


# --- Graph Nexus Engine (EngineControl.nexus_graph_engine) ---

try:
    from engine_control import ENGINE_ID_NEXUS_GRAPH as NEXUS_ENGINE_ID
except ImportError:
    NEXUS_ENGINE_ID = "nexus_graph_engine"

NEXUS_CONTROL_ID = NEXUS_ENGINE_ID  # alias
NEXUS_CONTAINER_NAME = "intellistock-graph-nexus"
NEXUS_CONTAINER_CACHE_ROOT = "/app/.cache"
_NEXUS_GRAPH_SUMMARY_CACHE = {"fetched_at": 0.0, "data": None}
_NEXUS_GRAPH_SUMMARY_TTL_SEC = max(5, int(os.environ.get("NEXUS_GRAPH_SUMMARY_TTL_SEC", "30")))
_NEXUS_RELATIONSHIP_LABELS = [
    ("IN_SECTOR", "In Sector"),
    ("SUPPLIER_OF", "Supplier Of"),
    ("STRATEGIC_PARTNER", "Strategic Partner"),
    ("COMPETES_WITH", "Competes With"),
    ("SUPPLIES_TO_SECTOR", "Supplies To Sector"),
    ("PARENT_OF", "Parent Of"),
    ("PARENT_OF_LEI", "Parent Of LEI"),
    ("HOLDS", "13F Holds"),
    ("CONTRACTS_WITH", "Contracts With"),
    ("CONTROLS", "Controls"),
    ("PATENT_PARTNER", "Patent Partner"),
    ("ETF_TRACKS_SECTOR", "ETF Tracks Sector"),
    ("ETF_TRACKS_THEME", "ETF Tracks Theme"),
    ("ETF_HOLDS", "ETF Holds"),
]
_NEXUS_PHASE3_DERIVED_CACHE_PATHS = [
    "parsed_edges",
    "supply_chain_sec_edgar.csv",
]


def _candidate_nexus_cache_roots():
    roots = []
    seen = set()
    for raw_root in (
        NEXUS_CONTAINER_CACHE_ROOT,
        os.environ.get("GRAPH_NEXUS_CACHE_DIR"),
    ):
        if not raw_root:
            continue
        root = os.path.realpath(str(raw_root))
        if root in seen:
            continue
        seen.add(root)
        roots.append(root)
    return roots


def _get_direct_nexus_cache_root():
    for root in _candidate_nexus_cache_roots():
        if os.path.isdir(root):
            return root
    return None


def _list_nexus_cache_entries_on_filesystem(root):
    entries = []
    if not root or not os.path.isdir(root):
        return entries
    for name in sorted(os.listdir(root), key=lambda value: value.lower()):
        path = os.path.join(root, name)
        try:
            stat = os.stat(path)
        except FileNotFoundError:
            continue
        entries.append({
            "name": name,
            "path": name,
            "is_dir": os.path.isdir(path),
            "size_bytes": None if os.path.isdir(path) else int(stat.st_size),
            "modified_at": datetime.datetime.utcfromtimestamp(stat.st_mtime).isoformat() + "Z",
        })
    return sorted(
        [entry for entry in entries if isinstance(entry, dict) and entry.get("path")],
        key=lambda entry: (not bool(entry.get("is_dir")), str(entry.get("path", "")).lower()),
    )


def _delete_nexus_cache_entries_on_filesystem(root, rel_paths):
    if not rel_paths:
        return []
    if not root or not os.path.isdir(root):
        raise ValueError("Nexus cache root is not available on the API filesystem.")
    real_root = os.path.realpath(root)
    deleted = []
    missing = []
    for rel in rel_paths:
        rel = str(rel or "").replace("\\", "/").strip().strip("/")
        if not rel:
            continue
        target = os.path.realpath(os.path.join(real_root, rel))
        if os.path.commonpath([real_root, target]) != real_root or target == real_root:
            raise ValueError("Invalid cache path: %s" % rel)
        if not os.path.exists(target):
            missing.append(rel)
            continue
        if os.path.isdir(target):
            shutil.rmtree(target)
        else:
            os.remove(target)
        deleted.append(rel)
    if missing:
        raise ValueError("Some selected cache entries were not found: %s" % ", ".join(sorted(set(missing))))
    return deleted


def _get_docker_client_or_raise():
    try:
        import docker
        return docker.from_env()
    except Exception as exc:
        raise ValueError("Docker is unavailable: %s" % exc)


def _get_nexus_container(client=None):
    try:
        docker_client = client or _get_docker_client_or_raise()
    except ValueError:
        return None
    try:
        container = docker_client.containers.get(NEXUS_CONTAINER_NAME)
        try:
            container.reload()
        except Exception:
            pass
        return container
    except Exception:
        return None


def _get_running_nexus_container(client=None):
    container = _get_nexus_container(client)
    if container is None:
        return None
    try:
        status = str(getattr(container, "status", "") or "").strip().lower()
    except Exception:
        status = ""
    return container if status == "running" else None


def _docker_exec_result(result):
    exit_code = getattr(result, "exit_code", None)
    output = getattr(result, "output", None)
    if exit_code is None and isinstance(result, tuple) and len(result) == 2:
        exit_code, output = result
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    return int(exit_code or 0), output or ""


def _exec_python_in_nexus_container(container, script, *args):
    result = container.exec_run(
        ["python", "-c", script, *[str(arg) for arg in args]],
        user="root",
    )
    exit_code, output = _docker_exec_result(result)
    if exit_code != 0:
        raise ValueError(output.strip() or "Container command failed")
    return output


def _list_nexus_cache_entries_in_container(container):
    script = (
        "import datetime, json, os, sys\n"
        "root = sys.argv[1]\n"
        "entries = []\n"
        "if os.path.isdir(root):\n"
        "    for name in sorted(os.listdir(root), key=lambda value: value.lower()):\n"
        "        path = os.path.join(root, name)\n"
        "        try:\n"
        "            stat = os.stat(path)\n"
        "        except FileNotFoundError:\n"
        "            continue\n"
        "        entries.append({\n"
        "            'name': name,\n"
        "            'path': name,\n"
        "            'is_dir': os.path.isdir(path),\n"
        "            'size_bytes': None if os.path.isdir(path) else int(stat.st_size),\n"
        "            'modified_at': datetime.datetime.utcfromtimestamp(stat.st_mtime).isoformat() + 'Z',\n"
        "        })\n"
        "print(json.dumps(entries))\n"
    )
    raw = _exec_python_in_nexus_container(container, script, NEXUS_CONTAINER_CACHE_ROOT)
    try:
        entries = json.loads(raw or "[]")
    except Exception as exc:
        raise ValueError("Could not read Nexus cache listing: %s" % exc)
    return sorted(
        [entry for entry in entries if isinstance(entry, dict) and entry.get("path")],
        key=lambda entry: (not bool(entry.get("is_dir")), str(entry.get("path", "")).lower()),
    )


def _normalize_nexus_cache_delete_paths(requested_paths, available_entries):
    if not requested_paths:
        return []
    if not isinstance(requested_paths, list):
        raise ValueError("delete_cache_paths must be a list of cache entries.")
    allowed = {str(entry.get("path")).strip("/"): entry for entry in (available_entries or []) if entry.get("path")}
    normalized = []
    seen = set()
    for raw_path in requested_paths:
        if raw_path is None:
            continue
        rel_path = str(raw_path).strip().replace("\\", "/").strip("/")
        if not rel_path or rel_path in (".", ".."):
            raise ValueError("Invalid cache path: %s" % raw_path)
        if rel_path.startswith("../") or "/../" in rel_path or rel_path.startswith("/"):
            raise ValueError("Invalid cache path: %s" % raw_path)
        if rel_path not in allowed:
            raise ValueError("Unknown cache path selected for deletion: %s" % rel_path)
        if rel_path not in seen:
            normalized.append(rel_path)
            seen.add(rel_path)
    return normalized


def _delete_nexus_cache_entries_in_container(container, rel_paths):
    if not rel_paths:
        return []
    script = (
        "import json, os, shutil, sys\n"
        "root = os.path.realpath(sys.argv[1])\n"
        "requested = json.loads(sys.argv[2])\n"
        "deleted = []\n"
        "missing = []\n"
        "for rel in requested:\n"
        "    rel = str(rel or '').replace('\\\\', '/').strip().strip('/')\n"
        "    if not rel:\n"
        "        continue\n"
        "    target = os.path.realpath(os.path.join(root, rel))\n"
        "    if os.path.commonpath([root, target]) != root or target == root:\n"
        "        raise SystemExit('Invalid cache path: %s' % rel)\n"
        "    if not os.path.exists(target):\n"
        "        missing.append(rel)\n"
        "        continue\n"
        "    if os.path.isdir(target):\n"
        "        shutil.rmtree(target)\n"
        "    else:\n"
        "        os.remove(target)\n"
        "    deleted.append(rel)\n"
        "print(json.dumps({'deleted': deleted, 'missing': missing}))\n"
    )
    raw = _exec_python_in_nexus_container(
        container,
        script,
        NEXUS_CONTAINER_CACHE_ROOT,
        json.dumps(rel_paths),
    )
    try:
        payload = json.loads(raw or "{}")
    except Exception as exc:
        raise ValueError("Could not parse Nexus cache deletion response: %s" % exc)
    missing = payload.get("missing") or []
    if missing:
        raise ValueError("Some selected cache entries were not found: %s" % ", ".join(sorted(set(missing))))
    return payload.get("deleted") or []


def _restart_nexus_container(container):
    try:
        container.restart(timeout=10)
        try:
            container.reload()
        except Exception:
            pass
        return {"mode": "direct"}
    except Exception as exc:
        try:
            container.remove(force=True)
        except Exception as remove_exc:
            raise ValueError(
                "Nexus rebuild was queued, but the running container could not be restarted or removed: %s / %s"
                % (exc, remove_exc)
            )
        return {"mode": "server_recreate", "error": str(exc)}


def _remove_nexus_container(container):
    try:
        container.remove(force=True)
        return {"mode": "server_recreate"}
    except Exception as exc:
        raise ValueError("Could not remove the Nexus container for destructive rebuild: %s" % exc)


def _ensure_table(conn, table_name):
    schema.ensure_schema(tables=[table_name])


def _upsert_nexus_progress_doc(conn, doc_id, updates):
    _ensure_table(conn, "GraphNexusProgress")
    payload = {"id": doc_id}
    payload.update(updates)
    store.insert("GraphNexusProgress", payload, conflict="update")


def _destructive_nexus_progress_reset_docs(queue_message):
    return (
        {
            "phase": 0,
            "last_completed_phase": 0,
            "progress_pct": 0.0,
            "status": "queued",
            "message": queue_message,
            "current_phase_label": "Queued rebuild",
            "current_phase_number": 1,
            "eta_remaining_sec": None,
            "stages": [],
            "phase_history": [],
            "started_at": None,
            "completed_at": None,
            "error": None,
        },
        {
            "last_ticker_index": 0,
            "progress_pct": 0.0,
            "status": "pending",
            "message": "Awaiting Phase 3 rebuild",
            "total_tickers": None,
            "edges_count": 0,
            "eta_remaining_sec": None,
            "current_phase_label": "",
            "current_phase_number": None,
            "error": None,
        },
    )


def _reset_nexus_rethink_status(conn, queue_message):
    graph_doc, scraper_doc = _destructive_nexus_progress_reset_docs(queue_message)
    _now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    graph_doc["last_updated"] = _now_iso
    scraper_doc["last_updated"] = _now_iso
    _upsert_nexus_progress_doc(conn, "graph_nexus", graph_doc)
    _upsert_nexus_progress_doc(conn, "sec_edgar_scraper", scraper_doc)


def _reset_nexus_bootstrap_progress_state(conn, queue_message=None, *, reset_progress_docs: bool):
    if reset_progress_docs:
        _reset_nexus_rethink_status(
            conn,
            queue_message or "Queued bootstrap rebuild from configured historical start date",
        )
    update_engine_doc(conn, NEXUS_ENGINE_ID, _nexus_bootstrap_reset_update(clear_start_date=False))


def _reset_nexus_graph_summary_cache():
    _NEXUS_GRAPH_SUMMARY_CACHE["fetched_at"] = 0.0
    _NEXUS_GRAPH_SUMMARY_CACHE["data"] = None


def _clear_nexus_graph_neo4j(progress_cb=None):
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ.get("NEO4J_PASSWORD", "intellistock")
    batch_size = max(100, int(os.environ.get("NEXUS_NEO4J_CLEAR_BATCH_SIZE", "10000")))
    min_batch_size = max(50, int(os.environ.get("NEXUS_NEO4J_CLEAR_MIN_BATCH_SIZE", "500")))
    try:
        from neo4j import GraphDatabase
    except Exception as exc:
        raise ValueError("Neo4j driver is unavailable: %s" % exc)
    driver = None

    def _delete_relationship_batch(session, current_batch_size: int) -> int:
        result = session.run(
            """
            MATCH ()-[r]-()
            WITH r LIMIT $limit
            DELETE r
            RETURN count(*) AS deleted
            """,
            limit=current_batch_size,
        )
        record = result.single()
        return int((record or {}).get("deleted") or 0)

    def _delete_node_batch(session, current_batch_size: int) -> int:
        result = session.run(
            """
            MATCH (n)
            WITH n LIMIT $limit
            DETACH DELETE n
            RETURN count(*) AS deleted
            """,
            limit=current_batch_size,
        )
        record = result.single()
        return int((record or {}).get("deleted") or 0)

    def _run_batched_delete(session, delete_fn, label: str) -> None:
        current_batch_size = batch_size
        deleted_total = 0
        while True:
            try:
                deleted = delete_fn(session, current_batch_size)
            except Exception as exc:
                message = str(exc).lower()
                if (
                    current_batch_size > min_batch_size
                    and ("heap" in message or "memory" in message or "outofmemory" in message)
                ):
                    current_batch_size = max(min_batch_size, current_batch_size // 2)
                    if progress_cb is not None:
                        progress_cb(
                            label,
                            deleted_total,
                            None,
                            current_batch_size,
                            f"{label} hit memory pressure; retrying with smaller batch size {current_batch_size:,}.",
                        )
                    continue
                raise ValueError(f"Could not clear Neo4j graph data during {label}: {exc}") from exc
            if deleted <= 0:
                if progress_cb is not None:
                    progress_cb(label, deleted_total, 0, current_batch_size, f"{label} complete.")
                return
            deleted_total += deleted
            if progress_cb is not None:
                progress_cb(
                    label,
                    deleted_total,
                    deleted,
                    current_batch_size,
                    f"{label}: deleted {deleted_total:,} item(s) so far.",
                )

    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            _run_batched_delete(session, _delete_relationship_batch, "relationship delete")
            _run_batched_delete(session, _delete_node_batch, "node delete")
    except Exception as exc:
        raise ValueError("Could not clear Neo4j graph data: %s" % exc)
    finally:
        if driver is not None:
            with suppress(Exception):
                driver.close()


def action_nexus_cache_entries():
    """List top-level Nexus cache entries from a directly mounted cache root or the running Nexus container."""
    result = {
        "available": False,
        "container_running": False,
        "cache_root": NEXUS_CONTAINER_CACHE_ROOT,
        "entries": [],
        "error": None,
    }
    try:
        direct_root = _get_direct_nexus_cache_root()
        if direct_root:
            result["cache_root"] = direct_root
            result["entries"] = _list_nexus_cache_entries_on_filesystem(direct_root)
            result["available"] = True
            result["container_running"] = _get_running_nexus_container() is not None
            return result

        client = _get_docker_client_or_raise()
        container = _get_running_nexus_container(client)
        if container is None:
            result["error"] = "Cache selection is available when the Nexus container is running or the Nexus cache root is mounted into the API environment."
            return result
        result["container_running"] = True
        result["entries"] = _list_nexus_cache_entries_in_container(container)
        result["available"] = True
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _queue_nexus_rebuild(conn, message):
    import datetime as _dt

    update_engine_doc(
        conn,
        NEXUS_ENGINE_ID,
        {
            "running": True,
            "start_phase": 1,
            "end_phase": 14,
            "selected_phases": None,
            "rebuild_requested_at": _dt.datetime.utcnow().isoformat() + "Z",
        },
    )
    _upsert_nexus_progress_doc(
        conn,
        "graph_nexus",
        {
            "status": "queued",
            "message": message,
            "last_updated": datetime.datetime.now(
                datetime.timezone.utc).isoformat(),
        },
    )


def _set_nexus_rebuild_operation(
    conn,
    *,
    active: bool,
    destructive: bool | None = None,
    step: str | None = None,
    message: str | None = None,
    current: int | None = None,
    total: int | None = None,
    unit: str | None = None,
    started_at: str | None = None,
):
    import datetime as _dt

    update = {
        "rebuild_operation_active": bool(active),
        "rebuild_operation_step": step,
        "rebuild_operation_message": message,
        "rebuild_operation_current": current,
        "rebuild_operation_total": total,
        "rebuild_operation_unit": unit,
        "rebuild_operation_updated_at": _dt.datetime.utcnow().isoformat() + "Z",
    }
    if destructive is not None:
        update["rebuild_operation_destructive"] = bool(destructive)
    if active:
        update["rebuild_operation_started_at"] = started_at or _dt.datetime.utcnow().isoformat() + "Z"
    else:
        update["rebuild_operation_started_at"] = None
        update["rebuild_operation_destructive"] = False
    update_engine_doc(conn, NEXUS_ENGINE_ID, update)


def ensure_nexus_control_table(conn):
    ensure_engine_control_table(conn)
    doc = get_engine_doc(conn, NEXUS_ENGINE_ID) or {}
    schema_version = int(doc.get("phase_selector_schema_version") or 1)
    if schema_version >= 3:
        return

    def _migrate_legacy_phase_value(value, *, is_end_field: bool):
        if value in (None, ""):
            return None
        try:
            phase = int(value)
        except Exception:
            return value
        if phase < 1:
            return value
        if phase == 7 and is_end_field:
            return 8
        if phase >= 8:
            return min(14, phase + 1)
        return phase

    update_engine_doc(conn, NEXUS_ENGINE_ID, {
        "phase_selector_schema_version": 3,
        "start_phase": _migrate_legacy_phase_value(doc.get("start_phase"), is_end_field=False),
        "end_phase": _migrate_legacy_phase_value(doc.get("end_phase"), is_end_field=True),
        "selected_phases": None,
        "auto_update_start_phase": _migrate_legacy_phase_value(doc.get("auto_update_start_phase"), is_end_field=False),
        "auto_update_end_phase": _migrate_legacy_phase_value(doc.get("auto_update_end_phase"), is_end_field=True),
    })


def action_nexus_control_get(conn):
    """Get Graph Nexus engine control state and auto-update configuration."""
    ensure_nexus_control_table(conn)
    doc = get_engine_doc(conn, NEXUS_ENGINE_ID)
    if doc is None:
        return {
            "running": False,
            "start_phase": None,
            "end_phase": None,
            "selected_phases": None,
            "selected_phase_labels": [],
            "phase_selector_schema_version": 3,
            "force_bootstrap_rebuild": False,
            "auto_update_enabled": False,
            "auto_update_interval_hours": 168,
            "auto_update_start_phase": 3,
            "auto_update_end_phase": 14,
            "start_phase_label": None,
            "end_phase_label": None,
            "auto_update_start_phase_label": _nexus_phase_label_from_value(3),
            "auto_update_end_phase_label": _nexus_phase_label_from_value(14),
            "phase_options": list(NEXUS_PHASE_OPTIONS),
            "delete_phase_options": list(NEXUS_DELETE_PHASE_OPTIONS),
            "phase7_history_quarters": 1,
            "historical_mode_enabled": False,
            "historical_start_date": None,
            "historical_bootstrap_complete": False,
            "historical_coverage_end": None,
            "historical_phase_manifests": {},
            "last_historical_bootstrap_started_at": None,
            "last_historical_bootstrap_completed_at": None,
            "last_historical_bootstrap_duration_sec": None,
            "last_historical_bootstrap_status": None,
            "next_auto_update_at": None,
            "last_auto_update_at": None,
            "last_run_started_at": None,
            "last_run_completed_at": None,
            "last_run_status": None,
            "rebuild_requested_at": None,
            "rebuild_operation_active": False,
            "rebuild_operation_destructive": False,
            "rebuild_operation_step": None,
            "rebuild_operation_message": None,
            "rebuild_operation_current": None,
            "rebuild_operation_total": None,
            "rebuild_operation_unit": None,
            "rebuild_operation_started_at": None,
            "rebuild_operation_updated_at": None,
            "delete_operation_active": False,
            "delete_operation_step": None,
            "delete_operation_message": None,
            "delete_operation_current": None,
            "delete_operation_total": None,
            "delete_operation_unit": None,
            "delete_operation_started_at": None,
            "delete_operation_updated_at": None,
            "delete_operation_error": None,
            "delete_operation_selected_phases": None,
            "delete_operation_phase_rows": [],
        }
    return {
        "running": bool(doc.get("running", False)),
        "start_phase": doc.get("start_phase"),
        "end_phase": doc.get("end_phase"),
        "selected_phases": list(doc.get("selected_phases") or []) or None,
        "selected_phase_labels": [
            _nexus_phase_label_from_value(value)
            for value in (doc.get("selected_phases") or [])
            if _nexus_phase_label_from_value(value)
        ],
        "phase_selector_schema_version": int(doc.get("phase_selector_schema_version") or 3),
        "start_phase_label": _nexus_phase_label_from_value(doc.get("start_phase")),
        "end_phase_label": _nexus_phase_label_from_value(doc.get("end_phase")),
        "force_bootstrap_rebuild": bool(doc.get("force_bootstrap_rebuild", False)),
        "auto_update_enabled": bool(doc.get("auto_update_enabled", False)),
        "auto_update_interval_hours": int(doc.get("auto_update_interval_hours") or 168),
        "auto_update_start_phase": doc.get("auto_update_start_phase"),
        "auto_update_end_phase": doc.get("auto_update_end_phase"),
        "auto_update_start_phase_label": _nexus_phase_label_from_value(doc.get("auto_update_start_phase")),
        "auto_update_end_phase_label": _nexus_phase_label_from_value(doc.get("auto_update_end_phase")),
        "phase_options": list(NEXUS_PHASE_OPTIONS),
        "delete_phase_options": list(NEXUS_DELETE_PHASE_OPTIONS),
        "phase7_history_quarters": int(doc.get("phase7_history_quarters") or 1),
        "historical_mode_enabled": bool(doc.get("historical_mode_enabled", False)),
        "historical_start_date": doc.get("historical_start_date"),
        "historical_bootstrap_complete": bool(doc.get("historical_bootstrap_complete", False)),
        "historical_coverage_end": doc.get("historical_coverage_end"),
        "historical_phase_manifests": dict(doc.get("historical_phase_manifests") or {}),
        "last_historical_bootstrap_started_at": doc.get("last_historical_bootstrap_started_at"),
        "last_historical_bootstrap_completed_at": doc.get("last_historical_bootstrap_completed_at"),
        "last_historical_bootstrap_duration_sec": doc.get("last_historical_bootstrap_duration_sec"),
        "last_historical_bootstrap_status": doc.get("last_historical_bootstrap_status"),
        "next_auto_update_at": doc.get("next_auto_update_at"),
        "last_auto_update_at": doc.get("last_auto_update_at"),
        "last_run_started_at": doc.get("last_run_started_at"),
        "last_run_completed_at": doc.get("last_run_completed_at"),
        "last_run_status": doc.get("last_run_status"),
        "rebuild_requested_at": doc.get("rebuild_requested_at"),
        "rebuild_operation_active": bool(doc.get("rebuild_operation_active", False)),
        "rebuild_operation_destructive": bool(doc.get("rebuild_operation_destructive", False)),
        "rebuild_operation_step": doc.get("rebuild_operation_step"),
        "rebuild_operation_message": doc.get("rebuild_operation_message"),
        "rebuild_operation_current": doc.get("rebuild_operation_current"),
        "rebuild_operation_total": doc.get("rebuild_operation_total"),
        "rebuild_operation_unit": doc.get("rebuild_operation_unit"),
        "rebuild_operation_started_at": doc.get("rebuild_operation_started_at"),
        "rebuild_operation_updated_at": doc.get("rebuild_operation_updated_at"),
        "delete_operation_active": bool(doc.get("delete_operation_active", False)),
        "delete_operation_step": doc.get("delete_operation_step"),
        "delete_operation_message": doc.get("delete_operation_message"),
        "delete_operation_current": doc.get("delete_operation_current"),
        "delete_operation_total": doc.get("delete_operation_total"),
        "delete_operation_unit": doc.get("delete_operation_unit"),
        "delete_operation_started_at": doc.get("delete_operation_started_at"),
        "delete_operation_updated_at": doc.get("delete_operation_updated_at"),
        "delete_operation_error": doc.get("delete_operation_error"),
        "delete_operation_selected_phases": list(doc.get("delete_operation_selected_phases") or []) or None,
        "delete_operation_phase_rows": list(doc.get("delete_operation_phase_rows") or []),
    }


def _normalize_nexus_historical_start_date(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except Exception:
        raise ValueError("historical_start_date must be in YYYY-MM-DD format")
    if parsed > datetime.datetime.now(datetime.timezone.utc).date():
        raise ValueError("historical_start_date cannot be in the future")
    return parsed.isoformat()


def _nexus_bootstrap_reset_update(*, clear_start_date: bool = False):
    update = {
        "force_bootstrap_rebuild": False,
        "historical_bootstrap_complete": False,
        "historical_coverage_end": None,
        "historical_phase_manifests": {},
        "last_historical_bootstrap_started_at": None,
        "last_historical_bootstrap_completed_at": None,
        "last_historical_bootstrap_duration_sec": None,
        "last_historical_bootstrap_status": None,
    }
    if clear_start_date:
        update["historical_start_date"] = None
    return update


def _nexus_force_bootstrap_start_date(existing_doc: dict | None, update: dict | None = None) -> str | None:
    """Resolve the start date that a force-bootstrap rebuild should use."""
    existing_doc = existing_doc or {}
    update = update or {}
    start_date = update.get("historical_start_date", existing_doc.get("historical_start_date"))
    if start_date:
        return start_date
    manifests = update.get("historical_phase_manifests") or existing_doc.get("historical_phase_manifests") or {}
    coverage_starts = []
    for manifest in manifests.values():
        if not isinstance(manifest, dict):
            continue
        normalized = _normalize_nexus_iso_date(manifest.get("coverage_start"))
        if normalized:
            coverage_starts.append(normalized)
    return min(coverage_starts) if coverage_starts else None


def action_nexus_control_set(
    conn,
    running=None,
    start_phase=None,
    end_phase=None,
    force_bootstrap_rebuild=None,
    auto_update_enabled=None,
    auto_update_interval_hours=None,
    auto_update_start_phase=None,
    auto_update_end_phase=None,
    phase7_history_quarters=None,
    historical_mode_enabled=None,
    historical_start_date=None,
    selected_phases=None,
):
    """Set Graph Nexus engine control.
    running=True to start, False to stop.
    start_phase, end_phase: optional phase selectors. Accepts execution-order ints 1–14 or display selectors like 2B / 6B.
    selected_phases: optional explicit phase selectors for this manual run.
    Pass start_phase=None, end_phase=None, selected_phases=None when starting to run all phases.
    Returns current state."""
    ensure_nexus_control_table(conn)
    existing_doc = get_engine_doc(conn, NEXUS_ENGINE_ID) or {}
    update = {"phase_selector_schema_version": 3}
    queue_message = None
    if running is not None:
        update["running"] = bool(running)
        update["phase_selector_schema_version"] = 3
    if running is True or selected_phases is not None:
        update["selected_phases"] = _normalize_nexus_phase_values(selected_phases)
    # When starting (or when explicitly passing range), set phase range; None = run all
    if running is True or start_phase is not None or end_phase is not None:
        update["start_phase"] = _normalize_nexus_phase_value(start_phase)
        update["end_phase"] = _normalize_nexus_phase_value(end_phase)
    if update.get("selected_phases"):
        update["start_phase"] = None
        update["end_phase"] = None
    if auto_update_enabled is not None:
        update["auto_update_enabled"] = bool(auto_update_enabled)
        if bool(auto_update_enabled) and running is None:
            update["running"] = True
        update["next_auto_update_at"] = None
    if auto_update_interval_hours is not None:
        hours = int(auto_update_interval_hours)
        if hours < 1:
            raise ValueError("auto_update_interval_hours must be >= 1")
        update["auto_update_interval_hours"] = hours
        update["next_auto_update_at"] = None
    if auto_update_start_phase is not None or auto_update_end_phase is not None:
        auto_start = _normalize_nexus_phase_value(auto_update_start_phase)
        auto_end = _normalize_nexus_phase_value(auto_update_end_phase)
        if auto_start is not None:
            auto_start = max(1, min(14, auto_start))
        if auto_end is not None:
            auto_end = max(1, min(14, auto_end))
        if auto_start is not None and auto_end is None:
            auto_end = 14
        if auto_end is not None and auto_start is None:
            auto_start = 1
        if auto_start is not None and auto_end is not None and auto_start > auto_end:
            auto_start, auto_end = auto_end, auto_start
        update["auto_update_start_phase"] = auto_start
        update["auto_update_end_phase"] = auto_end
        update["next_auto_update_at"] = None
    if phase7_history_quarters is not None:
        quarters = int(phase7_history_quarters)
        if quarters < 1:
            raise ValueError("phase7_history_quarters must be >= 1")
        update["phase7_history_quarters"] = quarters
    if historical_mode_enabled is not None:
        enabled = bool(historical_mode_enabled)
        if enabled and not (historical_start_date or existing_doc.get("historical_start_date")):
            raise ValueError("historical_start_date is required when enabling historical_mode_enabled")
        update["historical_mode_enabled"] = enabled
        if not enabled:
            update.update(_nexus_bootstrap_reset_update(clear_start_date=False))
    if historical_start_date is not None:
        normalized_start = _normalize_nexus_historical_start_date(historical_start_date)
        update["historical_mode_enabled"] = True
        update["historical_start_date"] = normalized_start
        update.update(_nexus_bootstrap_reset_update(clear_start_date=False))
    if force_bootstrap_rebuild is not None:
        requested = bool(force_bootstrap_rebuild)
        effective_start_date = _nexus_force_bootstrap_start_date(existing_doc, update)
        effective_historical_enabled = bool(
            update.get("historical_mode_enabled", existing_doc.get("historical_mode_enabled", False))
        )
        if requested and not effective_start_date:
            raise ValueError("force_bootstrap_rebuild requires a configured historical bootstrap start date")
        update["force_bootstrap_rebuild"] = requested
        if requested:
            if not effective_historical_enabled:
                update["historical_mode_enabled"] = True
            if effective_start_date and "historical_start_date" not in update:
                update["historical_start_date"] = effective_start_date
            update.update(_nexus_bootstrap_reset_update(clear_start_date=False))
            update["force_bootstrap_rebuild"] = True
            if running is True or start_phase is not None or end_phase is not None:
                queue_message = "Queued bootstrap rebuild from configured historical start date"
                _reset_nexus_bootstrap_progress_state(
                    conn,
                    queue_message,
                    reset_progress_docs=True,
                )
    if update:
        update_engine_doc(conn, NEXUS_ENGINE_ID, update)
    return action_nexus_control_get(conn)


# Graph Nexus execution-order phase options. The EX-21 split is exposed as "Phase 6B"
# without renaming later cache folders or phase keys.
NEXUS_PHASE_OPTIONS = [
    {"value": 1, "selector": "1", "label": "Phase 1: Company universe"},
    {"value": 2, "selector": "2", "label": "Phase 2: Easy relationships"},
    {"value": 3, "selector": "2b", "label": "Phase 2B: SEC sector/industry"},
    {"value": 4, "selector": "3", "label": "Phase 3: Supply chain"},
    {"value": 5, "selector": "4", "label": "Phase 4: Competitive"},
    {"value": 6, "selector": "5", "label": "Phase 5: Macro/BEA"},
    {"value": 7, "selector": "6", "label": "Phase 6: GLEIF hierarchy"},
    {"value": 8, "selector": "6b", "label": "Phase 6B: SEC EX-21 hierarchy"},
    {"value": 9, "selector": "7", "label": "Phase 7: 13F ownership"},
    {"value": 10, "selector": "8", "label": "Phase 8: USASpending"},
    {"value": 11, "selector": "9", "label": "Phase 9: Wikidata"},
    {"value": 12, "selector": "10", "label": "Phase 10: PatentsView"},
    {"value": 13, "selector": "11", "label": "Phase 11: 8-K agreements"},
    {"value": 14, "selector": "12", "label": "Phase 12: ETF universe"},
]
_NEXUS_PHASE_OPTIONS_BY_VALUE = {int(row["value"]): dict(row) for row in NEXUS_PHASE_OPTIONS}
_NEXUS_PHASE_SELECTOR_TO_VALUE = {}
for _row in NEXUS_PHASE_OPTIONS:
    _selector = str(_row["selector"]).strip().lower()
    _value = int(_row["value"])
    _NEXUS_PHASE_SELECTOR_TO_VALUE[_selector] = _value
    _NEXUS_PHASE_SELECTOR_TO_VALUE[str(_value)] = _value
    _NEXUS_PHASE_SELECTOR_TO_VALUE[f"phase{_selector}"] = _value

NEXUS_DELETE_PHASE_VALUES = [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
NEXUS_DELETE_PHASE_OPTIONS = [
    dict(_NEXUS_PHASE_OPTIONS_BY_VALUE[value])
    for value in NEXUS_DELETE_PHASE_VALUES
    if value in _NEXUS_PHASE_OPTIONS_BY_VALUE
]
_NEXUS_DELETE_PHASE_OPTION_VALUES = {int(row["value"]) for row in NEXUS_DELETE_PHASE_OPTIONS}
_NEXUS_DELETE_LOCK = threading.Lock()
_NEXUS_DELETE_THREAD = [None]


def _normalize_nexus_phase_value(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError("phase selector must not be boolean")
    if isinstance(value, (int, float)):
        phase = int(value)
        if 1 <= phase <= 14:
            return phase
        raise ValueError("phase selector must be between 1 and 14")
    raw = str(value or "").strip().lower().replace(" ", "").replace("-", "")
    if raw.startswith("phase"):
        raw = raw[5:]
    normalized = _NEXUS_PHASE_SELECTOR_TO_VALUE.get(raw)
    if normalized is None:
        raise ValueError("unknown phase selector: %s" % value)
    return normalized


def _normalize_nexus_phase_values(values):
    if values in (None, ""):
        return None
    if not isinstance(values, (list, tuple, set)):
        raise ValueError("selected_phases must be a list of phase selectors")
    normalized = []
    for value in values:
        phase = _normalize_nexus_phase_value(value)
        if phase is None:
            continue
        normalized.append(int(phase))
    deduped = sorted(set(normalized))
    return deduped or None


def _nexus_phase_label_from_value(value):
    try:
        phase = int(value)
    except Exception:
        return None
    row = _NEXUS_PHASE_OPTIONS_BY_VALUE.get(phase)
    return row.get("label") if row else None


def _nexus_phase_selector_from_value(value):
    try:
        phase = int(value)
    except Exception:
        return None
    row = _NEXUS_PHASE_OPTIONS_BY_VALUE.get(phase)
    return row.get("selector") if row else None


def _default_nexus_delete_phase_rows(selected_phases):
    rows = []
    for value in list(selected_phases or []):
        phase = int(value)
        rows.append({
            "phase_value": phase,
            "phase_selector": _nexus_phase_selector_from_value(phase),
            "label": _nexus_phase_label_from_value(phase) or f"Phase {phase}",
            "status": "pending",
            "progress_pct": 0.0,
            "current": 0,
            "total": 0,
            "unit": "records",
            "deleted_count": 0,
            "message": "Queued",
        })
    return rows


def _set_nexus_delete_operation(
    conn,
    *,
    active,
    step=None,
    message=None,
    current=None,
    total=None,
    unit=None,
    started_at=None,
    error=None,
    selected_phases=None,
    phase_rows=None,
):
    import datetime as _dt

    update = {
        "delete_operation_active": bool(active),
        "delete_operation_step": step,
        "delete_operation_message": message,
        "delete_operation_current": current,
        "delete_operation_total": total,
        "delete_operation_unit": unit,
        "delete_operation_updated_at": _dt.datetime.utcnow().isoformat() + "Z",
        "delete_operation_error": error,
    }
    if selected_phases is not None:
        update["delete_operation_selected_phases"] = list(selected_phases or []) or None
    if phase_rows is not None:
        update["delete_operation_phase_rows"] = list(phase_rows or [])
    if active:
        update["delete_operation_started_at"] = started_at or _dt.datetime.utcnow().isoformat() + "Z"
    elif started_at is not None:
        update["delete_operation_started_at"] = started_at
    update_engine_doc(conn, NEXUS_ENGINE_ID, update)


def _nexus_delete_query_count(session, query, params=None):
    record = session.run(query, **dict(params or {})).single()
    if not record:
        return 0
    try:
        return int(record.get("count") or 0)
    except Exception:
        return 0


def _nexus_delete_query_batch(session, query, *, limit, params=None):
    query_params = dict(params or {})
    query_params["limit"] = int(limit)
    record = session.run(query, **query_params).single()
    if not record:
        return 0
    try:
        return int(record.get("deleted") or 0)
    except Exception:
        return 0


def _nexus_delete_phase_specs():
    return {
        3: {
            "label": _nexus_phase_label_from_value(3) or "Phase 2B",
            "operations": [
                {
                    "label": "SEC sector edges",
                    "batch_size": 10000,
                    "count_query": "MATCH ()-[r:IN_SECTOR {source_scope: 'SEC_SECTOR'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:IN_SECTOR {source_scope: 'SEC_SECTOR'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "SEC sector intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'IN_SECTOR' AND h.source_scope = 'SEC_SECTOR'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'IN_SECTOR' AND h.source_scope = 'SEC_SECTOR'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        4: {
            "label": _nexus_phase_label_from_value(4) or "Phase 3",
            "operations": [
                {
                    "label": "supplier edges",
                    "batch_size": 10000,
                    "count_query": "MATCH ()-[r:SUPPLIER_OF {source_scope: 'SEC_10K_SUPPLIER'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:SUPPLIER_OF {source_scope: 'SEC_10K_SUPPLIER'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "10-K partner edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:STRATEGIC_PARTNER {source_scope: 'SEC_10K_STRATEGIC_PARTNER'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:STRATEGIC_PARTNER {source_scope: 'SEC_10K_STRATEGIC_PARTNER'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "supplier intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'SUPPLIER_OF' AND h.source_scope = 'SEC_10K_SUPPLIER'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'SUPPLIER_OF' AND h.source_scope = 'SEC_10K_SUPPLIER'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "10-K partner intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'STRATEGIC_PARTNER' AND h.source_scope = 'SEC_10K_STRATEGIC_PARTNER'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'STRATEGIC_PARTNER' AND h.source_scope = 'SEC_10K_STRATEGIC_PARTNER'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        5: {
            "label": _nexus_phase_label_from_value(5) or "Phase 4",
            "operations": [
                {
                    "label": "competitive edges",
                    "batch_size": 10000,
                    "count_query": "MATCH ()-[r:COMPETES_WITH {source_scope: 'SIC_COMPETITIVE'}]-() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:COMPETES_WITH {source_scope: 'SIC_COMPETITIVE'}]-()
                        WITH DISTINCT r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "competitive intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'COMPETES_WITH' AND h.source_scope = 'SIC_COMPETITIVE'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'COMPETES_WITH' AND h.source_scope = 'SIC_COMPETITIVE'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        6: {
            "label": _nexus_phase_label_from_value(6) or "Phase 5",
            "operations": [
                {
                    "label": "BEA sector edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:SUPPLIES_TO_SECTOR {source_scope: 'BEA_IO'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:SUPPLIES_TO_SECTOR {source_scope: 'BEA_IO'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "commodity exposure edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:EXPOSED_TO {source_scope: 'BEA_IO_COMMODITY'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:EXPOSED_TO {source_scope: 'BEA_IO_COMMODITY'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "BEA intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE (h.rel_type = 'SUPPLIES_TO_SECTOR' AND h.source_scope = 'BEA_IO')
                           OR (h.rel_type = 'EXPOSED_TO' AND h.source_scope = 'BEA_IO_COMMODITY')
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE (h.rel_type = 'SUPPLIES_TO_SECTOR' AND h.source_scope = 'BEA_IO')
                           OR (h.rel_type = 'EXPOSED_TO' AND h.source_scope = 'BEA_IO_COMMODITY')
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "commodity nodes",
                    "batch_size": 2000,
                    "count_query": "MATCH (c:Commodity) RETURN count(c) AS count",
                    "delete_query": """
                        MATCH (c:Commodity)
                        WITH c LIMIT $limit
                        WITH collect(c) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        7: {
            "label": _nexus_phase_label_from_value(7) or "Phase 6",
            "operations": [
                {
                    "label": "GLEIF hierarchy edges",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH ()-[r:PARENT_OF_ENTITY {source_scope: 'CORPORATE_HIERARCHY'}]->()
                        WHERE coalesce(r.gleif_supported, false)
                           OR any(src IN coalesce(r.evidence_sources, []) WHERE src STARTS WITH 'GLEIF')
                        RETURN count(r) AS count
                    """,
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF_ENTITY {source_scope: 'CORPORATE_HIERARCHY'}]->()
                        WHERE coalesce(r.gleif_supported, false)
                           OR any(src IN coalesce(r.evidence_sources, []) WHERE src STARTS WITH 'GLEIF')
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "GLEIF projection edges",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH ()-[r:PARENT_OF {source_scope: 'CORPORATE_HIERARCHY_PROJECTION'}]->()
                        WHERE any(src IN coalesce(r.evidence_sources, []) WHERE src STARTS WITH 'GLEIF')
                        RETURN count(r) AS count
                    """,
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF {source_scope: 'CORPORATE_HIERARCHY_PROJECTION'}]->()
                        WHERE any(src IN coalesce(r.evidence_sources, []) WHERE src STARTS WITH 'GLEIF')
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "legacy GLEIF parent edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:PARENT_OF {source_scope: 'GLEIF_PARENT'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF {source_scope: 'GLEIF_PARENT'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "legacy GLEIF parent LEI edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:PARENT_OF_LEI {source_scope: 'GLEIF_PARENT_LEI'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF_LEI {source_scope: 'GLEIF_PARENT_LEI'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "GLEIF hierarchy intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE (h.rel_type = 'PARENT_OF_ENTITY' AND h.source_scope = 'CORPORATE_HIERARCHY')
                           OR (h.rel_type = 'PARENT_OF' AND h.source_scope = 'CORPORATE_HIERARCHY_PROJECTION')
                           OR (h.rel_type = 'PARENT_OF' AND h.source_scope = 'GLEIF_PARENT')
                           OR (h.rel_type = 'PARENT_OF_LEI' AND h.source_scope = 'GLEIF_PARENT_LEI')
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE (h.rel_type = 'PARENT_OF_ENTITY' AND h.source_scope = 'CORPORATE_HIERARCHY')
                           OR (h.rel_type = 'PARENT_OF' AND h.source_scope = 'CORPORATE_HIERARCHY_PROJECTION')
                           OR (h.rel_type = 'PARENT_OF' AND h.source_scope = 'GLEIF_PARENT')
                           OR (h.rel_type = 'PARENT_OF_LEI' AND h.source_scope = 'GLEIF_PARENT_LEI')
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        8: {
            "label": _nexus_phase_label_from_value(8) or "Phase 6B",
            "operations": [
                {
                    "label": "EX-21 hierarchy edges",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH ()-[r:PARENT_OF_ENTITY {source_scope: 'CORPORATE_HIERARCHY'}]->()
                        WHERE coalesce(r.sec_ex21_supported, false)
                           OR 'SEC_EX21' IN coalesce(r.evidence_sources, [])
                        RETURN count(r) AS count
                    """,
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF_ENTITY {source_scope: 'CORPORATE_HIERARCHY'}]->()
                        WHERE coalesce(r.sec_ex21_supported, false)
                           OR 'SEC_EX21' IN coalesce(r.evidence_sources, [])
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "EX-21 projection edges",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH ()-[r:PARENT_OF {source_scope: 'CORPORATE_HIERARCHY_PROJECTION'}]->()
                        WHERE 'SEC_EX21' IN coalesce(r.evidence_sources, [])
                        RETURN count(r) AS count
                    """,
                    "delete_query": """
                        MATCH ()-[r:PARENT_OF {source_scope: 'CORPORATE_HIERARCHY_PROJECTION'}]->()
                        WHERE 'SEC_EX21' IN coalesce(r.evidence_sources, [])
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "EX-21 intervals",
                    "batch_size": 3000,
                    "count_query": """
                        MATCH (n:LegalEntity)<-[:EDGE_INTERVAL_SOURCE|EDGE_INTERVAL_TARGET]-(h:GraphEdgeInterval)
                        WHERE NOT n:Company
                          AND ('SEC_EX21' IN coalesce(n.source_systems, [])
                               OR coalesce(n.entity_key, '') STARTS WITH 'ex21:')
                          AND h.rel_type = 'PARENT_OF_ENTITY'
                          AND h.source_scope = 'CORPORATE_HIERARCHY'
                        RETURN count(DISTINCT h) AS count
                    """,
                    "delete_query": """
                        MATCH (n:LegalEntity)<-[:EDGE_INTERVAL_SOURCE|EDGE_INTERVAL_TARGET]-(h:GraphEdgeInterval)
                        WHERE NOT n:Company
                          AND ('SEC_EX21' IN coalesce(n.source_systems, [])
                               OR coalesce(n.entity_key, '') STARTS WITH 'ex21:')
                          AND h.rel_type = 'PARENT_OF_ENTITY'
                          AND h.source_scope = 'CORPORATE_HIERARCHY'
                        WITH DISTINCT h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "EX-21 legal entities",
                    "batch_size": 3000,
                    "count_query": """
                        MATCH (n:LegalEntity)
                        WHERE NOT n:Company
                          AND ('SEC_EX21' IN coalesce(n.source_systems, [])
                               OR coalesce(n.entity_key, '') STARTS WITH 'ex21:')
                        RETURN count(n) AS count
                    """,
                    "delete_query": """
                        MATCH (n:LegalEntity)
                        WHERE NOT n:Company
                          AND ('SEC_EX21' IN coalesce(n.source_systems, [])
                               OR coalesce(n.entity_key, '') STARTS WITH 'ex21:')
                        WITH n LIMIT $limit
                        WITH collect(n) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        9: {
            "label": _nexus_phase_label_from_value(9) or "Phase 7",
            "operations": [
                {
                    "label": "13F holdings edges",
                    "batch_size": 15000,
                    "count_query": "MATCH ()-[r:HOLDS {source_scope: '13F_HR'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:HOLDS {source_scope: '13F_HR'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "13F intervals",
                    "batch_size": 8000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'HOLDS' AND h.source_scope = '13F_HR'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'HOLDS' AND h.source_scope = '13F_HR'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "orphan institutions",
                    "batch_size": 3000,
                    "count_query": """
                        MATCH (i:Institution)
                        WHERE NOT EXISTS { MATCH (i)-[:HOLDS]-() }
                        RETURN count(i) AS count
                    """,
                    "delete_query": """
                        MATCH (i:Institution)
                        WHERE NOT EXISTS { MATCH (i)-[:HOLDS]-() }
                        WITH i LIMIT $limit
                        WITH collect(i) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        10: {
            "label": _nexus_phase_label_from_value(10) or "Phase 8",
            "operations": [
                {
                    "label": "USASpending edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:CONTRACTS_WITH {source_scope: 'USASPENDING_AWARD'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:CONTRACTS_WITH {source_scope: 'USASPENDING_AWARD'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "USASpending intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'CONTRACTS_WITH' AND h.source_scope = 'USASPENDING_AWARD'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'CONTRACTS_WITH' AND h.source_scope = 'USASPENDING_AWARD'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "orphan agencies",
                    "batch_size": 1000,
                    "count_query": """
                        MATCH (a:GovAgency)
                        WHERE NOT EXISTS { MATCH (a)-[]-() }
                        RETURN count(a) AS count
                    """,
                    "delete_query": """
                        MATCH (a:GovAgency)
                        WHERE NOT EXISTS { MATCH (a)-[]-() }
                        WITH a LIMIT $limit
                        WITH collect(a) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        11: {
            "label": _nexus_phase_label_from_value(11) or "Phase 9",
            "operations": [
                {
                    "label": "Wikidata control edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:CONTROLS {source_scope: 'WIKIDATA_CONTROLS'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:CONTROLS {source_scope: 'WIKIDATA_CONTROLS'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "Wikidata intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'CONTROLS' AND h.source_scope = 'WIKIDATA_CONTROLS'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'CONTROLS' AND h.source_scope = 'WIKIDATA_CONTROLS'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        12: {
            "label": _nexus_phase_label_from_value(12) or "Phase 10",
            "operations": [
                {
                    "label": "PatentsView edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:PATENT_PARTNER {source_scope: 'PATENTSVIEW_COASSIGNEE'}]-() RETURN count(DISTINCT r) AS count",
                    "delete_query": """
                        MATCH ()-[r:PATENT_PARTNER {source_scope: 'PATENTSVIEW_COASSIGNEE'}]-()
                        WITH DISTINCT r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "PatentsView intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'PATENT_PARTNER' AND h.source_scope = 'PATENTSVIEW_COASSIGNEE'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'PATENT_PARTNER' AND h.source_scope = 'PATENTSVIEW_COASSIGNEE'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        13: {
            "label": _nexus_phase_label_from_value(13) or "Phase 11",
            "operations": [
                {
                    "label": "8-K partner edges",
                    "batch_size": 5000,
                    "count_query": "MATCH ()-[r:STRATEGIC_PARTNER {source_scope: 'SEC_8K_ITEM_1_01'}]->() RETURN count(r) AS count",
                    "delete_query": """
                        MATCH ()-[r:STRATEGIC_PARTNER {source_scope: 'SEC_8K_ITEM_1_01'}]->()
                        WITH r LIMIT $limit
                        WITH collect(r) AS batch
                        FOREACH (rel IN batch | DELETE rel)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "8-K partner intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'STRATEGIC_PARTNER' AND h.source_scope = 'SEC_8K_ITEM_1_01'
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type = 'STRATEGIC_PARTNER' AND h.source_scope = 'SEC_8K_ITEM_1_01'
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
        14: {
            "label": _nexus_phase_label_from_value(14) or "Phase 12",
            "operations": [
                {
                    "label": "ETF nodes",
                    "batch_size": 2000,
                    "count_query": "MATCH (e:ETF) RETURN count(e) AS count",
                    "delete_query": """
                        MATCH (e:ETF)
                        WITH e LIMIT $limit
                        WITH collect(e) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
                {
                    "label": "ETF intervals",
                    "batch_size": 5000,
                    "count_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type IN ['ETF_TRACKS_SECTOR', 'ETF_TRACKS_THEME', 'ETF_HOLDS']
                          AND h.source_scope IN ['ETF_UNIVERSE_CLASSIFICATION', 'ETF_UNIVERSE_THEME', 'ETF_UNIVERSE_HOLDINGS']
                        RETURN count(h) AS count
                    """,
                    "delete_query": """
                        MATCH (h:GraphEdgeInterval)
                        WHERE h.rel_type IN ['ETF_TRACKS_SECTOR', 'ETF_TRACKS_THEME', 'ETF_HOLDS']
                          AND h.source_scope IN ['ETF_UNIVERSE_CLASSIFICATION', 'ETF_UNIVERSE_THEME', 'ETF_UNIVERSE_HOLDINGS']
                        WITH h LIMIT $limit
                        WITH collect(h) AS batch
                        FOREACH (node IN batch | DETACH DELETE node)
                        RETURN size(batch) AS deleted
                    """,
                },
            ],
        },
    }


def _run_nexus_delete_operation_in_background(selected_phases, started_at):
    current_thread = threading.current_thread()
    conn = None
    try:
        conn = get_conn()
        _execute_nexus_delete_operation(conn, selected_phases, started_at=started_at)
    except Exception:
        # Operation state is updated by _execute_nexus_delete_operation.
        pass
    finally:
        if conn is not None:
            with suppress(Exception):
                conn.close()
        with _NEXUS_DELETE_LOCK:
            if _NEXUS_DELETE_THREAD[0] is current_thread:
                _NEXUS_DELETE_THREAD[0] = None


def _start_nexus_delete_operation_async(selected_phases, *, started_at):
    with _NEXUS_DELETE_LOCK:
        existing = _NEXUS_DELETE_THREAD[0]
        if existing is not None and existing.is_alive():
            raise ValueError("A Nexus delete operation is already running")
        worker = threading.Thread(
            target=_run_nexus_delete_operation_in_background,
            args=(list(selected_phases or []), started_at),
            name="nexus-delete-edges",
            daemon=True,
        )
        _NEXUS_DELETE_THREAD[0] = worker
        worker.start()


def _execute_nexus_delete_operation(conn, selected_phases, *, started_at=None):
    from neo4j import GraphDatabase

    selected = [int(value) for value in list(selected_phases or [])]
    phase_specs = _nexus_delete_phase_specs()
    phase_rows = _default_nexus_delete_phase_rows(selected)
    started = started_at or datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    total_phases = len(selected)
    completed_phases = 0

    def _row_for(phase_value):
        for row in phase_rows:
            if int(row.get("phase_value") or 0) == int(phase_value):
                return row
        raise ValueError(f"Unknown delete phase row: {phase_value}")

    def _publish(step, message, *, active=True, error=None):
        _set_nexus_delete_operation(
            conn,
            active=active,
            step=step,
            message=message,
            current=completed_phases,
            total=total_phases,
            unit="phases",
            started_at=started,
            error=error,
            selected_phases=selected,
            phase_rows=phase_rows,
        )

    _publish("Queued delete", "Preparing selected phase cleanup...")

    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ.get("NEO4J_PASSWORD", "password")
    driver = None
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            for phase_value in selected:
                spec = phase_specs.get(int(phase_value))
                if spec is None:
                    raise ValueError(f"Delete is not supported for phase {phase_value}")
                row = _row_for(phase_value)
                row["status"] = "running"
                row["message"] = "Counting records..."
                row["progress_pct"] = 0.0
                row["current"] = 0
                row["deleted_count"] = 0
                row["unit"] = "records"
                _publish(row["label"], f"{row['label']}: counting records...")

                operations = list(spec.get("operations") or [])
                counts = []
                total_records = 0
                for operation in operations:
                    count = _nexus_delete_query_count(session, operation["count_query"], operation.get("params"))
                    counts.append(count)
                    total_records += count
                row["total"] = total_records

                if total_records <= 0:
                    row["status"] = "completed"
                    row["progress_pct"] = 100.0
                    row["message"] = "Nothing to delete."
                    completed_phases += 1
                    _publish(row["label"], f"{row['label']}: nothing to delete.")
                    continue

                deleted_total = 0
                for operation, operation_total in zip(operations, counts):
                    if operation_total <= 0:
                        continue
                    row["message"] = f"Deleting {operation['label']}..."
                    _publish(row["label"], row["message"])
                    while True:
                        deleted = _nexus_delete_query_batch(
                            session,
                            operation["delete_query"],
                            limit=operation.get("batch_size") or 5000,
                            params=operation.get("params"),
                        )
                        if deleted <= 0:
                            break
                        deleted_total += deleted
                        row["current"] = min(deleted_total, total_records)
                        row["deleted_count"] = deleted_total
                        row["progress_pct"] = round((row["current"] / total_records) * 100.0, 2)
                        _publish(row["label"], row["message"])

                row["status"] = "completed"
                row["current"] = total_records
                row["deleted_count"] = max(deleted_total, total_records)
                row["progress_pct"] = 100.0
                row["message"] = f"Deleted {int(row['deleted_count']):,} record(s)."
                completed_phases += 1
                _publish(row["label"], row["message"])
    except Exception as exc:
        failed_row = None
        for row in phase_rows:
            if row.get("status") == "running":
                failed_row = row
                break
        if failed_row is not None:
            failed_row["status"] = "failed"
            failed_row["message"] = str(exc)
        _set_nexus_delete_operation(
            conn,
            active=False,
            step="Delete failed",
            message=str(exc),
            current=completed_phases,
            total=total_phases,
            unit="phases",
            started_at=started,
            error=str(exc),
            selected_phases=selected,
            phase_rows=phase_rows,
        )
        raise
    finally:
        with suppress(Exception):
            driver.close()

    _set_nexus_delete_operation(
        conn,
        active=False,
        step="Delete complete",
        message="Selected phase cleanup complete.",
        current=total_phases,
        total=total_phases,
        unit="phases",
        started_at=started,
        error=None,
        selected_phases=selected,
        phase_rows=phase_rows,
    )


def action_nexus_delete_edges(conn, selected_phases):
    ensure_nexus_control_table(conn)
    control = get_engine_doc(conn, NEXUS_ENGINE_ID) or {}
    normalized = _normalize_nexus_phase_values(selected_phases)
    if not normalized:
        raise ValueError("Select at least one phase to delete.")
    unsupported = [value for value in normalized if int(value) not in _NEXUS_DELETE_PHASE_OPTION_VALUES]
    if unsupported:
        labels = ", ".join(str(value) for value in unsupported)
        raise ValueError(f"Edge delete is not supported for phase(s): {labels}")
    if bool(control.get("running")):
        raise ValueError("Stop Nexus before deleting edges.")
    if bool(control.get("rebuild_operation_active")):
        raise ValueError("Cannot delete edges while a rebuild is running.")
    if bool(control.get("delete_operation_active")):
        raise ValueError("A delete operation is already running.")

    started = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    phase_rows = _default_nexus_delete_phase_rows(normalized)
    _set_nexus_delete_operation(
        conn,
        active=True,
        step="Queued delete",
        message="Queued selected phase cleanup...",
        current=0,
        total=len(normalized),
        unit="phases",
        started_at=started,
        error=None,
        selected_phases=normalized,
        phase_rows=phase_rows,
    )
    try:
        _start_nexus_delete_operation_async(normalized, started_at=started)
    except Exception:
        _set_nexus_delete_operation(
            conn,
            active=False,
            step="Delete failed",
            message="Unable to start selected phase cleanup.",
            current=0,
            total=len(normalized),
            unit="phases",
            started_at=started,
            error="Unable to start selected phase cleanup.",
            selected_phases=normalized,
            phase_rows=phase_rows,
        )
        raise
    return {
        "success": True,
        "message": "Queued selected phase cleanup.",
        "selected_phases": list(normalized),
        "selected_phase_labels": [
            _nexus_phase_label_from_value(value) or f"Phase {value}"
            for value in normalized
        ],
    }


# Canonical Graph Nexus stage list (index, key, label, progress_pct) for pretty status (board interlocks phase removed)
NEXUS_STAGE_LABELS = [
    (0,  "init",       "Init Neo4j",                    5.0),
    (1,  "check",      "Check if built",               10.0),
    (2,  "phase1",     "Phase 1: Company universe",    16.0),
    (3,  "phase2",     "Phase 2: Easy relationships",  22.0),
    (4,  "phase2b",    "Phase 2b: SEC sector/industry", 28.0),
    (5,  "phase3",     "Phase 3: Supply chain",        34.0),
    (6,  "phase4",     "Phase 4: Competitive",         40.0),
    (7,  "phase5",     "Phase 5: Macro/BEA",           46.0),
    (8,  "phase6",     "Phase 6: GLEIF hierarchy",      52.0),
    (9,  "phase6_ex21","Phase 6B: SEC EX-21 hierarchy", 58.0),
    (10, "phase7",     "Phase 7: 13F ownership",        64.0),
    (11, "phase9",     "Phase 8: USASpending",          70.0),
    (12, "phase10",    "Phase 9: Wikidata",             76.0),
    (13, "phase11",    "Phase 10: PatentsView",         82.0),
    (14, "phase12",    "Phase 11: 8-K agreements",      88.0),
    (15, "phase_etf",  "Phase 12: ETF universe",        94.0),
    (16, "mark_built", "Mark built",                   100.0),
]
# Substeps per stage (same index order). Progress % for a stage = (substeps_completed / total) * 100.
NEXUS_STAGE_SUBSTEPS = [1, 1, 2, 2, 2, 3, 1, 3, 1, 1, 2, 2, 2, 2, 2, 1, 1]


def _nexus_merge_stages(graph_doc, graph_build_status):
    """Merge stored stages from graph_doc with canonical NEXUS_STAGE_LABELS; set graph_build_status['stages']."""
    if graph_build_status is None:
        return graph_build_status
    stored = graph_doc.get("stages") if graph_doc else None
    if not isinstance(stored, list):
        stored = []
    stored_by_idx = {}
    for s in stored:
        try:
            d = dict(s) if hasattr(s, "items") else s
            i = d.get("stage_index")
            if i is not None:
                stored_by_idx[int(i)] = d
        except Exception:
            pass
    stages = []
    for i, (idx, key, label, pct) in enumerate(NEXUS_STAGE_LABELS):
        total_substeps = NEXUS_STAGE_SUBSTEPS[i] if i < len(NEXUS_STAGE_SUBSTEPS) else 1
        entry = stored_by_idx.get(idx)
        if entry:
            e = dict(entry)
            if "label" not in e or not e["label"]:
                e["label"] = label
            if "progress_pct" not in e:
                e["progress_pct"] = pct
            if "key" not in e:
                e["key"] = key
            e["total_substeps"] = total_substeps
            if "substeps_completed" not in e or e.get("substeps_completed") is None:
                st = (e.get("status") or "").lower()
                e["substeps_completed"] = total_substeps if st in ("completed", "skipped") else (0 if st == "running" else 0)
            # Normalize Reql/datetime to ISO string for JSON (CLI/API/Discord)
            for k in ("started_at", "completed_at", "last_updated"):
                if k in e and e.get(k) is not None:
                    try:
                        v = e[k]
                        if hasattr(v, "isoformat"):
                            e[k] = v.isoformat()
                        elif not isinstance(v, str):
                            e[k] = str(v)
                    except Exception:
                        e[k] = str(e[k])
            stages.append(e)
        else:
            stages.append({
                "stage_index": idx,
                "key": key,
                "label": label,
                "progress_pct": pct,
                "status": "pending",
                "message": "",
                "total_substeps": total_substeps,
                "substeps_completed": 0,
            })
    graph_build_status["stages"] = stages
    return graph_build_status


def _nexus_stage_progress_bar(substeps_completed: int, total_substeps: int, width: int = 20) -> tuple[str, float]:
    """Return (bar_string, pct). pct is 0-100 based on substeps_completed/total_substeps."""
    if total_substeps is None or total_substeps <= 0:
        return "[" + "-" * width + "]", 0.0
    n = max(0, min(substeps_completed or 0, total_substeps))
    pct = (n / total_substeps) * 100.0
    filled = round((n / total_substeps) * width)
    filled = max(0, min(filled, width))
    bar = "[" + "#" * filled + "-" * (width - filled) + "]"
    return bar, pct


def format_nexus_status_for_cli(out):
    """Pretty-print Nexus status for CLI: control, graph build with per-stage progress bars (substep-based), scraper."""
    lines = []
    ctrl = out.get("control") or {}
    gb = out.get("graph_build")
    scr = out.get("scraper")
    built = out.get("graph_built")
    lines.append("  Nexus running: %s" % ctrl.get("running", False))
    lines.append("  Graph built:   %s" % built)
    if gb:
        lines.append("  Build status:  %s" % (gb.get("status_message") or gb.get("message") or gb.get("status") or "—"))
        if gb.get("eta_formatted"):
            lines.append("  ETA:           ~%s remaining" % gb.get("eta_formatted"))
        stages = gb.get("stages")
        if stages:
            lines.append("  ")
            lines.append("  Stages (progress = substeps completed within each stage):")
            w = max(len(s.get("label") or "") for s in stages)
            w = min(max(w, 28), 50)
            for s in stages:
                status = (s.get("status") or "pending").lower()
                if status == "completed":
                    icon = "✓"
                elif status == "running":
                    icon = "→"
                elif status == "skipped":
                    icon = "−"
                elif status == "failed":
                    icon = "✗"
                else:
                    icon = " "
                total = s.get("total_substeps") or 1
                done = s.get("substeps_completed")
                if done is None:
                    done = total if status in ("completed", "skipped") else 0
                done = max(0, min(int(done), total))
                bar, pct = _nexus_stage_progress_bar(done, total, width=20)
                sub_str = " %d/%d substeps %3.0f%%" % (done, total, pct)
                dur = s.get("duration_sec")
                dur_str = " (%.1fs)" % dur if dur is not None else ""
                msg = (s.get("message") or "").strip()
                if msg and len(msg) > 50:
                    msg = msg[:47] + "..."
                line = "    %s %s %s%s%s" % (icon, (s.get("label") or "").ljust(w), bar, sub_str, dur_str)
                if msg:
                    line += "  %s" % msg
                lines.append(line)
    if scr:
        lines.append("  Scraper:       status=%s, progress=%s%%, ticker %s, %s" % (
            scr.get("status"), scr.get("progress_pct"), scr.get("index"), scr.get("message") or "—"
        ))
    return "\n".join(lines)


def format_nexus_status_for_discord(out, max_field_chars=1024):
    """Build Discord embed dict for Nexus status: title, description, fields (stages in one code block)."""
    ctrl = out.get("control") or {}
    gb = out.get("graph_build")
    scr = out.get("scraper")
    built = out.get("graph_built")
    title = "Nexus status"
    parts = [
        "**Running:** %s" % ctrl.get("running", False),
        "**Graph built:** %s" % built,
    ]
    if gb:
        parts.append("**Build:** %s" % (gb.get("status_message") or gb.get("message") or gb.get("status") or "—"))
        if gb.get("eta_formatted"):
            parts.append("**ETA:** ~%s remaining" % gb.get("eta_formatted"))
    description = "\n".join(parts)
    fields = []
    stages = (gb or {}).get("stages")
    if stages:
        block_lines = []
        for s in stages:
            status = (s.get("status") or "pending").lower()
            icon = "✓" if status == "completed" else ("→" if status == "running" else ("−" if status == "skipped" else ("✗" if status == "failed" else "○")))
            total = s.get("total_substeps") or 1
            done = s.get("substeps_completed")
            if done is None:
                done = total if status in ("completed", "skipped") else 0
            done = max(0, min(int(done), total))
            bar, pct = _nexus_stage_progress_bar(done, total, width=10)
            sub_str = " %d/%d %3.0f%%" % (done, total, pct)
            dur = s.get("duration_sec")
            dur_str = " %.1fs" % dur if dur is not None else ""
            label = (s.get("label") or "").strip()[:28]
            block_lines.append("%s %s %s%s%s" % (icon, label.ljust(28), bar, sub_str, dur_str))
        body = "```\n%s\n```" % "\n".join(block_lines)
        if len(body) > max_field_chars:
            body = "```\n" + "\n".join(block_lines[:12]) + "\n... (%s more)\n```" % (len(block_lines) - 12)
        fields.append({"name": "Build stages", "value": body, "inline": False})
    if scr:
        fields.append({
            "name": "Scraper",
            "value": "status=%s, progress=%s%%, ticker %s, %s" % (
                scr.get("status"), scr.get("progress_pct"), scr.get("index"), (scr.get("message") or "—")[:200]
            ),
            "inline": False,
        })
    return {"title": title, "description": description, "color": 0x3498DB, "fields": fields}


def action_nexus_status(conn):
    """
    Comprehensive Graph Nexus status: control (running), graph build progress (GraphNexusProgress.graph_nexus),
    SEC EDGAR scraper progress (GraphNexusProgress.sec_edgar_scraper). For use by CLI, API, Discord.
    """
    out = {"control": action_nexus_control_get(conn)}
    out["bootstrap"] = _build_nexus_bootstrap_status(out["control"], None)
    out["graph_summary"] = _load_nexus_graph_summary(
        force_refresh=bool(
            out["control"].get("running")
            or out["control"].get("rebuild_operation_active")
            or out["control"].get("delete_operation_active")
        )
    )
    try:
        tables = store.table_list()
        if "GraphNexusProgress" not in tables:
            out["graph_build"] = None
            out["scraper"] = None
            out["graph_built"] = None
            out["bootstrap"] = _build_nexus_bootstrap_status(out["control"], None)
            return out
        graph_doc = store.get("GraphNexusProgress", "graph_nexus")
        scraper_doc = store.get("GraphNexusProgress", "sec_edgar_scraper")
        out["graph_build"] = _nexus_progress_doc_to_status(graph_doc, "last_completed_phase", "phase")
        scr = _nexus_progress_doc_to_status(scraper_doc, "last_ticker_index", "ticker")
        if scraper_doc and scr:
            scr["total_tickers"] = scraper_doc.get("total_tickers")
            scr["edges_count"] = scraper_doc.get("edges_count")
        out["scraper"] = scr
        out["graph_built"] = bool(
            graph_doc and (graph_doc.get("last_completed_phase") == 14 or graph_doc.get("status") == "completed")
        )
        # Merge stored stages with canonical list so CLI/API/Discord get full per-stage progress
        out["graph_build"] = _nexus_merge_stages(graph_doc, out.get("graph_build"))
        out["graph_build"] = _nexus_apply_control_to_graph_build(out["control"], out.get("graph_build"))
        out["bootstrap"] = _build_nexus_bootstrap_status(out["control"], out.get("graph_build"))
    except Exception:
        out["graph_build"] = None
        out["scraper"] = None
        out["graph_built"] = None
        out["bootstrap"] = _build_nexus_bootstrap_status(out["control"], None)
    return out


def _format_eta_seconds(sec):
    """Format seconds as human-readable ETA e.g. '1h 20m' or '45m 30s'."""
    if sec is None or sec < 0:
        return None
    sec = int(round(sec))
    if sec < 60:
        return "%ds" % sec
    m, s = divmod(sec, 60)
    if m < 60:
        return "%dm %ds" % (m, s) if s else "%dm" % m
    h, m = divmod(m, 60)
    return "%dh %dm" % (h, m) if m else "%dh" % h


def _nexus_progress_doc_to_status(doc, index_key, index_label):
    """Turn a progress doc into a status dict for API/CLI/Discord. Includes phase label and ETA when present."""
    if not doc:
        return None
    eta_sec = doc.get("eta_remaining_sec")
    eta_formatted = _format_eta_seconds(eta_sec) if eta_sec is not None else None
    phase_label = doc.get("current_phase_label") or ""
    phase_num = doc.get("current_phase_number")
    progress_pct = doc.get("progress_pct")
    message = doc.get("message") or ""
    # Build a single status line for display
    status_parts = []
    if phase_label:
        status_parts.append(phase_label)
    if progress_pct is not None:
        status_parts.append("%.0f%%" % progress_pct)
    if eta_formatted:
        status_parts.append("ETA ~%s" % eta_formatted)
    status_message = " — ".join(status_parts) if status_parts else message
    return {
        "status": doc.get("status"),
        "message": message,
        "status_message": status_message,
        "progress_pct": progress_pct,
        "last_updated": doc.get("last_updated"),
        "index": doc.get(index_key),
        "index_label": index_label,
        "eta_remaining_sec": eta_sec,
        "eta_formatted": eta_formatted,
        "current_phase_label": phase_label,
        "current_phase_number": phase_num,
    }


def _nexus_apply_control_to_graph_build(control, graph_build):
    if not graph_build:
        return graph_build
    control = dict(control or {})
    normalized = dict(graph_build)
    status = str(normalized.get("status") or "").strip().lower()
    service_running = bool(control.get("running"))
    rebuild_active = bool(control.get("rebuild_operation_active"))
    current_phase_number = normalized.get("current_phase_number")
    current_phase_label = str(normalized.get("current_phase_label") or "").strip()
    updated_stages = []
    running_stage_indexes = []
    for stage in list(normalized.get("stages") or []):
        entry = dict(stage)
        updated_stages.append(entry)
        if str(entry.get("status") or "").strip().lower() == "running":
            running_stage_indexes.append(entry.get("stage_index"))
    if len(running_stage_indexes) > 1:
        preferred_running_index = None
        if current_phase_label:
            for stage in updated_stages:
                if str(stage.get("label") or "").strip() == current_phase_label:
                    preferred_running_index = stage.get("stage_index")
                    break
        if preferred_running_index is None and isinstance(current_phase_number, int):
            for stage in updated_stages:
                label = str(stage.get("label") or "")
                if label.startswith(f"Phase {current_phase_number}:"):
                    preferred_running_index = stage.get("stage_index")
                    break
        if preferred_running_index is None:
            preferred_running_index = max(
                (idx for idx in running_stage_indexes if isinstance(idx, int)),
                default=running_stage_indexes[-1],
            )
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        for entry in updated_stages:
            if str(entry.get("status") or "").strip().lower() != "running":
                continue
            if entry.get("stage_index") == preferred_running_index:
                continue
            entry_idx = entry.get("stage_index")
            if isinstance(entry_idx, int) and isinstance(preferred_running_index, int) and entry_idx < preferred_running_index:
                entry["status"] = "completed"
                total_substeps = entry.get("total_substeps") or 1
                entry["substeps_completed"] = total_substeps
                entry.setdefault("completed_at", now_iso)
            else:
                entry["status"] = "stopped"
                if not entry.get("message"):
                    entry["message"] = "Stopped"
        normalized["stages"] = updated_stages
    if status == "running" and not service_running and not rebuild_active:
        normalized["status"] = "stopped"
        normalized["message"] = "Stopped"
        normalized["status_message"] = "Stopped"
        stopped_stages = []
        for stage in list(normalized.get("stages") or []):
            entry = dict(stage)
            if str(entry.get("status") or "").strip().lower() == "running":
                entry["status"] = "stopped"
                if not entry.get("message"):
                    entry["message"] = "Stopped"
            stopped_stages.append(entry)
        if stopped_stages:
            normalized["stages"] = stopped_stages
    return normalized


def _load_nexus_graph_summary(force_refresh: bool = False):
    now = time.monotonic()
    cached = _NEXUS_GRAPH_SUMMARY_CACHE.get("data")
    fetched_at = float(_NEXUS_GRAPH_SUMMARY_CACHE.get("fetched_at") or 0.0)
    if not force_refresh and cached is not None and (now - fetched_at) < _NEXUS_GRAPH_SUMMARY_TTL_SEC:
        return dict(cached)

    summary = {
        "relationship_counts": [],
        "node_counts": {},
        "fetched_at": None,
    }
    driver = None
    try:
        from neo4j import GraphDatabase

        uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
        user = os.environ.get("NEO4J_USER", "neo4j")
        password = os.environ.get("NEO4J_PASSWORD", "password")
        rel_types = [key for key, _ in _NEXUS_RELATIONSHIP_LABELS]
        driver = GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            rel_rows = list(session.run("""
                MATCH ()-[r]->()
                WITH type(r) AS rel_type,
                     sum(CASE WHEN coalesce(r.edge_state, 'open') = 'open' THEN 1 ELSE 0 END) AS active_count,
                     count(r) AS total_count
                WHERE rel_type IN $rel_types
                RETURN rel_type, active_count, total_count
            """, rel_types=rel_types))
            rel_map = {
                str(row.get("rel_type") or ""): {
                    "active_count": int(row.get("active_count") or 0),
                    "total_count": int(row.get("total_count") or 0),
                }
                for row in rel_rows
                if row.get("rel_type")
            }
            summary["relationship_counts"] = [
                {
                    "key": key,
                    "label": label,
                    "active_count": rel_map.get(key, {}).get("active_count", 0),
                    "total_count": rel_map.get(key, {}).get("total_count", 0),
                }
                for key, label in _NEXUS_RELATIONSHIP_LABELS
            ]

            node_row = session.run("""
                CALL { MATCH (:Company) RETURN count(*) AS companies }
                CALL { MATCH (:ETF) RETURN count(*) AS etfs }
                CALL { MATCH (:Institution) RETURN count(*) AS institutions }
                CALL { MATCH (:GovAgency) RETURN count(*) AS agencies }
                CALL { MATCH (:GraphEdgeInterval) RETURN count(*) AS edge_intervals }
                RETURN companies, etfs, institutions, agencies, edge_intervals
            """).single() or {}
            summary["node_counts"] = {
                "companies": int(node_row.get("companies") or 0),
                "etfs": int(node_row.get("etfs") or 0),
                "institutions": int(node_row.get("institutions") or 0),
                "agencies": int(node_row.get("agencies") or 0),
                "edge_intervals": int(node_row.get("edge_intervals") or 0),
            }
            summary["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass

    _NEXUS_GRAPH_SUMMARY_CACHE["fetched_at"] = now
    _NEXUS_GRAPH_SUMMARY_CACHE["data"] = dict(summary)
    return dict(summary)


_HISTORICAL_BOOTSTRAP_PHASES = [
    {"key": "phase3", "label": "Phase 3: Supply chain", "current_phase_number": 4},
    {"key": "phase7", "label": "Phase 7: 13F ownership", "current_phase_number": 9},
    {"key": "phase12", "label": "Phase 11: 8-K agreements", "current_phase_number": 13},
]


def _normalize_nexus_iso_date(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.datetime.strptime(raw[:10], "%Y-%m-%d").date().isoformat()
    except Exception:
        return None


def _parse_nexus_iso_datetime(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _build_nexus_bootstrap_status(control, graph_build):
    control = dict(control or {})
    graph_build = dict(graph_build or {})
    enabled = bool(control.get("historical_mode_enabled") and control.get("historical_start_date"))
    manifests = dict(control.get("historical_phase_manifests") or {})
    current_phase_number = graph_build.get("current_phase_number")
    build_status = str(graph_build.get("status") or "").strip().lower()
    running = build_status == "running"
    started_at = control.get("last_historical_bootstrap_started_at")
    completed_at = control.get("last_historical_bootstrap_completed_at")
    rebuild_requested_at = control.get("rebuild_requested_at")
    last_bootstrap_status = str(control.get("last_historical_bootstrap_status") or "").strip().lower()
    start_dt = _parse_nexus_iso_datetime(started_at)
    end_dt = _parse_nexus_iso_datetime(completed_at)
    rebuild_dt = _parse_nexus_iso_datetime(rebuild_requested_at)
    coverage_end_control = _normalize_nexus_iso_date(control.get("historical_coverage_end"))
    fresh_bootstrap_rebuild = bool(
        enabled
        and running
        and (
            bool(control.get("force_bootstrap_rebuild"))
            or (rebuild_dt is not None and (end_dt is None or rebuild_dt > end_dt))
        )
    )
    stale_bootstrap_completion = bool(
        enabled
        and rebuild_dt is not None
        and (end_dt is None or rebuild_dt > end_dt)
        and not coverage_end_control
    )
    bootstrap_running = bool(
        enabled
        and (
            last_bootstrap_status == "running"
            or fresh_bootstrap_rebuild
            or (
                running
                and start_dt is not None
                and (end_dt is None or start_dt > end_dt)
            )
        )
    )
    mask_stale_completion = bool(bootstrap_running or stale_bootstrap_completion)
    rows = []
    completed_count = 0
    max_coverage_end = None if mask_stale_completion else coverage_end_control

    for phase in _HISTORICAL_BOOTSTRAP_PHASES:
        manifest = dict(manifests.get(phase["key"]) or {})
        phase_reached_this_run = bool(
            mask_stale_completion
            and isinstance(current_phase_number, int)
            and current_phase_number > int(phase["current_phase_number"])
        )
        allow_manifest_completion = bool(not mask_stale_completion or phase_reached_this_run)
        coverage_start = _normalize_nexus_iso_date(manifest.get("coverage_start")) if allow_manifest_completion else None
        coverage_end = _normalize_nexus_iso_date(manifest.get("coverage_end")) if allow_manifest_completion else None
        if (
            coverage_end
            and not mask_stale_completion
            and (not max_coverage_end or coverage_end > max_coverage_end)
        ):
            max_coverage_end = coverage_end
        status = "pending"
        manifest_complete = bool(manifest.get("bootstrap_complete")) if allow_manifest_completion else False
        if running and current_phase_number == phase["current_phase_number"] and not manifest_complete:
            status = "running"
        elif manifest_complete:
            status = "completed"
            completed_count += 1
        elif coverage_end:
            status = "partial"
        rows.append({
            "key": phase["key"],
            "label": phase["label"],
            "status": status,
            "mode": manifest.get("mode"),
            "coverage_start": coverage_start,
            "coverage_end": coverage_end,
            "last_incremental_start": _normalize_nexus_iso_date(manifest.get("last_incremental_start")),
            "last_incremental_end": _normalize_nexus_iso_date(manifest.get("last_incremental_end")),
            "bootstrap_complete": manifest_complete,
            "edge_count": manifest.get("edge_count"),
            "filings_processed": manifest.get("filings_processed"),
            "processed_snapshots": manifest.get("processed_snapshots"),
            "latest_event_date": _normalize_nexus_iso_date(manifest.get("latest_event_date")),
            "last_period_key": manifest.get("last_period_key"),
        })

    all_phases_complete = bool(rows) and completed_count == len(_HISTORICAL_BOOTSTRAP_PHASES)
    complete = bool(
        (not mask_stale_completion and control.get("historical_bootstrap_complete"))
        or (not mask_stale_completion and last_bootstrap_status == "completed")
        or all_phases_complete
    )
    duration_sec = control.get("last_historical_bootstrap_duration_sec")
    has_history = bool(
        max_coverage_end
        or started_at
        or completed_at
        or any(row["status"] in ("partial", "completed") for row in rows)
    )
    status = "never_built"
    if enabled:
        if bootstrap_running or (running and not complete):
            status = "running"
        elif stale_bootstrap_completion:
            status = "partial"
        elif complete:
            status = "completed"
        elif any(row["status"] in ("partial", "completed") for row in rows):
            status = "partial"
        else:
            status = "pending"
    elif has_history:
        status = "disabled"

    if duration_sec is None and started_at and completed_at:
        if start_dt and end_dt and end_dt >= start_dt:
            duration_sec = round((end_dt - start_dt).total_seconds(), 1)

    if status == "never_built":
        message = (
            "Historical bootstrap has never been built. Enable it with a start date to backfill "
            "Phase 3, Phase 7, and Phase 11 for backtests."
        )
    elif not enabled:
        message = "Historical bootstrap disabled."
    elif status == "completed":
        message = (
            f"Historical bootstrap complete for {control.get('historical_start_date')} -> "
            f"{max_coverage_end or control.get('historical_coverage_end') or 'today'}."
        )
    elif status == "running":
        current_label = graph_build.get("current_phase_label")
        message = (
            f"Historical bootstrap running from {control.get('historical_start_date')}"
            + (f" — {current_label}" if current_label else ".")
        )
    elif status == "partial":
        if stale_bootstrap_completion and str(graph_build.get("status") or "").strip().lower() == "stopped":
            message = "Historical bootstrap rebuild was stopped before completion."
        else:
            message = (
                f"Historical bootstrap partially built through {max_coverage_end or 'unknown date'}."
            )
    else:
        message = f"Historical bootstrap queued from {control.get('historical_start_date')}."

    return {
        "enabled": enabled,
        "status": status,
        "active": status == "running",
        "complete": complete,
        "start_date": control.get("historical_start_date"),
        "coverage_end": None if mask_stale_completion else (max_coverage_end or control.get("historical_coverage_end")),
        "completed_phases": completed_count,
        "total_phases": len(_HISTORICAL_BOOTSTRAP_PHASES),
        "message": message,
        "phases": rows,
        "current_phase_label": graph_build.get("current_phase_label"),
        "current_phase_number": current_phase_number,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_sec": duration_sec,
        "last_status": control.get("last_historical_bootstrap_status"),
    }


def action_nexus_rebuild(conn=None, delete_cache_paths=None, destructive=False, force_bootstrap_rebuild=False):
    """
    Queue a Nexus rebuild from phase 1.
    Non-destructive mode keeps existing graph data online while phases rerun in place.
    Destructive mode clears Neo4j data and resets Nexus progress before restarting the rebuild.
    If the Nexus container is running, selected cache entries are deleted inside the container and
    the container is restarted so the rebuild starts from a clean process state.
    """
    requested_cache_paths = delete_cache_paths or []
    destructive = bool(destructive)
    force_bootstrap_rebuild = bool(force_bootstrap_rebuild)
    result = {
        "success": True,
        "message": (
            "Nexus full rebuild requested. Existing graph data stays online while phases rerun in place."
            if not destructive
            else "Destructive Nexus rebuild requested."
        ),
        "neo4j_cleared": False,
        "rethinkdb_cleared": False,
        "error": None,
        "non_destructive": not destructive,
        "deleted_cache_paths": [],
        "container_running": False,
        "container_restarted": False,
        "container_restart_mode": None,
        "cache_root": NEXUS_CONTAINER_CACHE_ROOT,
        "force_bootstrap_rebuild": force_bootstrap_rebuild,
    }
    owns_conn = conn is None
    rconn = conn or get_conn()
    try:
        control_doc = get_engine_doc(rconn, NEXUS_ENGINE_ID) or {}
        bootstrap_start_date = _nexus_force_bootstrap_start_date(control_doc)
        _set_nexus_rebuild_operation(
            rconn,
            active=True,
            destructive=destructive,
            step="preparing",
            message="Preparing Nexus rebuild request...",
        )
        direct_cache_root = _get_direct_nexus_cache_root()
        existing_container = _get_nexus_container()
        running_container = _get_running_nexus_container()
        result["container_running"] = running_container is not None
        if direct_cache_root:
            result["cache_root"] = direct_cache_root
        auto_delete_paths = []
        if destructive or force_bootstrap_rebuild:
            auto_delete_paths.extend(_NEXUS_PHASE3_DERIVED_CACHE_PATHS)

        normalized_paths = []
        if requested_cache_paths or auto_delete_paths:
            if direct_cache_root:
                available_entries = _list_nexus_cache_entries_on_filesystem(direct_cache_root)
            else:
                if running_container is None:
                    if requested_cache_paths:
                        raise ValueError(
                            "Selected cache entries can only be deleted while the Nexus container is running or the Nexus cache root is mounted into the API environment."
                        )
                    available_entries = []
                else:
                    available_entries = _list_nexus_cache_entries_in_container(running_container)
            if requested_cache_paths:
                normalized_paths = _normalize_nexus_cache_delete_paths(requested_cache_paths, available_entries)
            available_paths = {str(entry.get("path") or "") for entry in available_entries}
            for rel in auto_delete_paths:
                if rel in available_paths and rel not in normalized_paths:
                    normalized_paths.append(rel)
            if normalized_paths:
                if direct_cache_root:
                    _set_nexus_rebuild_operation(
                        rconn,
                        active=True,
                        destructive=destructive,
                        step="cache_cleanup",
                        message="Deleting selected Nexus cache entries...",
                        unit="entries",
                    )
                    result["deleted_cache_paths"] = _delete_nexus_cache_entries_on_filesystem(direct_cache_root, normalized_paths)
                else:
                    _set_nexus_rebuild_operation(
                        rconn,
                        active=True,
                        destructive=destructive,
                        step="cache_cleanup",
                        message="Deleting selected Nexus cache entries in the running container...",
                        unit="entries",
                    )
                    result["deleted_cache_paths"] = _delete_nexus_cache_entries_in_container(running_container, normalized_paths)

        if destructive:
            queue_message = "Queued destructive rebuild from phase 1 after clearing Neo4j and Nexus progress"
            if result["deleted_cache_paths"]:
                queue_message += " and selected cache entries"
            if existing_container is not None:
                _set_nexus_rebuild_operation(
                    rconn,
                    active=True,
                    destructive=True,
                    step="container_stop",
                    message="Stopping the existing Nexus container before destructive rebuild...",
                )
                remove_result = _remove_nexus_container(existing_container)
                result["container_restarted"] = True
                result["container_restart_mode"] = remove_result.get("mode")
            def _neo4j_progress(step_label, current, _batch_deleted, batch_size_used, progress_message):
                _set_nexus_rebuild_operation(
                    rconn,
                    active=True,
                    destructive=True,
                    step=step_label,
                    message=progress_message,
                    current=current,
                    unit="graph items",
                    total=None,
                )

            _set_nexus_rebuild_operation(
                rconn,
                active=True,
                destructive=True,
                step="neo4j_clear",
                message="Clearing Neo4j graph data in batches...",
                current=0,
                unit="graph items",
            )
            _reset_nexus_graph_summary_cache()
            _clear_nexus_graph_neo4j(progress_cb=_neo4j_progress)
            _reset_nexus_graph_summary_cache()
            result["neo4j_cleared"] = True
            _set_nexus_rebuild_operation(
                rconn,
                active=True,
                destructive=True,
                step="rethink_reset",
                message="Resetting Nexus rebuild state in RethinkDB...",
            )
            _reset_nexus_bootstrap_progress_state(
                rconn,
                queue_message,
                reset_progress_docs=True,
            )
            result["rethinkdb_cleared"] = True
            _set_nexus_rebuild_operation(
                rconn,
                active=True,
                destructive=True,
                step="queue_rebuild",
                message="Queueing the destructive Nexus rebuild...",
            )
            _queue_nexus_rebuild(rconn, queue_message)
        else:
            queue_message = "Queued non-destructive rebuild from phase 1"
            if result["deleted_cache_paths"]:
                queue_message += " after cache cleanup"
            if force_bootstrap_rebuild:
                if not bootstrap_start_date:
                    raise ValueError("force_bootstrap_rebuild requires a configured historical bootstrap start date")
                queue_message += " with historical bootstrap reset"
                _reset_nexus_bootstrap_progress_state(
                    rconn,
                    queue_message,
                    reset_progress_docs=True,
                )
                update_engine_doc(rconn, NEXUS_ENGINE_ID, {
                    **_nexus_bootstrap_reset_update(clear_start_date=False),
                    "historical_mode_enabled": True,
                    "historical_start_date": bootstrap_start_date,
                    "force_bootstrap_rebuild": True,
                })
            _set_nexus_rebuild_operation(
                rconn,
                active=True,
                destructive=False,
                step="queue_rebuild",
                message="Queueing the Nexus rebuild...",
            )
            _queue_nexus_rebuild(rconn, queue_message)

            if running_container is not None:
                _set_nexus_rebuild_operation(
                    rconn,
                    active=True,
                    destructive=False,
                    step="container_restart",
                    message="Restarting the Nexus container so the rebuild starts cleanly...",
                )
                restart_result = _restart_nexus_container(running_container)
                result["container_restarted"] = True
                result["container_restart_mode"] = restart_result.get("mode")
                if restart_result.get("mode") == "server_recreate":
                    _queue_nexus_rebuild(rconn, queue_message + " (container recreated)")

        message_bits = ["Destructive Nexus rebuild requested." if destructive else "Nexus full rebuild requested."]
        if result["deleted_cache_paths"]:
            message_bits.append(
                "Deleted cache entries: %s." % ", ".join(result["deleted_cache_paths"])
            )
        if destructive:
            if result["neo4j_cleared"]:
                message_bits.append("Neo4j graph data was cleared.")
            if result["rethinkdb_cleared"]:
                message_bits.append("Nexus progress in RethinkDB was reset.")
        elif force_bootstrap_rebuild:
            message_bits.append("Historical bootstrap checkpoints were reset so temporal phases will rebuild from the configured bootstrap start date.")
        if result["container_restarted"]:
            if result["container_restart_mode"] == "server_recreate":
                message_bits.append("The running Nexus container was replaced and will be recreated automatically.")
            else:
                message_bits.append("The running Nexus container was restarted automatically.")
        else:
            if destructive:
                message_bits.append("No existing Nexus container was running, so a fresh rebuild start was queued.")
            else:
                message_bits.append("No running Nexus container was found, so the rebuild was queued without a container restart.")
        message_bits.append(
            "Existing graph data stays online while phases rerun in place."
            if not destructive
            else "The graph is intentionally cleared first, so strategy reads will be unavailable until the rebuild repopulates Neo4j."
        )
        result["message"] = " ".join(message_bits)
        _set_nexus_rebuild_operation(
            rconn,
            active=False,
            step="completed",
            message="Nexus rebuild request completed.",
        )
    except Exception as e:
        result["success"] = False
        result["error"] = str(e)
        result["message"] = "Could not queue Nexus rebuild: %s" % str(e)
        with suppress(Exception):
            _set_nexus_rebuild_operation(
                rconn,
                active=False,
                step="failed",
                message=result["message"],
            )
    finally:
        if owns_conn:
            try:
                rconn.close()
            except Exception:
                pass
    return result


# --- Strategies ---


def action_strategies(conn, instance_filter=None):
    ensure_strategies_table(conn)
    tables = store.table_list()
    if "Strategies" not in tables:
        return {"strategies": []}
    rows = list(store.run(store.order_by("Strategies", index="id")))
    instances_by_strategy = {}
    if "Instances" in tables:
        instance_rows = list(
            store.pluck(store.run("Instances"), "id", "strategy_id")
        )
        for inst in instance_rows:
            sid = inst.get("strategy_id")
            if sid is None:
                continue
            instances_by_strategy.setdefault(sid, []).append(str(inst.get("id")))
    strategies = []
    for row in rows:
        row_id = row.get("id")
        strategies_array = row.get("strategies", [])
        if not isinstance(strategies_array, list):
            strategies_array = []
        normalized_array = []
        for strategy_doc in strategies_array:
            normalized_item = _normalize_strategy_payload_item(strategy_doc, strict=False)
            if normalized_item is not None:
                normalized_array.append(normalized_item)
        inst_ids = instances_by_strategy.get(row_id, [])
        strategies.append({
            "id": row_id,
            "name": row.get("name", "id=%s" % row_id),
            "strategies": normalized_array,
            "instances_using": inst_ids,
        })
    return {"strategies": strategies}


def action_get_strategy(conn, strategy_id):
    try:
        sid = int(strategy_id)
    except (TypeError, ValueError):
        raise ValueError("Strategy ID must be an integer")
    ensure_strategies_table(conn)
    doc = store.get("Strategies", sid)
    if doc is None:
        raise ValueError("Strategy not found: %s" % sid)
    normalized_array = []
    for strategy_doc in (doc.get("strategies") or []):
        normalized_item = _normalize_strategy_payload_item(strategy_doc, strict=False)
        if normalized_item is not None:
            normalized_array.append(normalized_item)
    return {
        "id": doc.get("id"),
        "name": doc.get("name"),
        "strategies": normalized_array,
    }


def action_create_strategy(conn, name, strategies):
    if not name or not str(name).strip():
        raise ValueError("Strategy name required")
    if not strategies or not isinstance(strategies, list):
        raise ValueError("At least one sub-strategy required")
    ensure_strategies_table(conn)
    normalized = []
    for s in strategies:
        item = _normalize_strategy_payload_item(s, strict=True)
        if item is not None:
            normalized.append(item)
    if not normalized:
        raise ValueError("No valid sub-strategies")
    # Retry loop to handle concurrent strategy creation (parallel threads may race on next_strategy_id)
    doc = {
        "name": str(name).strip(),
        "strategies": normalized,
    }
    max_attempts = 10
    for attempt in range(max_attempts):
        next_id = next_strategy_id(conn)
        doc["id"] = next_id
        result = store.insert("Strategies", doc, conflict="error")
        if result.get("inserted", 0) == 1:
            return {"id": next_id, "name": doc["name"], "strategies": normalized}
        # Duplicate key — another thread grabbed this ID; retry with a new one
    raise RuntimeError("Could not generate unique strategy id after %d attempts" % max_attempts)


def action_edit_strategy(conn, strategy_id, name=None, strategies=None, preserve_history=False):
    try:
        sid = int(strategy_id)
    except (TypeError, ValueError):
        raise ValueError("Strategy ID must be an integer")
    ensure_strategies_table(conn)
    doc = store.get("Strategies", sid)
    if doc is None:
        raise ValueError("Strategy not found: %s" % sid)
    update = {}
    if name is not None:
        update["name"] = str(name).strip()
    normalized = None
    if strategies is not None:
        if not isinstance(strategies, list):
            raise ValueError("strategies must be a list")
        normalized = []
        for s in strategies:
            item = _normalize_strategy_payload_item(s, strict=True)
            if item is not None:
                normalized.append(item)
        update["strategies"] = normalized
    if not update:
        return {"updated": True, "id": sid}
    store.update("Strategies", sid, update)
    result = {"updated": True, "id": sid}
    # "Preserve history": re-stamp existing Nexus saved-state to the new model
    # identities so the next boot reuses it instead of running a destructive
    # lookback + cleanup. Best-effort — a re-stamp failure must not fail the save.
    if preserve_history and normalized is not None:
        result.update(_apply_preserve_history(conn, sid, normalized))
    return result


def _apply_preserve_history(conn, sid, normalized):
    """Re-stamp every instance linked to strategy ``sid`` to the new identities.

    Returns ``{"restamp": [...]}`` on success or ``{"restamp_error": str}`` on
    failure — never raises, so a re-stamp problem cannot fail an otherwise-good
    config save.
    """
    try:
        import nexus_restamp as _nr
        nexus_cfg = _nr._nexus_config_from_strategies(normalized)
        resolved = _nr.resolve_for_identity(conn, nexus_cfg)
        restamps = [
            _nr.restamp_instance(conn, store, base_id, resolved)
            for base_id in _nr.linked_base_instance_ids(conn, store, sid)
        ]
        return {"restamp": restamps}
    except Exception as e:  # surface but never block the save
        return {"restamp_error": str(e)}


def action_preview_strategy_config_change(conn, strategy_id, strategies):
    """Read-only: would the proposed config change trigger a Nexus rebuild?

    Returns ``nexus_restamp.preview_change`` output: ``needs_prompt`` plus a
    per-linked-instance ``would_rebuild`` / ``snapshot_exists`` breakdown.
    """
    try:
        sid = int(strategy_id)
    except (TypeError, ValueError):
        raise ValueError("Strategy ID must be an integer")
    if strategies is not None and not isinstance(strategies, list):
        raise ValueError("strategies must be a list")
    import nexus_restamp as _nr
    return _nr.preview_change(conn, store, sid, strategies or [])


def action_delete_strategy(conn, strategy_id, force=False):
    try:
        sid = int(strategy_id)
    except (TypeError, ValueError):
        raise ValueError("Strategy ID must be an integer")
    ensure_strategies_table(conn)
    doc = store.get("Strategies", sid)
    if doc is None:
        return {"deleted": False, "id": sid}
    instances_using = list(
        store.run(store.filter("Instances", {"strategy_id": sid}))
    )
    if instances_using and not force:
        inst_ids = [str(i.get("id")) for i in instances_using]
        raise ValueError(
            "Strategy is used by instance(s): %s. Use force=true to delete anyway." % ", ".join(inst_ids)
        )
    store.delete("Strategies", sid)
    return {"deleted": True, "id": sid}


def action_unlink_strategy(conn, instance_id):
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    store.update("Instances", instance_id_actual, {"strategy_id": None})
    return {"unlinked": True, "instance_id": instance_id_actual}


def action_link_strategy(conn, instance_id, strategy_id):
    try:
        strategy_id_int = int(strategy_id)
    except (TypeError, ValueError):
        raise ValueError("Strategy ID must be an integer")
    ensure_instances_table(conn)
    ensure_strategies_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    strategy_doc = store.get("Strategies", strategy_id_int)
    if strategy_doc is None:
        raise ValueError("Strategy not found: %s" % strategy_id_int)
    current_strategy_id = doc.get("strategy_id")
    if current_strategy_id == strategy_id_int:
        strategy_name = strategy_doc.get("name", "id=%s" % strategy_id_int)
        raise ValueError(
            "Instance %s is already linked to strategy id=%s '%s'."
            % (instance_id_actual, strategy_id_int, strategy_name)
        )
    store.update("Instances", instance_id_actual, {"strategy_id": strategy_id_int})
    return {"linked": True, "instance_id": instance_id_actual, "strategy_id": strategy_id_int}


def action_link_brokerage_to_instance(conn, instance_id, brokerage_id):
    """Set or clear the brokerage on an instance. Pass brokerage_id=None to unlink."""
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    if brokerage_id:
        brok = store.get("BrokerageAccounts", brokerage_id)
        if brok is None:
            raise ValueError("Brokerage not found: %s" % brokerage_id)
    store.update("Instances", instance_id_actual, {"brokerage_id": brokerage_id})
    return {"linked": True, "instance_id": instance_id_actual, "brokerage_id": brokerage_id}


def action_link_data_brokerage_to_instance(conn, instance_id, brokerage_id):
    """Set or clear the market-data Alpaca brokerage on an instance.

    Use when the trading brokerage is paper (no market-data subscription) and
    you want bars/news to come from a separate live Alpaca account.

    Pass brokerage_id=None to clear (strategy will fall back to trading creds
    for data fetches).
    """
    ensure_instances_table(conn)
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    if brokerage_id:
        brok = store.get("BrokerageAccounts", brokerage_id)
        if brok is None:
            raise ValueError("Brokerage not found: %s" % brokerage_id)
        if (brok.get("brokerage_type") or "").strip().lower() != "alpaca":
            raise ValueError(
                "Data-source brokerage must be an Alpaca account "
                "(got brokerage_type=%r)" % brok.get("brokerage_type")
            )
    store.update("Instances", instance_id_actual, {"alpaca_data_brokerage_id": brokerage_id})
    return {
        "linked": True,
        "instance_id": instance_id_actual,
        "alpaca_data_brokerage_id": brokerage_id,
    }


# --- Backtests ---


#: How many tickers the list page renders before the "+N" chip.
_LIST_TICKER_PREVIEW = 4


def action_list_backtests(conn, instance_id=None, page=1, per_page=20, sort_by="completed_at", sort_order="desc"):
    ensure_backtest_instances_table(conn)
    from db import store as _store
    tables = store.table_list()
    has_queue = "BacktestInstances" in tables
    # BacktestResults lives in Postgres now, so its existence is a Postgres
    # question -- the ReQL table_list above only answers for the queue table.
    has_results = "BacktestResults" in _store.table_list()
    if not has_queue and not has_results:
        return {"backtests": [], "total": 0, "page": page, "per_page": per_page, "total_pages": 0}
    instance_filter = str(instance_id).strip() if instance_id is not None else None
    sort_by = (str(sort_by or "completed_at").strip().lower())
    if sort_by not in ("completed_at", "pnl", "pnl_percent"):
        sort_by = "completed_at"
    sort_order = "asc" if str(sort_order or "").strip().lower() == "asc" else "desc"

    queue_rows = []
    if has_queue:
        # 2026-04-26 perf: prefer the `instance` secondary index over a filter
        # so per-instance list pages do an O(log N) range read instead of a
        # full-table scan. Falls back to the filter if the index is not there
        # yet (e.g. the first deploy after this commit).
        #
        # get_all returns ROWS while filter returns a SELECTION, so the two
        # branches are resolved to rows here rather than downstream.
        if instance_filter:
            try:
                _qidx = set(store.index_list("BacktestInstances"))
            except Exception:
                _qidx = set()
            if "instance" in _qidx:
                _queue_docs = store.get_all(
                    "BacktestInstances", instance_filter, index="instance")
            else:
                _queue_docs = store.run(store.filter(
                    "BacktestInstances",
                    store.P.field("instance").default("")
                    .coerce_to_string().eq(instance_filter)))
        else:
            _queue_docs = store.run("BacktestInstances")
        queue_rows = list(store.pluck(_queue_docs, *_QUEUE_FIELDS))

    result_rows = []
    # 2026-08-21 perf: index-paged fast path, on Postgres since the
    # BacktestResults split. Pluck did NOT spare RethinkDB from loading each
    # full document (5-13MB of decisions/prices/logs per row), so the old
    # full-table pluck read the whole table on every page load - measured
    # 12.2s for 1,426 rows. brs.list_rows() reads the summary columns of the
    # ~per_page rows the page actually renders plus the handful of active
    # rows, over the `list_ts` / `instance_ts` / `status_norm` indexes
    # (db/schema.py); the six step arrays live in BacktestSteps and are never
    # fetched here. Status and progress come from the hot BacktestProgress
    # row, never from BacktestResults' stale generated status column.
    _pre_paged_total = None
    _fast = has_results and sort_by == "completed_at"
    if _fast:
        import backtest_result_store as _brs
        _active_rows, _page_rows, _db_total = _brs.list_rows(
            instance_filter=instance_filter, page=page, per_page=per_page,
            sort_order=sort_order, ticker_preview=_LIST_TICKER_PREVIEW)
        _page_i = max(1, int(page))
        # Explicit active rows belong to page 1 only - the python sort pins
        # them first, and pinning them onto every page would repeat them.
        # merged{} below dedupes any active row the slice also contained.
        result_rows = (_active_rows if _page_i == 1 else []) + _page_rows
        _pre_paged_total = _db_total
    elif has_results:
        # The pnl / pnl_percent sorts rank the WHOLE table in python below, so
        # the page window cannot be applied at the database and
        # _pre_paged_total stays None - the same shape the pre-index path had.
        # The scan itself is no longer expensive: it reads the same summary
        # columns, never a document.
        import backtest_result_store as _brs
        _unused_active, result_rows, _unused_total = _brs.list_rows(
            instance_filter=instance_filter, page=1, per_page=per_page,
            sort_order=sort_order, ticker_preview=_LIST_TICKER_PREVIEW,
            paged=False)

    def _to_unix_ts(value):
        if value is None:
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict):
            epoch = value.get("epoch_time")
            if epoch is not None:
                try:
                    return float(epoch)
                except (TypeError, ValueError):
                    return 0.0
            return 0.0
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return 0.0
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return float(dt.timestamp())
            except Exception:
                try:
                    return float(raw)
                except (TypeError, ValueError):
                    return 0.0
        return 0.0

    def _to_iso_string(value):
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            epoch = value.get("epoch_time")
            if epoch is not None:
                try:
                    return datetime.datetime.fromtimestamp(float(epoch), tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")
                except Exception:
                    return None
            return None
        if isinstance(value, (int, float)):
            try:
                return datetime.datetime.fromtimestamp(float(value), tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")
            except Exception:
                return None
        return str(value)

    def _is_terminal_status(status):
        return str(status or "").strip().lower() in ("finished", "completed", "stopped", "failed", "error", "cancelled")

    def _normalize_status_for_display(status):
        """Collapse paused_llm_critical / paused_<anything> down to "paused"
        for UI consumption. Without this the listing keeps the raw DB
        status and the sort + filter logic in this function (and in the
        frontend) doesn't recognise the row as a paused backtest — so it
        sorts to the bottom of the page and falls off page-1 entirely
        when there are 100+ rows."""
        s = str(status or "").strip().lower()
        if s.startswith("paused"):
            return "paused"
        return s

    def _is_active_status(status):
        s = str(status or "").strip().lower()
        return s in ("running", "queued", "pending", "paused") or s.startswith("paused")

    def _to_seconds(value):
        try:
            if value is None:
                return None
            return max(0, int(float(value)))
        except (TypeError, ValueError):
            return None

    def _elapsed_for(status, queue_row=None, result_row=None):
        import time as _time

        stored = _to_seconds((result_row or {}).get("time_elapsed_seconds"))
        if stored is None:
            stored = _to_seconds((queue_row or {}).get("time_elapsed_seconds"))

        st = str(status or "").strip().lower()

        # For actively-running backtests, prefer live wall-clock elapsed time
        # computed from created_at, because the stored time_elapsed_seconds in
        # the DB only updates at the end of each broker loop iteration (which
        # can take many minutes for heavy strategies like Nexus with LLM calls).
        if st in ("running", "queued", "pending", "paused"):
            start_ts = _to_unix_ts(
                (result_row or {}).get("started_at")
                or (result_row or {}).get("created_at")
                or (queue_row or {}).get("created_at")
                or (queue_row or {}).get("timestamp")
            )
            if start_ts > 0:
                live_elapsed = max(0, int(_time.time() - start_ts))
                # Use whichever is larger: stored (last DB write) or live
                # (wall-clock).  This prevents the timer appearing to jump
                # backward if stored is slightly ahead due to broker-side
                # compute overhead not included in queue wait time.
                if stored is not None:
                    return max(stored, live_elapsed)
                return live_elapsed
            # No start timestamp — fall back to stored value
            if stored is not None:
                return stored
            return None

        # For finished/error/stopped backtests, use stored value (final)
        if stored is not None:
            return stored

        start_ts = _to_unix_ts(
            (result_row or {}).get("started_at")
            or (result_row or {}).get("created_at")
            or (queue_row or {}).get("created_at")
            or (queue_row or {}).get("timestamp")
        )
        end_ts = _to_unix_ts(
            (result_row or {}).get("completed_at")
            or (result_row or {}).get("timestamp")
        )

        if start_ts > 0 and end_ts > 0 and end_ts >= start_ts:
            return max(0, int(end_ts - start_ts))
        return None

    queue_rows_by_id = {}
    merged = {}
    for row in queue_rows:
        rid = row.get("id")
        if rid is None:
            continue
        queue_rows_by_id[rid] = row
        sort_ts = _to_unix_ts(row.get("created_at") or row.get("timestamp"))
        completed_at = _to_iso_string(row.get("completed_at"))
        completed_ts = _to_unix_ts(completed_at)
        merged[rid] = {
            "id": rid,
            "instance": row.get("instance"),
            "stocks": row.get("stocks") or [],
            "stocks_total": len(row.get("stocks") or []),
            "start_date": str(row.get("start-date", ""))[:10],
            "end_date": str(row.get("end-date", ""))[:10],
            "completed_at": completed_at,
            "status": str(row.get("status", "")),
            "progress": None,
            "pnl": None,
            "pnl_percent": None,
            "time_elapsed_seconds": _elapsed_for(row.get("status"), queue_row=row),
            "_sort_ts": sort_ts,
            "_completed_ts": completed_ts,
        }

    for row in result_rows:
        rid = row.get("backtest_id", row.get("id"))
        if rid is None:
            continue
        result_sort_ts = _to_unix_ts(
            row.get("started_at")
            or row.get("created_at")
            or row.get("timestamp")
            or row.get("completed_at")
        )
        current = merged.get(rid)
        if current is None:
            queue_row = queue_rows_by_id.get(rid)
            status = str(row.get("status") or "").strip() or ""
            if queue_row is not None and bool(queue_row.get("paused")) and status.lower() in ("running", "queued", "pending"):
                status = "paused"
            # Collapse paused_llm_critical / paused_<anything> → paused so
            # the listing's sort + the frontend's status switch both see
            # the row as a paused backtest (active rank, top of list).
            status = _normalize_status_for_display(status) if str(status).lower().startswith("paused") else status
            completed_at_raw = row.get("completed_at")
            if completed_at_raw is None and _is_terminal_status(status):
                completed_at_raw = row.get("timestamp")
            completed_at = _to_iso_string(completed_at_raw)
            completed_ts = _to_unix_ts(completed_at)
            current = {
                "id": rid,
                "instance": row.get("instance_id", row.get("instance")),
                "stocks": row.get("tickers") or [],
                # The query slices `tickers` to a preview, so the true count
                # must travel separately or the UI's "+N more" chip reads +0.
                "stocks_total": int(
                    row.get("tickers_total")
                    if row.get("tickers_total") is not None
                    else len(row.get("tickers") or [])
                ),
                "start_date": str(row.get("start_date", ""))[:10],
                "end_date": str(row.get("end_date", ""))[:10],
                "completed_at": completed_at,
                "status": status,
                "progress": None,
                "pnl": None,
                "pnl_percent": None,
                "time_elapsed_seconds": _elapsed_for(status, queue_row=queue_row, result_row=row),
                "_sort_ts": result_sort_ts,
                "_completed_ts": completed_ts,
            }
        else:
            current["_sort_ts"] = max(float(current.get("_sort_ts") or 0.0), result_sort_ts)
        queue_row = queue_rows_by_id.get(rid)
        status = str(row.get("status") or current.get("status") or "").strip() or ""
        if queue_row is not None and bool(queue_row.get("paused")) and status.lower() in ("running", "queued", "pending"):
            status = "paused"
        status = _normalize_status_for_display(status) if str(status).lower().startswith("paused") else status
        completed_at_raw = row.get("completed_at")
        if completed_at_raw is None and _is_terminal_status(status):
            completed_at_raw = row.get("timestamp")
        completed_at = _to_iso_string(completed_at_raw)
        completed_ts = _to_unix_ts(completed_at)
        current["status"] = status
        current["progress"] = row.get("progress")
        current["pnl"] = row.get("pnl")
        current["pnl_percent"] = row.get("pnl_percent")
        current["time_elapsed_seconds"] = _elapsed_for(status, queue_row=queue_row, result_row=row)
        current["completed_at"] = completed_at
        current["_completed_ts"] = max(float(current.get("_completed_ts") or 0.0), completed_ts)
        merged[rid] = current

    def _sort_key(item):
        def _num(value):
            try:
                if value is None:
                    return None
                return float(value)
            except (TypeError, ValueError):
                return None

        status = str(item.get("status") or "").strip().lower()
        # Active includes paused_llm_critical and any "paused_<tag>" variant
        # — without this an LLM-critical pause lands as active_rank=1 and
        # gets sorted to the bottom of the list, off page-1 entirely.
        is_active = _is_active_status(status)
        active_rank = 0 if is_active else 1

        if sort_by == "pnl":
            value = _num(item.get("pnl"))
        elif sort_by == "pnl_percent":
            value = _num(item.get("pnl_percent"))
        else:  # completed_at
            value = _num(item.get("_completed_ts"))
            if not value:
                value = None
            # Active backtests often have no completed_at; sort those by recent start/create time.
            if value is None and is_active:
                value = _num(item.get("_sort_ts"))

        missing_rank = 0 if (is_active and value is None) else (1 if value is None else 0)
        sortable_value = 0.0 if value is None else value
        rid = item.get("id")
        try:
            rid_sort = int(rid)
        except Exception:
            rid_sort = 0
        if sort_order == "asc":
            return (active_rank, missing_rank, sortable_value, rid_sort)
        return (active_rank, missing_rank, -sortable_value, -rid_sort)

    all_backtests = sorted(merged.values(), key=_sort_key)
    all_backtests = [{k: v for k, v in bt.items() if not str(k).startswith("_")} for bt in all_backtests]
    page = max(1, int(page))
    per_page = max(1, min(100, int(per_page)))
    if _pre_paged_total is not None:
        # Index fast path already applied the page window at the DB; the rows
        # here ARE the page (plus pinned active rows on page 1). Re-slicing
        # with the page offset would discard them. Active rows (result-side
        # AND queue-side) always sort to the head of the global list, so in
        # the legacy path they appear on page 1 only — enforce the same here.
        if page > 1:
            all_backtests = [
                b for b in all_backtests
                if not _is_active_status(b.get("status"))
            ]
        total = max(int(_pre_paged_total), len(all_backtests))
        backtests = all_backtests[:per_page]
    else:
        total = len(all_backtests)
        offset = (page - 1) * per_page
        backtests = all_backtests[offset: offset + per_page]
    import math
    return {
        "backtests": backtests,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": math.ceil(total / per_page) if per_page else 1,
    }


def action_clear_instance_state(conn, instance_id: str, scope: str = "lookback_only",
                                 apply: bool = False) -> dict:
    """Dry-run / apply per-instance state wipe.

    Thin wrapper around ``clear_instance_state.execute``. ``apply=False``
    just counts what would be deleted; ``apply=True`` performs the
    deletes. Returns the same shape either way so the UI can render a
    "before" preview and an "after" confirmation with one code path.

    Raises ``ValueError`` on unknown scope (the API maps that to 400).
    """
    from clear_instance_state import execute as _execute
    if not (instance_id and str(instance_id).strip()):
        raise ValueError("instance_id is required")
    return _execute(
        conn,
        instance_id=str(instance_id).strip(),
        scope=str(scope or "lookback_only").strip(),
        apply=bool(apply),
    )


def action_create_backtest(
    conn,
    instance_id,
    stocks,
    start_date,
    end_date,
    granularity_sec=60,
    key=None,
    secret=None,
    initial_cash=100000.0,
    emulate_fee_venue=None,
    evidence_options=None,
):
    if not start_date or not end_date:
        raise ValueError("start_date, end_date required")  # V7.3: stocks can be empty for pure discovery
    # Deterministic-replay contract (2026-07-28). Validated BEFORE the row is
    # written so a mis-declared arm never reaches the queue; the broker
    # revalidates the stored copy. Drop keys the caller left as None so an
    # ordinary POST resolves to the all-default "off" contract.
    from backtest_evidence_options import validate_evidence_options
    _evidence_in = {k: v for k, v in (evidence_options or {}).items() if v is not None}
    _evidence = validate_evidence_options(_evidence_in)
    ensure_backtest_instances_table(conn)
    # The broker REQUIRES an instance: it validates instance_id on boot and
    # writes status=error when it is blank (broker.py, "instance_id is missing
    # or empty"). Accepting the create anyway queued a row, span a container,
    # and let it die there — and one such run stuck at status='running' with
    # its queue row already reaped, which reads as a hang rather than a
    # rejection. The chatbot tool passes args.get("instance_id"), so a model
    # that omits it produced exactly that. Refuse here, where the caller can
    # still act on the message.
    if not instance_id or not str(instance_id).strip():
        raise ValueError(
            "instance_id is required: a backtest runs a specific instance's "
            "strategy, and the broker refuses to start without one")
    instance_doc = _resolve_instance_doc(conn, instance_id)
    if instance_doc is None:
        raise ValueError(
            "instance_id %r does not exist" % (str(instance_id).strip(),))
    kind_normalized = str((instance_doc or {}).get("kind") or "").strip().lower()
    non_equity_compatibility = kind_normalized in {"crypto", "kalshi"}
    direct_key = (key or "").strip()
    direct_secret = (secret or "").strip()
    if not non_equity_compatibility and (direct_key or direct_secret):
        raise ValueError(
            "Stock credentials cannot be queued with a backtest; use a linked Alpaca brokerage"
        )
    # Strict point-in-time replay needs frozen snapshots, and none exist for
    # historical windows — capture only happens on live ticks. Left strict, every
    # equities backtest fails at lookback bar 1, which is why the UI could not
    # start one at all. So EQUITIES default to the declared research opt-out:
    # current-state data, stamped legacy_unverified and permanently
    # promotion-ineligible. Applied here rather than in the API layer so every
    # creation path inherits it — UI, CLI, chatbot, rerun script, Discord bot.
    # Crypto and Kalshi never get it; point-in-time replay is equities-only.
    if not non_equity_compatibility and _evidence_in.get("pit_mode") is None:
        _evidence["pit_mode"] = "research"

    default_key = (instance_doc.get("key") or "") if instance_doc and non_equity_compatibility else ""
    default_secret = (instance_doc.get("secret") or "") if instance_doc and non_equity_compatibility else ""
    stocks_list = [s.strip().upper() for s in (stocks if isinstance(stocks, list) else [stocks]) if s and str(s).strip()]
    # V7.3: stocks_list can be empty for pure discovery mode (Nexus discovers its own tickers)
    gran_sec = int(granularity_sec) if granularity_sec is not None else 60
    if initial_cash is None or float(initial_cash) <= 0:
        initial_cash = 100000.0
    key_val = (key if key is not None else default_key) or ""
    secret_val = (secret if secret is not None else default_secret) or ""
    if non_equity_compatibility:
        if not key_val:
            key_val = (os.environ.get("APCA_API_KEY_ID") or os.environ.get("KEY") or "").strip()
        if not secret_val:
            secret_val = (os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("SECRET") or "").strip()
    # Crypto fee emulation: resolve the taker rate to apply in this backtest. A
    # chosen venue emulates that venue's fee; "default"/None uses the instance's
    # own linked brokerage. Persist the resolved rate + venue so the broker fills
    # at it and the summary/UI can label it. (Harmless for equities — the emulator
    # only charges the taker fee on "/"-symbols.)
    try:
        from broker_adapters.fees import crypto_taker_fee, resolve_crypto_taker_fee, resolve_broker_type
        _venue_choice = (emulate_fee_venue or "").strip().lower()
        _fee_emulated = _venue_choice not in ("", "default")
        if _fee_emulated:
            _taker_rate = crypto_taker_fee(_venue_choice)
            _resolved_venue = _venue_choice
        else:
            _brok = None
            _bid = (instance_doc or {}).get("brokerage_id") if instance_doc else None
            if _bid:
                try:
                    _brok = store.get("BrokerageAccounts", str(_bid))
                except Exception:
                    _brok = None
            _taker_rate = resolve_crypto_taker_fee(instance_doc, _brok)
            _resolved_venue = resolve_broker_type(instance_doc, _brok) or "alpaca"
    except Exception:
        _venue_choice, _fee_emulated, _taker_rate, _resolved_venue = "default", False, 0.0025, "alpaca"
    doc = {
        "stocks": stocks_list,
        "start-date": str(start_date).strip()[:10],
        "end-date": str(end_date).strip()[:10],
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "granularity_sec": gran_sec,
        "status": "pending",
        "run": True,
        "paused": False,
        "initial_cash": float(initial_cash),
        # Crypto fee emulation (see above). emulate_fee_venue = the user's choice
        # ("default" or a venue id); emulate_taker_rate = the resolved fee applied;
        # fee_venue_resolved = the actual venue whose fee is used.
        "emulate_fee_venue": _venue_choice or "default",
        "fee_emulated": bool(_fee_emulated),
        "emulate_taker_rate": float(_taker_rate),
        "fee_venue_resolved": _resolved_venue,
    }
    if non_equity_compatibility:
        doc["key"] = key_val
        doc["secret"] = secret_val
    if instance_id:
        doc["instance"] = str(instance_id).strip()
    # Only stamp the evidence block when the run actually declares one, so an
    # ordinary backtest row stays byte-identical to before.
    if (_evidence["evidence_mode"] != "off"
            or _evidence["pit_mode"] != "strict"
            or _evidence["equity_total_cost_bps"] is not None
            or _evidence["equity_cost_tiers"] is not None
            or _evidence["nexus_candidate_overrides"]):
        if non_equity_compatibility:
            raise ValueError(
                "deterministic-replay evidence is equities-only; "
                "crypto and Kalshi backtests cannot declare it"
            )
        doc["evidence"] = dict(_evidence)
    backtest_id = insert_backtest_with_unique_id(conn, doc)
    # Post "Queued" to #backtests so the same message can be edited with progress/P&L by broker/engine
    try:
        tickers_str = ", ".join((doc["stocks"] or [])[:8])
        if doc.get("stocks") and len(doc["stocks"]) > 8:
            tickers_str += " (+%d)" % (len(doc["stocks"]) - 8)
        period_str = "%s → %s" % (doc.get("start-date") or "—", doc.get("end-date") or "—")
        difficulty = get_instance_avg_difficulty(conn, doc.get("instance"))
        high_usage = get_instance_high_usage(conn, doc.get("instance"))
        diff_val = "%.1f" % difficulty
        if high_usage:
            diff_val += " (HIGH USAGE)"
        action_enqueue_discord_message(
            conn, "backtests", content=None,
            embed={
                "title": "Backtest Queued",
                "description": "A backtest was added to the queue.",
                "color": 0x3498DB,
                "fields": [
                    {"name": "ID", "value": str(backtest_id), "inline": True},
                    {"name": "Instance", "value": str(doc["instance"]), "inline": True},
                    {"name": "Status", "value": "Queued", "inline": True},
                    {"name": "Difficulty", "value": diff_val, "inline": True},
                    {"name": "Period", "value": period_str, "inline": False},
                    {"name": "Tickers", "value": tickers_str or "—", "inline": False},
                ],
            },
            message_key=str(backtest_id),
        )
    except Exception:
        pass
    return {
        "id": backtest_id,
        "instance": doc["instance"],
        "stocks": doc["stocks"],
        "start_date": doc["start-date"],
        "end_date": doc["end-date"],
    }


def action_delete_backtest(conn, backtest_id):
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    tables = store.table_list()
    found = False
    if "BacktestInstances" in tables:
        doc = store.get("BacktestInstances", bid)
        if doc is not None:
            store.delete("BacktestInstances", bid)
            found = True
    # R17: no table_list guard -- delete_backtest goes to POSTGRES, and
    # gating it on the presence of the vestigial RethinkDB table would make
    # this silently no-op the day that table is dropped. delete_backtest
    # clears all three split tables, not just the metadata row.
    import backtest_result_store as _brs
    if _brs.delete_backtest(bid):
        found = True
    if not found:
        raise ValueError("Backtest not found: %s" % bid)
    return {"deleted": True, "id": bid}


def action_stop_backtest(conn, backtest_id):
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    ensure_backtest_instances_table(conn)
    doc = store.get("BacktestInstances", bid)
    if doc is None:
        raise ValueError("Backtest not found: %s" % bid)
    if (doc.get("status") or "").strip().lower() != "running":
        raise ValueError("Backtest is not running (status=%s). Use delete to remove from queue." % doc.get("status"))
    store.update("BacktestInstances", bid, {"run": False})
    # Mark BacktestResults as stopped so UI doesn't show stale "running" state.
    # R17: no table_list guard -- this write goes to POSTGRES.
    try:
        import backtest_result_store as _brs
        _brs.set_status(bid, "stopped")
    except Exception:
        pass
    return {"stop_requested": True, "id": bid}


def _stop_all_backtest_containers():
    """Stop and remove all Docker containers whose name contains 'backtest-instance' (running or orphaned). Returns count."""
    try:
        import docker
        client = docker.from_env()
        stopped = 0
        for c in client.containers.list(all=True):
            name = (c.name or "")
            if "backtest-instance" in name:
                try:
                    c.remove(force=True)
                    stopped += 1
                except Exception:
                    pass
        return stopped
    except Exception:
        return 0


def action_stop_all_backtests(conn):
    """Stop all backtests: set run=false for every row (so running brokers exit), delete all rows, and stop any backtest Docker containers (no orphans)."""
    ensure_backtest_instances_table(conn)
    rows = list(store.run("BacktestInstances"))
    ids = [row["id"] for row in rows]
    for bid in ids:
        try:
            store.update("BacktestInstances", bid, {"run": False})
        except Exception:
            pass
    for bid in ids:
        try:
            store.delete("BacktestInstances", bid)
        except Exception:
            pass
    containers_stopped = _stop_all_backtest_containers()
    # Mark any stale running BacktestResults as stopped so the UI reflects
    # reality. R4: the "still running?" predicate reads the hot
    # BacktestProgress row -- BacktestResults' generated status column is
    # advisory after the split and would be stale here. R17: no table_list
    # guard, the sweep goes to POSTGRES.
    try:
        import backtest_result_store as _brs
        _brs.stop_running()
    except Exception:
        pass
    return {"stopped": len(ids), "ids": ids, "containers_stopped": containers_stopped}


def action_pause_backtest(conn, backtest_id):
    """Set paused=true on the backtest row so the broker stops advancing and waits for resume."""
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    ensure_backtest_instances_table(conn)
    doc = store.get("BacktestInstances", bid)
    if doc is None:
        raise ValueError("Backtest not found: %s" % bid)
    store.update("BacktestInstances", bid, {"paused": True})
    return {"paused": True, "id": bid}


def action_resume_backtest(conn, backtest_id):
    """Set paused=false on the backtest row so the broker continues."""
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    ensure_backtest_instances_table(conn)
    doc = store.get("BacktestInstances", bid)
    if doc is None:
        raise ValueError("Backtest not found: %s" % bid)
    store.update("BacktestInstances", bid, {"paused": False})
    return {"paused": False, "id": bid}


def action_get_backtest_status(conn, backtest_id):
    """Get status and progress for a backtest. Prefer BacktestResults (authoritative); fallback to BacktestInstances (queue)."""
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    tables = store.table_list()
    queue_doc = None
    if "BacktestInstances" in tables:
        try:
            queue_doc = store.get("BacktestInstances", bid)
        except Exception:
            queue_doc = None

    def _to_unix_ts(value):
        if value is None:
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict):
            epoch = value.get("epoch_time")
            if epoch is not None:
                try:
                    return float(epoch)
                except (TypeError, ValueError):
                    return 0.0
            return 0.0
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return 0.0
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return float(dt.timestamp())
            except Exception:
                try:
                    return float(raw)
                except (TypeError, ValueError):
                    return 0.0
        return 0.0

    def _to_seconds(value):
        try:
            if value is None:
                return None
            return max(0, int(float(value)))
        except (TypeError, ValueError):
            return None

    def _elapsed_for(status, queue_row=None, result_row=None):
        import time as _time

        stored = _to_seconds((result_row or {}).get("time_elapsed_seconds"))
        if stored is None:
            stored = _to_seconds((queue_row or {}).get("time_elapsed_seconds"))

        st = str(status or "").strip().lower()

        # For actively-running backtests, prefer live wall-clock elapsed time
        # computed from created_at, because the stored time_elapsed_seconds in
        # the DB only updates at the end of each broker loop iteration (which
        # can take many minutes for heavy strategies like Nexus with LLM calls).
        if st in ("running", "queued", "pending", "paused"):
            start_ts = _to_unix_ts(
                (result_row or {}).get("started_at")
                or (result_row or {}).get("created_at")
                or (queue_row or {}).get("created_at")
                or (queue_row or {}).get("timestamp")
            )
            if start_ts > 0:
                live_elapsed = max(0, int(_time.time() - start_ts))
                # Use whichever is larger: stored (last DB write) or live
                # (wall-clock).  This prevents the timer appearing to jump
                # backward if stored is slightly ahead due to broker-side
                # compute overhead not included in queue wait time.
                if stored is not None:
                    return max(stored, live_elapsed)
                return live_elapsed
            # No start timestamp — fall back to stored value
            if stored is not None:
                return stored
            return None

        # For finished/error/stopped backtests, use stored value (final)
        if stored is not None:
            return stored

        start_ts = _to_unix_ts(
            (result_row or {}).get("started_at")
            or (result_row or {}).get("created_at")
            or (queue_row or {}).get("created_at")
            or (queue_row or {}).get("timestamp")
        )
        end_ts = _to_unix_ts(
            (result_row or {}).get("completed_at")
            or (result_row or {}).get("timestamp")
        )

        if start_ts > 0 and end_ts > 0 and end_ts >= start_ts:
            return max(0, int(end_ts - start_ts))
        return None
    # Prefer BacktestResults (written by broker when backtest runs)
    from db import store as _store
    if "BacktestResults" in _store.table_list():
        # The polled status endpoint: status, progress and _last_active off
        # the hot row, nexus_lookback and the timestamps _elapsed_for() needs
        # off the metadata row. No step row is fetched -- this is the call the
        # UI makes every few seconds while a backtest runs.
        import backtest_result_store as _brs
        result_doc = _store.get("BacktestResults", bid)
        if result_doc is not None:
            result_doc = dict(result_doc)
            result_doc.update(_brs.read_progress(bid) or {})
            status = str(result_doc.get("status") or "running").strip() or "running"
            # If the queue row is paused, reflect that state in the API for UI controls.
            if queue_doc is not None and bool(queue_doc.get("paused")) and status.lower() in ("running", "queued", "pending"):
                status = "paused"
            elapsed = _elapsed_for(status, queue_row=queue_doc, result_row=result_doc)
            resp = {
                "id": bid,
                "status": status,
                "progress": result_doc.get("progress"),
                "time_elapsed_seconds": elapsed,
                "nexus_lookback": result_doc.get("nexus_lookback"),
            }
            # Include _last_active so the UI can show how stale the progress
            # data is (broker only writes progress at end of each loop iteration).
            last_active = result_doc.get("_last_active")
            if last_active is not None:
                resp["_last_active"] = str(last_active)
            return resp
    # Fallback: still in queue (BacktestInstances)
    ensure_backtest_instances_table(conn)
    if queue_doc is None:
        queue_doc = store.get("BacktestInstances", bid)
    if queue_doc is not None:
        status = (queue_doc.get("status") or "pending").strip() or "pending"
        if bool(queue_doc.get("paused")) and status.lower() in ("running", "queued", "pending"):
            status = "paused"
        elapsed = _elapsed_for(status, queue_row=queue_doc, result_row=None)
        return {
            "id": bid,
            "status": status,
            "progress": None,
            "time_elapsed_seconds": elapsed,
        }
    raise ValueError("Backtest not found: %s" % bid)


def action_summarize_backtest(conn, backtest_id):
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    import backtest_result_store as _brs
    tables = store.table_list()   # BacktestInstances
    if "BacktestResults" not in tables:
        raise ValueError("BacktestResults table not found")
    # The summary reads the trades and the equity curve, not the decisions,
    # prices and logs (1.39M rows and 395 MB for a five-year 15-minute run,
    # 30 s to fetch). The curve is read below, as values plus the points the
    # equity_curve shows.
    doc = _brs.assemble(bid, keys=("backtest_trades",))
    if doc is None:
        raise ValueError("Backtest result not found: %s" % bid)

    def _to_unix_ts(value):
        if value is None:
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict):
            epoch = value.get("epoch_time")
            if epoch is not None:
                try:
                    return float(epoch)
                except (TypeError, ValueError):
                    return 0.0
            return 0.0
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return 0.0
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return float(dt.timestamp())
            except Exception:
                return 0.0
        return 0.0

    time_elapsed_seconds = doc.get("time_elapsed_seconds")
    try:
        if time_elapsed_seconds is not None:
            time_elapsed_seconds = max(0, int(float(time_elapsed_seconds)))
    except (TypeError, ValueError):
        time_elapsed_seconds = None
    if time_elapsed_seconds is None:
        import time as _time
        status = str(doc.get("status") or "").strip().lower()
        start_ts = _to_unix_ts(doc.get("started_at") or doc.get("created_at") or doc.get("start_date"))
        end_ts = _to_unix_ts(doc.get("completed_at") or doc.get("timestamp"))
        if status in ("running", "queued", "pending", "paused"):
            if start_ts > 0:
                time_elapsed_seconds = max(0, int(_time.time() - start_ts))
        elif start_ts > 0 and end_ts > 0 and end_ts >= start_ts:
            time_elapsed_seconds = max(0, int(end_ts - start_ts))

    # Pull rerun fields from BacktestInstances
    queue_doc = None
    if "BacktestInstances" in tables:
        queue_doc = store.get("BacktestInstances", bid)

    backtest_trades = doc.get("backtest_trades") or []
    total_trades, total_buys, total_sells, cycle_pnls, winning, losing, breakeven = round_trip_stats(
        backtest_trades
    )
    # Crypto fees, computed LIVE from the trade log so the fee card populates
    # DURING the run (not just at finish). Equity trades (no "/") are
    # commission-free, so a pure-equity run yields fees=None.
    #
    # Taker rate = the rate ACTUALLY applied to fills (which may be an emulated
    # venue's fee, not Alpaca's default): prefer the finish-time fee summary on
    # the result doc, then the running queue row's resolved rate, else 0.25%.
    _bt_row = queue_doc or {}
    _result_fees = doc.get("fees") if isinstance(doc.get("fees"), dict) else None
    _CRYPTO_TAKER = 0.0025
    try:
        if _result_fees and _result_fees.get("taker_rate") is not None:
            _CRYPTO_TAKER = float(_result_fees["taker_rate"])
        elif _bt_row.get("emulate_taker_rate") is not None:
            _CRYPTO_TAKER = float(_bt_row["emulate_taker_rate"])
    except (TypeError, ValueError):
        _CRYPTO_TAKER = 0.0025
    # Is this fee emulated, and which venue? Explicit from the running queue row;
    # for a COMPLETED run (queue row deleted) infer from the applied rate vs the
    # instance's own venue rate.
    _fee_emulated = _bt_row.get("fee_emulated")
    _fee_venue = _bt_row.get("emulate_fee_venue")
    _fee_venue = None if _fee_venue in (None, "", "default") else str(_fee_venue)
    if _fee_emulated is None or _fee_venue is None:
        try:
            from broker_adapters.fees import CRYPTO_FEE_VENUES, resolve_crypto_taker_fee
            _by_rate = {round(_rt, 6): (_vid, _lbl) for _vid, _lbl, _rt in CRYPTO_FEE_VENUES}
            _matched = _by_rate.get(round(_CRYPTO_TAKER, 6))
            if _fee_venue is None and _matched:
                _fee_venue = _matched[0]
            _inst_id2 = (_bt_row.get("instance") if _bt_row else None) or doc.get("instance_id")
            _inst_rate = None
            if _inst_id2:
                _idoc = _resolve_instance_doc(conn, _inst_id2)
                _ibrok = None
                _ibid = (_idoc or {}).get("brokerage_id") if _idoc else None
                if _ibid:
                    try:
                        _ibrok = store.get("BrokerageAccounts", str(_ibid))
                    except Exception:
                        _ibrok = None
                _inst_rate = resolve_crypto_taker_fee(_idoc, _ibrok)
            if _fee_emulated is None:
                _fee_emulated = bool(_inst_rate is not None and abs(_CRYPTO_TAKER - _inst_rate) > 1e-9)
        except Exception:
            if _fee_emulated is None:
                _fee_emulated = False
    _fee_paid = 0.0
    _fee_vol = 0.0
    for _t in backtest_trades:
        try:
            if "/" in str((_t or {}).get("ticker", "")):
                _notional = abs(float((_t or {}).get("total") or 0))
                _fee_paid += _notional * _CRYPTO_TAKER
                _fee_vol += _notional
        except (TypeError, ValueError):
            continue
    _fees_block = (
        {"total_fees": round(_fee_paid, 6), "total_volume": round(_fee_vol, 2), "taker_rate": _CRYPTO_TAKER,
         "emulated": bool(_fee_emulated), "venue": _fee_venue}
        if _fee_vol > 0
        else None
    )
    from backtest_risk_metrics import (
        sleeve_churn as _sleeve_churn,
        sleeve_symbols_from_schema as _sleeve_syms_from_schema,
    )
    curve = _summary_curve_block(bid)
    return {
        "id": bid,
        "status": doc.get("status"),
        "instance_id": (queue_doc.get("instance") if queue_doc else None) or doc.get("instance_id"),
        "granularity": (queue_doc.get("granularity_sec") if queue_doc else None) or doc.get("granularity_sec"),
        "initial_cash": (queue_doc.get("initial_cash") if queue_doc else None) or doc.get("initial_cash"),
        "start_date": doc.get("start_date"),
        "end_date": doc.get("end_date"),
        "tickers": doc.get("tickers") or [],
        "pnl": doc.get("pnl"),
        "pnl_percent": doc.get("pnl_percent"),
        # Crypto fee accounting {total_fees, total_volume, taker_rate, emulated,
        # venue}; None for equity runs (commission-free). Live from the trade log.
        "fees": _fees_block,
        # The emulated-fee venue choice, so "rerun" preserves it ("default" = the
        # instance's own brokerage fee, i.e. not emulated).
        "emulate_fee_venue": (_fee_venue if (_fee_emulated and _fee_venue) else "default"),
        "pnl_per_stock": doc.get("pnl_per_stock") or {},
        "pnl_percent_per_stock": doc.get("pnl_percent_per_stock") or {},
        "stock_price_change": doc.get("stock_price_change") or {},
        "time_elapsed_seconds": time_elapsed_seconds,
        "portfolio_start_value": curve["portfolio_start_value"],
        "portfolio_end_value": curve["portfolio_end_value"],
        "total_trades": total_trades,
        "total_buys": total_buys,
        "total_sells": total_sells,
        "round_trips": len(cycle_pnls),
        "winning_round_trips": winning,
        "losing_round_trips": losing,
        "breakeven_round_trips": breakeven,
        "win_rate_percent": (winning / len(cycle_pnls) * 100.0) if cycle_pnls else 0,
        "avg_winning_round_trip": sum(p for p in cycle_pnls if p > 0) / winning if winning else None,
        "avg_losing_round_trip": sum(p for p in cycle_pnls if p < 0) / losing if losing else None,
        "total_round_trip_pnl": sum(cycle_pnls) if cycle_pnls else None,
        "portfolio_value_high": curve["portfolio_value_high"],
        "portfolio_value_low": curve["portfolio_value_low"],
        # high/low are run EXTREMES and cannot express a drawdown: bt 820236's
        # low ($5,869.45) sits below its $6,000 start, so it PRECEDES the peak
        # ($6,974.29) and the 15.84% that falls out of them is not a decline
        # anyone suffered. Six of the promotion gate's criteria are evaluated
        # against the equity curve, which the run built and then discarded, so
        # they could not be computed at all. Carry the ordered series and the
        # true peak-to-trough with it.
        "risk_metrics": curve["risk_metrics"],
        # The core is a residual of the satellite, and its funding release is
        # exempt from the rebalance cadence, so it saw-tooths on the one lane
        # the turnover budget does not police. bt 820236: 26 SPY fills, 17
        # side-flips, $11,186 of post-initial gross around a $2,398 core. That
        # had to be reconstructed by parsing a log; it belongs on the row.
        "sleeve_churn": _sleeve_churn(
            doc.get("backtest_trades") or [],
            _sleeve_syms_from_schema(doc.get("strategy_schema")),
        ),
        "strategy_schema": doc.get("strategy_schema"),
        "strategy_id": doc.get("strategy_id"),
        "pause_reason_tag":   doc.get("pause_reason_tag"),
        "pause_reason_text":  doc.get("pause_reason_text"),
        "pause_provider":     doc.get("pause_provider"),
        "pause_model":        doc.get("pause_model"),
        "pause_call_site":    doc.get("pause_call_site"),
        "pause_attempts":     doc.get("pause_attempts"),
        "pause_bar_time":     doc.get("pause_bar_time"),
        "pause_sample":       doc.get("pause_sample"),
        "paused_at":          doc.get("paused_at"),
        "resumed_at":         doc.get("resumed_at"),
        # Deterministic-replay provenance (2026-07-28). Read-only identities and
        # audit verdicts only — never prompts, model responses or credentials.
        # Absent on ordinary backtests, so existing consumers are unaffected.
        "evidence": _evidence_summary_projection(doc),
        # The TR regime scorecard (trend_research/scorecard.py), verbatim:
        # absent on runs without a strategy_trend_research lane, {"error": ...}
        # when scoring failed. The web and iOS backtest pages render it.
        "tr_scorecard": doc.get("tr_scorecard"),
    }


# The summary's equity-curve figures of FINALIZED curves, by
# (backtest id, the final copy's identity). A finalized curve does not change;
# finalize_steps rewriting it changes its identity. A running backtest has no
# final copy and is never cached.
_SUMMARY_CURVE_CACHE: "dict" = {}
_SUMMARY_CURVE_CACHE_MAX = 16
_SUMMARY_CURVE_LOCK = threading.Lock()


def _summary_curve_block(bid):
    """The summary fields read off the equity curve: start, end, high and low
    values and the risk_metrics block.

    The curve is read as every point's value, whole only at the points
    risk_metrics' equity_curve shows (backtest_result_store.assemble_curve):
    a five-year 15-minute curve is 92k points that each carry their prices and
    a positions snapshot, and decoding all of them to use one number each was
    most of the 1.8 s the summary took. A finalized curve's figures are kept
    (up to _SUMMARY_CURVE_CACHE_MAX backtests) while its identity holds.
    """
    import copy as _copy
    import backtest_result_store as _brs
    from backtest_risk_metrics import EQUITY_CURVE_POINTS, downsample_indices, risk_metrics

    identity = _brs.final_curve_identity(bid)
    if identity is not None:
        with _SUMMARY_CURVE_LOCK:
            hit = _SUMMARY_CURVE_CACHE.get((bid, identity))
        if hit is not None:
            return _copy.deepcopy(hit)
    history = _brs.assemble_curve(bid, lambda count: downsample_indices(count, EQUITY_CURVE_POINTS))
    start_val = history[0].get("value") if history else None
    block = {
        "portfolio_start_value": start_val,
        "portfolio_end_value": history[-1].get("value") if len(history) > 1 else start_val,
        "portfolio_value_high": max(float(h.get("value") or 0) for h in history) if history else None,
        "portfolio_value_low": min(float(h.get("value") or 0) for h in history) if history else None,
        "risk_metrics": risk_metrics(history),
    }
    # Kept only when the final copy is the same one after the read as before.
    if identity is not None and _brs.final_curve_identity(bid) == identity:
        with _SUMMARY_CURVE_LOCK:
            _SUMMARY_CURVE_CACHE[(bid, identity)] = _copy.deepcopy(block)
            while len(_SUMMARY_CURVE_CACHE) > _SUMMARY_CURVE_CACHE_MAX:
                _SUMMARY_CURVE_CACHE.pop(next(iter(_SUMMARY_CURVE_CACHE)))
    return block


_EVIDENCE_SUMMARY_FIELDS = (
    "evidence_mode", "matrix_id", "arm_name", "arm_id", "cost_scenario_id",
    "equity_total_cost_bps", "equity_cost_tiers",
    "nexus_candidate_overrides", "receipt_id",
    "fixture_id", "trade_ledger_hash", "executed_source_identity",
    "execution_cost_model_hash", "benchmark_manifest", "promotion_eligible",
    "audits", "terminal", "cost_reconciliation", "decision_fill_audit",
    "pit_mode", "pit_provenance",
)


def _evidence_summary_projection(doc):
    """Project only the whitelisted evidence fields off a BacktestResults row.

    A whitelist rather than a blacklist: the stored block grows over time and a
    blacklist would leak the first field someone forgets to exclude.
    """
    stored = (doc or {}).get("evidence")
    if not isinstance(stored, dict) or not stored:
        return None
    return {key: stored[key] for key in _EVIDENCE_SUMMARY_FIELDS if key in stored}


def action_backtest_logs(conn, backtest_id):
    import os as _os
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    from db import store as _store
    import backtest_result_store as _brs
    if "BacktestResults" not in _store.table_list():
        raise ValueError("BacktestResults table not found")
    doc = _brs.assemble(bid)
    if doc is None:
        raise ValueError("Backtest result not found: %s" % bid)

    # Try to read from persistent log file on the shared volume (full, unlimited log)
    log_dir = _os.environ.get("BACKTEST_LOG_DIR", "/app/backtest_logs")
    log_file_path = _os.path.join(log_dir, f"{bid}.log")
    if _os.path.isfile(log_file_path):
        try:
            with open(log_file_path, "r", encoding="utf-8", errors="replace") as f:
                logs = [line.rstrip("\n") for line in f if line.strip()]
            return {
                "id": bid,
                "status": doc.get("status"),
                "error": doc.get("error"),
                "source": "file",
                "logs": logs,
            }
        except Exception:
            pass

    # Fall back to RethinkDB logs array (capped at 500 lines for older backtests)
    logs = doc.get("logs") or []
    if not isinstance(logs, list):
        logs = []
    return {
        "id": bid,
        "status": doc.get("status"),
        "error": doc.get("error"),
        "source": "db",
        "logs": logs,
    }


def action_list_nexus_graph_builds(conn, limit=50):
    """List recent nexus graph builds (newest first), minimal summary fields."""
    tables = store.table_list()
    if "NexusGraphBuilds" not in tables:
        return {"builds": []}
    rows = list(
        store.run(store.limit(store.order_by(
            "NexusGraphBuilds", index="started_at", desc=True),
            int(limit) if limit else 50))
    )
    out = []
    for row in rows:
        totals = row.get("totals") or {}
        phases = row.get("phases_run") or []
        phase_summary = []
        for p in phases:
            phase_summary.append({
                "phase_key": p.get("phase_key"),
                "label": p.get("label"),
                "duration_sec": p.get("duration_sec"),
                "status": p.get("status"),
                "nodes_delta": p.get("nodes_delta"),
                "edges_delta": p.get("edges_delta"),
                "work_units": p.get("work_units"),
            })
        out.append({
            "id": row.get("id"),
            "started_at": row.get("started_at_iso"),
            "completed_at": row.get("completed_at_iso"),
            "duration_seconds": row.get("duration_seconds"),
            "mode": row.get("mode"),
            "final_status": row.get("final_status"),
            "selected_phases": row.get("selected_phases"),
            "new_nodes": totals.get("new_nodes"),
            "new_edges": totals.get("new_edges"),
            "nodes_after": totals.get("nodes_after"),
            "edges_after": totals.get("edges_after"),
            "phase_count": len(phases),
            "phases": phase_summary,
            "warnings": row.get("warnings") or [],
            "log_file_path": row.get("log_file_path"),
        })
    return {"builds": out}


def _resolve_latest_nexus_graph_build_id(conn):
    """Return the id of the most recent build (by started_at), or None if none exist."""
    tables = store.table_list()
    if "NexusGraphBuilds" not in tables:
        return None
    try:
        latest = list(store.run(store.limit(store.order_by(
            "NexusGraphBuilds", index="started_at", desc=True), 1)))
    except Exception:
        latest = []
    return (latest[0].get("id") if latest else None) or None


def action_get_nexus_graph_build(conn, build_id):
    """Return full build document including phases_run and log_tail.

    build_id="latest" resolves to the most recently started build.
    """
    tables = store.table_list()
    if "NexusGraphBuilds" not in tables:
        raise ValueError("NexusGraphBuilds table not found")
    if str(build_id).lower() == "latest":
        resolved = _resolve_latest_nexus_graph_build_id(conn)
        if not resolved:
            raise ValueError("No nexus graph builds found")
        build_id = resolved
    doc = store.get("NexusGraphBuilds", str(build_id))
    if doc is None:
        raise ValueError("Nexus graph build not found: %s" % build_id)
    return doc


class NexusBuildNotFoundError(LookupError):
    """Raised when no nexus graph build can be resolved (maps to 404 at the API boundary)."""


# Max lines per /logs response. Protects worker memory + network on large builds.
# Client is expected to poll again immediately (no cadence wait) when truncated=True.
_NEXUS_LOGS_MAX_LINES_PER_RESPONSE = int(
    __import__("os").environ.get("NEXUS_LOGS_MAX_LINES_PER_RESPONSE", "5000")
)


def action_nexus_graph_build_logs(conn, build_id, since_line=0):
    """Read log file for a nexus graph build; fall back to log_tail in DB.

    build_id="latest" resolves to the most recently started build. Raises
    NexusBuildNotFoundError if no build exists or the id is unknown — the
    API layer turns that into a 404 so the UI can distinguish "no builds
    yet" from a real backend failure (which surfaces as 5xx).

    since_line: return only lines with 0-based index >= since_line. Default 0
    returns the full log (back-compat). Used by the UI's live-tail poll loop
    to fetch deltas instead of re-shipping the whole file.

    Returns a dict with:
      id            — build id
      final_status  — "running" | "completed" | "failed" | None
      source        — "file" (log dir) or "db" (log_tail fallback, capped 500)
      logs          — slice of lines starting at max(since_line, 0)
      next_line     — cursor client should echo on next poll (monotonic per build)
      total_lines   — total lines currently readable from source
      truncated     — True if the response was capped; client should poll again
                      immediately to catch up, no cadence wait
    """
    import os as _os
    try:
        since_line = max(0, int(since_line))
    except (TypeError, ValueError):
        since_line = 0
    tables = store.table_list()
    if "NexusGraphBuilds" not in tables:
        raise NexusBuildNotFoundError("NexusGraphBuilds table not found")
    if str(build_id).lower() == "latest":
        resolved = _resolve_latest_nexus_graph_build_id(conn)
        if not resolved:
            raise NexusBuildNotFoundError("No nexus graph builds found")
        build_id = resolved
    doc = store.get("NexusGraphBuilds", str(build_id))
    if doc is None:
        raise NexusBuildNotFoundError("Nexus graph build not found: %s" % build_id)

    final_status = doc.get("final_status")
    log_dir = _os.environ.get("NEXUS_GRAPH_LOG_DIR", "/app/nexus_graph_logs")
    log_file_path = doc.get("log_file_path") or _os.path.join(log_dir, f"build_{build_id}.log")

    all_lines = None
    source = None
    if log_file_path and _os.path.isfile(log_file_path):
        try:
            with open(log_file_path, "r", encoding="utf-8", errors="replace") as f:
                # Only include COMPLETE lines (those ending in \n) so a writer
                # flushing mid-line doesn't ship a partial line that would be
                # superseded on the next poll at the same index. The final
                # unterminated line is deferred until it finishes.
                raw = f.read()
            file_lines = raw.splitlines(keepends=True)
            complete_stripped = []
            for line in file_lines:
                if not line.endswith("\n"):
                    continue  # partial trailing write — defer until next poll
                s = line.rstrip("\n")
                if s.strip():
                    complete_stripped.append(s)
            all_lines = complete_stripped
            source = "file"
        except Exception:
            all_lines = None

    if all_lines is None:
        # Fall back to log_tail (last 500 lines) stored in the row.
        tail = doc.get("log_tail") or []
        if not isinstance(tail, list):
            tail = []
        all_lines = list(tail)
        source = "db"

    total = len(all_lines)
    # Guard since_line > total (e.g. log file rotated, truncated, or source
    # swapped from db→file between polls — in all cases we want to return
    # zero lines, not wrap around to the end).
    start = since_line if since_line <= total else total
    sliced = all_lines[start:]

    # Cap response to keep payloads small and amortize first-load cost across
    # multiple polls. Client re-polls immediately when truncated=True.
    truncated = False
    if len(sliced) > _NEXUS_LOGS_MAX_LINES_PER_RESPONSE:
        sliced = sliced[:_NEXUS_LOGS_MAX_LINES_PER_RESPONSE]
        next_line = start + _NEXUS_LOGS_MAX_LINES_PER_RESPONSE
        truncated = True
    else:
        # Monotonic floor: never echo a cursor smaller than what the client
        # already sent. Protects against cursor "retreat" when the file
        # rotates, truncates, or the source swaps db→file mid-stream.
        next_line = max(since_line, total)

    return {
        "id": build_id,
        "final_status": final_status,
        "source": source,
        "logs": sliced,
        "next_line": next_line,
        "total_lines": total,
        "truncated": truncated,
    }


# ── Live trading: state read + command submit + log tail ────────────────────
# All actions here raise NexusBuildNotFoundError / ValueError. Mapped to 404
# / 400 by _run in api/main.py. Destructive commands (halt / close_position /
# submit_order) are admin-gated at the HTTP layer, not here.


class LiveInstanceNotFoundError(LookupError):
    """Raised when the instance has no LiveState row (never booted or broker
    already torn down). API layer returns 404; UI shows a 'not running'
    empty state."""


_LIVE_LOGS_MAX_LINES_PER_RESPONSE = int(os.environ.get("LIVE_LOGS_MAX_LINES_PER_RESPONSE", "5000"))


def action_get_live_state(conn, instance_id):
    """Return live state for this instance — broker-direct + LiveState merge.

    Pulls cash/equity/positions/recent_trades/portfolio_history live from the
    broker (Alpaca for equities). The container-written LiveState row is now
    informational only — used for ``status`` / ``trading_active`` / ``lookback``
    / ``log_file_path`` / ``uptime_sec`` and as a fallback when the broker
    fetch fails.
    """
    import live_state as _ls_mod
    from live_broker_fetch import fetch_broker_live_state
    _inst = _resolve_instance_doc(conn, instance_id) if instance_id else None
    if _inst is None:
        raise ValueError("Instance not found: %s" % instance_id)
    real_id = str(_inst.get("id", instance_id))

    # Broker-direct fetch (never raises).
    try:
        broker_state = fetch_broker_live_state(conn, real_id)
    except Exception as _bf_e:
        broker_state = {
            "broker_fetch_error": "broker_fetch_unhandled: %s: %s" % (type(_bf_e).__name__, _bf_e),
            "broker_fetched_at_iso": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "broker_fetch_age_seconds": 0,
        }

    # Container-written LiveState row (may be None if container never booted).
    # The RethinkDB handle is gone since the Postgres port; the live_state
    # helpers ignore their first argument (they take pooled connections).
    ls_row = _ls_mod.get_live_state(None, conn, real_id)
    container_seconds_since_update = None
    container_stale = False
    if isinstance(ls_row, dict):
        try:
            iso = ls_row.get("last_updated_iso")
            if iso:
                from datetime import datetime as _dt, timezone as _tz
                then = _dt.fromisoformat(iso.replace("Z", "+00:00"))
                if then.tzinfo is None:
                    then = then.replace(tzinfo=_tz.utc)
                container_seconds_since_update = int(
                    max(0, (_dt.now(_tz.utc) - then).total_seconds())
                )
                container_stale = container_seconds_since_update > 30
        except Exception:
            container_seconds_since_update = None
            container_stale = False

    broker_fetch_ok = not broker_state.get("broker_fetch_error")

    # Legacy contract: if neither path produced state, surface 404.
    if not broker_fetch_ok and not isinstance(ls_row, dict):
        raise LiveInstanceNotFoundError(
            "No live state for instance %s — broker fetch failed (%s) and "
            "container has never written a state row." %
            (real_id, broker_state.get("broker_fetch_error") or "unknown")
        )

    # Merge: start from broker fetch (authoritative), fall back to container row
    # for fields broker fetch couldn't produce.
    merged: dict = {}
    if broker_fetch_ok:
        merged.update(broker_state)
    if isinstance(ls_row, dict):
        # Only fill in fields we don't already have from broker fetch.
        for k, v in ls_row.items():
            if k in ("id", "last_updated", "last_updated_iso"):
                merged.setdefault(k, v)
                continue
            if not broker_fetch_ok or merged.get(k) in (None, [], {}):
                merged.setdefault(k, v)
        # Always carry these informational fields from the container row.
        for k in ("lookback", "log_file_path", "uptime_sec"):
            if ls_row.get(k) is not None:
                merged[k] = ls_row.get(k)
    # Always include broker_fetch_* metadata even if we merged onto ls_row.
    for k in ("broker_fetched_at_iso", "broker_fetch_error", "broker_fetch_age_seconds"):
        if k in broker_state:
            merged[k] = broker_state[k]

    # Status / trading_active: container row is the source of truth for whether
    # the broker loop is alive. Default to "halted" / False when row missing.
    if isinstance(ls_row, dict):
        if ls_row.get("status"):
            merged["status"] = ls_row["status"]
        elif broker_fetch_ok:
            merged["status"] = "running"
        else:
            merged["status"] = "halted"
        ls_active = bool(ls_row.get("trading_active", False))
    else:
        merged["status"] = "running" if broker_fetch_ok else "halted"
        ls_active = False
    merged["trading_active"] = bool(ls_active and broker_fetch_ok)

    # Container-staleness fields kept for diagnostic UI surfaces.
    merged["container_seconds_since_update"] = container_seconds_since_update
    merged["container_stale"] = container_stale

    # Redefined `stale`: the broker fetch itself is broken (NOT the container).
    merged["stale"] = bool(broker_state.get("broker_fetch_error"))
    merged["seconds_since_update"] = 0 if broker_fetch_ok else container_seconds_since_update

    return merged


def action_submit_live_command(conn, instance_id, command_type, payload, submitted_by=None):
    """Submit a command (halt / close_position / submit_order) to the broker
    for this instance. Returns {command_id}. The broker's command worker
    picks it up within ~1s and writes the result back to LiveCommands."""
    import live_state as _ls_mod
    inst = _resolve_instance_doc(conn, instance_id) if instance_id else None
    if inst is None:
        raise ValueError("Instance not found: %s" % instance_id)
    real_id = str(inst.get("id", instance_id))
    if not inst.get("runCommand", False):
        if command_type == "halt":
            # User explicitly asked to halt an already-stopped instance.
            # Return a synthetic completed command so the UI toast resolves.
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            cmd_id = _ls_mod.submit_command(
                None, conn,
                instance_id=real_id, type="halt",
                payload=dict(payload or {}),
                submitted_by=submitted_by,
            )
            _ls_mod.complete_command(None, conn, cmd_id, result={"already_halted": True, "noted_at": now_iso})
            return {"command_id": cmd_id, "status": "completed", "result": {"already_halted": True}}
        raise ValueError("Instance %s is not running; cannot %s" % (real_id, command_type))
    try:
        cmd_id = _ls_mod.submit_command(
            None, conn,
            instance_id=real_id,
            type=command_type,
            payload=payload or {},
            submitted_by=submitted_by,
        )
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("submit_command failed: %s" % e)
    return {"command_id": cmd_id, "status": "pending"}


def action_get_live_command(conn, command_id):
    """Return the LiveCommands row (status + result) for a submitted command."""
    import live_state as _ls_mod
    doc = _ls_mod.get_command(None, conn, command_id)
    if doc is None:
        raise LiveInstanceNotFoundError("Live command not found: %s" % command_id)
    return doc


# --- swing-trader port: signals, decisions, the wheel book (plan B Task 21) ---
# The swing and wheel lanes write SwingSignals / SwingWheelScans (swing_trader.
# signals_store). An approval is final after one compare-and-swap and reaches
# the broker as a submit_order LiveCommand {"source": "swing_approval",
# "signal_id"} that plan A-live's handler rebuilds at the live price. The
# handler claims the signal approved -> submitted before it sends anything, so
# a duplicate command (a redelivery, or a re-send) places nothing.

class SwingBrokerUnavailableError(RuntimeError):
    """The routes answer 503. The wheel book is unknown because the broker
    cannot be read (an empty book would read as "no open puts"); or an
    approval provably did not reach the broker: the instance is not running
    or has crashed (the signal stays pending), or the command was not queued
    and the signal was put back to pending (FW-api-I1). Either way a retry
    later is safe. A queue write whose outcome is unknown is NOT this error:
    it is the decision route's 202 "uncertain" answer."""


class SwingDecisionRaceError(RuntimeError):
    """This click lost the compare-and-swap to a concurrent decision (409)."""


class SwingRegradeMismatchError(RuntimeError):
    """An approval sent with `expect_regrade_count` for a card that has been
    regraded since (412): the strike, size and score it would trade are not
    the ones the operator reviewed. Distinct from SwingDecisionRaceError (409,
    decided elsewhere) so a client can tell the two apart by status."""


class SwingResendConflictError(RuntimeError):
    """A re-send refused (409): the signal is not approved, or a broker
    command for it is still pending or running."""


class SwingDismissConflictError(RuntimeError):
    """A dismiss refused (409): the card is not an approved one, or its order
    is working or filled at the broker (a live order is never hidden)."""


def _swing_log(msg, color="white"):
    try:
        from intellistock_logger import intellistock_logger as _ilog
        _ilog.log(str(msg), color, service="SwingApi")
    except Exception:
        print("[SwingApi] %s" % msg)


def _finite_or_none(value):
    """A finite float, else None: a nan/inf from the broker is no value (and
    would make the JSON response itself fail)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _swing_instance(conn, instance_id):
    inst = _resolve_instance_doc(conn, instance_id) if instance_id else None
    if inst is None:
        raise LookupError("Instance not found: %s" % instance_id)
    return inst, str(inst.get("id", instance_id))


def _swing_table_missing(exc) -> bool:
    """A swing table no lane has created yet: Postgres SQLSTATE 42P01
    (undefined_table), which db.pool re-raises unwrapped, found anywhere in
    the exception's cause chain. The lanes create their tables only when a
    scan is due (signals_store.ensure_tables), so an instance started after
    the day's scan has none until the next session (FW item 4, M-4)."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if getattr(exc, "sqlstate", None) == "42P01":
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _swing_read(read, empty):
    """read(), or `empty` when a swing table does not exist yet. Every other
    failure propagates."""
    try:
        return read()
    except Exception as exc:
        if _swing_table_missing(exc):
            return empty
        raise


def _ny_date_of(instant):
    """The New York calendar date of an aware datetime (swing_trader.clock's
    ET conversion)."""
    from swing_trader import clock
    return datetime.date.fromisoformat(clock.ny_date(instant))


def _ny_today(now=None):
    """Today's New York date, at `now` or now."""
    return _ny_date_of(now or datetime.datetime.now(datetime.timezone.utc))


def action_swing_list_signals(conn, instance_id, status=None, limit=100):
    """{"signals": [...]} newest first (interfaces §9 item 1); empty before a
    lane has created its tables. Each row carries `order`: the broker status
    its card shows (_swing_order_view), or null."""
    from swing_trader import signals_store
    _inst, real_id = _swing_instance(conn, instance_id)
    rows = _swing_read(
        lambda: signals_store.list_signals(real_id, status=(status or None), limit=limit),
        [])
    return {"signals": [r for r in _swing_with_orders(real_id, rows) if not _swing_hidden(r)]}


#: The broker holds or filled the order: its card is never dismissed, and a
#: dismissed card whose order turns live is listed again.
SWING_ORDER_LIVE = frozenset({"working", "partially_filled", "filled"})


def _swing_order_has_shares(order):
    order = order if isinstance(order, dict) else {}
    return (str(order.get("state") or "") in SWING_ORDER_LIVE
            or (_swing_number(order.get("filled_qty")) or 0) > 0)


def _swing_hidden(row):
    """A dismissed card stays out of the lists, unless its order went live
    (a live or filled order is never hidden)."""
    return bool(row.get("dismissed_at")) and not _swing_order_has_shares(row.get("order"))


def action_swing_dismiss_signal(conn, instance_id, signal_id, dismissed_by=None):
    """Hide an approved card whose order was not placed (rejected, failed,
    never picked up, canceled or expired unfilled). It stamps dismissed_at /
    dismissed_by on the row, which stays for history, and the lists leave it
    out. It never touches the broker or the order.

    Unknown, or another instance's: LookupError (404). Not an approved card,
    or an order working, partly or fully filled: SwingDismissConflictError
    (409). Already dismissed: the row, unchanged."""
    from swing_trader import signals_store
    _inst, real_id = _swing_instance(conn, instance_id)
    signal = _swing_read(lambda: signals_store.get_signal(signal_id), None)
    if not signal or str(signal.get("instance_id") or "") != real_id:
        raise LookupError("Signal not found: %s" % signal_id)
    row = _swing_with_orders(real_id, [signal])[0]
    status = str(row.get("status") or "")
    if status not in ("approved", "approved_half", "submitted", "failed"):
        raise SwingDismissConflictError(
            "This signal is %s, not an approved card; only an approval whose order "
            "was not placed can be dismissed." % (status or "unset"))
    order = row.get("order") if isinstance(row.get("order"), dict) else {}
    if _swing_order_has_shares(order):
        raise SwingDismissConflictError(
            "This order is %s at the broker, so its card cannot be dismissed."
            % str(order.get("state") or "placed").replace("_", " "))
    if row.get("dismissed_at"):
        return {"signal": row}
    patch = {"dismissed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "dismissed_by": str(dismissed_by or "operator")}
    signals_store.update_signal(signal_id, patch)
    return {"signal": dict(row, **patch)}


def action_swing_get_signal(conn, instance_id, signal_id):
    """{"signal": {...}} with its `order` block: what a card polls after an
    approval until the broker answers. Unknown, or another instance's:
    LookupError (404)."""
    from swing_trader import signals_store
    _inst, real_id = _swing_instance(conn, instance_id)
    signal = _swing_read(lambda: signals_store.get_signal(signal_id), None)
    if not signal or str(signal.get("instance_id") or "") != real_id:
        raise LookupError("Signal not found: %s" % signal_id)
    return {"signal": _swing_with_orders(real_id, [signal])[0]}


# --- the broker status on a swing / wheel card ----------------------------------
# An approval reaches the broker asynchronously (the 1-second command worker,
# broker._execute_swing_approval), so a card reads its outcome back from what
# is stored: the signal row (status, order_client_id), the newest
# swing_approval LiveCommand for it (status, error), and the order's
# LiveOrderLifecycle row (the broker's own state, fills and reason).

#: The broker has not answered yet: a card keeps polling in these states.
SWING_ORDER_WAITING = frozenset({"sending", "unknown"})
#: Nothing further will happen to the order.
SWING_ORDER_TERMINAL = frozenset({"filled", "rejected", "canceled", "expired", "failed",
                                  "not_sent"})

_SWING_LIFECYCLE_STATES = {
    "intent": "sending", "submitting": "sending", "unknown": "unknown",
    "acknowledged": "working", "partial": "partially_filled", "filled": "filled",
    "canceled": "canceled", "rejected": "rejected", "expired": "expired",
}

# broker_adapters.errors: a refusal the broker answered, by class name.
_SWING_BROKER_REFUSALS = {
    "InsufficientBuyingPower": "Not enough buying power",
    "PDTRestricted": "Pattern day trader rule: no day trades left",
    "AssetHalted": "Trading in this symbol is halted",
    "AssetNotTradable": "This symbol can't be traded on this account",
    "WashSale": "Blocked by the wash-sale rule",
    "FractionalNotAllowed": "This symbol can't be traded in fractional shares",
    "OptionsNotPermitted": "The account isn't approved for this option order",
    "BrokerPreflightBlocked": "Blocked by the broker's pre-trade checks",
    "BrokerError": "The broker refused the order",
}

# live_orders.gate reason codes, in the operator's words.
_SWING_GATE_WORDS = {
    "cash.insufficient": "Not enough cash",
    "exposure.max_order_notional": "Larger than the per-order limit",
    "exposure.max_position_quantity": "Over the position size limit",
    "idempotency.open_order_exists": "An order for it is already working",
    "identity.not_armed": "Live orders aren't armed on this instance",
    "identity.account_mismatch": "The order's account doesn't match this instance",
    "identity.instance_mismatch": "The order's instance doesn't match",
    "authorization.source_denied": "This order source isn't allowed",
    "market.closed": "The market is closed",
    "market.regular_hours_required": "Options trade only during regular hours",
    "option.already_short_contract": "Already short this contract",
    "option.collateral_insufficient": "Not enough cash to secure the put",
    "option.collateral_unknown": "The put's collateral couldn't be checked",
    "option.underlying_cap": "Over the cap for this underlying",
    "option.underlying_cap_unknown": "The cap for this underlying couldn't be checked",
    "quote.stale": "The quote was out of date",
    "quote.invalid_price": "The quote had no usable price",
    "quote.timestamp_mismatch": "The quote moved while the order was checked",
    "quote.reference_price_mismatch": "The price moved while the order was checked",
    "positions.stale": "Positions were out of date",
    "risk.snapshot_mismatch": "The risk limits changed while the order was checked",
    "persistence.intent.failed": "The order could not be recorded",
    "persistence.submitting.failed": "The order could not be recorded",
}

_SWING_EXC_DETAIL = re.compile(r"\s*\((?:[A-Za-z_][\w.]*(?:Error|Exception)\b[^)]*|[^)]*\bError: [^)]*)\)\s*$")
_SWING_EXC_PREFIX = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Conflict|Unreadable):\s*")


def _swing_sentence(text):
    text = str(text or "").strip().rstrip(";,")
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else text + "."


def _swing_code_words(code):
    code = str(code or "").strip()
    if code.startswith("broker.rejected."):
        name = code.rsplit(".", 1)[-1]
        return _SWING_BROKER_REFUSALS.get(name, "The broker refused the order")
    if code in _SWING_GATE_WORDS:
        return _SWING_GATE_WORDS[code]
    if code.startswith("dependency."):
        what = code.split(".")[1] if code.count(".") else code
        return "A safety check wasn't ready (%s)" % what.replace("_", " ")
    return "Blocked by the order checks (%s)" % code


def _swing_plain_reason(text):
    """A command error or a lifecycle reason in plain words, or None.

    "order gate blocked: market.closed — approve again after the open" reads
    "The market is closed. Approve again after the open."; a refusal the
    broker answered reads by its error class ("Not enough buying power.");
    a rebuild error loses its exception class; anything else is kept as the
    broker handler wrote it, without a trailing "(SomeError: ...)"."""
    text = str(text or "").strip()
    if not text:
        return None
    head, _sep, tail = text.partition(" — ")
    head = _SWING_EXC_DETAIL.sub("", head).strip()
    tail = _SWING_EXC_DETAIL.sub("", tail).strip()
    lower = head.lower()
    if lower.startswith("order gate blocked:"):
        words = []
        for code in head.split(":", 1)[1].split(","):
            if code.strip():
                said = _swing_code_words(code)
                if said not in words:
                    words.append(said)
        head = ". ".join(words) or "Blocked by the order checks"
    elif lower.startswith("swing approval failed:"):
        head = _SWING_EXC_PREFIX.sub("", head.split(":", 1)[1].strip())
    elif lower.startswith("order outcome unknown"):
        head = "The broker has not confirmed the order yet"
    elif lower.startswith("unified live order service unavailable"):
        head = "Live order placement isn't available on this instance"
    else:
        name, colon, rest = head.partition(":")
        if colon and name.strip() in _SWING_BROKER_REFUSALS:
            head = _SWING_BROKER_REFUSALS[name.strip()]
        elif colon and "transport outcome unknown" in rest:
            head = "The broker has not confirmed the order yet"
        else:
            head = _SWING_EXC_PREFIX.sub("", head)
    said = _swing_sentence(head)
    if tail:
        said = (said + " " + _swing_sentence(tail)).strip()
    return said or None


def _swing_number(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def _swing_iso(value):
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return str(value) if value else None


def _swing_latest_approval_commands(real_id, limit=200):
    """{signal_id: its newest swing_approval submit_order LiveCommand} for this
    instance, from the newest `limit` submit_order commands. Raises when the
    queue cannot be read."""
    import live_state as _ls_mod
    pred = (store.P.field("instance_id").eq(str(real_id))
            & store.P.field("type").eq("submit_order"))
    sel = store.limit(store.order_by(store.filter(_ls_mod.LIVE_COMMANDS_TABLE, pred),
                                     fields=(store.desc("created_at"),)), limit)
    out = {}
    for cmd in store.run(sel):
        payload = cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {}
        if str(payload.get("source") or "") != "swing_approval":
            continue
        sid = str(payload.get("signal_id") or "")
        if sid and sid not in out:
            out[sid] = cmd
    return out


def _swing_lifecycle_rows(keys):
    """{client_order_id: LiveOrderLifecycle row} for the given order keys."""
    wanted = sorted({str(k) for k in keys if k})
    if not wanted:
        return {}
    from nexus_runtime_state import LIFECYCLE_TABLE
    out = {}
    for row in store.get_all(LIFECYCLE_TABLE, *wanted):
        if isinstance(row, dict):
            out[str(row.get("client_order_id") or row.get("id") or "")] = row
    return out


def _swing_with_orders(real_id, rows):
    """Copies of `rows` with each one's `order` block. The status is for
    display: a read that fails leaves what it would have added out (the
    command's error, the broker's fills), never the row."""
    rows = [dict(r) for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return rows
    commands, lifecycles = {}, {}
    if any(str(r.get("status") or "") in ("pending", "approved", "approved_half",
                                           "submitted", "failed") for r in rows):
        try:
            commands = _swing_latest_approval_commands(real_id)
        except Exception as exc:
            _swing_log("swing order status: the command queue could not be read (%s: %s)"
                       % (type(exc).__name__, exc), "yellow")
    keys = [r.get("order_client_id") for r in rows
            if str(r.get("status") or "") in ("submitted", "failed")]
    try:
        lifecycles = _swing_lifecycle_rows(keys)
    except Exception as exc:
        _swing_log("swing order status: the order lifecycle could not be read (%s: %s)"
                   % (type(exc).__name__, exc), "yellow")
    for row in rows:
        try:
            row["order"] = _swing_order_view(
                row, commands.get(str(row.get("id") or "")),
                lifecycles.get(str(row.get("order_client_id") or "")))
        except Exception as exc:
            _swing_log("swing order status for %s could not be read (%s: %s)"
                       % (row.get("id"), type(exc).__name__, exc), "yellow")
            row["order"] = None
    return rows


def _swing_order_view(signal, command=None, lifecycle=None):
    """The broker status a card shows for one signal, or None when it has none
    (still pending and never refused, rejected by the operator, ...).

    {"state", "waiting", "terminal", "reason", "qty", "filled_qty",
     "avg_price", "client_order_id", "broker_order_id", "command_id",
     "updated_at"}. state is one of:
    - sending: approved, the broker has not placed it yet;
    - unknown: placed, but the broker has not confirmed it (a reconcile will);
    - stalled: approved, and the broker's command finished without placing it;
    - working, partially_filled, filled, canceled, expired, rejected: the
      broker's own state for the order (LiveOrderLifecycle);
    - failed: refused before it reached the broker (the order checks, a
      rebuild error, a stale approval);
    - not_sent: a transient refusal put the signal back to pending; approving
      it again is safe.
    `waiting` is true while the broker has not answered (sending, unknown).
    """
    status = str(signal.get("status") or "")
    cmd = command if isinstance(command, dict) else None
    cmd_status = str((cmd or {}).get("status") or "")
    cmd_error = str((cmd or {}).get("error") or "")
    result = (cmd or {}).get("result") if isinstance((cmd or {}).get("result"), dict) else {}
    key = signal.get("order_client_id") or result.get("client_order_id") or None

    def view(state, reason=None, **extra):
        out = {"state": state, "waiting": state in SWING_ORDER_WAITING,
               "terminal": state in SWING_ORDER_TERMINAL, "reason": reason or None,
               "qty": None, "filled_qty": None, "avg_price": None,
               "client_order_id": key, "broker_order_id": result.get("order_id") or None,
               "command_id": (cmd or {}).get("id"),
               "updated_at": _swing_iso((cmd or {}).get("completed_at")
                                        or signal.get("claimed_at")
                                        or signal.get("decided_at"))}
        out.update(extra)
        return out

    if status == "pending":
        # A transient refusal (no quote before the open, an unreadable book)
        # puts an approval back to pending: say why, once per approval.
        made = _as_utc((cmd or {}).get("created_at"))
        born = _as_utc(signal.get("created_at"))
        if cmd_status == "failed" and made is not None and (born is None or made >= born):
            return view("not_sent", _swing_plain_reason(cmd_error)
                        or "The broker could not place it yet; approve again.")
        return None
    if status in ("approved", "approved_half"):
        decided = _as_utc(signal.get("decided_at"))
        made = _as_utc((cmd or {}).get("created_at"))
        if (cmd is None or cmd_status in ("pending", "running")
                or (decided is not None and made is not None and made < decided)):
            return view("sending")
        return view("stalled", _swing_plain_reason(cmd_error)
                    or "The broker finished its command without placing the order.")
    if status not in ("submitted", "failed"):
        return None
    if isinstance(lifecycle, dict) and lifecycle.get("events"):
        return _swing_lifecycle_view(lifecycle, view, cmd_error)
    if status == "submitted":
        if signal.get("order_client_id"):
            return view("working")
        if cmd_status == "failed":
            return view("unknown", "The broker has not confirmed the order yet. Check open "
                                   "orders before placing it by hand.")
        return view("sending")
    refused = "broker.rejected." in cmd_error
    reason = _swing_plain_reason(cmd_error) if cmd_status == "failed" else None
    return view("rejected" if refused else "failed",
                reason or "No order was recorded for this approval. Check open orders "
                          "before placing it by hand.")


def _swing_lifecycle_view(lifecycle, view, cmd_error=""):
    """The order's LiveOrderLifecycle row as a card status."""
    events = [e for e in lifecycle.get("events") or [] if isinstance(e, dict)]
    last = events[-1] if events else {}
    raw = str(lifecycle.get("state") or last.get("state") or "").lower()
    state = _SWING_LIFECYCLE_STATES.get(raw, "unknown")
    intent = lifecycle.get("intent") if isinstance(lifecycle.get("intent"), dict) else {}
    average = None
    broker_id = None
    for event in reversed(events):
        if average is None and event.get("cumulative_average_price") is not None:
            average = _swing_number(event.get("cumulative_average_price"))
        if broker_id is None and event.get("broker_order_id"):
            broker_id = str(event.get("broker_order_id"))
    reason = None
    if state in ("rejected", "canceled", "expired", "unknown"):
        reason = _swing_plain_reason(last.get("reason"))
        if state == "rejected" and not reason:
            reason = _swing_plain_reason(cmd_error) or "The broker rejected the order."
    filled = _swing_number(last.get("cumulative_quantity"))
    return view(state, reason,
                qty=_swing_number(intent.get("quantity")),
                filled_qty=filled if filled else (0.0 if filled == 0 else None),
                avg_price=average,
                client_order_id=str(lifecycle.get("client_order_id") or "") or None,
                broker_order_id=broker_id,
                updated_at=_swing_iso(last.get("occurred_at")))


def action_swing_decide_signal(conn, instance_id, signal_id, decision, reason=None,
                               decided_by=None, expect_regrade_count=None):
    """Decide a pending signal (interfaces §9 item 2). Not pending:
    SignalConflict, a ValueError (400). Unknown or another instance's:
    LookupError (404). Lost the compare-and-swap: SwingDecisionRaceError
    (409). An approval that provably cannot reach the broker (instance not
    running or crashed, or the command provably not queued): the signal is
    pending (again) and SwingBrokerUnavailableError (503). A queue write that
    raised but may have landed: {"uncertain": True, "detail", ...}, which the
    route answers as 202 (FW-api-I1, _swing_after_failed_enqueue). A
    rejection needs no broker.

    `expect_regrade_count`: the card's `regrade.count` (0 when never
    regraded) as the client rendered it. On an approval that no longer
    matches, SwingRegradeMismatchError (412): a regrade rewrote the strike,
    size and score since. Absent: no check (older clients). A rejection is
    never checked."""
    from swing_trader import approvals, signals_store
    inst, real_id = _swing_instance(conn, instance_id)
    signal = _swing_read(lambda: signals_store.get_signal(signal_id), None)
    if not signal or str(signal.get("instance_id") or "") != real_id:
        raise LookupError("Signal not found: %s" % signal_id)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    decided = approvals.decide(signal, decision, decided_by, reason, now_iso)
    approving = decided["status"] in approvals.APPROVED_STATUSES
    if approving and expect_regrade_count is not None:
        current = int(((signal.get("regrade") or {}).get("count")) or 0)
        if int(expect_regrade_count) != current:
            raise SwingRegradeMismatchError(
                "This card was regraded since you opened it; review the new terms "
                "and approve again.")
    if approving and not inst.get("runCommand", False):
        raise SwingBrokerUnavailableError(
            "Instance %s is not running, so the approval could not reach the broker; "
            "the signal stays pending" % real_id)
    if approving and inst.get("crashed"):
        # M6: a crashed instance is held open for its logs; no broker loop
        # would pick the command up.
        raise SwingBrokerUnavailableError(
            "Instance %s has crashed, so the approval could not reach the broker; "
            "the signal stays pending" % real_id)
    if not signals_store.cas_signal(signal_id, expect_status="pending", doc=decided):
        raise SwingDecisionRaceError("signal %s was decided first by another click; "
                                     "decisions are final" % signal_id)
    out = {"signal": decided, "command_id": None}
    if approving:
        started = datetime.datetime.now(datetime.timezone.utc)
        try:
            cmd = action_submit_live_command(
                conn, real_id, "submit_order",
                {"source": "swing_approval", "signal_id": str(signal_id)}, decided_by)
        except Exception as exc:
            return _swing_after_failed_enqueue(real_id, signal_id, signal, decided, exc,
                                               started)
        out["command_id"] = (cmd or {}).get("command_id")
    # The card's broker status: "sending" until the command worker answers
    # (GET .../signals/{id} reads it back); null for a rejection, which
    # reaches no broker. Added beside the old fields, which stay as they were.
    order = (_swing_order_view(decided, {"id": out["command_id"], "status": "pending"})
             if approving else None)
    out["signal"] = dict(decided, order=order)
    out["order"] = order
    return out


def _as_utc(value):
    """A LiveCommands time field as an aware UTC datetime, or None. The store
    decodes time_fields to datetimes; the in-process FakeStore keeps the ISO
    string."""
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime.datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc)


def _swing_approval_commands(real_id, signal_id, *, since=None, open_only=False,
                             limit=200):
    """The submit_order LiveCommands carrying {"source": "swing_approval",
    "signal_id": signal_id} for this instance, newest first: those created at
    or after `since`, or with open_only those still pending or running.
    Raises when the queue cannot be read; callers treat that as "unknown",
    never as "none"."""
    import live_state as _ls_mod
    pred = (store.P.field("instance_id").eq(str(real_id))
            & store.P.field("type").eq("submit_order"))
    if open_only:
        pred = pred & (store.P.field("status").eq("pending")
                       | store.P.field("status").eq("running"))
    sel = store.limit(store.order_by(store.filter(_ls_mod.LIVE_COMMANDS_TABLE, pred),
                                     fields=(store.desc("created_at"),)), limit)
    out = []
    for cmd in store.run(sel):
        payload = cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {}
        if (str(payload.get("source") or "") != "swing_approval"
                or str(payload.get("signal_id") or "") != str(signal_id)):
            continue
        if since is not None:
            at = _as_utc(cmd.get("created_at"))
            if at is None or at < since:
                continue
        out.append(cmd)
    return out


def _swing_uncertain(signal_doc, command_id, *, what="Approval"):
    """FW-api-I1: the approval is recorded, and the broker command may have
    been queued. The route answers 202 with this body. The wording is the
    controller's (follow-up 1): it never invites a hand order, and it carries
    no exception text; every caller logs that server-side first."""
    return {"signal": signal_doc, "command_id": command_id, "uncertain": True,
            "detail": ("%s received, but its delivery to the broker could not be "
                       "confirmed. Do NOT place this order by hand — it may still be "
                       "queued. The card will show submitted or failed shortly." % what)}


def _swing_after_failed_enqueue(real_id, signal_id, prior, decided, exc, started):
    """The command-queue write raised after the approval landed (FW-api-I1).

    A raise does not prove the row is absent: the COMMIT can reach Postgres
    and the acknowledgement be lost, and the broker's command worker can then
    claim the signal. So the queue and the signal are re-read first:
    - a command for this signal created since the attempt, or a signal that
      no longer reads the decided status (only the broker's claim moves it),
      means it was queued: answer "uncertain" (202) and leave the row alone;
    - either read failing means nothing is known: "uncertain" too;
    - otherwise it is provably not queued: put the signal back to pending and
      raise SwingBrokerUnavailableError (503, "not queued — try again"). A row
      that lands after the re-read finds the signal pending, and the broker's
      handler ignores a command whose signal is not approved.
    """
    from swing_trader import signals_store
    status = decided["status"]
    since = started - datetime.timedelta(seconds=1)
    try:
        found = _swing_approval_commands(real_id, signal_id, since=since)
        current = signals_store.get_signal(signal_id)
    except Exception as rexc:
        _swing_log("swing approval %s on %s: the command write raised (%s) and the queue "
                   "could not be re-read (%s: %s); the order may be in flight"
                   % (signal_id, real_id, exc, type(rexc).__name__, rexc), "red")
        return _swing_uncertain(decided, None)
    now_status = str((current or {}).get("status") or "")
    if found or now_status != status:
        command_id = found[0].get("id") if found else None
        _swing_log("swing approval %s on %s: the command write raised (%s), but %s; the "
                   "order may be in flight"
                   % (signal_id, real_id, exc,
                      "command %s is queued" % command_id if found
                      else "the signal now reads %s" % (now_status or "missing")), "red")
        return _swing_uncertain(current or decided, command_id)
    try:
        reverted, revert_error = signals_store.cas_signal(
            signal_id, expect_status=status, doc=prior), None
    except Exception as rexc:
        reverted, revert_error = False, rexc
    if not reverted:
        why = ("the revert raised %s: %s" % (type(revert_error).__name__, revert_error)
               if revert_error is not None else "the row no longer read %s" % status)
        _swing_log("swing approval %s on %s: the command write raised (%s) and the signal "
                   "could not be put back to pending (%s); the order may be in flight"
                   % (signal_id, real_id, exc, why), "red")
        return _swing_uncertain(decided, None)
    raise SwingBrokerUnavailableError(
        "the approval was not queued for the broker (%s); the signal is pending again "
        "— not queued, try again" % exc)


def action_swing_resend_signal(conn, instance_id, signal_id, requested_by=None):
    """Re-send a stuck approval (FW item 3). An approved or approved_half
    signal with no pending or running command for it gets the approval's
    submit_order payload queued again. The row is not touched: the broker's
    handler claims it approved -> submitted before it sends anything, so a
    copy that arrives second (a late original, a second re-send) places
    nothing.

    Unknown, or another instance's: LookupError (404). Not approved, approved
    on a day other than today (New York, from decided_at), or a command for
    it still pending or running: SwingResendConflictError (409).
    The instance not running or crashed, the queue unreadable, or the command
    provably not queued: SwingBrokerUnavailableError (503). A queue write
    that raised but may have landed: the 202 "uncertain" body."""
    from swing_trader import approvals, signals_store
    inst, real_id = _swing_instance(conn, instance_id)
    signal = _swing_read(lambda: signals_store.get_signal(signal_id), None)
    if not signal or str(signal.get("instance_id") or "") != real_id:
        raise LookupError("Signal not found: %s" % signal_id)
    status = str(signal.get("status") or "")
    if status not in approvals.APPROVED_STATUSES:
        raise SwingResendConflictError(
            "signal %s is %s, not approved; there is no approval to re-send"
            % (signal_id, status or "unset"))
    # Round 3 minor 1: only an approval made today (New York) is re-sent; an
    # older one is stale, and the operator approves the lane's fresh signal.
    # It reads decided_at, not `session`: a wheel signal's session is its
    # weekly scan day. The server alone decides this 409.
    decided_at = _as_utc(signal.get("decided_at"))
    made_on = _ny_date_of(decided_at).isoformat() if decided_at else None
    if made_on != _ny_today().isoformat():
        raise SwingResendConflictError(
            "this approval was made on %s; approve a fresh signal instead"
            % (made_on or "an unknown date"))
    try:
        open_commands = _swing_approval_commands(real_id, signal_id, open_only=True)
    except Exception as exc:
        raise SwingBrokerUnavailableError(
            "the command queue could not be read (%s: %s), so a re-send cannot rule out "
            "one already queued; nothing was re-sent — try again"
            % (type(exc).__name__, exc))
    if open_commands:
        cmd = open_commands[0]
        raise SwingResendConflictError(
            "command %s for signal %s is still %s; the broker runs it when it picks it "
            "up, so nothing was re-sent" % (cmd.get("id"), signal_id, cmd.get("status")))
    if not inst.get("runCommand", False):
        raise SwingBrokerUnavailableError(
            "Instance %s is not running, so the re-send could not reach the broker; the "
            "signal still reads %s" % (real_id, status))
    if inst.get("crashed"):
        raise SwingBrokerUnavailableError(
            "Instance %s has crashed, so the re-send could not reach the broker; the "
            "signal still reads %s" % (real_id, status))
    started = datetime.datetime.now(datetime.timezone.utc)
    try:
        cmd = action_submit_live_command(
            conn, real_id, "submit_order",
            {"source": "swing_approval", "signal_id": str(signal_id)}, requested_by)
    except Exception as exc:
        # The same re-read as a failed approval (FW-api-I1). Nothing to revert:
        # the row was never changed.
        try:
            found = _swing_approval_commands(
                real_id, signal_id, since=started - datetime.timedelta(seconds=1))
        except Exception as rexc:
            _swing_log("swing re-send %s on %s: the command write raised (%s) and the "
                       "queue could not be re-read (%s: %s); the order may be in flight"
                       % (signal_id, real_id, exc, type(rexc).__name__, rexc), "red")
            return _swing_uncertain(signal, None, what="Re-send")
        if found:
            _swing_log("swing re-send %s on %s: the command write raised (%s), but command "
                       "%s is queued" % (signal_id, real_id, exc, found[0].get("id")), "red")
            return _swing_uncertain(signal, found[0].get("id"), what="Re-send")
        raise SwingBrokerUnavailableError(
            "the re-send was not queued for the broker (%s); the signal still reads %s "
            "— not queued, try again" % (exc, status))
    _swing_log("swing approval %s on %s re-sent by %s (command %s)"
               % (signal_id, real_id, requested_by or "operator",
                  (cmd or {}).get("command_id")), "yellow")
    return {"signal": signal, "command_id": (cmd or {}).get("command_id")}


def _wheel_underlying_prices(instance_id, symbols):
    """{underlying: price} from the instance's own Alpaca data credentials:
    the IEX latest trade, then yfinance (ST app.py _fetch_live_price). A symbol
    with no quote is absent, and the row reports null."""
    import live_broker_fetch as _lbf
    from swing_trader import market_data
    wanted = sorted({str(s).upper() for s in (symbols or []) if s})
    if not wanted:
        return {}
    creds = _lbf._load_credentials(str(instance_id))
    if creds.get("error"):
        return {}
    try:
        client = market_data.data_client(creds.get("key"), creds.get("secret"))
    except RuntimeError:
        return {}
    try:
        prices = market_data.live_prices(wanted, client=client) or {}
    except Exception:
        return {}
    return {s: v for s, v in ((s, _finite_or_none(p)) for s, p in prices.items())
            if v is not None and v > 0}


def _wheel_put_fields(p, parsed):
    """(underlying, strike, expiry) from A-live's contract fields, each one
    falling back to the OCC symbol when the broker could not fill it in: one
    malformed row never turns the whole book into a 400."""
    underlying = str(p.get("underlying") or parsed[0]).upper()
    strike = _finite_or_none(p.get("strike"))
    if not strike or strike <= 0:              # M3: nan/inf/0/"n/a" read the OCC strike
        strike = float(parsed[3])
    expiry = str(p.get("expiry") or "")[:10]
    try:
        datetime.date.fromisoformat(expiry)
    except ValueError:
        expiry = parsed[1]
    return underlying, strike, expiry


#: The swing-port lanes and the config flag that switches each on, as
#: broker._LANE_ENABLE_FLAGS names them.
_SWING_LANE_FLAGS = {
    "strategy_swing": "strategy_swing_enabled", "strategyswing": "strategy_swing_enabled",
    "strategy_wheel": "strategy_wheel_enabled", "strategywheel": "strategy_wheel_enabled",
}


def _swing_flag_on(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _swing_lane_enabled(inst, lane) -> bool:
    """broker._lane_enabled, over the instance's strategy document as
    broker.load_strategies_from_db loads it (specs with a `strategy` and a
    `weight`; settings are `conditions` under `config`). broker.py cannot be
    imported here, so this mirrors it; keep the two in step."""
    flag = _SWING_LANE_FLAGS.get(str(lane or "").strip().lower())
    strategy_id = (inst or {}).get("strategy_id")
    if flag is None or strategy_id is None:
        return False
    try:
        doc = store.get("Strategies", strategy_id)
    except Exception as exc:
        _swing_log("strategy %s unreadable for the lane check (%s)" % (strategy_id, exc),
                   "yellow")
        return False
    specs = (doc or {}).get("strategies")
    for spec in (specs if isinstance(specs, list) else []):
        try:
            if (not isinstance(spec, dict) or spec.get("strategy") is None
                    or "weight" not in spec):
                continue
            if _SWING_LANE_FLAGS.get(str(spec.get("strategy")).strip().lower()) != flag:
                continue
            merged = dict(spec.get("conditions") or {})
            merged.update(dict(spec.get("config") or {}))
            if _swing_flag_on(merged.get(flag, False)):
                return True
        except Exception:
            continue
    return False


def _swing_require_wheel_lane(inst):
    if not _swing_lane_enabled(inst, "strategy_wheel"):
        raise ValueError("this instance has no enabled wheel lane")


def _swing_require_running(inst, real_id, what):
    if not inst.get("runCommand", False):
        raise SwingBrokerUnavailableError(
            "Instance %s is not running, so %s could not reach it" % (real_id, what))
    if inst.get("crashed"):
        raise SwingBrokerUnavailableError(
            "Instance %s has crashed, so %s could not reach it" % (real_id, what))


def action_swing_regrade_signal(conn, instance_id, signal_id, requested_by=None):
    """Ask the instance to re-score one pending wheel signal at today's bars
    (swing_trader/wheel_manual.py). Marks the row's `regrade` block queued and
    queues a swing_regrade LiveCommand; the instance rewrites the score,
    strike and reasoning in place and sets the block to done or failed. The
    signal stays pending throughout.

    Not a pending wheel signal: ValueError (400). Unknown or another
    instance's: LookupError (404). A regrade already under way:
    SwingDecisionRaceError (409). The instance is not running, or the command
    could not be queued: SwingBrokerUnavailableError (503). The instance's
    strategy has no enabled wheel lane: ValueError (400)."""
    from swing_trader import signals_store, wheel_manual
    inst, real_id = _swing_instance(conn, instance_id)
    signal = _swing_read(lambda: signals_store.get_signal(signal_id), None)
    if not signal or str(signal.get("instance_id") or "") != real_id:
        raise LookupError("Signal not found: %s" % signal_id)
    _swing_require_wheel_lane(inst)
    if signal.get("lane") != "wheel":
        raise ValueError("only wheel signals can be regraded")
    if signal.get("status") != "pending":
        raise ValueError("signal %s is %s, not pending" % (signal_id, signal.get("status")))
    if wheel_manual.regrade_in_progress(signal):
        raise SwingDecisionRaceError("signal %s is already being regraded" % signal_id)
    _swing_require_running(inst, real_id, "the regrade")
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    block = wheel_manual.request_block(signal, requested_by, now_iso)
    signals_store.update_signal(signal_id, {"regrade": block})
    try:
        cmd = action_submit_live_command(
            conn, real_id, wheel_manual.REGRADE_COMMAND,
            {"signal_id": str(signal_id), "instance_id": real_id}, requested_by)
    except Exception as exc:
        signals_store.update_signal(signal_id, {"regrade": wheel_manual.failed_block(
            dict(signal, regrade=block), "could not be queued: %s" % exc, now_iso)})
        raise SwingBrokerUnavailableError("the regrade could not be queued: %s" % exc)
    return {"signal": dict(signal, regrade=block),
            "command_id": (cmd or {}).get("command_id")}


def action_wheel_manual_scan(conn, instance_id, requested_by=None):
    """Start a wheel scan now (swing_trader/wheel_manual.py). REVIEW ONLY: it
    writes pending cards and places no order. One run at a time per instance:
    SwingDecisionRaceError (409) while one is under way. Not running, or the
    command could not be queued: SwingBrokerUnavailableError (503). No enabled
    wheel lane on the instance's strategy: ValueError (400)."""
    from swing_trader import signals_store, wheel_manual
    from swing_trader.refdata import RUNS_TABLE
    _store = wheel_manual.store
    inst, real_id = _swing_instance(conn, instance_id)
    _swing_require_wheel_lane(inst)
    signals_store.ensure_tables()
    if wheel_manual.run_in_progress(wheel_manual.latest_run(real_id)):
        raise SwingDecisionRaceError("a wheel run is already under way for %s" % real_id)
    _swing_require_running(inst, real_id, "the wheel run")
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    run = wheel_manual.new_run(real_id, requested_by, now_iso)
    run["phase"] = "queued"
    _store.insert(RUNS_TABLE, dict(run), conflict="replace")
    try:
        cmd = action_submit_live_command(
            conn, real_id, wheel_manual.SCAN_COMMAND,
            {"run_id": run["id"], "instance_id": real_id, "requested_by": requested_by},
            requested_by)
    except Exception as exc:
        _store.update(RUNS_TABLE, run["id"], {
            "status": "failed", "phase": "failed", "finished_at": now_iso,
            "error": "could not be queued: %s" % exc})
        raise SwingBrokerUnavailableError("the wheel run could not be queued: %s" % exc)
    return {"run": run, "in_progress": True, "command_id": (cmd or {}).get("command_id")}


def action_wheel_manual_scan_status(conn, instance_id):
    """{"run": the newest manual run row or null, "in_progress": bool}. A run
    whose heartbeat stopped (the instance restarted under it) reads as not in
    progress, so the button comes back."""
    from swing_trader import wheel_manual
    _inst, real_id = _swing_instance(conn, instance_id)
    run = _swing_read(lambda: wheel_manual.latest_run(real_id), None)
    return {"run": run, "in_progress": wheel_manual.run_in_progress(run)}


def action_wheel_overview(conn, instance_id, *, today=None):
    """The wheel book (interfaces §9 item 3): short puts from broker truth,
    ITM % signed (negative out of the money, null without an underlying
    quote), collateral, cash, and the 20 newest scan rows."""
    import live_broker_fetch as _lbf
    from swing_trader import signals_store, wheel_rules
    _inst, real_id = _swing_instance(conn, instance_id)
    state = _lbf.fetch_broker_live_state(conn, real_id) or {}
    if state.get("broker_fetch_error"):
        raise SwingBrokerUnavailableError("broker unavailable: %s" % state["broker_fetch_error"])
    today = today or _ny_today()
    puts = []
    for p in state.get("positions") or []:
        parsed = wheel_rules.occ_parts(p.get("symbol"))
        kind = str(p.get("option_type") or (parsed[2] if parsed else "")).lower()
        qty = _finite_or_none(p.get("qty"))
        if qty is None or parsed is None or qty >= 0 or kind != "put":
            continue                           # M3: a nan/inf qty skips only that row
        underlying, strike, expiry = _wheel_put_fields(p, parsed)
        puts.append((p, underlying, strike, expiry, int(round(abs(qty)))))
    prices = _wheel_underlying_prices(real_id, [u for _p, u, _s, _e, _q in puts])
    rows = []
    for p, underlying, strike, expiry, n in puts:
        spot = _finite_or_none(prices.get(underlying))
        multiplier = _finite_or_none(p.get("multiplier"))
        if not multiplier or multiplier <= 0:
            multiplier = 100.0                 # M3: the row's multiplier, default 100
        rows.append({
            "contract": str(p.get("symbol")).upper(),
            "underlying": underlying,
            "strike": strike,
            "expiry": expiry,
            "qty": n,
            "avg_entry_price": _finite_or_none(p.get("avg_entry_price")),
            "current_price": _finite_or_none(p.get("last_price")),
            "underlying_price": spot,
            "itm_pct": (round((strike - spot) / strike * 100.0, 2)
                        if spot is not None and strike > 0 else None),
            "dte": (datetime.date.fromisoformat(expiry) - today).days,
            "collateral": round(strike * multiplier * n, 2),
            "unrealized_pl": _finite_or_none(p.get("unrealized_pnl")),
        })
    return {"open_puts": rows,
            "collateral_total": round(sum(r["collateral"] for r in rows), 2),
            "cash": _finite_or_none(state.get("cash")),
            "recent_scans": _swing_read(
                lambda: signals_store.list_wheel_scans(real_id, limit=20), [])}


def action_swing_calibration(conn, instance_id):
    from swing_trader import calibration
    _inst, real_id = _swing_instance(conn, instance_id)
    report = _swing_read(lambda: calibration.calibration_report(real_id), None)
    return report if report is not None else calibration.calibration_report(rows=[])


def action_live_trading_logs(conn, instance_id, since_line=0):
    """Live-tail of this instance's broker log file.

    Contract mirrors action_nexus_graph_build_logs exactly so the frontend
    can reuse the same cursor/reseed logic: returns {id, logs, next_line,
    total_lines, source, truncated, final_status}.
    """
    import live_state as _ls_mod
    try:
        since_line = max(0, int(since_line))
    except (TypeError, ValueError):
        since_line = 0
    inst = _resolve_instance_doc(conn, instance_id) if instance_id else None
    if inst is None:
        raise ValueError("Instance not found: %s" % instance_id)
    real_id = str(inst.get("id", instance_id))
    state = _ls_mod.get_live_state(None, conn, real_id)
    running = bool(inst.get("runCommand", False)) and state is not None
    # Try the log file first. Gracefully fall back to a DB log_tail if the
    # state row is present and carries one (live_state doesn't write log_tail
    # today — kept as a forward-compat hook).
    all_lines = None
    source = None
    log_dir = os.environ.get("LIVE_TRADING_LOG_DIR", "/app/live_trading_logs")
    # Reuse the state's log_file_path if available (accommodates custom dirs).
    path = None
    if isinstance(state, dict):
        path = state.get("log_file_path")
    if not path:
        path = _ls_mod.log_file_path_for(real_id, log_dir)
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
            file_lines = raw.splitlines(keepends=True)
            complete_stripped = []
            for line in file_lines:
                if not line.endswith("\n"):
                    continue
                s = line.rstrip("\n")
                if s.strip():
                    complete_stripped.append(s)
            all_lines = complete_stripped
            source = "file"
        except Exception:
            all_lines = None
    if all_lines is None:
        tail = (state or {}).get("log_tail") or []
        if not isinstance(tail, list):
            tail = []
        all_lines = list(tail)
        source = "db"

    total = len(all_lines)
    start = since_line if since_line <= total else total
    sliced = all_lines[start:]
    truncated = False
    if len(sliced) > _LIVE_LOGS_MAX_LINES_PER_RESPONSE:
        sliced = sliced[:_LIVE_LOGS_MAX_LINES_PER_RESPONSE]
        next_line = start + _LIVE_LOGS_MAX_LINES_PER_RESPONSE
        truncated = True
    else:
        next_line = max(since_line, total)

    # final_status mirrors the nexus endpoint's shape: "running" while alive,
    # "halted" once the state row is gone. The UI keys off this to decide
    # poll cadence (running = 5s, else = 15s).
    final_status = "running" if running else "halted"

    return {
        "id": real_id,
        "final_status": final_status,
        "source": source,
        "logs": sliced,
        "next_line": next_line,
        "total_lines": total,
        "truncated": truncated,
    }


def action_backtest_best_per_strategy(conn):
    """Return best backtest result (by pnl) per strategy_id, joining BacktestResults with Instances.
    Used by StrategiesView to show best backtest even for strategies with no AIBacktestingResults."""
    from db import store as _store
    import backtest_result_store as _brs
    tables = store.table_list()   # Instances
    if "Instances" not in tables or "BacktestResults" not in _store.table_list():
        return {"by_strategy": {}}
    # Build instance_id -> strategy_id map
    instances = list(store.pluck(store.run("Instances"), "id", "strategy_id"))
    inst_to_strat = {}
    for inst in instances:
        iid = str(inst.get("id", ""))
        sid = inst.get("strategy_id")
        if iid and sid is not None:
            inst_to_strat[iid] = sid
    # Fetch all completed BacktestResults (skip running/queued/pending)
    skip_statuses = {"running", "queued", "pending"}
    # Five summary columns over the whole table, joined to the hot row for
    # status -- the pluck it replaces still materialised every document.
    results = _brs.best_by_strategy_rows()
    best_by_strat = {}
    for row in results:
        if (row.get("status") or "").lower() in skip_statuses:
            continue
        inst_id = str(row.get("instance_id") or "")
        strat_id = inst_to_strat.get(inst_id)
        if strat_id is None:
            continue
        pnl = float(row.get("pnl") or 0)
        pct = float(row.get("pnl_percent") or 0)
        bid = row.get("id")
        existing = best_by_strat.get(strat_id)
        if existing is None or pnl > existing["best_pnl"]:
            best_by_strat[strat_id] = {"best_pnl": pnl, "best_pct": pct, "backtest_id": bid}
    return {"by_strategy": {str(k): v for k, v in best_by_strat.items()}}


def action_graph_backtest_data(conn, backtest_id):
    """Return graph/playback data for client-side plotting and decision traces."""
    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    from db import store as _store
    import backtest_result_store as _brs
    if "BacktestResults" not in _store.table_list():
        raise ValueError("BacktestResults table not found")
    doc = _brs.assemble(bid)
    if doc is None:
        raise ValueError("Backtest result not found: %s" % bid)
    portfolio_value_history = doc.get("portfolio_value_history") or []
    if not portfolio_value_history:
        raise ValueError("No portfolio value history for this backtest")
    return {
        "id": bid,
        "portfolio_value_history": portfolio_value_history,
        "backtest_trades": doc.get("backtest_trades") or [],
        "backtest_prices": doc.get("backtest_prices") or [],
        "backtest_decisions": doc.get("backtest_decisions") or [],
    }


def action_get_backtest_playback_data(conn, backtest_id):
    """Transform BacktestResults into a time-ordered event stream for the playback UI.

    Returns:
        {
            events: [...],  # ordered list of {type: date|strategy|decision|portfolio, ...}
            metadata: {start_date, end_date, initial_cash, tickers, strategy_schema, pnl, pnl_percent}
        }
    """
    from datetime import datetime as _dt, timezone as _tz
    from collections import defaultdict

    try:
        bid = int(backtest_id)
    except (TypeError, ValueError):
        raise ValueError("Backtest ID must be an integer")
    from db import store as _store
    import backtest_result_store as _brs
    if "BacktestResults" not in _store.table_list():
        raise ValueError("BacktestResults table not found")
    doc = _brs.assemble(bid)
    if doc is None:
        raise ValueError("Backtest result not found: %s" % bid)

    status = (doc.get("status") or "").strip().lower()
    if status in ("pending", "queued"):
        raise ValueError("Backtest has not started yet (status=%s)" % status)

    portfolio_history = doc.get("portfolio_value_history") or []
    trades = doc.get("backtest_trades") or []
    strategy_schema = doc.get("strategy_schema")
    initial_cash = doc.get("initial_cash") or 100000.0

    def _parse_ts(ts_val):
        """Parse a timestamp (ISO string or datetime) to a datetime object."""
        if ts_val is None:
            return None
        if isinstance(ts_val, _dt):
            return ts_val
        if isinstance(ts_val, str):
            raw = ts_val.strip()
            if not raw:
                return None
            try:
                dt = _dt.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is not None:
                    dt = dt.astimezone(_tz.utc).replace(tzinfo=None)
                return dt
            except Exception:
                return None
        return None

    def _date_key(dt_obj):
        """Return 'YYYY-MM-DD' for grouping."""
        return dt_obj.strftime("%Y-%m-%d") if dt_obj else None

    def _fmt_date_label(dt_obj):
        """e.g. 'March 5, 2026'"""
        return dt_obj.strftime("%B %-d, %Y") if dt_obj else "Unknown"

    def _fmt_time(dt_obj):
        """e.g. '09:30 AM'"""
        return dt_obj.strftime("%I:%M %p").lstrip("0") if dt_obj else ""

    # Use platform-safe strftime (Windows uses %#d instead of %-d)
    import platform
    _is_windows = platform.system() == "Windows"

    def _fmt_date_label_safe(dt_obj):
        if dt_obj is None:
            return "Unknown"
        if _is_windows:
            return dt_obj.strftime("%B %#d, %Y")
        return dt_obj.strftime("%B %-d, %Y")

    def _fmt_time_safe(dt_obj):
        if dt_obj is None:
            return ""
        raw = dt_obj.strftime("%I:%M %p")
        return raw.lstrip("0") if raw else ""

    # ── Group trades by date ──
    trades_by_date = defaultdict(lambda: {"buys": [], "sells": []})
    for t in trades:
        ts = _parse_ts(t.get("timestamp"))
        dk = _date_key(ts)
        if dk is None:
            continue
        entry = {
            "ticker": t.get("ticker"),
            "qty": t.get("shares"),
            "price": t.get("price"),
            "total": t.get("total"),
        }
        action = (t.get("action") or "").lower()
        if action == "buy":
            trades_by_date[dk]["buys"].append(entry)
        elif action == "sell":
            trades_by_date[dk]["sells"].append(entry)

    # ── Group portfolio snapshots by date (take last snapshot per date) ──
    snapshots_by_date = {}
    for snap in portfolio_history:
        ts = _parse_ts(snap.get("timestamp"))
        dk = _date_key(ts)
        if dk is None:
            continue
        # Keep last snapshot per date (most recent state)
        snapshots_by_date[dk] = snap

    # ── Group backtest_decisions by date ──
    decisions = doc.get("backtest_decisions") or []
    decisions_by_date = defaultdict(list)
    for d in decisions:
        ts = _parse_ts(d.get("timestamp"))
        dk = _date_key(ts)
        if dk is None:
            continue
        decisions_by_date[dk].append(d)

    # ── Collect all unique dates ──
    all_dates = sorted(set(
        list(trades_by_date.keys()) +
        list(snapshots_by_date.keys()) +
        list(decisions_by_date.keys())
    ))

    # ── Build event stream ──
    events = []
    event_id = 0

    # Compute cumulative position tracking for holdings display
    cumulative_positions = {}  # ticker -> {qty, total_cost}

    for dk in all_dates:
        dt_obj = _parse_ts(dk + "T00:00:00")

        # 1) Date marker
        event_id += 1
        snap = snapshots_by_date.get(dk)
        snap_ts = _parse_ts(snap.get("timestamp")) if snap else dt_obj
        events.append({
            "id": event_id,
            "type": "date",
            "label": _fmt_date_label_safe(dt_obj),
            "time": _fmt_time_safe(snap_ts) if snap_ts else "09:30 AM",
            "desc": "Market Open",
        })

        # 2) Sub-strategy evaluations from backtest_decisions
        day_decisions = decisions_by_date.get(dk, [])
        if day_decisions:
            # Group sub-strategy evaluations per symbol
            for dec in day_decisions:
                symbol = dec.get("symbol") or "?"
                strats = dec.get("strategies") or []
                action_str = dec.get("action") or "hold"
                norm_score = dec.get("normalized_score")

                # Emit one strategy event per sub-strategy that evaluated this symbol
                for sub in strats:
                    event_id += 1
                    sub_name = (sub.get("strategy") or "Unknown").strip()
                    sub_score = sub.get("decision", 0)
                    sub_reason = sub.get("reason") or ""
                    sub_weight = sub.get("weight")
                    score_label = {1: "BUY", 0: "HOLD", -1: "SELL"}.get(sub_score, "HOLD")
                    events.append({
                        "id": event_id,
                        "type": "strategy",
                        "name": sub_name,
                        "desc": "%s → %s" % (symbol, score_label),
                        "reason": sub_reason[:300] if sub_reason else ("Weight: %s" % sub_weight if sub_weight else ""),
                        "tickers": [symbol],
                    })

                # Emit outcome event with the aggregated result
                if strats:
                    event_id += 1
                    action_label = {1: "BUY", 0: "HOLD", -1: "SELL"}.get(dec.get("decision", 0), "HOLD")
                    score_str = "%.3f" % norm_score if norm_score is not None else "—"
                    events.append({
                        "id": event_id,
                        "type": "outcome",
                        "name": "%s → Final: %s" % (symbol, action_label),
                        "details": "Weighted score: %s (%d strategies)" % (score_str, len(strats)),
                    })

        elif strategy_schema and dk == all_dates[0]:
            # Fallback for older backtests without decisions data: emit static schema
            subs = strategy_schema.get("strategies") or []
            for sub in subs:
                event_id += 1
                sub_name = (sub.get("strategy") or "Unknown").strip()
                scope = (sub.get("execution_scope") or "per_symbol").strip()
                scope_label = "Run-once Strategy" if scope == "run_once" else "Per-ticker Strategy"
                events.append({
                    "id": event_id,
                    "type": "strategy",
                    "name": sub_name,
                    "desc": scope_label,
                    "reason": "Weight: %s" % sub.get("weight", "?"),
                })

        # 3) Decision events (trades)
        day_trades = trades_by_date.get(dk)
        if day_trades and (day_trades["buys"] or day_trades["sells"]):
            event_id += 1
            events.append({
                "id": event_id,
                "type": "decision",
                "buys": day_trades["buys"],
                "sells": day_trades["sells"],
            })

            # Update cumulative positions
            for buy in day_trades["buys"]:
                ticker = buy.get("ticker")
                if not ticker:
                    continue
                if ticker not in cumulative_positions:
                    cumulative_positions[ticker] = {"qty": 0.0, "total_cost": 0.0}
                cumulative_positions[ticker]["qty"] += float(buy.get("qty") or 0)
                cumulative_positions[ticker]["total_cost"] += float(buy.get("total") or 0)

            for sell in day_trades["sells"]:
                ticker = sell.get("ticker")
                if not ticker:
                    continue
                if ticker in cumulative_positions:
                    sell_qty = float(sell.get("qty") or 0)
                    pos = cumulative_positions[ticker]
                    avg = pos["total_cost"] / pos["qty"] if pos["qty"] > 0 else 0
                    pos["qty"] = max(0, pos["qty"] - sell_qty)
                    pos["total_cost"] = pos["qty"] * avg
                    if pos["qty"] <= 0:
                        del cumulative_positions[ticker]

        # 4) Portfolio snapshot
        if snap:
            positions_snap = snap.get("positions_snapshot") or {}
            prices_snap = snap.get("prices") or {}
            holdings = []
            for ticker, qty in positions_snap.items():
                if float(qty or 0) <= 0:
                    continue
                curr_price = prices_snap.get(ticker)
                pos = cumulative_positions.get(ticker)
                avg_cost = (pos["total_cost"] / pos["qty"]) if (pos and pos["qty"] > 0) else curr_price
                holdings.append({
                    "ticker": ticker,
                    "qty": float(qty),
                    "avg": round(float(avg_cost), 2) if avg_cost else None,
                    "curr": round(float(curr_price), 2) if curr_price else None,
                })

            event_id += 1
            events.append({
                "id": event_id,
                "type": "portfolio",
                "value": snap.get("value"),
                "cash": snap.get("cash"),
                "date": snap.get("timestamp") if isinstance(snap.get("timestamp"), str) else (snap.get("timestamp").isoformat() if hasattr(snap.get("timestamp"), "isoformat") else str(snap.get("timestamp"))),
                "holdings": holdings,
            })

    # ── Metadata ──
    metadata = {
        "start_date": doc.get("start_date"),
        "end_date": doc.get("end_date"),
        "initial_cash": initial_cash,
        "tickers": doc.get("tickers") or [],
        "strategy_schema": strategy_schema,
        "pnl": doc.get("pnl"),
        "pnl_percent": doc.get("pnl_percent"),
        "status": doc.get("status"),
        "granularity_sec": doc.get("granularity_sec"),
    }

    return {
        "id": bid,
        "events": events,
        "metadata": metadata,
    }


# ─────────────────────────────────────────────────────────────────────────────
#  Nexus Market Trends & Discovered Stocks
# ─────────────────────────────────────────────────────────────────────────────

_NEXUS_TRENDS_TABLE = "GraphNexusMarketTrends"
_NEXUS_DISCOVERED_TABLE = "GraphNexusDiscoveredStocks"


def _ensure_nexus_trends_tables(conn):
    """Ensure trends and discovered stocks tables exist."""
    schema.ensure_schema(tables=[_NEXUS_TRENDS_TABLE])
    if _NEXUS_DISCOVERED_TABLE not in tables:
        schema.ensure_schema(tables=[_NEXUS_DISCOVERED_TABLE])


def action_list_trends(conn, instance_id=None, status=None, match_base=False):
    """List market trends, optionally filtered by instance_id and/or status.

    The strategy writes rows under a SCOPE-suffixed instance_id, e.g.
    'alpaca-main|<config_hash>'. When match_base is True, instance_id matches the
    base (the part before the first '|'), so a plain id like 'alpaca-main' finds
    those scoped rows. Default False keeps exact-match behaviour for the CLI."""
    _ensure_nexus_trends_tables(conn)
    preds = []
    if instance_id:
        if match_base:
            # Rows are written under a SCOPE-suffixed id, 'alpaca-main|<hash>';
            # match on the part before the first '|'.
            preds.append(store.P.field("instance_id").default("")
                         .split_nth("|", 0).eq(instance_id))
        else:
            preds.append(store.P.field("instance_id").eq(instance_id))
    if status:
        preds.append(store.P.field("status").eq(status))
    query = _NEXUS_TRENDS_TABLE
    if preds:
        pred = preds[0]
        for extra in preds[1:]:
            pred = pred & extra
        query = store.filter(query, pred)
    cursor = store.run(store.limit(
        store.order_by(query, index="updated_at", desc=True), 100))
    trends = list(cursor)
    return {"trends": trends, "count": len(trends)}


def action_get_trend(conn, trend_id):
    """Get a single trend by its full ID."""
    _ensure_nexus_trends_tables(conn)
    if not trend_id:
        raise ValueError("Trend ID required")
    doc = store.get(_NEXUS_TRENDS_TABLE, str(trend_id))
    if doc is None:
        raise ValueError("Trend not found: %s" % trend_id)
    return {"trend": doc}


def action_end_trend(conn, trend_id, reason="manually ended"):
    """Manually end an active trend."""
    _ensure_nexus_trends_tables(conn)
    if not trend_id:
        raise ValueError("Trend ID required")
    doc = store.get(_NEXUS_TRENDS_TABLE, str(trend_id))
    if doc is None:
        raise ValueError("Trend not found: %s" % trend_id)
    if doc.get("status") == "ended":
        return {"ended": False, "message": "Trend already ended"}
    from datetime import datetime
    store.update(_NEXUS_TRENDS_TABLE, str(trend_id), {
        "status": "ended",
        "ended_at": datetime.utcnow().isoformat(),
        "end_reason": reason,
    })
    return {"ended": True, "id": trend_id}


def action_delete_trend(conn, trend_id):
    """Delete a trend entirely."""
    _ensure_nexus_trends_tables(conn)
    if not trend_id:
        raise ValueError("Trend ID required")
    doc = store.get(_NEXUS_TRENDS_TABLE, str(trend_id))
    if doc is None:
        raise ValueError("Trend not found: %s" % trend_id)
    store.delete(_NEXUS_TRENDS_TABLE, str(trend_id))
    return {"deleted": True, "id": trend_id}


def action_list_discovered_stocks(conn, instance_id=None, status=None, match_base=False):
    """List discovered stocks, optionally filtered by instance_id and/or status.
    match_base matches the base of a scope-suffixed instance_id (see
    action_list_trends). Default False keeps exact-match behaviour for the CLI."""
    _ensure_nexus_trends_tables(conn)
    preds = []
    if instance_id:
        if match_base:
            # Rows are written under a SCOPE-suffixed id, 'alpaca-main|<hash>';
            # match on the part before the first '|'.
            preds.append(store.P.field("instance_id").default("")
                         .split_nth("|", 0).eq(instance_id))
        else:
            preds.append(store.P.field("instance_id").eq(instance_id))
    if status:
        preds.append(store.P.field("status").eq(status))
    query = _NEXUS_DISCOVERED_TABLE
    if preds:
        pred = preds[0]
        for extra in preds[1:]:
            pred = pred & extra
        query = store.filter(query, pred)
    cursor = store.run(store.limit(
        store.order_by(query, index="discovered_at", desc=True), 100))
    stocks = list(cursor)
    return {"stocks": stocks, "count": len(stocks)}


def action_remove_discovered_stock(conn, instance_id, ticker):
    """Remove a discovered stock (mark as removed)."""
    _ensure_nexus_trends_tables(conn)
    if not instance_id or not ticker:
        raise ValueError("Instance ID and ticker required")
    ticker = ticker.upper().strip()
    doc_id = f"{instance_id}:{ticker}"
    doc = store.get(_NEXUS_DISCOVERED_TABLE, doc_id)
    if doc is None:
        raise ValueError("Discovered stock not found: %s" % doc_id)
    from datetime import datetime
    store.update(_NEXUS_DISCOVERED_TABLE, doc_id, {
        "status": "removed",
        "removed_at": datetime.utcnow().isoformat(),
    })
    return {"removed": True, "ticker": ticker, "instance_id": instance_id}


_NEXUS_TRADE_CONTEXTS_TABLE = "GraphNexusTradeContexts"
_NEXUS_TRADE_OUTCOMES_TABLE = "GraphNexusTradeOutcomes"


def _ensure_nexus_trade_tables(conn):
    tables = store.table_list()
    if _NEXUS_TRADE_CONTEXTS_TABLE not in tables:
        schema.ensure_schema(tables=[_NEXUS_TRADE_CONTEXTS_TABLE])
    if _NEXUS_TRADE_OUTCOMES_TABLE not in tables:
        schema.ensure_schema(tables=[_NEXUS_TRADE_OUTCOMES_TABLE])
    # Task 8: function index on the base instance id (part before the first
    # '|' of the scope-suffixed instance_id) so telemetry reads never scan
    # the 100k-row tables with a lambda filter again.
    for _tbl in (_NEXUS_TRADE_CONTEXTS_TABLE, _NEXUS_TRADE_OUTCOMES_TABLE):
        try:
            existing = store.index_list(_tbl)
            if "base_instance_id" not in existing:
                schema.ensure_schema(tables=[_tbl])
        except Exception:
            pass


def action_nexus_trade_contexts(conn, instance_id, limit=40):
    """Latest per-symbol bot rationale (reason + event type) for an instance.
    Read-only. Empty when the instance has no nexus trade contexts."""
    from nexus_telemetry import dedupe_latest_contexts
    if not instance_id:
        return {"contexts": []}
    _ensure_nexus_trade_tables(conn)
    # The strategy writes instance_id scope-suffixed (e.g. 'alpaca-main|<hash>');
    # the base_instance_id function index matches the base directly (Task 8 —
    # no full-table lambda filter).
    cursor = (
        store.run(store.limit(store.order_by(
            store.filter(_NEXUS_TRADE_CONTEXTS_TABLE,
                         {"base_instance_id": instance_id}),
            index="date_key", desc=True), 400))
    )
    return {"contexts": dedupe_latest_contexts(list(cursor), limit=limit)}


def action_nexus_outcome_stats(conn, instance_id):
    """Aggregate signal->outcome hit-rate for an instance. Read-only."""
    from nexus_telemetry import summarize_outcomes
    if not instance_id:
        return summarize_outcomes([])
    _ensure_nexus_trade_tables(conn)
    # Indexed base-instance read (see action_nexus_trade_contexts).
    cursor = (
        store.run(store.limit(store.filter(
            _NEXUS_TRADE_OUTCOMES_TABLE,
            {"base_instance_id": instance_id}), 2000))
    )
    return summarize_outcomes(list(cursor))


def action_nexus_config_get(conn, instance_id):
    """Get nexus trend/discovery configuration for an instance."""
    if not instance_id:
        raise ValueError("Instance ID required")
    tables = store.table_list()
    if "Instances" not in tables:
        return {"config": {}}
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    # Extract nexus-related config from the instance's strategy configs
    strategies = doc.get("strategies") or []
    nexus_config = {}
    for s in strategies:
        if (s.get("strategy") or "").strip().lower() == "graph_nexus_analysis":
            nexus_config = dict(s.get("config") or {})
            break
    # Return only trend/discovery related keys
    trend_keys = [
        "trend_tracking_enabled", "stock_finder_enabled", "sell_enforcement_enabled",
        "max_discovered_stocks", "trend_min_strength_to_buy", "trend_max_age_days",
        "nexus_portfolio_pct", "google_news_enabled",
    ]
    filtered = {k: nexus_config.get(k) for k in trend_keys if k in nexus_config}
    # Provide defaults for missing keys
    defaults = {
        "trend_tracking_enabled": True,
        "stock_finder_enabled": True,
        "sell_enforcement_enabled": True,
        "max_discovered_stocks": 90,
        "trend_min_strength_to_buy": 0.5,
        "trend_max_age_days": 90,
        "nexus_portfolio_pct": 0.80,
        "google_news_enabled": True,
    }
    for k, v in defaults.items():
        if k not in filtered:
            filtered[k] = v
    return {"config": filtered, "instance_id": instance_id}


def action_nexus_config_set(conn, instance_id, updates):
    """Update nexus trend/discovery configuration for an instance."""
    if not instance_id:
        raise ValueError("Instance ID required")
    if not updates or not isinstance(updates, dict):
        raise ValueError("Updates dict required")
    doc = _resolve_instance_doc(conn, instance_id)
    if doc is None:
        raise ValueError("Instance not found: %s" % instance_id)
    instance_id_actual = doc.get("id", instance_id)
    strategies = list(doc.get("strategies") or [])
    nexus_idx = None
    for i, s in enumerate(strategies):
        if (s.get("strategy") or "").strip().lower() == "graph_nexus_analysis":
            nexus_idx = i
            break
    if nexus_idx is None:
        raise ValueError("No graph_nexus_analysis strategy found on instance %s" % instance_id)
    config = dict(strategies[nexus_idx].get("config") or {})
    # Only allow known trend/discovery keys
    allowed_keys = {
        "trend_tracking_enabled", "stock_finder_enabled", "sell_enforcement_enabled",
        "max_discovered_stocks", "trend_min_strength_to_buy", "trend_max_age_days",
        "nexus_portfolio_pct", "google_news_enabled",
    }
    applied = {}
    for k, v in updates.items():
        if k in allowed_keys:
            config[k] = v
            applied[k] = v
    strategies[nexus_idx]["config"] = config
    store.update("Instances", instance_id_actual, {
        "strategies": strategies,
    })
    return {"updated": True, "applied": applied, "instance_id": instance_id_actual}


# ── Brokerage Accounts ────────────────────────────────────────────────────────

BROKERAGE_ACCOUNTS_TABLE = "BrokerageAccounts"


def _ensure_brokerage_accounts_table(conn):
    schema.ensure_schema(tables=[BROKERAGE_ACCOUNTS_TABLE])


# Field-name suffixes that always mask completely: a secret, a bearer token
# and an RSA private key have no shape worth showing.
_FULL_MASK_SUFFIXES = ("_secret", "_token", "_private_key")
# Field-name suffixes that mask to first-four/last-four so an operator can tell
# two accounts apart in a list.
_PARTIAL_MASK_SUFFIXES = ("_key",)


def _is_secret_field(name: str) -> bool:
    n = str(name or "").lower()
    return n.endswith(_FULL_MASK_SUFFIXES) or n.endswith(_PARTIAL_MASK_SUFFIXES)


def _mask_brokerage_doc(doc):
    """Return a copy with sensitive credentials masked for display.

    Masking is decided by the FIELD NAME, not an allowlist of four. The
    allowlist was the bug: kalshi_private_key was added to the row and simply
    never added to the list, so GET /brokerages returned the Fernet ciphertext
    of the RSA key that signs live Kalshi orders to any authenticated caller.
    A name-based rule masks the next such field the day it is written.

    ``*_secret``, ``*_token`` and ``*_private_key`` mask completely.
    ``*_key`` keeps the first and last four characters (an account
    fingerprint, not a credential) and masks completely when it is too short
    for that to leave anything hidden.

    When the stored value is Fernet-encrypted (starts with "fernet:"), we mask
    it without exposing the tag - decrypt briefly for display-only masking
    of the original key's shape.

    This function is also used for edit-form pre-population; the _looks_masked()
    helper lets the update action recognise echoed masks and treat them as
    'keep existing' rather than validating the mask against the broker.
    """
    d = dict(doc)
    try:
        from secret_store import decrypt as _decrypt, is_encrypted as _is_enc
    except Exception:
        _decrypt = lambda v: v
        _is_enc = lambda v: False

    def _mask_key(val):
        if not val:
            return val
        try:
            raw = _decrypt(val) if _is_enc(val) else val
        except Exception:
            # An undecryptable value must still never be returned raw.
            return "****"
        raw = raw or ""
        if len(raw) > 8:
            return raw[:4] + "****" + raw[-4:]
        return "****"

    for name, value in list(d.items()):
        if not value or not isinstance(value, str):
            continue
        lowered = name.lower()
        if lowered.endswith(_FULL_MASK_SUFFIXES):
            d[name] = "****"
        elif lowered.endswith(_PARTIAL_MASK_SUFFIXES):
            d[name] = _mask_key(value)
    return d


def _looks_masked(val: str) -> bool:
    """True if a submitted value looks like it was echoed from _mask_brokerage_doc.

    Users editing an account often leave the masked value in the form rather
    than blanking it; treating that submission as 'keep existing' matches the
    UI's intent ('leave blank to keep existing').
    """
    if not val or not isinstance(val, str):
        return False
    v = val.strip()
    # Exact full-mask or any value containing the **** sentinel.
    return v == "****" or "****" in v


def action_list_brokerages(conn):
    """List all linked brokerage accounts (credentials masked)."""
    _ensure_brokerage_accounts_table(conn)
    docs = list(store.run(BROKERAGE_ACCOUNTS_TABLE))
    return {"accounts": [_mask_brokerage_doc(d) for d in docs]}


_ALPACA_DATA_FEED_CHOICES = ("iex", "sip")


def alpaca_run_diagnostic_suite(
    key: str,
    secret: str,
    feed: str = "iex",
    paper: bool = True,
) -> dict:
    """R16: multi-endpoint test suite with structured per-test results so the
    UI can show exactly which capabilities work BEFORE saving the brokerage.
    """
    import requests as _req
    feed = (feed or "iex").strip().lower()
    if feed not in _ALPACA_DATA_FEED_CHOICES:
        feed = "iex"
    headers = {"APCA-API-KEY-ID": key or "", "APCA-API-SECRET-KEY": secret or ""}
    trading_base = "https://paper-api.alpaca.markets" if bool(paper) else "https://api.alpaca.markets"
    data_base = "https://data.alpaca.markets"

    def _run(label: str, url: str, params: dict | None = None) -> dict:
        try:
            r = _req.get(url, headers=headers, params=params or {}, timeout=10)
        except Exception as e:
            return {
                "name": label,
                "ok": False,
                "status": 0,
                "message": f"transport error: {type(e).__name__}: {e}"[:240],
                "url": url,
            }
        ok = bool(r.ok)
        snippet = ""
        try:
            j = r.json()
            if isinstance(j, dict):
                snippet = (
                    j.get("message")
                    or j.get("error")
                    or j.get("code")
                    or (str(list(j.keys())[:5]) if j else "")
                )
        except Exception:
            snippet = (r.text or "")[:160]
        message = "ok" if ok else f"HTTP {r.status_code}: {snippet or r.reason}"[:240]
        return {
            "name": label,
            "ok": ok,
            "status": int(r.status_code),
            "message": message,
            "url": url,
        }

    tests: list[dict] = [
        _run("account", f"{trading_base}/v2/account"),
        _run("clock", f"{trading_base}/v2/clock"),
        _run(
            f"bars_{feed}",
            f"{data_base}/v2/stocks/AAPL/bars",
            {"timeframe": "1Day", "limit": 1, "feed": feed},
        ),
        _run(
            f"latest_quote_{feed}",
            f"{data_base}/v2/stocks/AAPL/quotes/latest",
            {"feed": feed},
        ),
        _run("news", f"{data_base}/v1beta1/news", {"symbols": "AAPL", "limit": 2}),
    ]

    passed = sum(1 for t in tests if t["ok"])
    failed = len(tests) - passed
    hints: list[str] = []
    bars_test = next((t for t in tests if t["name"].startswith("bars_")), None)
    if bars_test and not bars_test["ok"] and bars_test["status"] in (401, 403):
        if feed == "sip":
            hints.append(
                "SIP feed needs Alpaca 'Algo Trader Plus' ($99/mo) or equivalent. "
                "Subscribe on the Alpaca dashboard or switch this account to IEX."
            )
        else:
            hints.append(
                "IEX bars rejected — LIVE accounts must explicitly subscribe to "
                "'Basic Market Data' on the Alpaca dashboard. Paper accounts have "
                "it auto-enabled."
            )
    acct_test = next((t for t in tests if t["name"] == "account"), None)
    if acct_test and not acct_test["ok"] and acct_test["status"] in (401, 403):
        hints.append(
            "Trading API rejected the credentials. Check the key matches the "
            f"selected paper={bool(paper)} setting (paper keys only work on "
            "paper-api.alpaca.markets, live keys only work on api.alpaca.markets)."
        )
    if failed and not hints:
        hints.append(
            "One or more endpoints failed — check the per-test messages above for "
            "specific HTTP status and Alpaca error text."
        )

    return {
        "ok": failed == 0,
        "summary": {"passed": passed, "failed": failed, "total": len(tests)},
        "feed": feed,
        "paper": bool(paper),
        "tests": tests,
        "hints": hints,
    }


def _alpaca_validate_data_access(key: str, secret: str, feed: str) -> dict:
    """Validate the Alpaca bars endpoint accepts this feed/key combo BEFORE save.
    Returns ``{"ok": True, "bars": N, "feed": ...}`` on 2xx, a warning dict on
    transient 5xx/429, or raises ValueError on permanent 4xx so the UI shows
    why the feed choice won't work.
    """
    import requests as _req
    feed = (feed or "iex").strip().lower()
    if feed not in _ALPACA_DATA_FEED_CHOICES:
        raise ValueError(
            f"alpaca_data_feed must be one of {_ALPACA_DATA_FEED_CHOICES}, got {feed!r}"
        )
    try:
        resp = _req.get(
            "https://data.alpaca.markets/v2/stocks/AAPL/bars",
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            params={"timeframe": "1Day", "limit": 1, "feed": feed},
            timeout=10,
        )
    except Exception as e:
        raise ValueError(
            f"Could not reach data.alpaca.markets to test feed={feed!r}: "
            f"{type(e).__name__}: {e}"
        )
    if resp.status_code in (401, 403):
        detail = ""
        try:
            body = resp.json() or {}
            detail = body.get("message") or body.get("code") or resp.text[:160]
        except Exception:
            detail = resp.text[:160]
        if feed == "sip":
            hint = (
                "SIP feed requires Alpaca 'Algo Trader Plus' ($99/mo) or an "
                "equivalent paid plan. Subscribe on the Alpaca dashboard, "
                "or switch this account to IEX."
            )
        else:
            hint = (
                "IEX data is free but LIVE accounts must explicitly "
                "subscribe to 'Basic Market Data' on the Alpaca dashboard "
                "(paper accounts have it auto-enabled)."
            )
        raise ValueError(
            f"Alpaca data access validation failed for feed={feed} "
            f"(HTTP {resp.status_code}): {detail} — {hint}"
        )
    # Bug-sweep b682c5e: transient status codes shouldn't block saves —
    # the creds are probably fine, Alpaca just can't answer right now.
    if resp.status_code in (408, 425, 429, 500, 502, 503, 504):
        return {
            "ok": False,
            "warning": f"transient HTTP {resp.status_code} — feed unverified at save time",
            "feed": feed,
        }
    if not resp.ok:
        raise ValueError(
            f"Alpaca data test returned HTTP {resp.status_code}: {resp.text[:160]}"
        )
    try:
        bars = (resp.json() or {}).get("bars") or []
    except Exception:
        bars = []
    return {"ok": True, "bars": len(bars), "feed": feed}


def action_link_alpaca(conn, account_name, key, secret, paper=True, alpaca_data_feed="iex"):
    """Link an Alpaca account. Validates credentials via Alpaca API before saving."""
    account_name = (account_name or "").strip()
    key = (key or "").strip()
    secret = (secret or "").strip()
    alpaca_data_feed = (alpaca_data_feed or "iex").strip().lower()
    if alpaca_data_feed not in _ALPACA_DATA_FEED_CHOICES:
        raise ValueError(
            f"alpaca_data_feed must be one of {_ALPACA_DATA_FEED_CHOICES}"
        )
    if not account_name:
        raise ValueError("account_name is required")
    if not key or not secret:
        raise ValueError("key and secret are required for Alpaca")

    import requests as _req
    base_url = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
    try:
        resp = _req.get(
            f"{base_url}/v2/account",
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            timeout=10,
        )
        if not resp.ok:
            detail = ""
            try:
                detail = resp.json().get("message") or resp.json().get("code") or ""
            except Exception:
                pass
            raise ValueError(f"Alpaca validation failed (HTTP {resp.status_code}): {detail}")
        acct_data = resp.json()
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Could not connect to Alpaca to validate: {e}")

    # 2026-04-23: verify the bars endpoint accepts this feed choice BEFORE save
    # so the account row can never silently store a feed the credentials
    # won't authorize.
    data_access = _alpaca_validate_data_access(key, secret, alpaca_data_feed)

    _ensure_brokerage_accounts_table(conn)
    import datetime
    now = datetime.datetime.utcnow().isoformat()
    # A missing credential key is a failed link; plaintext persistence is not
    # an acceptable fallback for broker credentials.
    from secret_store import encrypt as _encrypt
    _enc_key = _encrypt(key)
    _enc_secret = _encrypt(secret)
    doc = {
        "account_name": account_name,
        "brokerage_type": "alpaca",
        "alpaca_key": _enc_key,
        "alpaca_secret": _enc_secret,
        "alpaca_paper": bool(paper),
        "alpaca_base_url": base_url,
        "alpaca_account_number": acct_data.get("account_number", ""),
        "alpaca_data_feed": alpaca_data_feed,
        "status": "active",
        "last_error": None,
        "created_at": now,
        "updated_at": now,
        "last_refresh_at": now,
    }
    result = store.insert(BROKERAGE_ACCOUNTS_TABLE, doc)
    inserted_id = (result.get("generated_keys") or [None])[0]
    doc["id"] = inserted_id
    return {"linked": True, "account": _mask_brokerage_doc(doc), "data_access": data_access}


def action_delete_brokerage(conn, brokerage_id):
    """Delete a linked brokerage account."""
    brokerage_id = (brokerage_id or "").strip()
    if not brokerage_id:
        raise ValueError("brokerage_id is required")
    _ensure_brokerage_accounts_table(conn)
    doc = store.get(BROKERAGE_ACCOUNTS_TABLE, brokerage_id)
    if doc is None:
        raise ValueError(f"Brokerage account not found: {brokerage_id}")
    store.delete(BROKERAGE_ACCOUNTS_TABLE, brokerage_id)
    return {"deleted": True, "id": brokerage_id}


def action_update_brokerage(
    conn,
    brokerage_id,
    account_name=None,
    key=None,
    secret=None,
    paper=None,
    alpaca_data_feed=None,
):
    """Update a linked brokerage account's name and/or credentials.

    2026-04-23: accepts ``alpaca_data_feed`` (iex|sip). When the feed OR the
    key/secret changes, a live test call to data.alpaca.markets validates
    that the chosen feed is authorized before the row is updated.
    """
    brokerage_id = (brokerage_id or "").strip()
    if not brokerage_id:
        raise ValueError("brokerage_id is required")
    _ensure_brokerage_accounts_table(conn)
    doc = store.get(BROKERAGE_ACCOUNTS_TABLE, brokerage_id)
    if doc is None:
        raise ValueError(f"Brokerage account not found: {brokerage_id}")

    btype = doc.get("brokerage_type")
    import datetime
    now = datetime.datetime.utcnow().isoformat()
    update = {"updated_at": now}
    data_access_result = None  # populated if we run the feed validation

    # Updates require encrypted existing values and an available Fernet key.
    # A plaintext legacy row must be migrated before it can be used.
    from secret_store import decrypt_required as _decrypt_required, encrypt as _encrypt

    if btype == "alpaca":
        account_name = (account_name or "").strip()
        key = (key or "").strip()
        secret = (secret or "").strip()

        # Echoed masks (e.g. frontend re-submits the displayed "PKAB****WXYZ"
        # string) must be treated as "keep existing" rather than a new value.
        if _looks_masked(key):
            key = ""
        if _looks_masked(secret):
            secret = ""

        if account_name:
            update["account_name"] = account_name

        # 2026-04-23: accept alpaca_data_feed change even without new creds,
        # but ALWAYS validate the feed works with whatever creds we'll end up
        # storing (existing or new).
        _incoming_feed = (alpaca_data_feed or "").strip().lower() if alpaca_data_feed is not None else None
        if _incoming_feed and _incoming_feed not in _ALPACA_DATA_FEED_CHOICES:
            raise ValueError(
                f"alpaca_data_feed must be one of {_ALPACA_DATA_FEED_CHOICES}"
            )
        _effective_feed = _incoming_feed or (doc.get("alpaca_data_feed") or "iex")

        if key or secret:
            use_key = key or _decrypt_required(doc.get("alpaca_key", ""), field="alpaca_key")
            use_secret = secret or _decrypt_required(doc.get("alpaca_secret", ""), field="alpaca_secret")
            use_paper = paper if paper is not None else doc.get("alpaca_paper", True)
            base_url = "https://paper-api.alpaca.markets" if use_paper else "https://api.alpaca.markets"

            import requests as _req
            try:
                resp = _req.get(
                    f"{base_url}/v2/account",
                    headers={"APCA-API-KEY-ID": use_key, "APCA-API-SECRET-KEY": use_secret},
                    timeout=10,
                )
                if not resp.ok:
                    detail = ""
                    try:
                        detail = resp.json().get("message") or resp.json().get("code") or ""
                    except Exception:
                        pass
                    raise ValueError(f"Alpaca validation failed (HTTP {resp.status_code}): {detail}")
                acct_data = resp.json()
            except ValueError:
                raise
            except Exception as e:
                raise ValueError(f"Could not connect to Alpaca to validate: {e}")

            # 2026-04-23: run the data-access validation alongside /v2/account
            # so stored feed never mismatches subscription state.
            data_access_result = _alpaca_validate_data_access(
                use_key, use_secret, _effective_feed,
            )

            if key:
                update["alpaca_key"] = _encrypt(key)
            if secret:
                update["alpaca_secret"] = _encrypt(secret)
            if paper is not None:
                update["alpaca_paper"] = bool(paper)
                update["alpaca_base_url"] = base_url
            update["alpaca_account_number"] = acct_data.get("account_number", "")
            update["status"] = "active"
            update["last_error"] = None
            update["last_refresh_at"] = now
        elif paper is not None:
            update["alpaca_paper"] = bool(paper)
            update["alpaca_base_url"] = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"

        # Feed-only change path: no new key/secret but caller flipped iex↔sip.
        # Validate against the existing stored creds so we don't silently
        # save a feed the account can't use.
        #
        # Bug-sweep 2026-04-23: short-circuit when the feed is unchanged to
        # avoid a wasteful data.alpaca.markets round-trip on every save that
        # just renames an account. Also: fail LOUD (not silent) when decrypt
        # fails on existing creds — previously we swallowed the exception
        # and persisted the feed change unvalidated, defeating the gate.
        if _incoming_feed and not (key or secret):
            _stored_feed = str(doc.get("alpaca_data_feed") or "").strip().lower()
            if _incoming_feed != _stored_feed:
                try:
                    _use_key = _decrypt_required(doc.get("alpaca_key", ""), field="alpaca_key")
                    _use_secret = _decrypt_required(doc.get("alpaca_secret", ""), field="alpaca_secret")
                except Exception as _dec_e:
                    raise ValueError(
                        f"Cannot validate feed change: stored credentials could "
                        f"not be decrypted ({type(_dec_e).__name__}). Re-enter "
                        f"API key + secret along with the feed change, or fix "
                        f"INTELLISTOCK_CRED_KEY env."
                    )
                if not (_use_key and _use_secret):
                    raise ValueError(
                        "Cannot validate feed change: stored credentials are "
                        "empty or unreadable. Re-enter API key + secret."
                    )
                data_access_result = _alpaca_validate_data_access(
                    _use_key, _use_secret, _incoming_feed,
                )
        if _incoming_feed:
            update["alpaca_data_feed"] = _incoming_feed

    else:
        raise ValueError(f"Unsupported brokerage type: {btype}")

    store.update(BROKERAGE_ACCOUNTS_TABLE, brokerage_id, update)
    updated_doc = store.get(BROKERAGE_ACCOUNTS_TABLE, brokerage_id)
    _out = {"updated": True, "account": _mask_brokerage_doc(updated_doc)}
    if data_access_result is not None:
        _out["data_access"] = data_access_result
    return _out


def action_get_portfolio_history(conn, brokerage_id, range_str="1M"):
    """
    Fetch portfolio value history for a linked brokerage account.
    Returns: {account_name, brokerage_type, range, timestamps (ms), values,
              current_value, open_value, change_abs, change_pct, currency}
    """
    brokerage_id = (brokerage_id or "").strip()
    range_str = (range_str or "1M").strip().upper()
    if range_str not in ("1D", "1W", "1M", "3M", "YTD", "1Y", "ALL"):
        raise ValueError(f"Invalid range: {range_str}. Must be one of 1D, 1W, 1M, 3M, YTD, 1Y, ALL")

    _ensure_brokerage_accounts_table(conn)
    doc = store.get(BROKERAGE_ACCOUNTS_TABLE, brokerage_id)
    if doc is None:
        raise ValueError(f"Brokerage account not found: {brokerage_id}")

    btype = str(doc.get("brokerage_type") or "").strip().lower()
    account_name = doc.get("account_name", "Account")

    if btype == "alpaca":
        from stock_credential_boundary import resolve_alpaca_brokerage_credentials
        alpaca_creds = resolve_alpaca_brokerage_credentials(
            doc,
            expected_brokerage_id=brokerage_id,
        )
        data = _fetch_alpaca_portfolio_history(
            key=alpaca_creds.key,
            secret=alpaca_creds.secret,
            base_url=doc.get("alpaca_base_url", "https://paper-api.alpaca.markets"),
            range_str=range_str,
        )
    else:
        raise ValueError(f"Unsupported brokerage type: {btype}")

    # Self-heal: a successful history fetch proves the stored creds are valid,
    # so clear any stale "expired" status left over from a prior transient
    # failure. Only touch the row if status actually needs changing.
    if doc.get("status") != "active" or doc.get("last_error"):
        try:
            import datetime as _dt
            store.update(BROKERAGE_ACCOUNTS_TABLE, brokerage_id, {
                "status": "active",
                "last_error": None,
                "updated_at": _dt.datetime.utcnow().isoformat(),
            })
        except Exception:
            pass  # best-effort; don't fail the history fetch

    timestamps = data.get("timestamps") or []
    values = data.get("values") or []

    # Keep 1D LIVE: the Alpaca portfolio-history series is sampled at 15-min
    # marks, so values[-1] lags the real account by up to a bar. Append a
    # fresh broker-direct equity "tip" (Alpaca /v2/account) so current_value
    # and the curve's end track the live account every poll — like the
    # live-trading screen. Best-effort: any failure falls back to the sample.
    if range_str == "1D" and btype == "alpaca":
        try:
            live_eq = _fetch_alpaca_current_equity(
                key=alpaca_creds.key,
                secret=alpaca_creds.secret,
                base_url=doc.get("alpaca_base_url", "https://paper-api.alpaca.markets"),
            )
        except Exception:
            live_eq = None
        if live_eq is not None and live_eq > 0:
            import time as _t
            now_ms = int(_t.time() * 1000)
            if timestamps and now_ms <= timestamps[-1]:
                values[-1] = live_eq
            else:
                timestamps.append(now_ms)
                values.append(live_eq)

    current_value = values[-1] if values else 0.0
    open_value = values[0] if values else 0.0
    change_abs = current_value - open_value
    change_pct = (change_abs / open_value * 100.0) if open_value else 0.0

    return {
        "account_name": account_name,
        "brokerage_type": btype,
        "brokerage_id": brokerage_id,
        "range": range_str,
        "timestamps": timestamps,
        "values": values,
        "current_value": round(current_value, 2),
        "open_value": round(open_value, 2),
        "change_abs": round(change_abs, 2),
        "change_pct": round(change_pct, 4),
        "currency": "USD",
    }


_alpaca_http_local = threading.local()


def _alpaca_http():
    """This thread's requests.Session for the Alpaca REST reads below.

    Keep-alive: a repeat read from the same thread reuses its open connection
    instead of a new TCP and TLS handshake per request (the 1D history reads
    one host twice, back to back). One session per thread, because a
    requests.Session is not documented as thread-safe; cookies are refused,
    so nothing one account's response sets is sent with another's request.
    """
    session = getattr(_alpaca_http_local, "session", None)
    if session is None:
        import requests as _req
        from http.cookiejar import DefaultCookiePolicy
        session = _req.Session()
        session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        _alpaca_http_local.session = session
    return session


def _fetch_alpaca_current_equity(key, secret, base_url):
    """Live broker-direct account equity (Alpaca /v2/account) for a fresh 1D
    tip, so the dashboard value/curve update every poll instead of every bar.
    Returns a float, or None on any failure (caller falls back to the sample)."""
    resp = _alpaca_http().get(
        f"{base_url}/v2/account",
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        timeout=10,
    )
    if not resp.ok:
        raise ValueError(f"Alpaca account error (HTTP {resp.status_code})")
    eq = (resp.json() or {}).get("equity")
    return float(eq) if eq is not None else None


def _fetch_alpaca_portfolio_history(key, secret, base_url, range_str):
    """Call Alpaca /v2/account/portfolio/history and return normalized timestamps+values."""
    from datetime import datetime, timezone

    range_map = {
        "1D":  {"period": "1D",  "timeframe": "15Min"},
        "1W":  {"period": "1W",  "timeframe": "1H"},
        "1M":  {"period": "1M",  "timeframe": "1D"},
        "3M":  {"period": "3M",  "timeframe": "1D"},
        "YTD": {"period": "1A",  "timeframe": "1D"},
        "1Y":  {"period": "1A",  "timeframe": "1D"},
        "ALL": {"period": "all", "timeframe": "1W"},
    }
    params = dict(range_map.get(range_str, range_map["1M"]))
    # 2026-06-11 fix: was "market_hours"/extended_hours=false, so Alpaca returned
    # ONLY 9:30-16:00 ET points — the portfolio value (and the iOS widget that
    # reads current_value = values[-1]) froze at RTH close even though Alpaca
    # marks equity 24/5. "continuous" includes the pre/post-market + overnight
    # session so the series + current_value stay live at any hour.
    params["intraday_reporting"] = "continuous"
    params["extended_hours"] = "true"

    try:
        resp = _alpaca_http().get(
            f"{base_url}/v2/account/portfolio/history",
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            params=params,
            timeout=15,
        )
        if not resp.ok:
            raise ValueError(f"Alpaca API error (HTTP {resp.status_code}): {resp.text[:200]}")
        raw = resp.json()
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Alpaca request failed: {e}")

    timestamps_s = raw.get("timestamp") or []
    equities = raw.get("equity") or []

    pairs = [
        (int(t) * 1000, float(v))
        for t, v in zip(timestamps_s, equities)
        if t is not None and v is not None
    ]

    if range_str == "YTD":
        now = datetime.now(tz=timezone.utc)
        ytd_start_ms = int(datetime(now.year, 1, 1, tzinfo=timezone.utc).timestamp()) * 1000
        pairs = [(t, v) for t, v in pairs if t >= ytd_start_ms]

    return {"timestamps": [p[0] for p in pairs], "values": [p[1] for p in pairs]}


def ensure_agent_cycle_log_table(conn):
    schema.ensure_schema(tables=[AGENT_CYCLE_LOG_TABLE])


def action_agent_cycle_log_create(conn, cycle_id, name):
    ensure_agent_cycle_log_table(conn)
    import uuid
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat() + "Z"
    doc = {
        "id": str(uuid.uuid4()),
        "cycle_id": cycle_id,
        "name": name,
        "created_at": now,
        "updated_at": now,
        "status": "running",
        "stages": [],
        "final_result": None,
    }
    store.insert(AGENT_CYCLE_LOG_TABLE, doc)
    return {"id": doc["id"]}


def action_agent_cycle_log_update(conn, log_id, status=None, stages=None, final_result=None):
    ensure_agent_cycle_log_table(conn)
    from datetime import datetime, timezone
    update = {"updated_at": datetime.now(timezone.utc).isoformat() + "Z"}
    if status is not None:
        update["status"] = status
    if stages is not None:
        update["stages"] = stages
    if final_result is not None:
        update["final_result"] = final_result
    store.update(AGENT_CYCLE_LOG_TABLE, log_id, update)
    return {"ok": True}


def action_agent_run_force_stop(conn, log_id):
    """Mark a specific agent cycle log entry as stopped (manual cleanup for stale 'running' entries)."""
    from datetime import datetime, timezone
    ensure_agent_cycle_log_table(conn)
    now = datetime.now(timezone.utc).isoformat() + "Z"
    store.update(AGENT_CYCLE_LOG_TABLE, log_id, {"status": "stopped", "updated_at": now, "final_result": "Manually marked as stopped."})
    return {"ok": True, "id": log_id}


def action_list_agent_runs(conn, page=1, per_page=20):
    ensure_agent_cycle_log_table(conn)
    total = store.count(AGENT_CYCLE_LOG_TABLE)
    offset = (page - 1) * per_page
    cursor = (
        store.run(store.slice(store.order_by(
            AGENT_CYCLE_LOG_TABLE, index="created_at", desc=True),
            offset, offset + per_page))
    )
    rows = list(cursor)
    return {
        "runs": rows,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": max(1, (total + per_page - 1) // per_page),
    }


# --- Bot Trade Decisions (per-instance live buy/sell decisions + reasoning) ---
#
# Unlike AgentCycleLog (which logs the AI *strategy-backtesting* engine), this
# table records the actual buy/sell decisions an instance made while LIVE — one
# row per confirmed trade — with the reasoning the strategies produced. The
# mobile stock screen's "Bot activity" reads it by brokerage + symbol so each
# position shows why the bot traded it. Written best-effort from broker.py's
# live loop; never on the critical trade path.

BOT_TRADE_DECISIONS_TABLE = "BotTradeDecisions"


def ensure_bot_trade_decisions_table(conn):
    schema.ensure_schema(tables=[BOT_TRADE_DECISIONS_TABLE])
    # Secondary index for fast per-account lookups.
    idxs = list(store.index_list(BOT_TRADE_DECISIONS_TABLE))
    if "brokerage_id" not in idxs:
        # R25: db.schema owns the index set; CREATE INDEX is synchronous.
        schema.ensure_schema(tables=[BOT_TRADE_DECISIONS_TABLE])


def _swing_trade_events(instance_id, symbol=None):
    """The orders the instance's swing/wheel approval lane sent, shaped like
    BotTradeDecisions events. That lane never writes the decision log, so
    without these a wheel put the bot sold showed no bot activity. A symbol
    matches the option contract or its underlying."""
    if not instance_id:
        return []
    from swing_trader import signals_store
    try:
        rows = signals_store.all_signals(instance_id)
    except Exception:
        return []
    sym = str(symbol or "").upper()
    events = []
    for d in rows:
        order = d.get("submitted_order")
        if not isinstance(order, dict):
            continue
        contract = str(order.get("contract") or "").upper()
        underlying = str(order.get("underlying") or d.get("symbol") or "").upper()
        if sym and sym not in (contract, underlying):
            continue
        intent = str(order.get("position_intent") or order.get("side") or "")
        side = "sell" if intent.lower().startswith("sell") else "buy"
        outcome = d.get("outcome") if isinstance(d.get("outcome"), dict) else {}
        price = outcome.get("premium_received")
        if price is None:
            price = outcome.get("fill_price")
        if price is None:
            price = order.get("limit_price")
        lane = str(d.get("lane") or "swing")
        what = " ".join(w for w in (intent.replace("_", " "), str(order.get("option_type") or "")) if w)
        events.append({
            "id": f"swing-{d.get('id')}",
            "symbol": contract or underlying,
            "side": side,
            "ts": d.get("claimed_at") or d.get("decided_at") or d.get("created_at"),
            "price": price,
            "strategy": f"{lane.capitalize()} · {what}" if what else lane.capitalize(),
            "action_intent": intent or None,
            "reason": str(d.get("reasoning") or ""),
            "score": d.get("score"),
            "override_applied": False,
            "contributors": [],
            "source": "swing",
        })
    return events


def action_list_bot_trade_decisions(conn, brokerage_id, symbol=None, page=1, per_page=20,
                                    instance_id=None):
    """Recent bot trade decisions for a brokerage (newest first), optionally
    filtered to one symbol, plus the orders the linked instance's swing/wheel
    lane sent (`instance_id`). Returns {events, total, page, per_page}."""
    ensure_bot_trade_decisions_table(conn)
    sel = store.get_all(BOT_TRADE_DECISIONS_TABLE, str(brokerage_id),
                        index="brokerage_id")
    rows = list(sel)
    if symbol:
        sym = str(symbol).upper()
        rows = [d for d in rows if str(d.get("symbol") or "").upper() == sym]
    rows += _swing_trade_events(instance_id, symbol)
    rows.sort(key=lambda d: str(d.get("ts") or d.get("created_at") or ""), reverse=True)
    total = len(rows)
    page = max(1, int(page or 1))
    per_page = max(1, int(per_page or 20))
    offset = (page - 1) * per_page
    return {
        "events": rows[offset:offset + per_page],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


# ---------------------------------------------------------------------------
# Models CRUD  (centralized LLM model configurations)
# ---------------------------------------------------------------------------

MODELS_TABLE = "Models"


def _ensure_models_table(conn):
    schema.ensure_schema(tables=[MODELS_TABLE])


def _mask_model_doc(doc):
    """Return a copy with api_key masked for display."""
    d = dict(doc)
    k = d.get("api_key") or ""
    if len(k) > 8:
        d["api_key"] = k[:4] + "****" + k[-4:]
    elif k:
        d["api_key"] = "****"
    return d


def action_list_models(conn):
    _ensure_models_table(conn)
    docs = list(store.run(MODELS_TABLE))
    return {"models": [_mask_model_doc(d) for d in docs]}


def action_get_model(conn, model_id):
    _ensure_models_table(conn)
    doc = store.get(MODELS_TABLE, model_id)
    if doc is None:
        raise ValueError(f"Model not found: {model_id}")
    return _mask_model_doc(doc)


def action_get_model_raw(conn, model_id):
    """Return the UNMASKED model doc — internal use only (never serialized to a
    client). Used by /llm/test so a saved key can be reused without re-entry."""
    _ensure_models_table(conn)
    doc = store.get(MODELS_TABLE, model_id)
    if doc is None:
        raise ValueError(f"Model not found: {model_id}")
    if doc.get("api_key"):
        from secret_store import decrypt_required
        doc = dict(doc)
        doc["api_key"] = decrypt_required(
            doc["api_key"],
            field="Models.api_key",
        )
    return doc


def _validate_claude_cli_extra_args(extra_args):
    """Run the extra_args string through the provider's allowlist validator.
    Raised ValueError on disallowed flags so the API layer can return 400."""
    if extra_args is None:
        return ""
    s = str(extra_args).strip()
    if not s:
        return ""
    try:
        from chatbot.claude_cli_provider import validate_extra_args
    except Exception:
        # If the provider module isn't importable yet (e.g. during a partial
        # migration) we still want to reject obviously-dangerous flags.
        return s
    # Will raise ValueError on a hard-rejected or unknown flag.
    validate_extra_args(s)
    return s


def _validate_codex_cli_extra_args(extra_args):
    """Run codex-cli's extra_args string through the provider's allowlist.
    Mirrors _validate_claude_cli_extra_args but delegates to the codex
    provider's own (different) allowlist."""
    if extra_args is None:
        return ""
    s = str(extra_args).strip()
    if not s:
        return ""
    try:
        from chatbot.codex_cli_provider import validate_extra_args
    except Exception:
        return s
    # validate_extra_args raises CodexCliValidationError; let it propagate
    # (the API layer catches generic Exception and returns 400). Normalize
    # to ValueError so action callers can rely on a stable exception type.
    try:
        validate_extra_args(s)
    except Exception as e:
        raise ValueError(str(e)) from e
    return s


_PROVIDER_MODEL_INCOMPAT_PREFIXES: dict[str, tuple[str, ...]] = {
    "gemini": ("claude-", "gpt-", "o1-", "o3-", "o4-"),
    "openai": ("claude-", "gemini-"),
    "nvidia": ("claude-", "gemini-"),
    "anthropic": ("gpt-", "gemini-", "o1-", "o3-", "o4-"),
    "claude-cli": ("gpt-", "gemini-", "o1-", "o3-", "o4-"),
    "codex-cli": ("claude-", "gemini-"),
    # Azure deliberately omitted — deployment names are operator-defined
    # and can legitimately be any string.
}


def _validate_provider_model_compat(provider: str, model: str) -> None:
    """Reject obviously-incompatible provider+model combinations at save
    time so the operator can't ship a row like ``provider=gemini`` paired
    with ``model=claude-sonnet-4-6`` (which produces 404 NOT_FOUND on
    every call). See ``_PROVIDER_MODEL_INCOMPAT_PREFIXES`` for the per-
    provider blocklist.

    Skips validation for unrecognized providers (forward-compat) and for
    azure (deployment names are arbitrary). Empty values pass — callers
    have separate emptiness handling.

    Raises ValueError with a user-facing hint about the likely correct
    provider for the model.
    """
    p = (provider or "").strip().lower()
    m = (model or "").strip().lower()
    if not p or not m:
        return
    blocklist = _PROVIDER_MODEL_INCOMPAT_PREFIXES.get(p)
    if not blocklist:
        return
    for prefix in blocklist:
        if m.startswith(prefix):
            # Suggest the likely correct provider given the model prefix.
            suggestion_map = {
                "claude-": "'anthropic' or 'claude-cli'",
                "gpt-": "'openai' or 'azure'",
                "o1-": "'openai' or 'azure'",
                "o3-": "'openai' or 'azure'",
                "o4-": "'openai' or 'azure'",
                "gemini-": "'gemini'",
            }
            suggestion = suggestion_map.get(prefix, "the appropriate vendor")
            raise ValueError(
                f"Incompatible provider+model: provider={p!r} does not "
                f"serve models named {model!r} (prefix {prefix!r}). "
                f"Change provider to {suggestion}, or change the model "
                f"name to match {p}. (Azure deployments are exempt — "
                f"if you're using an Azure deployment named like a Claude "
                f"or GPT model, set provider='azure'.)"
            )


def action_create_model(conn, name, provider, model, api_key=None,
                        openai_base_url=None, nvidia_base_url=None,
                        azure_openai_endpoint=None, azure_openai_api_version=None,
                        reasoning_effort=None,
                        cli_path=None, extra_args=None,
                        ollama_base_url=None, ollama_keep_alive=None,
                        ollama_think=None,
                        bedrock_region=None, bedrock_reasoning=None,
                        openrouter_base_url=None, openrouter_referer=None,
                        openrouter_title=None,
                        model_cache_family=None,
                        input_cost_per_1m=None, output_cost_per_1m=None,
                        cache_creation_cost_per_1m=None,
                        cache_read_cost_per_1m=None):
    from secret_store import encrypt as _encrypt

    _ensure_models_table(conn)
    provider_n = (provider or "").strip().lower()
    _validate_provider_model_compat(provider_n, model)
    extra_args_clean = ""
    if provider_n == "claude-cli":
        extra_args_clean = _validate_claude_cli_extra_args(extra_args)
    elif provider_n == "codex-cli":
        extra_args_clean = _validate_codex_cli_extra_args(extra_args)
    now = datetime.datetime.utcnow().isoformat() + "Z"
    doc = {
        "name": (name or "").strip(),
        "provider": provider_n,
        "model": (model or "").strip(),
        "api_key": _encrypt((api_key or "").strip()) if (api_key or "").strip() else "",
        "openai_base_url": (openai_base_url or "").strip(),
        "nvidia_base_url": (nvidia_base_url or "").strip(),
        "azure_openai_endpoint": (azure_openai_endpoint or "").strip(),
        "azure_openai_api_version": (azure_openai_api_version or "2024-10-21").strip(),
        "reasoning_effort": (reasoning_effort or "").strip(),
        "cli_path": (cli_path or "").strip(),
        "extra_args": extra_args_clean,
        # Ollama-specific (empty strings for non-ollama rows is fine; the
        # dispatcher only reads them when provider == "ollama").
        "ollama_base_url": (ollama_base_url or "").strip(),
        "ollama_keep_alive": (ollama_keep_alive or "").strip(),
        "ollama_think": (ollama_think or "").strip().lower(),
        # Bedrock-specific (empty for non-bedrock rows; the dispatcher only
        # reads them when provider == "bedrock"). region is required at call
        # time; reasoning is "off"/"low"/"medium"/"high".
        "bedrock_region": (bedrock_region or "").strip(),
        "bedrock_reasoning": (bedrock_reasoning or "").strip().lower(),
        # OpenRouter-specific (empty for non-openrouter rows; the dispatcher
        # only reads them when provider == "openrouter"). base_url defaults to
        # the public API; referer/title are optional leaderboard-attribution
        # headers (HTTP-Referer / X-Title).
        "openrouter_base_url": (openrouter_base_url or "").strip(),
        "openrouter_referer": (openrouter_referer or "").strip(),
        "openrouter_title": (openrouter_title or "").strip(),
        # Cache-grouping tag (canonical_model_cache_key override).
        "model_cache_family": (model_cache_family or "").strip().lower(),
        # Optional per-model pricing override ($/1M tokens). None means
        # "use llm_pricing.yaml defaults" at cost-computation time.
        "input_cost_per_1m": input_cost_per_1m,
        "output_cost_per_1m": output_cost_per_1m,
        "cache_creation_cost_per_1m": cache_creation_cost_per_1m,
        "cache_read_cost_per_1m": cache_read_cost_per_1m,
        "created_at": now,
        "updated_at": now,
    }
    result = store.insert(MODELS_TABLE, doc)
    doc["id"] = result["generated_keys"][0]
    return {"created": True, "model": _mask_model_doc(doc)}


def action_edit_model(conn, model_id, **kwargs):
    from secret_store import encrypt as _encrypt

    _ensure_models_table(conn)
    doc = store.get(MODELS_TABLE, model_id)
    if doc is None:
        raise ValueError(f"Model not found: {model_id}")
    # If the resulting provider is claude-cli, validate extra_args before
    # persisting. We re-run the allowlist check against whichever value
    # would end up on disk: the incoming kwargs override, or the existing
    # value already in the doc. This catches a case where the user only
    # changes the provider (e.g. ``gemini`` → ``claude-cli``) and leaves a
    # stale ``extra_args`` in place that would never have been valid for
    # the new provider — saving that combination would have left a banned
    # flag persisted because validation only ran when ``extra_args`` itself
    # was in kwargs.
    new_provider = (kwargs.get("provider") or doc.get("provider") or "").strip().lower()
    # Validate the EFFECTIVE provider+model combination after applying
    # incoming kwargs over the existing doc. Without this, an operator
    # could edit just one of the two fields and leave the row in an
    # incompatible state (e.g. flip provider to 'gemini' while keeping
    # model='claude-sonnet-4-6'). Mirrors the extra_args validator
    # immediately below.
    effective_model = (
        kwargs["model"] if ("model" in kwargs and kwargs["model"] is not None)
        else doc.get("model")
    )
    _validate_provider_model_compat(new_provider, effective_model)
    if new_provider == "claude-cli":
        effective_extra = (
            kwargs["extra_args"] if ("extra_args" in kwargs and kwargs["extra_args"] is not None)
            else doc.get("extra_args")
        )
        if effective_extra:
            validated = _validate_claude_cli_extra_args(effective_extra)
            # Persist the canonical (validator-emitted) value so any
            # numeric/enum rewrites land in the doc.
            kwargs["extra_args"] = validated
    elif new_provider == "codex-cli":
        effective_extra = (
            kwargs["extra_args"] if ("extra_args" in kwargs and kwargs["extra_args"] is not None)
            else doc.get("extra_args")
        )
        if effective_extra:
            validated = _validate_codex_cli_extra_args(effective_extra)
            kwargs["extra_args"] = validated
    # The four cost-override fields special-case explicit None as "clear
    # the override" so a user can remove a previously-set pricing override
    # from the UI. All other fields treat None as "leave unchanged" (the
    # historical contract; callers omit fields they don't want to touch).
    _PRICING_FIELDS = (
        "input_cost_per_1m", "output_cost_per_1m",
        "cache_creation_cost_per_1m", "cache_read_cost_per_1m",
    )
    update = {"updated_at": datetime.datetime.utcnow().isoformat() + "Z"}
    for field in ("name", "provider", "model", "api_key", "openai_base_url",
                  "nvidia_base_url", "azure_openai_endpoint",
                  "azure_openai_api_version", "reasoning_effort",
                  "cli_path", "extra_args",
                  "ollama_base_url", "ollama_keep_alive", "ollama_think",
                  "bedrock_region", "bedrock_reasoning",
                  "openrouter_base_url", "openrouter_referer", "openrouter_title",
                  "model_cache_family",
                  "input_cost_per_1m", "output_cost_per_1m",
                  "cache_creation_cost_per_1m", "cache_read_cost_per_1m"):
        if field not in kwargs:
            continue
        val = kwargs[field]
        if val is None:
            if field in _PRICING_FIELDS:
                # Clear the override.
                update[field] = None
            # Otherwise leave the doc field untouched.
            continue
        if isinstance(val, str):
            val = val.strip()
            if field == "provider":
                val = val.lower()
        # The secret is masked on read ("ABSK****xxxx"). If the form submits the
        # masked value (unchanged) or a blank string, KEEP the stored key instead
        # of overwriting it — otherwise editing any other field would wipe the key.
        if field == "api_key" and (val == "" or _looks_masked(val)):
            continue
        update[field] = _encrypt(val) if field == "api_key" else val
    store.update(MODELS_TABLE, model_id, update)
    updated = store.get(MODELS_TABLE, model_id)
    # If the conversation is using a claude-cli session with this model,
    # the session manager will close + respawn on the next turn when it
    # notices the model/system_prompt/extra_args signature changed.
    # Invalidate runtime cache (model_resolver doc cache + llm_utils
    # terminal-failure cache). Without the latter, a user who fixed a
    # misconfigured provider+model would keep hitting the suppression
    # short-circuit until the worker restarted — the very symptom we're
    # trying to avoid by surfacing terminal errors clearly.
    try:
        from model_resolver import invalidate_model_cache
        invalidate_model_cache(model_id)
    except Exception:
        pass
    try:
        from llm_utils import invalidate_terminal_failure_cache
        prev_provider = (doc.get("provider") or "").strip().lower()
        prev_model = (doc.get("model") or "").strip()
        invalidate_terminal_failure_cache(prev_provider, prev_model)
        # Also clear by the NEW values in case the user swapped to a
        # different combo that itself had been terminal previously.
        new_provider = (updated.get("provider") or "").strip().lower()
        new_model = (updated.get("model") or "").strip()
        if (new_provider, new_model) != (prev_provider, prev_model):
            invalidate_terminal_failure_cache(new_provider, new_model)
    except Exception:
        pass
    return {"updated": True, "model": _mask_model_doc(updated)}


def _find_strategies_referencing_model(conn, model_id):
    """Return list of strategies that reference the given model_id."""
    strategies = list(store.run("Strategies"))
    result = []
    for strat in strategies:
        for sub in (strat.get("strategies") or []):
            cfg = sub.get("config") or {}
            for key, val in cfg.items():
                if key.endswith("llm_model_id") and val == model_id:
                    result.append(strat)
                    break
            else:
                continue
            break
    return result


def _restore_inline_from_model(conn, model_id, model_doc):
    """Refuse the former plaintext credential restoration path."""
    raise ValueError(
        "Referenced models cannot be converted to inline credentials; reassign "
        "or remove every strategy model reference before deletion"
    )


def action_delete_model(conn, model_id, force=False):
    _ensure_models_table(conn)
    doc = store.get(MODELS_TABLE, model_id)
    if doc is None:
        return {"deleted": False, "id": model_id}
    referencing = _find_strategies_referencing_model(conn, model_id)
    if referencing:
        names = [s["name"] for s in referencing]
        raise ValueError(
            f"Model is used by strategy(ies): {', '.join(names)}. "
            "Please reassign or remove those model references before deleting it."
        )
    store.delete(MODELS_TABLE, model_id)
    try:
        from model_resolver import invalidate_model_cache
        invalidate_model_cache(model_id)
    except Exception:
        pass
    try:
        from llm_utils import invalidate_terminal_failure_cache
        invalidate_terminal_failure_cache(
            (doc.get("provider") or "").strip().lower(),
            (doc.get("model") or "").strip(),
        )
    except Exception:
        pass
    return {"deleted": True, "id": model_id}


def action_resolve_model_for_runtime(conn, model_id):
    """Return full (unmasked) model doc for runtime use."""
    _ensure_models_table(conn)
    return store.get(MODELS_TABLE, model_id)


def action_model_strategies(conn, model_id):
    """Return strategies referencing this model."""
    _ensure_models_table(conn)
    refs = _find_strategies_referencing_model(conn, model_id)
    return {"strategies": [{"id": s["id"], "name": s["name"]} for s in refs]}


# ── Self-learning subsystem (Phase 1: observe-only) ────────────────────────
# The subsystem writes no strategy config and takes no autonomous action in
# Phase 1. Aggregation lives in self_learning.api_shape and the counters are
# computed BY RethinkDB (self_learning.store.counts) so they cannot silently
# become "the newest 500 runs" once the tables grow.
def action_learning_findings(conn, limit=100):
    from self_learning import store
    store.ensure_tables(conn)
    return {"findings": store.list_findings(conn, limit=limit)}


def action_learning_funnels(conn, limit=100):
    from self_learning import store
    store.ensure_tables(conn)
    return {"funnels": store.list_funnels(conn, limit=limit)}


def action_learning_observations(conn, run_id, limit=500):
    from self_learning import store
    store.ensure_tables(conn)
    return {"observations": store.list_observations(conn, run_id, limit=limit)}


def _learning_engine_running(conn):
    try:
        doc = store.get("EngineControl", "self_learning_engine")
        return bool((doc or {}).get("running", False))
    except Exception:
        return False


def action_learning_overview(conn):
    from self_learning import store
    from self_learning.api_shape import overview
    store.ensure_tables(conn)
    return overview(counts=store.counts(conn), config=store.get_config(conn),
                    engine_running=_learning_engine_running(conn))


def action_learning_get_control(conn):
    """Engine on/off plus the operator-settable config."""
    from self_learning import store
    store.ensure_tables(conn)
    return {"running": _learning_engine_running(conn),
            "config": store.get_config(conn)}


def action_learning_set_control(conn, running=None, config=None):
    """Flip the engine and/or patch the config.

    Without this the six LearningConfig keys are unreachable and the engine can
    only be started by a manual docker run on the host — i.e. six inert levers
    and a dead daemon.
    """
    from self_learning import store
    import engine_control as _ec
    store.ensure_tables(conn)
    if running is not None:
        _ec.ensure_engine_control_table(conn)
        store.insert("EngineControl", {"id": "self_learning_engine", "running": bool(running)},
            conflict="update")
    if config:
        store.put_config(conn, config)
    return action_learning_get_control(conn)


def action_learning_levers(conn, strategy_id=None):
    """The tunable surface, derived from the INTELLISTOCK_SCHEMA headers every
    strategy already declares. This is what makes the subsystem
    strategy-agnostic — RSI's four tunables and Nexus's ~300 come through one
    code path — so it is exposed rather than left as an unreachable module."""
    from self_learning.levers import lever_surface
    from strategies_meta import get_available_strategies
    surface = lever_surface(get_available_strategies())
    if strategy_id:
        surface = [l for l in surface if l.strategy_id == str(strategy_id)]
    by_strategy = {}
    for lever in surface:
        by_strategy.setdefault(lever.strategy_id, []).append(lever.to_doc())
    return {"levers": [l.to_doc() for l in surface],
            "by_strategy": by_strategy,
            "strategy_count": len(by_strategy),
            "lever_count": len(surface)}


def action_learning_acknowledge(conn, finding_id, status="acknowledged"):
    """Set a finding's status.

    Findings are re-detected every run, so without an explicit status the
    open-findings counter could never decrease. `store.put_findings` merges on
    conflict and preserves whatever is set here.
    """
    from self_learning import store
    store.ensure_tables(conn)
    allowed = {"open", "acknowledged", "resolved", "wontfix"}
    status = str(status or "acknowledged")
    if status not in allowed:
        raise ValueError("status must be one of %s" % sorted(allowed))
    store.update(store.FINDINGS, str(finding_id), {"status": status})
    return {"id": str(finding_id), "status": status}


# ── Self-learning Phase 2 reads (Measure) ──────────────────────────────────
def action_learning_noise_floors(conn, limit=200):
    """Which targets have a MEASURED dispersion floor, and which do not.

    A target with no floor cannot promote anything, so this panel is the honest
    answer to "can any of this be trusted yet".
    """
    from self_learning import store
    store.ensure_tables(conn)
    return {"floors": store.list_noise_floors(conn, limit=limit)}


def action_learning_experiments(conn, limit=100):
    """The pre-registration ledger, including refused and failed specs.

    Terminal-but-unsuccessful specs stay visible on purpose: a ledger that drops
    them is a highlight reel, and the trial count stops meaning anything.
    """
    from self_learning import store
    store.ensure_tables(conn)
    return {"experiments": store.list_experiments(conn, limit=limit)}


def action_learning_outcomes(conn, run_id, limit=2000):
    """Forward outcomes for one run, refusals included.

    Reports `total` and `truncated` alongside the rows. Returning an
    unannounced slice of a few thousand outcomes would let a caller compute a
    median over an arbitrary sample and believe it was the population.
    """
    from db import store as _store
    from self_learning import store
    store.ensure_tables(conn)
    limit = max(1, min(int(limit or 2000), 5000))
    selection = _store.filter(store.OUTCOMES, {"run_id": str(run_id)})
    total = int(_store.count(selection) or 0)
    rows = list(_store.run(_store.limit(
        _store.order_by(selection, index="as_of"), limit)))
    return {"outcomes": rows, "total": total,
            "truncated": bool(total > len(rows))}


# ── Self-learning Phase 3 (Hypothesize) ────────────────────────────────────
def action_learning_hypotheses(conn, limit=200, target=None):
    """The hypothesis ledger — rejections included, deliberately.

    Rejected hypotheses are the generator's memory. Hiding them is how a loop
    re-proposes the idea it already disproved twice.
    """
    from self_learning import store
    store.ensure_tables(conn)
    return {"hypotheses": store.list_hypotheses(conn, limit=limit, target=target)}


def action_learning_approvals(conn, limit=200):
    """The approval queue. Live-rung items are pinned: they wait indefinitely."""
    from self_learning import store
    from self_learning.approvals import queue_view
    store.ensure_tables(conn)
    rows = store.list_approvals(conn, limit=limit)
    view = queue_view(rows)
    view["all"] = rows
    return view


def action_learning_decide_approval(conn, approval_id, decision, reason="",
                                    actor="operator"):
    """Approve or reject a pending proposal."""
    from datetime import datetime, timezone
    from self_learning import store
    from self_learning.approvals import from_doc, resolve as resolve_approval
    store.ensure_tables(conn)
    row = store.get_approval(conn, approval_id)
    if not row:
        raise ValueError("approval not found: %s" % approval_id)
    updated = resolve_approval(
        from_doc(row), decision=decision,
        now_iso=datetime.now(timezone.utc).isoformat(), actor=actor,
        reason=reason)
    store.put_approval(conn, updated)
    return updated.to_doc()


def action_learning_roles(conn):
    """Which AI roles are configured, and with which model.

    A role with no model is reported UNCONFIGURED rather than silently falling
    back, so the tab can show exactly what is and is not wired.
    """
    from self_learning import store
    from self_learning.roles import all_role_configs, model_id_key, ROLES
    store.ensure_tables(conn)
    resolved = store.resolved_config(conn)
    configs = all_role_configs(resolved)
    return {
        "roles": {role: cfg.to_doc() for role, cfg in configs.items()},
        "model_id_keys": {role: model_id_key(role) for role in ROLES},
        "unconfigured": [role for role, cfg in configs.items()
                         if not cfg.configured],
    }


def action_learning_reports(conn, limit=50):
    from self_learning import store
    store.ensure_tables(conn)
    return {"reports": store.list_reports(conn, limit=limit)}


def action_learning_intents(conn, limit=200):
    """What the loop decided, and why.

    Every turn records its intents — including the ones that were BLOCKED. A
    decision that leaves no trace is the same unprovable state as a lever that
    never announced itself, and this repo has thirteen of those.
    """
    from self_learning import store
    store.ensure_tables(conn)
    return {"intents": store.list_intents(conn, limit=limit)}


def action_learning_budget(conn):
    """The spend ceiling and what is left of it."""
    from datetime import datetime, timezone
    from self_learning import budget as learning_budget
    from self_learning import store
    store.ensure_tables(conn)
    config = store.get_config(conn)
    state = learning_budget.state_from_ledger(
        store.list_budget_ledger(conn, limit=2000),
        now_iso=datetime.now(timezone.utc).isoformat(),
        daily_limit_usd=config.get("daily_budget_usd", 0),
        monthly_limit_usd=config.get("monthly_budget_usd", 0))
    return state.to_doc()


def action_learning_permissions(conn):
    """The action-class x rung matrix, merged over the defaults."""
    from self_learning import store
    from self_learning.permissions import (
        ACTION_CLASSES, RUNGS, merge_matrix,
    )
    store.ensure_tables(conn)
    config = store.get_config(conn)
    return {"matrix": merge_matrix(config.get("permission_matrix")),
            "action_classes": list(ACTION_CLASSES), "rungs": list(RUNGS),
            "document_allowlist": config.get("document_allowlist") or []}


def action_learning_targets(conn):
    """The strategy documents and instances an operator can pick from.

    Purpose-built rather than making the tab fetch and join `/strategies` and
    `/instances` itself: both carry payloads far larger than a picker needs, and
    this is read on a phone.

    Each row carries a THREE-STATE money flag — "live", "paper" or "unknown" —
    because arming a document is what lets the subsystem write to it, and "this
    is the real-money one" must not require cross-referencing another tab.

    Three states rather than a boolean on purpose. A first cut inferred live
    from `brokerage_id` alone, which flagged all 19 instances and 123 documents
    as REAL MONEY — including `alpaca-paper-pit`. A warning that is always on is
    noise, and it buried the one instance that genuinely is real money. Equally,
    calling an undetermined account "paper" would under-warn on exactly the case
    that matters, so unknown stays unknown.
    """
    from self_learning import store
    store.ensure_tables(conn)
    config = store.get_config(conn)

    instances = (action_instances(conn) or {}).get("instances") or []
    strategies = (action_strategies(conn) or {}).get("strategies") or []

    # brokerage_id -> "live" | "paper" | "unknown"
    brokerage_money = {}
    try:
        _ensure_brokerage_accounts_table(conn)
        for row in store.run(BROKERAGE_ACCOUNTS_TABLE):
            paper = row.get("alpaca_paper")
            if paper is True:
                money = "paper"
            elif paper is False:
                money = "live"
            else:
                # Non-Alpaca (Kalshi) rows carry no alpaca_paper. Their
                # paper-vs-real discriminator is per-instance, not per-account.
                money = "unknown"
            brokerage_money[str(row.get("id"))] = money
    except Exception:
        brokerage_money = {}

    def _money_for(inst):
        brokerage_id = inst.get("brokerage_id")
        if not brokerage_id:
            return "none"          # no account attached: nothing to lose
        money = brokerage_money.get(str(brokerage_id), "unknown")
        if money != "unknown":
            return money
        if str(inst.get("kind") or "") == "kalshi":
            try:
                from kalshi.mode import is_real_mode
                return "live" if is_real_mode(
                    str(inst.get("kalshi_environment") or ""),
                    bool(inst.get("kalshi_live_enabled")),
                    bool(inst.get("kalshi_paper_mode"))) else "paper"
            except Exception:
                return "unknown"
        return "unknown"

    by_id = {str(inst.get("id")): inst for inst in instances}

    strategy_rows = []
    for row in strategies:
        used_by = [str(i) for i in (row.get("instances_using") or [])]
        monies = {_money_for(by_id.get(i) or {}) for i in used_by}
        # A document is only as safe as the riskiest instance using it.
        money = ("live" if "live" in monies
                 else "unknown" if "unknown" in monies
                 else "paper" if "paper" in monies else "none")
        strategy_rows.append({
            "id": str(row.get("id")),
            "name": row.get("name") or f"id={row.get('id')}",
            "sub_strategies": len(row.get("strategies") or []),
            "instances_using": used_by,
            "instance_names": [
                (by_id.get(i) or {}).get("name") or i for i in used_by],
            "money": money,
            "is_live": money == "live",
            "armed": str(row.get("id")) in {
                str(d) for d in (config.get("document_allowlist") or [])},
        })

    watched = {str(w) for w in (config.get("watched_instances") or [])}
    instance_rows = []
    for inst in instances:
        money = _money_for(inst)
        instance_rows.append({
            "id": str(inst.get("id")),
            "name": inst.get("name") or str(inst.get("id")),
            "kind": inst.get("kind") or "equity",
            "strategy_id": (None if inst.get("strategy_id") is None
                            else str(inst.get("strategy_id"))),
            "running": bool(inst.get("runCommand")),
            "money": money,
            "is_live": money == "live",
            "watched": (not watched) or str(inst.get("id")) in watched,
        })

    _order = {"live": 0, "unknown": 1, "paper": 2, "none": 3}
    strategy_rows.sort(key=lambda d: (_order.get(d["money"], 9), d["name"].lower()))
    instance_rows.sort(key=lambda d: (_order.get(d["money"], 9), d["name"].lower()))

    return {
        "strategies": strategy_rows,
        "instances": instance_rows,
        "document_allowlist": [str(d) for d in (config.get("document_allowlist") or [])],
        "watched_instances": sorted(watched),
        # An empty watch list means every instance, which is the opposite of the
        # allowlist's empty-means-nothing. Say so rather than let the UI guess.
        "watching_all": not watched,
        "live_documents": [d["id"] for d in strategy_rows if d["money"] == "live"],
    }


def action_learning_llm_usage(conn, limit=500):
    """Tokens and cost for the subsystem's own LLM calls, split by role.

    Reads the same LLMUsage table the rest of the app writes to, filtered to
    the `self_learning` tag set by `llm.call_role`. These are the RECORDED
    costs of the calls, not an estimate reconstructed from a price list.
    """
    from self_learning import store
    store.ensure_tables(conn)
    return store.llm_usage(conn, limit=limit)


def action_learning_engine_status(conn):
    """What the engine container reports about ITSELF.

    The deploy check verifies the API container only; the engine runs from a
    separate image tag. Without this, a stale engine and a broken one look
    identical from the tab.
    """
    from self_learning import store
    store.ensure_tables(conn)
    from datetime import datetime, timezone
    from self_learning.timeline import to_naive_utc
    status = store.get_engine_status(conn)
    flagged_running = _learning_engine_running(conn)

    # "It says running but has not turned" is the state that wasted an hour:
    # the control flag is what the OPERATOR asked for, the turn timestamp is
    # what the engine actually did. Report the gap rather than either alone.
    last_turn = to_naive_utc(status.get("last_turn_at"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stale_seconds = None if last_turn is None else int((now - last_turn).total_seconds())
    # The heartbeat turns every 120s; three missed beats is not a blip.
    alive = bool(stale_seconds is not None and stale_seconds < 360)

    return {
        "reported": bool(status),
        "source_fingerprint": status.get("source_fingerprint"),
        "started_at": status.get("started_at"),
        "last_turn_at": status.get("last_turn_at"),
        "seconds_since_last_turn": stale_seconds,
        "last_turn_kinds": status.get("last_turn_kinds") or {},
        "has_propose_executor": bool(status.get("has_propose_executor")),
        "flagged_running": flagged_running,
        "alive": alive,
        "diagnosis": (
            "not started" if not status else
            "flagged running but has not turned recently — the engine container "
            "is probably stopped or stuck on an older image; it needs a "
            "host-side restart" if flagged_running and not alive else
            "stopped by the operator" if not flagged_running else
            "healthy"),
    }


def action_learning_activity(conn):
    """Which role calls are in flight right now.

    Polled by the tab so a model call in progress shows as a spinner on the
    finding and ladder step it belongs to, instead of the operator staring at
    an unchanged screen wondering whether anything is happening.
    """
    from datetime import datetime, timezone
    from self_learning import store
    store.ensure_tables(conn)
    rows = store.list_activity(
        conn, now_iso=datetime.now(timezone.utc).isoformat())
    return {"activity": rows, "busy": any(x.get("active") for x in rows)}


def action_learning_purge(conn, confirm=False):
    """Delete the subsystem's derived data so it re-observes from scratch.

    Settings — mode, budgets, the document allowlist and the four role models —
    are KEPT, as is the shared LLMUsage ledger. Only what the subsystem itself
    derived is removed.
    """
    from self_learning import store
    store.ensure_tables(conn)
    return store.purge(conn, confirm=bool(confirm))
