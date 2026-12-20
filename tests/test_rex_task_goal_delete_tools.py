"""Synthetic tests for task.delete / goal.delete (approval-gated)."""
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
        self.tasks = [{"id": "t1", "title": "شراء خبز", "status": "pending"},
                      {"id": "t2", "title": "شراء خبز", "status": "done"}]
        self.goals = [{"id": "g1", "title": "تعلم إنجليزي",
                       "status": "active", "progress": 40}]
        self.deleted = []

    def get_task(self, user_id, task_id):
        return next((dict(r) for r in self.tasks if r["id"] == task_id), None)

    def list_tasks(self, user_id):
        return [dict(r) for r in self.tasks]

    def delete_task(self, user_id, task_id, now=None,
                    _manage_transaction=True, expected_summary=None):
        self.deleted.append(("task", task_id, _manage_transaction))
        self.tasks = [r for r in self.tasks if r["id"] != task_id]
        return True

    def get_goal(self, user_id, goal_id):
        return next((dict(r) for r in self.goals if r["id"] == goal_id), None)

    def list_goals(self, user_id):
        return [dict(r) for r in self.goals]

    def list_goal_history(self, user_id, goal_id):
        return [{"id": 1}, {"id": 2}]

    def delete_goal(self, user_id, goal_id, now=None,
                    _manage_transaction=True):
        self.deleted.append(("goal", goal_id, _manage_transaction))
        self.goals = [r for r in self.goals if r["id"] != goal_id]
        return True


def test_catalogued_write_everywhere():
    for tool in ("task.delete", "goal.delete"):
        assert tool in WRITE_TOOLS and tool not in READ_ONLY_TOOLS
        assert tool in BRAIN_WRITE_TOOLS and tool in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["task.delete"] == kinds["goal.delete"] == "write"


def test_proposal_and_pinned_forms_strict():
    assert normalize_tool_call("task.delete", {"title": "x"}, NOW)[1] == {"title": "x"}
    pinned = {"task_id": "t1", "expected_title": "شراء خبز",
              "expected_status": "pending",
              "expected_history_count": 2,
              "expected_history_latest_id": 7,
              "expected_occurrence_counts": {
                  "completed": 1, "cancelled": 0, "fired": 0,
                  "pending": 1, "other": 0}}
    assert normalize_tool_call("task.delete", pinned, NOW)[1] == pinned
    gpinned = {"goal_id": "g1", "expected_title": "تعلم إنجليزي",
               "expected_status": "active", "expected_progress": 40,
               "expected_history_count": 2}
    assert normalize_tool_call("goal.delete", gpinned, NOW)[1] == gpinned
    for tool, bad in (
            ("task.delete", {}), ("task.delete", {"title": "x", "force": True}),
            ("task.delete", {**pinned, "expected_status": "active"}),
            ("task.delete", {**pinned, "expected_status": True}),
            ("task.delete", {"task_id": "t1", "expected_title": "x"}),
            ("task.delete", {**pinned, "expected_history_count": True}),
            ("task.delete", {**pinned, "expected_history_count": -1}),
            ("task.delete", {**pinned, "expected_history_latest_id": 1.5}),
            ("task.delete", {k: v for k, v in pinned.items()
                             if k != "expected_history_count"}),
            ("task.delete", {**pinned, "expected_occurrence_counts": {
                "completed": 1}}),
            ("goal.delete", {**gpinned, "expected_status": "pending"}),
            # Pre-batch-4 pinned form (no progress/history pins) and
            # malformed new pins fail closed.
            ("goal.delete", {"goal_id": "g1",
                             "expected_title": "تعلم إنجليزي",
                             "expected_status": "active"}),
            ("goal.delete", {**gpinned, "expected_progress": True}),
            ("goal.delete", {**gpinned, "expected_progress": 101}),
            ("goal.delete", {**gpinned, "expected_history_count": -1}),
            ("goal.delete", {"goal_id": "g1", "user_id": "u2"})):
        with pytest.raises(ToolError):
            normalize_tool_call(tool, bad, NOW)


def test_bare_selector_never_executes():
    store = RecordingStore()
    for tool, args in (("task.delete", {"task_id": "t1"}),
                       ("goal.delete", {"title": "تعلم إنجليزي"})):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", tool, args, NOW)
    assert store.deleted == [] and len(store.tasks) == 2 and store.goals


def test_pinned_delete_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "task.delete",
        {"task_id": "t1", "expected_title": "شراء خبز",
         "expected_status": "pending", "expected_history_count": 2,
         "expected_history_latest_id": 7,
         "expected_occurrence_counts": {"completed": 1, "cancelled": 0,
                                         "fired": 0, "pending": 1, "other": 0}},
        NOW)["result"]
    assert result == {"deleted": True, "title": "شراء خبز",
                      "status": "pending", "undoable": False,
                      "deleted_occurrence_counts": {
                          "completed": 1, "cancelled": 0, "fired": 0,
                          "pending": 1, "other": 0},
                      "history_rows_kept": 3,
                      "live": False, "external_delivery": False}
    result = execute_local_tool(
        store, "u1", "goal.delete",
        {"goal_id": "g1", "expected_title": "تعلم إنجليزي",
         "expected_status": "active", "expected_progress": 40,
         "expected_history_count": 2}, NOW)["result"]
    assert result["deleted"] is True and result["undoable"] is False
    assert store.deleted == [("task", "t1", True), ("goal", "g1", True)]


def test_stale_title_or_status_fails_closed():
    store = RecordingStore()
    summary = {"expected_history_count": 0,
               "expected_history_latest_id": 0,
               "expected_occurrence_counts": {"completed": 0,
                                               "cancelled": 0,
                                               "fired": 0, "pending": 0, "other": 0}}
    for args in ({"task_id": "t1", "expected_title": "اسم قديم",
                  "expected_status": "pending", **summary},
                 {"task_id": "t1", "expected_title": "شراء خبز",
                  "expected_status": "done", **summary}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "task.delete", args, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.delete",
                           {"goal_id": "g1", "expected_title": "تعلم إنجليزي",
                            "expected_status": "archived",
                            "expected_progress": 40,
                            "expected_history_count": 2}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.delete",
                           {"goal_id": "g1", "expected_title": "تعلم إنجليزي",
                            "expected_status": "active",
                            "expected_progress": 41,
                            "expected_history_count": 2}, NOW)
    assert store.deleted == [] and len(store.tasks) == 2 and store.goals


def test_missing_target_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "task.delete",
                           {"task_id": "nope", "expected_title": "x",
                            "expected_status": "pending",
                            "expected_history_count": 0,
                            "expected_history_latest_id": 0,
                            "expected_occurrence_counts": {
                                "completed": 0, "cancelled": 0,
                                "fired": 0, "pending": 0, "other": 0}}, NOW)
    assert store.deleted == []
