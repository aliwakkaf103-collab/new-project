"""Synthetic tests for task.detail + goal.detail (read-only).

No network and no real keys. Each resolves one owned row in any
status and projects bounded fields only (no user ids, idempotency
keys, recurrence anchors, or review reasons). Missing, foreign, or
ambiguous selectors fail closed; a detail read never mutates.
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
        self.tasks = [
            {"id": "t1", "user_id": "u1", "title": "دواء الضغط",
             "status": "pending", "due_at": NOW + 3600,
             "recurrence": "daily", "repeat_minutes": 1440,
             "timezone": "Asia/Damascus", "list_name": "health",
             "priority": 2, "created_at": NOW - 100,
             "updated_at": NOW - 10, "completed_at": None,
             "last_fired_at": NOW - 86400,
             "idempotency_key": "secret-key",
             "recurrence_anchor": "anchor", "review_reason": "why"},
            {"id": "t2", "user_id": "u1", "title": "دواء الضغط المسائي",
             "status": "done", "due_at": NOW - 3600,
             "recurrence": "none", "repeat_minutes": 0,
             "timezone": "Asia/Damascus", "list_name": "personal",
             "priority": 0, "created_at": NOW - 200,
             "updated_at": NOW - 50, "completed_at": NOW - 40,
             "last_fired_at": None},
        ]
        self.goals = [
            {"id": "g1", "user_id": "u1", "title": "تعلم الإنجليزية",
             "description": "وصف " * 600, "status": "active",
             "progress": 40, "target_at": NOW + 86400 * 90,
             "created_at": NOW - 1000, "updated_at": NOW - 20,
             "completed_at": None},
            {"id": "g2", "user_id": "u1", "title": "تعلم الإنجليزية للأطفال",
             "description": None, "status": "archived",
             "progress": 10, "target_at": None,
             "created_at": NOW - 2000, "updated_at": NOW - 30,
             "completed_at": None},
        ]

    def get_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((r for r in self.tasks if r["id"] == task_id), None)

    def list_tasks(self, user_id, **kwargs):
        return list(self.tasks) if user_id == "u1" else []

    def get_goal(self, user_id, goal_id):
        if user_id != "u1":
            return None
        return next((r for r in self.goals if r["id"] == goal_id), None)

    def list_goals(self, user_id, status=None):
        if user_id != "u1":
            return []
        return [r for r in self.goals
                if status is None or r["status"] == status]


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    for tool in ("task.detail", "goal.detail"):
        assert kinds[tool] == "read"
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS


def test_task_detail_by_exact_title_projection():
    assert normalize_tool_call(
        "task.detail", {"title": "دواء الضغط"}, NOW)[1] == {
        "title": "دواء الضغط"}
    result = execute_local_tool(
        RecordingStore(), "u1", "task.detail",
        {"title": "دواء الضغط"}, NOW)["result"]
    assert result["id"] == "t1"
    assert result["recurrence"] == "daily"
    assert result["list_name"] == "health"
    assert result["priority"] == 2
    assert result["citation_scope"] == "owner_only"
    for leaked in ("user_id", "idempotency_key", "recurrence_anchor",
                   "review_reason"):
        assert leaked not in result


def test_task_detail_done_status_by_id():
    result = execute_local_tool(
        RecordingStore(), "u1", "task.detail",
        {"task_id": "t2"}, NOW)["result"]
    assert result["status"] == "done"
    assert result["completed_at"] == NOW - 40


def test_task_detail_ambiguous_query_fails_closed():
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "task.detail",
            {"query": "دواء"}, NOW)


def test_task_detail_foreign_and_missing_fail_closed():
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u2", "task.detail",
            {"task_id": "t1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "task.detail",
            {"title": "غير موجودة"}, NOW)


def test_task_detail_rejects_extra_arguments():
    for args in ({}, {"task_id": "t1", "title": "دواء الضغط"},
                 {"title": "دواء الضغط", "limit": 5},
                 {"title": "دواء الضغط", "user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("task.detail", args, NOW)


def test_goal_detail_by_exact_title_truncates_description():
    assert normalize_tool_call(
        "goal.detail", {"title": "تعلم الإنجليزية"}, NOW)[1] == {
        "title": "تعلم الإنجليزية"}
    result = execute_local_tool(
        RecordingStore(), "u1", "goal.detail",
        {"title": "تعلم الإنجليزية"}, NOW)["result"]
    assert result["id"] == "g1"
    assert result["progress"] == 40
    assert len(result["description"]) == 2000
    assert "user_id" not in result
    assert result["citation_scope"] == "owner_only"


def test_goal_detail_archived_by_id_none_description():
    result = execute_local_tool(
        RecordingStore(), "u1", "goal.detail",
        {"goal_id": "g2"}, NOW)["result"]
    assert result["status"] == "archived"
    assert result["description"] is None


def test_goal_detail_ambiguous_foreign_missing_fail_closed():
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "goal.detail",
            {"query": "تعلم"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u2", "goal.detail",
            {"goal_id": "g1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "goal.detail",
            {"title": "غير موجود"}, NOW)


def test_goal_detail_rejects_extra_arguments():
    for args in ({}, {"goal_id": "g1", "query": "تعلم"},
                 {"title": "تعلم الإنجليزية", "progress": 50}):
        with pytest.raises(ToolError):
            normalize_tool_call("goal.detail", args, NOW)
