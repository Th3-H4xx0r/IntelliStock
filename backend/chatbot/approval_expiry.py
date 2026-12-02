"""Chatbot approval expiry (MCP security review finding C-10).

A chatbot tool call that waits for the operator's approval used to stay
approvable forever, so a submit_order could run days later at another price.
The operator now sets an expiry in the app's MCP settings
(mcp_settings.chatbot_approval_ttl_s). With none set, nothing expires, which
is how it always behaved.

Both approve paths (orchestration.confirm_pending_tool and
mcp_bridge.resolve_mcp_pending) call refuse_if_expired before they claim the
message. An expired one is resolved as expired, with a tool message recording
it, and the approve is refused with a ValueError the route answers as a 400;
the tool never runs. When the settings cannot be read the approve is refused
too (fail closed) and the message stays pending.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

import mcp_settings
from chatbot import conversations as conv_store

EXPIRED_DETAIL = ("This request expired: approvals last {minutes} minutes (Settings, MCP). "
                  "It was not run; ask again.")
UNAVAILABLE_DETAIL = "Approval settings are unavailable right now; nothing was run. Try again."


def refuse_if_expired(conn, user_id: str, conv_id: str, message_id: str, pending_msg: Dict[str, Any], *,
                      changes: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> None:
    """Raise ValueError unless the pending message may still be approved.

    changes is what the caller's own decline writes on the message, so an
    expired message ends exactly as a declined one, and extra is added to the
    recorded tool result.
    """
    try:
        ttl_s = mcp_settings.chatbot_approval_ttl_s()
        expired = ttl_s is not None and mcp_settings.chatbot_approval_expired(pending_msg.get("created_at"))
    except mcp_settings.SettingsUnavailable:
        raise ValueError(UNAVAILABLE_DETAIL) from None
    if not expired:
        return
    claimed = conv_store.transition_message(conn, user_id, conv_id, message_id,
                                            expect_status=conv_store.STATUS_PENDING, changes=changes)
    if claimed is not None:
        pending = claimed.get("pending_tool") or {}
        name = pending.get("name") or ""
        conv_store.append_messages(conn, user_id, conv_id, [conv_store.new_message(
            "tool",
            content=json.dumps({"error": "approval_expired", "tool": name, **(extra or {})}),
            tool_call_id=pending.get("tool_call_id") or message_id,
            name=name,
        )])
    raise ValueError(EXPIRED_DETAIL.format(minutes=max(1, int(ttl_s // 60))))
