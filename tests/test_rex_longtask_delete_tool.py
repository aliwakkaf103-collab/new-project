"""Synthetic tests for longtask.delete (approval-gated)."""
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
        self.rows = [
            {"id": "lt1", "title": "ترتيب السفر", "status": "paused",
             "steps": ["أ", "ب"], "current_step": 1},
            {"id": "lt2", "title": "ترتيب السفر", "status": "completed",
             "steps": ["أ"], "current_step": 1},
        ]
        self.deleted = []

    def get_long_task(self, user_id, task_id):
        return next((dict(r) for r in self.rows if r["id"] == task_id), None)

    def list_long_tasks(self, user_id):
        return [dict(r) for r in self.rows]

    def delete_long_task(self, user_id, task_id, now=None,
                         _manage_transaction=True):
        self.deleted.append((task_id, _manage_transaction))
        self.rows = [r for r in self.rows if r["id"] != task_id]
        return True


def test_catalogued_write_everywhere():
    assert "longtask.delete" in WRITE_TOOLS
    assert "longtask.delete" not in READ_ONLY_TOOLS
    assert "longtask.delete" in BRAIN_WRITE_TOOLS
    assert "longtask.delete" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["longtask.delete"] == "write"


def test_proposal_and_pinned_forms_strict():
    assert normalize_tool_call(
        "longtask.delete", {"title": "x"}, NOW)[1] == {"title": "x"}
    pinned = {"longtask_id": "lt1", "expected_title": "ترتيب السفر",
              "expected_status": "paused"}
    assert normalize_tool_call("longtask.delete", pinned, NOW)[1] == pinned
    for bad in ({}, {"title": "x", "force": True},
                {**pinned, "expected_status": "active"},
                {**pinned, "expected_status": True},
                {"longtask_id": "lt1", "expected_title": "x"},
                {"longtask_id": "lt1", "user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.delete", bad, NOW)


def test_bare_selector_never_executes():
    store = RecordingStore()
    for args in ({"longtask_id": "lt1"}, {"title": "ترتيب السفر"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "longtask.delete", args, NOW)
    assert store.deleted == [] and len(store.rows) == 2


def test_pinned_delete_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.delete",
        {"longtask_id": "lt1", "expected_title": "ترتيب السفر",
         "expected_status": "paused"}, NOW)["result"]
    assert result == {"deleted": True, "title": "ترتيب السفر",
                      "status": "paused", "undoable": False,
                      "live": False, "external_delivery": False}
    assert store.deleted == [("lt1", True)]


def test_stale_title_or_status_fails_closed():
    store = RecordingStore()
    for args in ({"longtask_id": "lt1", "expected_title": "اسم قديم",
                  "expected_status": "paused"},
                 {"longtask_id": "lt1", "expected_title": "ترتيب السفر",
                  "expected_status": "running"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "longtask.delete", args, NOW)
    assert store.deleted == [] and len(store.rows) == 2


def test_missing_target_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.delete",
                           {"longtask_id": "nope", "expected_title": "x",
                            "expected_status": "pending"}, NOW)
    assert store.deleted == []
