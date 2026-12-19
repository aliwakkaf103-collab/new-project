"""Synthetic tests for memory.review (needs-review queue, read-only)."""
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


class RecordingStore:
    def __init__(self, total=2):
        self.calls = []
        self.approvals = []
        self.total = total

    def memory_review_queue(self, user_id, limit=20):
        self.calls.append((user_id, limit))
        rows = [
            {"id": "d1", "user_id": "u1", "memory_key": "city",
             "reference_id": "t-secret", "kind": "task",
             "title": "مهمة " + "ط" * 300, "status": "needs_review",
             "created_at": NOW - 100, "updated_at": NOW - 50},
            {"id": "d2", "user_id": "u1", "memory_key": "drink",
             "reference_id": "n-secret", "kind": "notification",
             "title": "تذكير", "status": "needs_review",
             "created_at": NOW - 90, "updated_at": NOW - 40},
        ]
        return {"total": self.total, "items": rows[:limit]}

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def test_catalogued_read_only_everywhere():
    assert "memory.review" in READ_ONLY_TOOLS
    assert "memory.review" not in WRITE_TOOLS
    assert "memory.review" in BRAIN_READ_TOOLS
    assert "memory.review" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["memory.review"] == "read"


def test_limit_only_bounded():
    assert normalize_tool_call("memory.review", {}, NOW) == (
        "memory.review", {"limit": 20})
    assert normalize_tool_call("memory.review", {"limit": 50}, NOW)[1] == {
        "limit": 50}
    for bad in ({"limit": 0}, {"limit": 51}, {"limit": True},
                {"limit": 2.5}, {"user_id": "u2"}, {"key": "city"},
                {"resolve": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("memory.review", bad, NOW)


def test_projection_no_ids_no_approval():
    store = RecordingStore()
    res = execute_local_tool(store, "u1", "memory.review",
                             {"limit": 1}, NOW)["result"]
    assert store.calls == [("u1", 1)]
    assert store.approvals == []
    assert res["total"] == 2 and res["truncated"] is True
    assert len(res["items"]) == 1
    item = res["items"][0]
    assert item["key"] == "city" and item["kind"] == "task"
    assert item["status"] == "needs_review"
    assert len(item["title"]) == 200 and item["title_truncated"] is True
    assert res["live"] is False and res["external_delivery"] is False
    assert res["citation_scope"] == "owner_only"
    blob = repr(res)
    for leaked in ("d1", "t-secret", "reference_id", "u1"):
        assert leaked not in blob


def test_empty_queue_honest():
    store = RecordingStore(total=0)
    store.memory_review_queue = lambda user_id, limit=20: {
        "total": 0, "items": []}
    res = execute_local_tool(store, "u1", "memory.review", {}, NOW)["result"]
    assert res["total"] == 0 and res["items"] == []
    assert res["truncated"] is False
