"""Synthetic tests for notification.read_all (approval-gated)."""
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
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self, unread=3):
        self.unread = unread
        self.marked = []

    def count_unread_notifications(self, user_id):
        return self.unread

    def mark_all_notifications_read(self, user_id, now=None, *,
                                    expected_count=None,
                                    _manage_transaction=True):
        if expected_count is not None and expected_count != self.unread:
            raise StoreError("notifications changed since approval")
        self.marked.append((user_id, expected_count,
                            _manage_transaction))
        marked, self.unread = self.unread, 0
        return marked


def test_catalogued_write_everywhere():
    assert "notification.read_all" in WRITE_TOOLS
    assert "notification.read_all" not in READ_ONLY_TOOLS
    assert "notification.read_all" in BRAIN_WRITE_TOOLS
    assert "notification.read_all" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["notification.read_all"] == "write"


def test_proposal_form_strict():
    assert normalize_tool_call(
        "notification.read_all", {}, NOW)[1] == {}
    pinned = {"expected_count": 3}
    assert normalize_tool_call(
        "notification.read_all", pinned, NOW)[1] == pinned
    for bad in ({"expected_count": 0}, {"expected_count": -1},
                {"expected_count": True}, {"expected_count": 1.5},
                {"expected_count": "3"}, {"expected_count": 100001},
                {"user_id": "u2"}, {"status": "unread"},
                {"expected_count": 3, "force": True},
                {"include_snoozed": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.read_all", bad, NOW)


def test_bare_proposal_never_executes():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "notification.read_all", {}, NOW)
    assert store.marked == [] and store.unread == 3


def test_pinned_mark_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "notification.read_all",
        {"expected_count": 3}, NOW)["result"]
    assert result == {"marked_read": 3, "unread_remaining": 0,
                      "live": False, "external_delivery": False}
    assert store.marked == [("u1", 3, True)]
    assert store.unread == 0


def test_stale_count_fails_closed():
    store = RecordingStore(unread=4)  # one arrived after the card
    with pytest.raises(StoreError):
        execute_local_tool(store, "u1", "notification.read_all",
                           {"expected_count": 3}, NOW)
    assert store.marked == [] and store.unread == 4


def test_shrunk_count_fails_closed():
    store = RecordingStore(unread=2)  # one was read after the card
    with pytest.raises(StoreError):
        execute_local_tool(store, "u1", "notification.read_all",
                           {"expected_count": 3}, NOW)
    assert store.marked == [] and store.unread == 2
