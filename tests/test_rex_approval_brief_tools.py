"""Synthetic tests for approval.detail + brief.outbox.

approval.detail resolves exactly one owned approval (known id or a
unique action query) in any status and projects effective status plus
a bounded, truncated scalar argument summary -- pinned ids,
idempotency/history/occurrence keys, secret-shaped fields, and the
payload hash never leave; it never approves, rejects, or executes.
brief.outbox projects the local delivery ledger (status/due/created/
claimed) bounded, with no ids and no brief content, and never claims
or sends. Missing, foreign, or ambiguous selectors fail closed.
"""
import pytest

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
        self.approvals = [
            {"id": "a1", "user_id": "u1", "action": "task.create",
             "payload": {"title": "دواء " * 100, "due_at": NOW + 3600,
                         "task_id": "t9", "idempotency_key": "idem-1",
                         "history_id": 7, "occurrence_key": "occ-1",
                         "api_token": "SECRET", "steps": ["x", "y"],
                         "recurrence": {"kind": "daily"}},
             "payload_hash": "deadbeef", "status": "pending",
             "created_at": NOW - 60, "expires_at": NOW + 840,
             "used_at": None},
            {"id": "a2", "user_id": "u1", "action": "task.complete",
             "payload": {"task_id": "t1"}, "payload_hash": "cafe",
             "status": "pending", "created_at": NOW - 5000,
             "expires_at": NOW - 4100, "used_at": None},
            {"id": "a3", "user_id": "u1", "action": "goal.create",
             "payload": {"title": "إنجليزي"}, "payload_hash": "beef",
             "status": "used", "created_at": NOW - 9000,
             "expires_at": NOW - 8100, "used_at": NOW - 8000},
        ]
        self.outbox = [
            {"id": "b2", "user_id": "u1", "status": "pending",
             "due_at": NOW + 3600, "created_at": NOW - 10,
             "claimed_at": None},
            {"id": "b1", "user_id": "u1", "status": "claimed",
             "due_at": NOW - 3600, "created_at": NOW - 3700,
             "claimed_at": NOW - 3500},
        ]

    def get_approval(self, user_id, approval_id):
        if user_id != "u1":
            return None
        return next((r for r in self.approvals
                     if r["id"] == approval_id), None)

    def list_approvals(self, user_id):
        return list(self.approvals) if user_id == "u1" else []

    def list_brief_outbox(self, user_id, limit=50):
        return list(self.outbox[:limit]) if user_id == "u1" else []


def run(store, tool, args, user="u1", now=NOW):
    return execute_local_tool(store, user, tool, args, now)["result"]


def test_tools_are_read_only_and_catalogued():
    for tool in ("approval.detail", "brief.outbox"):
        assert tool in READ_ONLY_TOOLS and tool not in WRITE_TOOLS
    names = {entry["id"] for entry in tool_catalog()}
    assert {"approval.detail", "brief.outbox"} <= names


def test_approval_detail_by_id_bounded_summary():
    result = run(RecordingStore(), "approval.detail",
                 {"approval_id": "a1"})
    assert result["action"] == "task.create"
    assert result["status"] == "pending" and result["actionable"] is True
    args = result["arguments"]
    assert len(args["title"]) == 200
    assert args["due_at"] == NOW + 3600
    assert args["steps"] == {"items": 2}
    assert args["recurrence"] == {"fields": 1}
    for hidden in ("task_id", "idempotency_key", "history_id",
                   "occurrence_key", "api_token"):
        assert hidden not in args
    assert "payload_hash" not in result and "payload" not in result
    assert "user_id" not in result


def test_approval_detail_expired_pending_not_actionable():
    result = run(RecordingStore(), "approval.detail",
                 {"approval_id": "a2"})
    assert result["status"] == "expired"
    assert result["actionable"] is False


def test_approval_detail_used_status_and_query_resolution():
    result = run(RecordingStore(), "approval.detail",
                 {"query": "goal.create"})
    assert result["id"] == "a3" and result["status"] == "used"
    assert result["used_at"] == NOW - 8000
    assert result["actionable"] is False


def test_approval_detail_ambiguous_and_missing_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, "approval.detail", {"query": "task"})
    with pytest.raises(ToolError):
        run(store, "approval.detail", {"approval_id": "nope"})
    with pytest.raises(ToolError):
        run(store, "approval.detail", {"query": "memory"})


def test_approval_detail_foreign_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, "approval.detail", {"approval_id": "a1"}, user="u2")
    with pytest.raises(ToolError):
        run(store, "approval.detail", {"query": "goal"}, user="u2")


def test_approval_detail_argument_validation():
    for bad in ({}, {"approval_id": "a1", "query": "task"},
                {"title": "x"}, {"approval_id": ""},
                {"query": "x", "user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("approval.detail", bad, NOW)


def test_brief_outbox_projection_and_filter():
    store = RecordingStore()
    result = run(store, "brief.outbox", {})
    assert result["total"] == 2 and result["truncated"] is False
    assert result["delivery"] == "local_outbox"
    assert result["external_delivery"] is False
    assert result["items"][0]["status"] == "pending"
    assert all("id" not in item and "user_id" not in item
               for item in result["items"])
    claimed = run(store, "brief.outbox", {"status": "claimed"})
    assert claimed["total"] == 1
    assert claimed["items"][0]["claimed_at"] == NOW - 3500
    limited = run(store, "brief.outbox", {"limit": 1})
    assert len(limited["items"]) == 1 and limited["truncated"] is True


def test_brief_outbox_foreign_empty_and_validation():
    store = RecordingStore()
    assert run(store, "brief.outbox", {}, user="u2")["total"] == 0
    for bad in ({"status": "sent"}, {"limit": 0}, {"limit": 51},
                {"limit": True}, {"query": "x"}):
        with pytest.raises(ToolError):
            normalize_tool_call("brief.outbox", bad, NOW)
