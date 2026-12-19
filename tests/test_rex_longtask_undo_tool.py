"""Synthetic tests for longtask.undo (approval-gated undo)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_undoable_longtask,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.rows = {
            "l1": {"id": "l1", "title": "سفر الشغل", "status": "cancelled",
                   "current_step": 1, "total_steps": 3, "progress": 33,
                   "steps": ["a", "b", "c"]},
            "l2": {"id": "l2", "title": "بحث السوق", "status": "pending",
                   "current_step": 0, "total_steps": 2, "progress": 0,
                   "steps": ["a", "b"]},
        }
        self.peeks = {"l1": {"history_id": 7, "action": "cancelled",
                             "created_at": NOW}}
        self.undos = []

    def get_long_task(self, user_id, task_id):
        row = self.rows.get(task_id)
        return dict(row) if row else None

    def list_long_tasks(self, user_id):
        return [dict(row) for row in self.rows.values()]

    def peek_long_task_undo(self, user_id, task_id):
        peek = self.peeks.get(task_id)
        return dict(peek) if peek else None

    def undo_long_task(self, user_id, task_id, now=None,
                       expected_history_id=None,
                       _manage_transaction=True):
        self.undos.append((user_id, task_id, expected_history_id,
                           _manage_transaction))
        self.rows[task_id]["status"] = "paused"
        return {"item": dict(self.rows[task_id]), "undone": True,
                "action": "cancelled"}


def test_catalogued_write_everywhere():
    assert "longtask.undo" in WRITE_TOOLS
    assert "longtask.undo" not in READ_ONLY_TOOLS
    assert "longtask.undo" in BRAIN_WRITE_TOOLS
    assert "longtask.undo" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["longtask.undo"] == "write"


def test_argument_form_strict():
    assert normalize_tool_call(
        "longtask.undo", {"title": "سفر الشغل"}, NOW)[1] == {
        "title": "سفر الشغل"}
    assert normalize_tool_call(
        "longtask.undo", {"longtask_id": "l1", "history_id": 7}, NOW)[1] == {
        "longtask_id": "l1", "history_id": 7}
    for bad in ({},  # no selector
                {"longtask_id": "l1", "title": "x"},
                {"title": "x", "history_id": 7},
                {"longtask_id": "l1", "history_id": True},
                {"longtask_id": "l1", "history_id": 0},
                {"longtask_id": "l1", "status": "paused"}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.undo", bad, NOW)


def test_resolve_pins_history():
    store = RecordingStore()
    resolved = resolve_undoable_longtask(store, "u1", {"title": "سفر الشغل"})
    assert resolved["longtask"]["id"] == "l1"
    assert resolved["undo"]["history_id"] == 7
    assert resolved["undo"]["action"] == "cancelled"


def test_resolve_no_undo_rejected():
    store = RecordingStore()
    with pytest.raises(ToolError):
        resolve_undoable_longtask(store, "u1", {"longtask_id": "l2"})
    with pytest.raises(ToolError):
        resolve_undoable_longtask(store, "u1", {"longtask_id": "missing"})


def test_execute_requires_pinned_form():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.undo",
                           {"title": "سفر الشغل"}, NOW)
    assert store.undos == []


def test_execute_undoes_once_untouched_rest():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.undo",
        {"longtask_id": "l1", "history_id": 7}, NOW)["result"]
    assert result["status"] == "paused"
    assert result["title"] == "سفر الشغل"
    assert result["current_step"] == 1 and result["total_steps"] == 3
    assert result["undone"] is True
    assert result["undone_action"] == "cancelled"
    assert "steps" not in result
    assert store.undos == [("u1", "l1", 7, True)]
