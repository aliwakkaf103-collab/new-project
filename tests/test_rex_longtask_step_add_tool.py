"""Synthetic tests for longtask.step_add (approval-gated append)."""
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
            "l1": {"id": "l1", "title": "تجهيز السفر", "status": "paused",
                   "current_step": 1, "total_steps": 2, "progress": 50,
                   "steps": ["حجز", "شنطة"]},
            "l2": {"id": "l2", "title": "بحث السوق", "status": "completed",
                   "current_step": 1, "total_steps": 1, "progress": 100,
                   "steps": ["a"]},
            "l3": {"id": "l3", "title": "خطة كاملة", "status": "pending",
                   "current_step": 0, "total_steps": 20, "progress": 0,
                   "steps": [f"s{i}" for i in range(20)]},
        }
        self.adds = []

    def get_long_task(self, user_id, task_id):
        row = self.rows.get(task_id)
        return dict(row) if row else None

    def list_long_tasks(self, user_id):
        return [dict(row) for row in self.rows.values()]

    def add_long_task_step(self, user_id, task_id, step, now=None,
                           expected_total_steps=None,
                           _manage_transaction=True):
        self.adds.append((user_id, task_id, step, expected_total_steps,
                          _manage_transaction))
        row = self.rows[task_id]
        if expected_total_steps is not None and \
                len(row["steps"]) != expected_total_steps:
            raise ToolError("conflict", "conflict")
        row["steps"] = [*row["steps"], step]
        row["total_steps"] = len(row["steps"])
        return dict(row)


def test_catalogued_write_everywhere():
    assert "longtask.step_add" in WRITE_TOOLS
    assert "longtask.step_add" not in READ_ONLY_TOOLS
    assert "longtask.step_add" in BRAIN_WRITE_TOOLS
    assert "longtask.step_add" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["longtask.step_add"] == "write"


def test_argument_forms_strict():
    good = normalize_tool_call(
        "longtask.step_add",
        {"title": "تجهيز السفر", "step": "  تأمين  "}, NOW)[1]
    assert good == {"title": "تجهيز السفر", "step": "تأمين"}
    pinned = normalize_tool_call(
        "longtask.step_add",
        {"longtask_id": "l1", "step": "تأمين",
         "expected_total_steps": 2}, NOW)[1]
    assert pinned == {"longtask_id": "l1", "step": "تأمين",
                      "expected_total_steps": 2}
    for bad in ({"title": "x"},
                {"title": "x", "step": ""},
                {"title": "x", "step": "y" * 201},
                {"title": "x", "step": "y", "expected_total_steps": 2},
                {"longtask_id": "l1", "step": "y",
                 "expected_total_steps": 20},
                {"longtask_id": "l1", "step": "y",
                 "expected_total_steps": True},
                {"longtask_id": "l1", "title": "x", "step": "y"},
                {"step": "y"}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.step_add", bad, NOW)


def test_execute_pinned_appends():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.step_add",
        {"longtask_id": "l1", "step": "تأمين",
         "expected_total_steps": 2}, NOW)["result"]
    assert result["total_steps"] == 3
    assert result["added_step"] == "تأمين"
    assert result["step_index"] == 2
    assert result["status"] == "paused"
    assert result["current_step"] == 1
    assert store.rows["l1"]["steps"] == ["حجز", "شنطة", "تأمين"]


def test_execute_bare_selector_rejected():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.step_add",
            {"title": "تجهيز السفر", "step": "تأمين"}, NOW)
    assert store.adds == []


def test_execute_finished_and_full_fail_closed():
    store = RecordingStore()
    for task_id, total in (("l2", 1), ("l3", 19)):
        with pytest.raises(ToolError):
            execute_local_tool(
                store, "u1", "longtask.step_add",
                {"longtask_id": task_id, "step": "x",
                 "expected_total_steps": total}, NOW)
    assert store.adds == []


def test_execute_stale_count_fails_closed():
    store = RecordingStore()
    store.rows["l1"]["steps"].append("جديدة")
    store.rows["l1"]["total_steps"] = 3
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.step_add",
            {"longtask_id": "l1", "step": "تأمين",
             "expected_total_steps": 2}, NOW)
