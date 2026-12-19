"""Synthetic tests for task.update (approval-gated priority/list)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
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
        self.rows = {
            "t1": {"id": "t1", "title": "تقرير الشغل", "status": "pending",
                   "due_at": NOW + 3600, "priority": 0,
                   "list_name": "personal"},
            "t2": {"id": "t2", "title": "شراء خضرة", "status": "done",
                   "due_at": NOW - 3600, "priority": 10,
                   "list_name": "personal"},
        }
        self.updates = []

    def get_task(self, user_id, task_id):
        row = self.rows.get(task_id)
        return dict(row) if row else None

    def list_tasks(self, user_id, now=None):
        return [dict(row) for row in self.rows.values()]

    def update_task(self, user_id, task_id, now=None,
                    _manage_transaction=True, **changes):
        self.updates.append((user_id, task_id, changes,
                             _manage_transaction))
        self.rows[task_id].update(changes)
        return dict(self.rows[task_id])


def test_catalogued_write_everywhere():
    assert "task.update" in WRITE_TOOLS
    assert "task.update" not in READ_ONLY_TOOLS
    assert "task.update" in BRAIN_WRITE_TOOLS
    assert "task.update" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["task.update"] == "write"


def test_argument_form_strict():
    good = normalize_tool_call(
        "task.update", {"title": "تقرير الشغل", "priority": 90}, NOW)[1]
    assert good == {"title": "تقرير الشغل", "priority": 90}
    good = normalize_tool_call(
        "task.update",
        {"task_id": "t1", "list_name": " الشغل ", "priority": -100}, NOW)[1]
    assert good == {"task_id": "t1", "list_name": "الشغل", "priority": -100}
    for bad in ({"task_id": "t1"},  # no field: empty update
                {"priority": 5},  # no selector
                {"task_id": "t1", "priority": 101},
                {"task_id": "t1", "priority": -101},
                {"task_id": "t1", "priority": True},
                {"task_id": "t1", "priority": 1.5},
                {"task_id": "t1", "list_name": "  "},
                {"task_id": "t1", "list_name": "x" * 81},
                {"task_id": "t1", "title": "x", "priority": 5},
                {"task_id": "t1", "due_at": NOW, "priority": 5},
                {"task_id": "t1", "status": "done", "priority": 5},
                {"task_id": "t1", "user_id": "u2", "priority": 5}):
        with pytest.raises(ToolError):
            normalize_tool_call("task.update", bad, NOW)


def test_execute_priority_and_list():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "task.update",
        {"title": "تقرير الشغل", "priority": 90, "list_name": "الشغل"},
        NOW, manage_transaction=False)
    inner = result["result"]
    assert inner["priority"] == 90
    assert inner["list_name"] == "الشغل"
    assert inner["title"] == "تقرير الشغل"
    assert inner["due_at"] == NOW + 3600
    assert store.updates == [("u1", "t1",
                              {"priority": 90, "list_name": "الشغل"}, False)]


def test_execute_partial_field_only():
    store = RecordingStore()
    execute_local_tool(store, "u1", "task.update",
                       {"task_id": "t1", "priority": 50}, NOW)
    assert store.updates[0][2] == {"priority": 50}
    assert store.rows["t1"]["list_name"] == "personal"


def test_execute_noop_fails_closed():
    store = RecordingStore()
    for args in ({"task_id": "t1", "priority": 0},
                 {"task_id": "t1", "list_name": "personal"},
                 {"task_id": "t1", "priority": 0,
                  "list_name": "personal"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "task.update", args, NOW)
    assert store.updates == []


def test_execute_finished_or_missing_fails_closed():
    store = RecordingStore()
    for args in ({"task_id": "t2", "priority": 5},
                 {"title": "شراء خضرة", "priority": 5},
                 {"task_id": "missing", "priority": 5},
                 {"title": "ما في", "priority": 5}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "task.update", args, NOW)
    assert store.updates == []
