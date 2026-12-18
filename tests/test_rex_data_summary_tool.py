"""Synthetic tests for data.summary (owner-scoped counts only)."""
import pytest

from rex.model_brain import READ_TOOLS as BRAIN_READ_TOOLS
from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
SUMMARY = {
    "memories": 3,
    "tasks": {"pending": 2, "fired": 1, "done": 4, "cancelled": 0,
              "other": 0, "total": 7},
    "goals": {"active": 1, "completed": 0, "archived": 0,
              "other": 0, "total": 1},
    "files": {"total": 2, "bytes": 1234},
    "notifications": {"unread": 1, "snoozed": 0, "read": 5,
                      "other": 0, "total": 6},
    "long_tasks": {"pending": 1, "running": 0, "paused": 0,
                   "interrupted": 0, "completed": 0, "cancelled": 0,
                   "other": 0, "total": 1},
    "approvals": {"pending": 1, "total": 9},
    "conversation_turns": 0,
    "brief_outbox_pending": 0,
    "audit_events": 42,
    "storage_encrypted": False,
    "audit_chain_ok": True,
}


class RecordingStore:
    def __init__(self):
        self.calls = []
        self.approvals = []

    def data_summary(self, user_id, now=None):
        self.calls.append((user_id, now))
        return dict(SUMMARY)

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def test_catalogued_read_only_everywhere():
    assert "data.summary" in READ_ONLY_TOOLS
    assert "data.summary" not in WRITE_TOOLS
    assert "data.summary" in BRAIN_READ_TOOLS
    assert "data.summary" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["data.summary"] == "read"


def test_no_arguments_only():
    assert normalize_tool_call("data.summary", {}, NOW) == (
        "data.summary", {})
    for bad in ({"user_id": "u2"}, {"limit": 5}, {"export": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("data.summary", bad, NOW)


def test_projection_is_counts_only_no_approval():
    store = RecordingStore()
    result = execute_local_tool(store, "u1", "data.summary", {}, NOW)
    res = result["result"]
    assert store.calls == [("u1", NOW)]
    assert store.approvals == []
    assert res["memories"] == 3 and res["files"]["bytes"] == 1234
    assert res["live"] is False and res["external_delivery"] is False
    assert res["citation_scope"] == "owner_only"
    blob = repr(res)
    for leaked in ("u1", "title", "content", "payload", "hash"):
        assert leaked not in blob
