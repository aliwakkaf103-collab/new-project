"""Synthetic tests for longtask.history.

longtask.history resolves exactly one owned long task (known id or a
unique title/query) in any status and projects the latest bounded
slice of its provenance chronologically -- action/time plus
before/after title/status/current_step/total_steps only, never step
texts, history ids, or user ids. Missing, foreign, or ambiguous
selectors fail closed; a task created before history tracking
honestly returns zero items. It never starts or advances steps.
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


def _snap(status, step, title="بحث السوق"):
    return {"title": title, "status": status,
            "current_step": step, "total_steps": 3,
            "steps": ["سرية"], "user_id": "u1"}


class RecordingStore:
    def __init__(self):
        self.tasks = [
            {"id": "lt1", "user_id": "u1", "title": "بحث السوق",
             "status": "paused", "current_step": 1, "total_steps": 3,
             "steps": ["أ", "ب", "ج"]},
            {"id": "lt2", "user_id": "u1", "title": "بحث المنافسين",
             "status": "completed", "current_step": 2, "total_steps": 2,
             "steps": ["أ", "ب"]},
            {"id": "lt3", "user_id": "u1", "title": "قديم بلا تاريخ",
             "status": "pending", "current_step": 0, "total_steps": 1,
             "steps": ["أ"]},
        ]
        self.history = {
            "lt1": [
                {"id": 1, "user_id": "u1", "long_task_id": "lt1",
                 "action": "created", "before_snapshot": None,
                 "after_snapshot": _snap("pending", 0),
                 "created_at": NOW - 900},
                {"id": 2, "user_id": "u1", "long_task_id": "lt1",
                 "action": "running",
                 "before_snapshot": _snap("pending", 0),
                 "after_snapshot": _snap("running", 0),
                 "created_at": NOW - 800},
                {"id": 3, "user_id": "u1", "long_task_id": "lt1",
                 "action": "step_completed",
                 "before_snapshot": _snap("running", 0),
                 "after_snapshot": _snap("running", 1),
                 "created_at": NOW - 700},
                {"id": 4, "user_id": "u1", "long_task_id": "lt1",
                 "action": "paused",
                 "before_snapshot": _snap("running", 1),
                 "after_snapshot": _snap("paused", 1),
                 "created_at": NOW - 600},
            ],
            "lt2": [],
            "lt3": [],
        }

    def get_long_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((r for r in self.tasks if r["id"] == task_id), None)

    def list_long_tasks(self, user_id):
        return list(self.tasks) if user_id == "u1" else []

    def list_long_task_history(self, user_id, task_id):
        if user_id != "u1" or task_id not in self.history:
            raise ToolError("long task history not found")
        return list(self.history[task_id])


def run(store, args, user="u1", now=NOW):
    return execute_local_tool(
        store, user, "longtask.history", args, now)["result"]


def test_tool_is_read_only_and_catalogued():
    assert "longtask.history" in READ_ONLY_TOOLS
    assert "longtask.history" not in WRITE_TOOLS
    names = {entry["id"] for entry in tool_catalog()}
    assert "longtask.history" in names


def test_history_by_id_projects_bounded_snapshots():
    result = run(RecordingStore(), {"longtask_id": "lt1"})
    assert [i["action"] for i in result["items"]] == [
        "created", "running", "step_completed", "paused"]
    assert result["total"] == 4 and result["truncated"] is False
    assert result["longtask"]["status"] == "paused"
    first = result["items"][0]
    assert first["before"] is None
    assert first["after"] == {"title": "بحث السوق", "status": "pending",
                              "current_step": 0, "total_steps": 3}
    text = repr(result)
    assert "سرية" not in text and "user_id" not in text
    assert "'id': 1" not in text


def test_history_by_title_and_limit_truncates_latest_slice():
    result = run(RecordingStore(), {"title": "بحث السوق", "limit": 2})
    assert [i["action"] for i in result["items"]] == [
        "step_completed", "paused"]
    assert result["total"] == 4 and result["truncated"] is True


def test_history_empty_for_pre_tracking_task_is_honest():
    result = run(RecordingStore(), {"title": "قديم بلا تاريخ"})
    assert result["items"] == [] and result["total"] == 0
    assert result["truncated"] is False


def test_history_missing_foreign_ambiguous_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, {"longtask_id": "nope"})
    with pytest.raises(ToolError):
        run(store, {"longtask_id": "lt1"}, user="u2")
    with pytest.raises(ToolError):
        run(store, {"query": "بحث"})  # matches two tasks


def test_normalize_rejects_extra_and_bad_arguments():
    tool, args = normalize_tool_call(
        "longtask.history", {"title": "بحث السوق"}, NOW)
    assert tool == "longtask.history"
    assert args == {"title": "بحث السوق", "limit": 20}
    for bad in ({"title": "x", "history_id": 3},
                {"title": "x", "user_id": "u2"},
                {"title": "x", "longtask_id": "lt1"},
                {"limit": 5},
                {"title": "x", "limit": 0},
                {"title": "x", "limit": 21},
                {"title": "x", "limit": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.history", bad, NOW)
