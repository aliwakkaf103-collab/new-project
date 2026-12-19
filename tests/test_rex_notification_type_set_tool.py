"""Synthetic tests: approval-gated notification.type.set local tool.

Per-type notification controls (task/brief enabled, digest delay,
frequency cap/window) could be changed only through the API, so a chat
request («وقّف إشعارات المهام») had no executor and was rejected in
local review. The new write tool pins target + expected current state
before the approval card; channel stays in-app only.
No network, no real keys, nobody contacted.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
PINNED = {
    "kind": "task", "enabled": False, "digest_after_minutes": 30,
    "frequency_cap": 5, "window_minutes": 120,
    "expected_enabled": True, "expected_digest_after_minutes": 0,
    "expected_frequency_cap": 0, "expected_window_minutes": 60,
}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "notif-type-set.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def test_catalog_brain_prompt_wiring():
    from rex import model_brain

    assert "notification.type.set" in WRITE_TOOLS
    assert "notification.type.set" in model_brain.WRITE_TOOLS
    assert model_brain.WRITE_TOOLS == WRITE_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["notification.type.set"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False
    assert len(tool_catalog()) == 108
    assert "وقّف إشعارات المهام" in model_brain.SYRIAN_SYSTEM_PROMPT
    assert "notification.type.set" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_proposal_and_fail_closed():
    tool, args = normalize_tool_call(
        "notification.type.set", {"kind": "brief", "enabled": False}, NOW)
    assert tool == "notification.type.set"
    assert args == {"kind": "brief", "enabled": False}
    tool, args = normalize_tool_call("notification.type.set", PINNED, NOW)
    assert args == PINNED
    for bad in (
        {}, {"kind": "task"}, {"kind": "sms", "enabled": False},
        {"kind": "task", "enabled": "no"},
        {"kind": "task", "digest_after_minutes": -1},
        {"kind": "task", "digest_after_minutes": 7 * 24 * 60 + 1},
        {"kind": "task", "frequency_cap": 1001},
        {"kind": "task", "frequency_cap": True},
        {"kind": "task", "window_minutes": 0},
        {"kind": "task", "enabled": False, "channel": "sms"},
        {"kind": "task", "enabled": False, "channel_consent": True},
        {"kind": "task", "enabled": False, "user_id": "u2"},
        {"kind": "task", "enabled": False, "expected_enabled": True},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.type.set", bad, NOW)


def test_pinned_execution_and_foreign_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    out = execute_local_tool(
        store, owner, "notification.type.set", PINNED, NOW)["result"]
    assert out["kind"] == "task" and out["enabled"] is False
    assert out["channel"] == "in_app"
    assert out["digest_after_minutes"] == 30
    assert out["frequency_cap"] == 5 and out["window_minutes"] == 120
    assert out["live"] is False and out["external_delivery"] is False
    assert "user_id" not in out and "channel_consent" not in out
    assert owner not in str(out)
    # The other user and the owner's brief control are untouched.
    assert store.get_notification_type_preference(other, "task")["enabled"]
    assert store.get_notification_type_preference(owner, "brief")["enabled"]


def test_bare_stale_replay_noop_fail_closed(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    with pytest.raises(ToolError):  # bare proposal never guesses
        execute_local_tool(store, owner, "notification.type.set",
                           {"kind": "task", "enabled": False}, NOW)
    execute_local_tool(store, owner, "notification.type.set", PINNED, NOW)
    with pytest.raises(ToolError):  # replay: expected state moved
        execute_local_tool(store, owner, "notification.type.set",
                           PINNED, NOW + 1)
    stale = dict(PINNED, enabled=True, digest_after_minutes=0,
                 frequency_cap=0, window_minutes=60)
    with pytest.raises(ToolError):  # stale card vs newer state
        execute_local_tool(store, owner, "notification.type.set",
                           stale, NOW + 2)
    noop = {
        "kind": "brief", "enabled": True, "digest_after_minutes": 0,
        "frequency_cap": 0, "window_minutes": 60,
        "expected_enabled": True, "expected_digest_after_minutes": 0,
        "expected_frequency_cap": 0, "expected_window_minutes": 60,
    }
    with pytest.raises(ToolError):  # no-op
        execute_local_tool(store, owner, "notification.type.set",
                           noop, NOW + 3)


def test_approval_transaction_rollback(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    # Simulate the approval executor: run inside a transaction that is
    # then rolled back; the control must not change.
    with store.lock:
        try:
            execute_local_tool(
                store, owner, "notification.type.set", PINNED, NOW,
                manage_transaction=False)
            raise RuntimeError("rollback")
        except RuntimeError:
            store.db.rollback()
    current = store.get_notification_type_preference(owner, "task")
    assert current["enabled"] is True and current["updated_at"] is None


def test_service_review_pins_and_rejects(tmp_path):
    from rex.service import RexService

    store, owner, _other = _store_with_users(tmp_path)
    service = RexService(store, clock=lambda: NOW, brain=object(),
                         environ={})
    from types import SimpleNamespace

    item, approval = service._review_model_proposal(
        owner,
        SimpleNamespace(tool="notification.type.set",
                        arguments={"kind": "task", "enabled": False}),
        NOW)
    assert item["review"]["approved"] is True
    assert item["requires_approval"] is True
    assert item["arguments"] == {
        "kind": "task", "enabled": False, "digest_after_minutes": 0,
        "frequency_cap": 0, "window_minutes": 60,
        "expected_enabled": True, "expected_digest_after_minutes": 0,
        "expected_frequency_cap": 0, "expected_window_minutes": 60,
    }
    # Review alone changes nothing.
    assert store.get_notification_type_preference(owner, "task")["enabled"]
    for bad_args in (
        {"kind": "task", "enabled": True},  # no-op vs defaults
        dict(PINNED),  # model must not carry expected_*
    ):
        item, approval = service._review_model_proposal(
            owner,
            SimpleNamespace(tool="notification.type.set",
                            arguments=bad_args),
            NOW)
        assert item["review"]["approved"] is False
        assert approval is None
