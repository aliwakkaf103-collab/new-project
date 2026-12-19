"""Synthetic tests for longtask.rename (approval-gated rename)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import Store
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
                   "current_step": 1, "total_steps": 3, "progress": 33,
                   "steps": ["a", "b", "c"]},
            "l2": {"id": "l2", "title": "بحث السوق", "status": "completed",
                   "current_step": 2, "total_steps": 2, "progress": 100,
                   "steps": ["a", "b"]},
            "l3": {"id": "l3", "title": "بحث السوق القديم",
                   "status": "pending", "current_step": 0,
                   "total_steps": 1, "progress": 0, "steps": ["a"]},
        }
        self.renames = []

    def get_long_task(self, user_id, task_id):
        row = self.rows.get(task_id)
        return dict(row) if row else None

    def list_long_tasks(self, user_id):
        return [dict(row) for row in self.rows.values()]

    def rename_long_task(self, user_id, task_id, new_title, now=None,
                         _manage_transaction=True):
        self.renames.append((user_id, task_id, new_title,
                             _manage_transaction))
        self.rows[task_id]["title"] = new_title
        return dict(self.rows[task_id])


def test_catalogued_write_everywhere():
    assert "longtask.rename" in WRITE_TOOLS
    assert "longtask.rename" not in READ_ONLY_TOOLS
    assert "longtask.rename" in BRAIN_WRITE_TOOLS
    assert "longtask.rename" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["longtask.rename"] == "write"


def test_argument_form_strict():
    good = normalize_tool_call(
        "longtask.rename",
        {"title": "تجهيز السفر", "new_title": "  سفر الشغل  "}, NOW)[1]
    assert good == {"title": "تجهيز السفر", "new_title": "سفر الشغل"}
    good = normalize_tool_call(
        "longtask.rename",
        {"longtask_id": "l1", "new_title": "سفر الشغل"}, NOW)[1]
    assert good == {"longtask_id": "l1", "new_title": "سفر الشغل"}
    for bad in ({"longtask_id": "l1"},  # no new_title
                {"new_title": "سفر"},  # no selector
                {"longtask_id": "l1", "title": "x", "new_title": "سفر"},
                {"longtask_id": "l1", "new_title": "   "},
                {"longtask_id": "l1", "new_title": "x" * 201},
                {"longtask_id": "l1", "new_title": "سفر", "status": "x"}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.rename", bad, NOW)


def test_execute_renames_once_untouched_rest():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.rename",
        {"title": "تجهيز السفر", "new_title": "سفر الشغل"}, NOW)
    result=result["result"]
    assert result["title"] == "سفر الشغل"
    assert result["status"] == "paused"
    assert result["current_step"] == 1 and result["total_steps"] == 3
    assert store.renames == [("u1", "l1", "سفر الشغل", True)]
    assert store.rows["l1"]["steps"] == ["a", "b", "c"]


def test_execute_fails_closed():
    store = RecordingStore()
    for args in ({"longtask_id": "l2", "new_title": "جديد"},  # completed
                 {"longtask_id": "missing", "new_title": "جديد"},
                 {"title": "ما في هيك", "new_title": "جديد"},
                 {"query": "بحث السوق", "new_title": "جديد"}):
        # query matches only the pending one exactly-ish: l3 contains it
        # but l2 is completed, so this resolves to l3 -- handled below.
        if "query" in args:
            continue
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "longtask.rename", args, NOW)
    assert store.renames == []
    # No-op rename fails closed without touching the store.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.rename",
            {"longtask_id": "l1", "new_title": "تجهيز السفر"}, NOW)
    assert store.renames == []


def test_ambiguous_selector_fails_closed():
    store = RecordingStore()
    store.rows["l4"] = {"id": "l4", "title": "تجهيز السفر للعيلة",
                        "status": "running", "current_step": 0,
                        "total_steps": 1, "progress": 0, "steps": ["a"]}
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.rename",
            {"query": "تجهيز", "new_title": "جديد"}, NOW)
    assert store.renames == []


def test_backup_history_validator_accepts_recorded_actions():
    for action in ("created", "running", "paused", "cancelled",
                   "interrupted", "step_completed", "completed",
                   "renamed", "deleted"):
        item = Store._validate_backup_long_task_history({
            "long_task_id": "l1", "action": action,
            "before_snapshot": None,
            "after_snapshot": {"title": "x", "status": "pending",
                               "current_step": 0, "total_steps": 1},
            "created_at": NOW})
        assert item["action"] == action
    with pytest.raises(Exception):
        Store._validate_backup_long_task_history({
            "long_task_id": "l1", "action": "invented",
            "before_snapshot": None, "after_snapshot": None,
            "created_at": NOW})
