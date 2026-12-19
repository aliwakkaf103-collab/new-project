"""Synthetic tests for task.repeat (approval-gated recurrence)."""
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
            "t1": {"id": "t1", "title": "دواء الصبح", "status": "pending",
                   "due_at": NOW + 3600, "recurrence": "none",
                   "repeat_minutes": 0},
            "t2": {"id": "t2", "title": "رياضة", "status": "pending",
                   "due_at": NOW + 7200, "recurrence": "daily",
                   "repeat_minutes": 1440},
            "t3": {"id": "t3", "title": "شراء خضرة", "status": "done",
                   "due_at": NOW - 3600, "recurrence": "none",
                   "repeat_minutes": 0},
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
    assert "task.repeat" in WRITE_TOOLS
    assert "task.repeat" not in READ_ONLY_TOOLS
    assert "task.repeat" in BRAIN_WRITE_TOOLS
    assert "task.repeat" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["task.repeat"] == "write"


def test_argument_form_strict():
    good = normalize_tool_call(
        "task.repeat", {"title": "دواء الصبح", "recurrence": "daily"},
        NOW)[1]
    assert good == {"title": "دواء الصبح", "recurrence": "daily",
                    "repeat_minutes": 1440}
    good = normalize_tool_call(
        "task.repeat",
        {"task_id": "t2", "recurrence": "none", "repeat_minutes": 0},
        NOW)[1]
    assert good == {"task_id": "t2", "recurrence": "none",
                    "repeat_minutes": 0}
    good = normalize_tool_call(
        "task.repeat",
        {"task_id": "t1", "recurrence": "interval",
         "repeat_minutes": 120}, NOW)[1]
    assert good["repeat_minutes"] == 120
    for bad in ({"task_id": "t1"},  # no recurrence
                {"recurrence": "daily"},  # no selector
                {"task_id": "t1", "recurrence": "monthly"},
                {"task_id": "t1", "recurrence": "daily",
                 "repeat_minutes": 60},  # contradictory pair
                {"task_id": "t1", "recurrence": "none",
                 "repeat_minutes": 1440},
                {"task_id": "t1", "recurrence": "interval"},
                {"task_id": "t1", "recurrence": "interval",
                 "repeat_minutes": 0},
                {"task_id": "t1", "recurrence": "interval",
                 "repeat_minutes": 10081},
                {"task_id": "t1", "recurrence": "interval",
                 "repeat_minutes": True},
                {"task_id": "t1", "title": "x", "recurrence": "daily"},
                {"task_id": "t1", "due_at": NOW, "recurrence": "daily"},
                {"task_id": "t1", "status": "done",
                 "recurrence": "daily"},
                {"task_id": "t1", "user_id": "u2",
                 "recurrence": "daily"}):
        with pytest.raises(ToolError):
            normalize_tool_call("task.repeat", bad, NOW)


def test_execute_make_daily_and_stop():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "task.repeat",
        {"title": "دواء الصبح", "recurrence": "daily"}, NOW,
        manage_transaction=False)
    inner = result["result"]
    assert inner["recurrence"] == "daily"
    assert inner["repeat_minutes"] == 1440
    assert inner["due_at"] == NOW + 3600
    assert store.updates == [("u1", "t1",
                              {"repeat_minutes": 1440,
                               "recurrence": "daily"}, False)]
    execute_local_tool(store, "u1", "task.repeat",
                       {"task_id": "t2", "recurrence": "none"}, NOW)
    assert store.rows["t2"]["recurrence"] == "none"
    assert store.rows["t2"]["repeat_minutes"] == 0


def test_execute_interval():
    store = RecordingStore()
    execute_local_tool(
        store, "u1", "task.repeat",
        {"task_id": "t1", "recurrence": "interval",
         "repeat_minutes": 120}, NOW)
    assert store.updates[0][2] == {"repeat_minutes": 120,
                                   "recurrence": "interval"}


def test_execute_noop_fails_closed():
    store = RecordingStore()
    for args in ({"task_id": "t1", "recurrence": "none"},
                 {"task_id": "t2", "recurrence": "daily"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "task.repeat", args, NOW)
    assert store.updates == []


def test_execute_finished_or_missing_fails_closed():
    store = RecordingStore()
    for args in ({"task_id": "t3", "recurrence": "daily"},
                 {"title": "شراء خضرة", "recurrence": "daily"},
                 {"task_id": "missing", "recurrence": "daily"},
                 {"title": "ما في", "recurrence": "daily"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "task.repeat", args, NOW)
    assert store.updates == []
