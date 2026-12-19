"""Synthetic tests for read-only approval.list / longtask.list.

No network and no real keys. «شو ناطر موافقتي» / «شو عم تشتغل عليه» had
no local executor, so such model proposals were rejected in local
review. Covers fail-closed arguments, owner-scoped bounded projections
(no approval payload/hash, no long-task step text), effective expiry
(a stale pending card is expired, never actionable), status/query
filtering, truncation, and service review as read_only with no card.
The model can list approvals but can never approve or reject.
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
            {"id": "a1", "action": "task.create", "status": "pending",
             "created_at": NOW - 60, "expires_at": NOW + 600,
             "user_id": "u1", "payload": {"title": "سرّي"},
             "payload_hash": "deadbeef"},
            {"id": "a2", "action": "goal.create", "status": "pending",
             "created_at": NOW - 3600, "expires_at": NOW - 10,
             "user_id": "u1", "payload": {"title": "قديم"},
             "payload_hash": "cafe"},
            {"id": "a3", "action": "memory.forget", "status": "used",
             "created_at": NOW - 7200, "expires_at": NOW - 6000,
             "user_id": "u1", "payload": {}, "payload_hash": "beef"},
            {"id": "a4", "action": "task.create", "status": "pending",
             "created_at": NOW, "expires_at": NOW + 600,
             "user_id": "u2", "payload": {}, "payload_hash": "f00d"},
        ]
        self.long_tasks = [
            {"id": "l1", "title": "بحث السوق", "status": "running",
             "current_step": 2, "total_steps": 5, "progress": 0.4,
             "updated_at": NOW - 30, "user_id": "u1",
             "steps": ["خطوة سرية"]},
            {"id": "l2", "title": "تلخيص ملفات", "status": "completed",
             "current_step": 3, "total_steps": 3, "progress": 1.0,
             "updated_at": NOW - 900, "user_id": "u1", "steps": ["x"]},
            {"id": "l3", "title": "شغل غيري", "status": "running",
             "current_step": 1, "total_steps": 2, "progress": 0.5,
             "updated_at": NOW, "user_id": "u2", "steps": ["y"]},
        ]
        self.seen_users = []

    def list_approvals(self, user_id):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.approvals if r["user_id"] == user_id]

    def list_long_tasks(self, user_id):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.long_tasks if r["user_id"] == user_id]


def test_list_tools_in_catalog_not_write():
    for tool in ("approval.list", "longtask.list"):
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS
        entry = {i["id"]: i for i in tool_catalog()}[tool]
        assert entry["kind"] == "read"
        assert entry["live"] is False and entry["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("approval.list", {}, {"status": "pending", "query": None, "limit": 20}),
    ("approval.list", {"status": "all", "limit": 5},
     {"status": "all", "query": None, "limit": 5}),
    ("approval.list", {"status": "rejected"},
     {"status": "rejected", "query": None, "limit": 20}),
    ("longtask.list", {}, {"status": "all", "query": None, "limit": 20}),
    ("longtask.list", {"status": "running", "query": "بحث"},
     {"status": "running", "query": "بحث", "limit": 20}),
])
def test_normalize_defaults(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("approval.list", {"user_id": "u2"}),
    ("approval.list", {"status": "running"}),
    ("approval.list", {"approve": True}),
    ("approval.list", {"limit": 0}),
    ("approval.list", {"limit": True}),
    ("longtask.list", {"user_id": "u2"}),
    ("longtask.list", {"status": "active"}),
    ("longtask.list", {"steps": True}),
    ("longtask.list", {"limit": 51}),
    ("longtask.list", "nope"),
])
def test_normalize_fails_closed(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_approval_list_pending_excludes_expired_and_payload():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "approval.list", {}, NOW)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert [i["id"] for i in result["items"]] == ["a1"]
    assert result["total"] == 1 and result["truncated"] is False
    assert set(result["items"][0]) == {
        "id", "action", "status", "created_at", "expires_at"}
    assert "سرّي" not in str(result) and "deadbeef" not in str(result)
    assert store.seen_users == ["u1"]


def test_approval_list_all_shows_effective_expired():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "approval.list", {"status": "all"}, NOW)["result"]
    assert [(i["id"], i["status"]) for i in result["items"]] == [
        ("a1", "pending"), ("a2", "expired"), ("a3", "used")]
    result = execute_local_tool(
        store, "u1", "approval.list",
        {"status": "expired"}, NOW)["result"]
    assert [i["id"] for i in result["items"]] == ["a2"]
    result = execute_local_tool(
        store, "u1", "approval.list",
        {"status": "all", "query": "goal", "limit": 1}, NOW)["result"]
    assert [i["id"] for i in result["items"]] == ["a2"]


def test_longtask_list_owner_scoped_no_steps():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.list", {}, NOW)["result"]
    assert [i["id"] for i in result["items"]] == ["l1", "l2"]
    assert result["total"] == 2 and result["truncated"] is False
    for item in result["items"]:
        assert set(item) == {"id", "title", "status", "current_step",
                             "total_steps", "progress", "updated_at"}
    assert "خطوة سرية" not in str(result)
    assert store.seen_users == ["u1"]


def test_longtask_list_status_query_truncation():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.list", {"status": "running"}, NOW)["result"]
    assert [i["id"] for i in result["items"]] == ["l1"]
    result = execute_local_tool(
        store, "u1", "longtask.list", {"limit": 1}, NOW)["result"]
    assert result["total"] == 2 and result["truncated"] is True
    assert len(result["items"]) == 1


def test_service_review_read_only_no_approval():
    from rex.service import RexService

    class Proposal:
        def __init__(self, tool, arguments):
            self.tool = tool
            self.arguments = arguments
            self.reason_ar = "عرض"
            self.requires_approval = True  # model flag must be ignored

    class Store(RecordingStore):
        def create_approval(self, *a, **k):
            raise AssertionError("read tool must not create approval")

    service = RexService.__new__(RexService)
    service.store = Store()
    for tool in ("approval.list", "longtask.list"):
        item, card = service._review_model_proposal(
            "u1", Proposal(tool, {}), NOW)
        assert item["status"] == "read_only"
        assert item["requires_approval"] is False
        assert card is None
