"""Notification taxonomy + classifier."""
from __future__ import annotations


def test_explicit_key_wins():
    from notification_types import classify
    # even if content looks like something else, the explicit key is honored
    assert classify(content="ORDER FILL [x]", notif_key="halt") == "halt"
    # unknown explicit key falls through to content classification
    assert classify(content="ORDER FILL [x]", notif_key="bogus") == "order_fill"


def test_classify_by_content_prefix():
    from notification_types import classify
    assert classify(content="ORDER FILL [main] BUY 1 AAPL") == "order_fill"
    assert classify(content="ORDER SUBMIT [main] ...") == "order_submit"
    assert classify(content="HALT [main] manual") == "halt"
    assert classify(content="CRASH LOOP [main] ...") == "crash_loop"
    assert classify(content="Claude Code rate limit hit") == "claude_rate_limit"


def test_classify_broker_boot_with_instance_prefix():
    # actual content is "[alpaca-main] Broker boot | broker=alpaca ..."
    from notification_types import classify
    assert classify(content="[alpaca-main] Broker boot | broker=alpaca paper=False") == "broker_boot"
    assert classify(content="[alpaca-main] Monitor cycle | ...") == "monitor_cycle"


def test_classify_by_embed_title():
    from notification_types import classify
    assert classify(content="", embed={"title": "Backtest Finished"}) == "backtest"
    assert classify(content="", embed={"title": "Morning Brief — 2026-06-11"}) == "brief_morning"


def test_unclassified_falls_back_to_other():
    from notification_types import classify
    assert classify(content="some random message", channel="cli") == "other"
    assert classify(content=None, embed=None) == "other"


def test_default_routing_discord_on_push_off_except_critical():
    # Discord defaults ON for every type; push defaults OFF for every type EXCEPT
    # the curated push-on-by-default set (instance_crash) — a real-money instance
    # going dark warrants a phone push out of the box.
    from notification_types import (
        default_routing, NOTIFICATION_TYPE_KEYS, _PUSH_ON_BY_DEFAULT,
    )
    r = default_routing()
    assert set(r.keys()) == set(NOTIFICATION_TYPE_KEYS)
    for key, v in r.items():
        assert v["discord"] is True
        assert v["push"] is (key in _PUSH_ON_BY_DEFAULT)
    # instance_crash, plus the swing-trader port's reviews, entries, exits and
    # position alerts (spec §10), an approved swing/wheel order the broker
    # refused (plan C final review), and a wheel assignment (fix wave item 4:
    # the shares now held are money at risk, and ST pushed it at priority 1),
    # and a silent watchdog, which refuses every new order (2026-10-02)
    assert _PUSH_ON_BY_DEFAULT == {
        "instance_crash", "watchdog_down",
        "swing_entry", "swing_pending_review", "swing_exit",
        "wheel_put_placed", "wheel_pending_review", "wheel_position_alert",
        "wheel_assignment", "swing_approval_failed", "mcp_security"}
    assert r["instance_crash"]["push"] is True


def test_mcp_security_types_are_locked_and_cannot_be_routed_away():
    """Finding G-17: a stolen app session must not be able to silence the alerts that would reveal it."""
    from interactive_utils import _merge_notification_categories, _validate_provided_categories
    from notification_types import LOCKED_ROUTES, classify, locked_route, public_types

    assert LOCKED_ROUTES == {"mcp_security": {"discord": True, "push": True},
                             "mcp_session": {"discord": True, "push": False}}
    off = {"discord": False, "push": False}
    assert _validate_provided_categories({"mcp_security": off, "order_fill": off}) == {
        "mcp_security": {"discord": True, "push": True}, "order_fill": off}
    merged = _merge_notification_categories({"mcp_security": off, "mcp_session": off})
    assert merged["mcp_security"] == {"discord": True, "push": True}
    assert merged["mcp_session"] == {"discord": True, "push": False}
    assert locked_route("order_fill") is None
    # Only an explicit key reaches a locked type: no text inside another message classifies as one.
    assert classify("notifications", "MCP SECURITY [lockout] x") == "other"
    assert classify("notifications", "x", notif_key="mcp_security") == "mcp_security"
    shown = {t["key"]: t for t in public_types()}
    assert shown["mcp_security"]["locked"] is True and "locked" not in shown["order_fill"]


def test_resolve_routing_ignores_a_stored_preference_for_a_locked_type(monkeypatch):
    import notifications

    monkeypatch.setattr(notifications, "_operator_prefs",
                        lambda conn: ("u-op", {"mcp_security": {"discord": False, "push": False},
                                               "order_fill": {"discord": False, "push": False}}))
    route = notifications.resolve_routing(None, "notifications", "MCP SECURITY [x]", notif_key="mcp_security")
    assert (route["discord"], route["push"], route["push_user_id"]) == (True, True, "u-op")
    route = notifications.resolve_routing(None, "trades", "ORDER FILL [x]", notif_key="order_fill")
    assert (route["discord"], route["push"]) == (False, False)


def test_instance_crash_type_present_and_classifies():
    from notification_types import NOTIFICATION_TYPE_KEYS, classify, type_for_key
    assert "instance_crash" in NOTIFICATION_TYPE_KEYS
    meta = type_for_key("instance_crash")
    assert meta["group"] == "Risk & Halts"
    assert meta["channel"] == "notifications"
    assert classify(content="INSTANCE CRASH [alpaca-main] supervisor died") == "instance_crash"


def test_groups_exclude_other_and_are_ordered():
    from notification_types import groups_in_order
    groups = groups_in_order()
    assert groups[0] == "Trading"
    assert "Other" not in groups
    assert "Risk & Halts" in groups and "Broker Health" in groups


def test_nine_live_alert_keys_present():
    from notification_types import NOTIFICATION_TYPE_KEYS
    for k in ["order_submit", "order_fill", "order_reject", "order_retry",
              "strategy_start", "strategy_error", "halt", "drawdown_halt", "crash_loop"]:
        assert k in NOTIFICATION_TYPE_KEYS


def test_swing_approval_failed_type_present_and_classifies():
    from notification_types import NOTIFICATION_TYPE_KEYS, classify, type_for_key
    assert "swing_approval_failed" in NOTIFICATION_TYPE_KEYS
    meta = type_for_key("swing_approval_failed")
    assert meta["group"] == "Swing & Wheel"
    assert meta["channel"] == "trades"
    assert classify(content="SWING APPROVAL FAILED [swing-paper] AAPL refused") \
        == "swing_approval_failed"
