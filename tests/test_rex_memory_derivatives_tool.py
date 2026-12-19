"""Synthetic tests for memory.derivatives.

memory.derivatives reads what is linked to one owned memory by exact
key (linked tasks/notifications/brief registrations as kind/title/
status), bounded, with an optional include_inactive flag.  It fails
closed for missing/foreign keys and never invalidates or deletes.
"""
import pytest

from rex.model_brain import READ_TOOLS as BRAIN_READ_TOOLS
from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.service import RexService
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
    def __init__(self):
        self.memories = [
            {"memory_key": "favorite_drink", "value": "شاي",
             "user_id": "u1"},
            {"memory_key": "city", "value": "دمشق", "user_id": "u1"},
        ]
        self.derivatives = [
            {"id": "d1", "user_id": "u1", "memory_key": "favorite_drink",
             "kind": "task", "reference_id": "t1",
             "title": "اشتري شاي", "status": "active",
             "created_at": NOW - 100, "updated_at": NOW - 50},
            {"id": "d2", "user_id": "u1", "memory_key": "favorite_drink",
             "kind": "notification", "reference_id": "n1",
             "title": "تذكير الشاي", "status": "needs_review",
             "created_at": NOW - 90, "updated_at": NOW - 40},
            {"id": "d3", "user_id": "u1", "memory_key": "favorite_drink",
             "kind": "brief", "reference_id": "b1",
             "title": "موجز قديم", "status": "invalidated",
             "created_at": NOW - 80, "updated_at": NOW - 30},
        ]
        self.approvals = []

    def list_memories(self, user_id, query=None):
        if user_id != "u1":
            return []
        rows = list(self.memories)
        if query:
            rows = [r for r in rows if query in r["memory_key"]
                    or query in r["value"]]
        return rows

    def memory_derivatives(self, user_id, key, include_inactive=False):
        rows = [r for r in self.derivatives
                if r["user_id"] == user_id and r["memory_key"] == key]
        if not include_inactive:
            rows = [r for r in rows
                    if r["status"] in ("active", "needs_review")]
        return rows

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def run(store, args, user="u1"):
    return execute_local_tool(
        store, user, "memory.derivatives", args, NOW)["result"]


def test_tool_is_read_only_and_catalogued_everywhere():
    assert "memory.derivatives" in READ_ONLY_TOOLS
    assert "memory.derivatives" not in WRITE_TOOLS
    assert "memory.derivatives" in BRAIN_READ_TOOLS
    assert "memory.derivatives" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog()
             if t["id"] == "memory.derivatives"]
    assert len(entry) == 1 and entry[0]["kind"] == "read"
    assert entry[0]["live"] is False
    assert entry[0]["external_action"] is False


def test_defaults_active_and_needs_review_only():
    result = run(RecordingStore(), {"key": "favorite_drink"})
    assert result["key"] == "favorite_drink"
    assert result["include_inactive"] is False
    assert result["total"] == 2
    assert result["status_counts"] == {"active": 1, "needs_review": 1}
    assert [i["kind"] for i in result["items"]] == ["task", "notification"]
    assert result["truncated"] is False
    assert result["citation_scope"] == "owner_only"


def test_include_inactive_shows_invalidated():
    result = run(RecordingStore(),
                 {"key": "favorite_drink", "include_inactive": True})
    assert result["total"] == 3
    assert result["status_counts"]["invalidated"] == 1


def test_no_internal_ids_in_projection():
    result = run(RecordingStore(),
                 {"key": "favorite_drink", "include_inactive": True})
    for item in result["items"]:
        assert set(item) == {"kind", "title", "title_truncated",
                             "status", "created_at", "updated_at"}


def test_empty_links_is_honest_zero_not_error():
    result = run(RecordingStore(), {"key": "city"})
    assert result["total"] == 0 and result["items"] == []
    assert result["status_counts"] == {}


def test_missing_and_foreign_key_fail_closed():
    with pytest.raises(ToolError):
        run(RecordingStore(), {"key": "nope"})
    with pytest.raises(ToolError):
        run(RecordingStore(), {"key": "favorite_drink"}, user="u2")


def test_limit_bounds_and_truncation():
    store = RecordingStore()
    result = run(store, {"key": "favorite_drink", "limit": 1,
                         "include_inactive": True})
    assert len(result["items"]) == 1
    assert result["total"] == 3 and result["truncated"] is True
    for bad in (0, 51, True, "2"):
        with pytest.raises(ToolError):
            normalize_tool_call(
                "memory.derivatives",
                {"key": "favorite_drink", "limit": bad}, NOW)


def test_argument_shape_is_strict():
    for bad in ({}, {"key": "favorite_drink", "user_id": "u2"},
                {"key": "favorite_drink", "reference_id": "t1"},
                {"key": "favorite_drink", "include_inactive": "yes"},
                {"key": "favorite_drink", "include_inactive": 1},
                {"key": ""}, {"key": "x" * 121}):
        with pytest.raises(ToolError):
            normalize_tool_call("memory.derivatives", bad, NOW)
    tool, args = normalize_tool_call(
        "memory.derivatives", {"key": "favorite_drink"}, NOW)
    assert tool == "memory.derivatives"
    assert args == {"key": "favorite_drink", "limit": 20,
                    "include_inactive": False}


def test_long_title_truncated():
    store = RecordingStore()
    store.derivatives[0]["title"] = "ط" * 250
    result = run(store, {"key": "favorite_drink"})
    assert len(result["items"][0]["title"]) == 200
    assert result["items"][0]["title_truncated"] is True
    assert result["items"][1]["title_truncated"] is False


def test_read_never_creates_approval():
    store = RecordingStore()
    run(store, {"key": "favorite_drink", "include_inactive": True})
    assert store.approvals == []


def test_service_review_passes_read_without_approval():
    store = RecordingStore()
    service = RexService(store, clock=lambda: NOW)

    class Proposal:
        tool = "memory.derivatives"
        arguments = {"key": "favorite_drink"}
        reason_ar = "عرض الروابط"

    item, approval = service._review_model_proposal("u1", Proposal(), NOW)
    assert approval is None
    assert item["requires_approval"] is False
    assert item["status"] != "rejected_local_review"
    assert store.approvals == []
