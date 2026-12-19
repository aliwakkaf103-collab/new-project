"""Synthetic tests for notification.unread (approval-gated)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import StoreError
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_read_notification,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.rows = {
            "n1": {"id": "n1", "title": "دواء الصبح", "status": "read",
                   "due_at": NOW - 60, "snoozed_until": None,
                   "read_at": NOW - 30, "original_due_at": NOW - 60},
            "n2": {"id": "n2", "title": "دواء المسا", "status": "unread",
                   "due_at": NOW - 30, "snoozed_until": None,
                   "read_at": None, "original_due_at": NOW - 30},
            "n3": {"id": "n3", "title": "اجتماع", "status": "snoozed",
                   "due_at": NOW + 900, "snoozed_until": NOW + 900,
                   "read_at": None, "original_due_at": NOW - 90},
        }
        self.marked_unread = []

    def get_notification(self, user_id, notification_id):
        row = self.rows.get(notification_id)
        return dict(row) if row else None

    def list_notifications(self, user_id):
        return [dict(row) for row in self.rows.values()]

    def mark_notification_unread(self, user_id, notification_id, now=None,
                                 _manage_transaction=True):
        row = self.rows[notification_id]
        if row["status"] != "read":
            raise StoreError("notification is not read")
        self.marked_unread.append((user_id, notification_id,
                                   _manage_transaction))
        row.update(status="unread", read_at=None)
        return dict(row)


def test_catalogued_write_everywhere():
    assert "notification.unread" in WRITE_TOOLS
    assert "notification.unread" not in READ_ONLY_TOOLS
    assert "notification.unread" in BRAIN_WRITE_TOOLS
    assert "notification.unread" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["notification.unread"] == "write"


def test_selector_form_strict():
    for good in ({"notification_id": "n1"}, {"title": "دواء الصبح"},
                 {"query": "دواء"}):
        assert normalize_tool_call(
            "notification.unread", good, NOW)[1] == good
    for bad in ({}, {"minutes": 5}, {"notification_id": "n1",
                "title": "دواء"}, {"user_id": "u2"},
                {"notification_id": ""}, {"title": "  "},
                {"force": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.unread", bad, NOW)


def test_resolver_only_read():
    store = RecordingStore()
    row = resolve_read_notification(store, "u1", {"title": "دواء الصبح"})
    assert row["id"] == "n1"
    for selector in ({"notification_id": "n2"}, {"notification_id": "n3"},
                     {"notification_id": "missing"}, {"title": "دواء المسا"},
                     {"title": "ما في"}):
        with pytest.raises(ToolError):
            resolve_read_notification(store, "u1", selector)


def test_execute_returns_unread_due_unchanged():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "notification.unread",
        {"notification_id": "n1"}, NOW, manage_transaction=False)
    inner = result["result"]
    assert inner["status"] == "unread"
    assert inner["due_at"] == NOW - 60
    assert store.rows["n1"]["read_at"] is None
    assert store.marked_unread == [("u1", "n1", False)]


def test_execute_stale_fails_closed():
    store = RecordingStore()
    store.rows["n1"]["status"] = "unread"  # already unread after card
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "notification.unread",
                           {"notification_id": "n1"}, NOW)
    assert store.marked_unread == []


def test_ambiguous_title_fails_closed():
    store = RecordingStore()
    store.rows["n4"] = {"id": "n4", "title": "دواء الصبح",
                        "status": "read", "due_at": NOW - 300,
                        "snoozed_until": None, "read_at": NOW - 10,
                        "original_due_at": NOW - 300}
    with pytest.raises(ToolError):
        resolve_read_notification(store, "u1", {"title": "دواء الصبح"})
