"""Synthetic tests for task.history (read-only provenance).

No network and no real keys. The model proposes one owned task
selector plus a bounded limit; execution returns the latest slice
chronologically with title/status/due_at projections only and no
internal ids, and fails closed for missing/foreign/ambiguous tasks.
"""
import pytest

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


def _snap(title, status="pending", due=NOW + 3600):
    return {"id": "t1", "user_id": "u1", "title": title, "status": status,
            "due_at": due, "idempotency_key": "secret-key"}


class RecordingStore:
    def __init__(self):
        self.tasks = [
            {"id": "t1", "title": "دوا الضغط", "status": "done",
             "due_at": NOW + 3600},
            {"id": "t2", "title": "دوا الضغط المسائي", "status": "pending",
             "due_at": NOW + 7200},
        ]
        self.history = {("u1", "t1"): [
            {"id": 1, "action": "created", "created_at": NOW - 300,
             "undone_at": None, "before_snapshot": None,
             "after_snapshot": _snap("دوا الضغط")},
            {"id": 2, "action": "rescheduled", "created_at": NOW - 200,
             "undone_at": None, "before_snapshot": _snap("دوا الضغط"),
             "after_snapshot": _snap("دوا الضغط", due=NOW + 7200)},
            {"id": 3, "action": "updated", "created_at": NOW - 100,
             "undone_at": NOW - 50,
             "before_snapshot": _snap("دوا الضغط", due=NOW + 7200),
             "after_snapshot": _snap("x" * 900, "done", NOW + 7200)},
        ]}

    def get_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((t for t in self.tasks if t["id"] == task_id), None)

    def list_tasks(self, user_id):
        return list(self.tasks) if user_id == "u1" else []

    def list_task_history(self, user_id, task_id):
        rows = self.history.get((user_id, task_id))
        if not rows:
            raise StoreError("task history not found")
        return rows


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["task.history"] == "read"
    assert "task.history" in READ_ONLY_TOOLS
    assert "task.history" not in WRITE_TOOLS


def test_normalize_selector_and_limit():
    assert normalize_tool_call(
        "task.history", {"title": "دوا الضغط"}, NOW)[1] == {
        "title": "دوا الضغط", "limit": 20}
    assert normalize_tool_call(
        "task.history", {"task_id": "t1", "limit": 5}, NOW)[1] == {
        "task_id": "t1", "limit": 5}


@pytest.mark.parametrize("args", [
    {}, {"limit": 5}, {"task_id": "t1", "title": "x"},
    {"task_id": "t1", "history_id": 3}, {"task_id": "t1", "user_id": "u2"},
    {"task_id": "t1", "limit": 0}, {"task_id": "t1", "limit": 21},
    {"task_id": "t1", "limit": True}, {"title": ""},
])
def test_normalize_rejects(args):
    with pytest.raises(ToolError):
        normalize_tool_call("task.history", args, NOW)


def test_execute_by_title_any_status_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "task.history", {"title": "دوا الضغط"}, NOW)["result"]
    assert result["task"]["id"] == "t1"
    assert result["task"]["status"] == "done"
    assert [i["action"] for i in result["items"]] == [
        "created", "rescheduled", "updated"]
    assert result["items"][0]["before"] is None
    assert result["items"][1]["after"]["due_at"] == NOW + 7200
    assert len(result["items"][2]["after"]["title"]) == 500
    assert result["total"] == 3 and result["truncated"] is False
    assert "secret-key" not in str(result)
    assert "idempotency" not in str(result)


def test_execute_limit_latest_slice():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "task.history", {"task_id": "t1", "limit": 2}, NOW)["result"]
    assert [i["action"] for i in result["items"]] == [
        "rescheduled", "updated"]
    assert result["truncated"] is True


def test_execute_ambiguous_and_missing_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "task.history", {"query": "دوا"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "task.history", {"task_id": "nope"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u2", "task.history", {"task_id": "t1"}, NOW)


def test_execute_no_history_fails_closed():
    store = RecordingStore()
    with pytest.raises(StoreError):
        execute_local_tool(
            store, "u1", "task.history", {"task_id": "t2"}, NOW)
