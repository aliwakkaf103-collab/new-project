"""Synthetic tests: notification.preferences surfaces per-type controls.

Per-type notification controls (task/brief enabled, digest delay,
frequency cap/window) lived in the store but were invisible from
chat, so "are task notifications on?" could not be answered. The
existing read-only tool now projects them (stored user_id /
channel_consent internals withheld) without a new catalog entry.
No network, no real keys, nobody contacted.
"""
import pytest

from rex.tools import (
    READ_ONLY_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "notif-types.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _read(store, user):
    return execute_local_tool(
        store, user, "notification.preferences", {}, NOW)["result"]


def test_catalog_unchanged_read_only():
    assert "notification.preferences" in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["notification.preferences"]
    assert entry["kind"] == "read"
    assert entry["live"] is False and entry["external_action"] is False
    assert len(tool_catalog()) == 107


def test_prompt_routes_per_type_questions():
    from rex import model_brain

    assert "notification.preferences" in model_brain.READ_TOOLS
    assert "إشعارات المهام شغالة؟" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_still_takes_no_arguments():
    tool, args = normalize_tool_call("notification.preferences", {}, NOW)
    assert tool == "notification.preferences" and args == {}
    for bad in ({"kind": "task"}, {"user_id": "u2"}, {"enabled": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.preferences", bad, NOW)


def test_defaults_projected_without_internals(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    out = _read(store, owner)
    assert [t["kind"] for t in out["types"]] == ["task", "brief"]
    for row in out["types"]:
        assert row["enabled"] is True and row["channel"] == "in_app"
        assert row["digest_after_minutes"] == 0
        assert row["frequency_cap"] == 0 and row["window_minutes"] == 60
        assert row["updated_at"] is None
        assert "user_id" not in row and "channel_consent" not in row
    assert out["live"] is False and out["external_delivery"] is False


def test_stored_controls_and_foreign_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    store.update_notification_type_preference(
        owner, "task", False, digest_after_minutes=30,
        frequency_cap=5, window_minutes=120, now=NOW)
    store.update_notification_type_preference(
        other, "brief", False, now=NOW)
    out = _read(store, owner)
    by_kind = {t["kind"]: t for t in out["types"]}
    assert by_kind["task"]["enabled"] is False
    assert by_kind["task"]["digest_after_minutes"] == 30
    assert by_kind["task"]["frequency_cap"] == 5
    assert by_kind["task"]["window_minutes"] == 120
    assert by_kind["task"]["updated_at"] == NOW
    # The other user's brief change never leaks into the owner's read.
    assert by_kind["brief"]["enabled"] is True
    assert owner not in str(out) and other not in str(out)


def test_read_does_not_mutate(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    before = store.get_notification_type_preferences(owner)
    _read(store, owner)
    assert store.get_notification_type_preferences(owner) == before
