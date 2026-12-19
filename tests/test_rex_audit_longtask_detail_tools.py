"""Synthetic tests for longtask.detail + audit.list (read-only).

No network and no real keys. longtask.detail resolves one owned long
task in any status and projects bounded steps with per-step state;
audit.list projects event name + time only (no hashes/raw data) with
chain_ok from verification. Both fail closed / owner-scoped.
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
        self.long_tasks = [
            {"id": "lt1", "title": "خطة الإطلاق", "status": "running",
             "steps": ["جمع", "مراجعة", "نشر"], "current_step": 1,
             "total_steps": 3, "progress": 1 / 3,
             "created_at": NOW - 100, "updated_at": NOW - 10},
            {"id": "lt2", "title": "خطة الإطلاق التجريبي", "status": "completed",
             "steps": ["واحدة"], "current_step": 1, "total_steps": 1,
             "progress": 1.0, "created_at": NOW - 200,
             "updated_at": NOW - 50},
        ]
        self.audit = [
            {"id": i, "event": f"task.event{i}", "created_at": NOW - 100 + i,
             "data": {"secret": "raw"}, "hash": "h" * 64,
             "prev_hash": "p" * 64}
            for i in range(5)
        ] + [{"id": 9, "event": "goal.created", "created_at": NOW - 1,
              "data": {}, "hash": "h" * 64, "prev_hash": "p" * 64}]
        self.chain = True

    def get_long_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((r for r in self.long_tasks if r["id"] == task_id), None)

    def list_long_tasks(self, user_id):
        return list(self.long_tasks) if user_id == "u1" else []

    def list_audit(self, user_id):
        return list(self.audit) if user_id == "u1" else []

    def verify_audit(self, user_id):
        return self.chain and user_id == "u1"


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    for tool in ("longtask.detail", "audit.list"):
        assert kinds[tool] == "read"
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS


def test_detail_normalize_and_execute_by_title():
    assert normalize_tool_call(
        "longtask.detail", {"title": "خطة الإطلاق"}, NOW)[1] == {
        "title": "خطة الإطلاق"}
    result = execute_local_tool(
        RecordingStore(), "u1", "longtask.detail",
        {"title": "خطة الإطلاق"}, NOW)["result"]
    assert result["status"] == "running"
    assert [s["state"] for s in result["steps"]] == [
        "done", "current", "pending"]
    assert result["citation_scope"] == "owner_only"


def test_detail_completed_has_no_current_step():
    result = execute_local_tool(
        RecordingStore(), "u1", "longtask.detail",
        {"longtask_id": "lt2"}, NOW)["result"]
    assert [s["state"] for s in result["steps"]] == ["done"]


@pytest.mark.parametrize("args", [
    {}, {"longtask_id": "lt1", "title": "x"}, {"user_id": "u2"},
    {"title": ""}, {"query": "x", "limit": 5},
])
def test_detail_rejects_bad_arguments(args):
    with pytest.raises(ToolError):
        normalize_tool_call("longtask.detail", args, NOW)


def test_detail_foreign_and_ambiguous_fail_closed():
    with pytest.raises(ToolError):
        execute_local_tool(RecordingStore(), "u2", "longtask.detail",
                           {"longtask_id": "lt1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(RecordingStore(), "u1", "longtask.detail",
                           {"query": "خطة"}, NOW)


def test_audit_normalize_defaults_and_bounds():
    assert normalize_tool_call("audit.list", {}, NOW)[1] == {
        "query": None, "limit": 20}
    assert normalize_tool_call(
        "audit.list", {"query": "goal", "limit": 50}, NOW)[1] == {
        "query": "goal", "limit": 50}


@pytest.mark.parametrize("args", [
    {"limit": 0}, {"limit": 51}, {"limit": True}, {"user_id": "u2"},
    {"query": ""}, {"status": "all"},
])
def test_audit_rejects_bad_arguments(args):
    with pytest.raises(ToolError):
        normalize_tool_call("audit.list", args, NOW)


def test_audit_latest_slice_projection_only():
    result = execute_local_tool(
        RecordingStore(), "u1", "audit.list", {"limit": 2}, NOW)["result"]
    assert result["total"] == 6
    assert result["truncated"] is True
    assert result["chain_ok"] is True
    assert [i["event"] for i in result["items"]] == [
        "task.event4", "goal.created"]
    for item in result["items"]:
        assert set(item) == {"event", "created_at"}


def test_audit_query_filter_and_broken_chain_reported():
    store = RecordingStore()
    store.chain = False
    result = execute_local_tool(
        store, "u1", "audit.list", {"query": "goal"}, NOW)["result"]
    assert result["total"] == 1
    assert result["chain_ok"] is False


def test_audit_foreign_user_empty():
    result = execute_local_tool(
        RecordingStore(), "u2", "audit.list", {}, NOW)["result"]
    assert result["items"] == []
    assert result["total"] == 0
