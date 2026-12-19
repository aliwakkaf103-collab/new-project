"""Synthetic tests for goal.history (read-only provenance).

No network and no real keys. The model proposes one owned goal
selector plus a bounded limit; execution returns the latest slice
chronologically with title/status/progress/target_at projections
only and no internal ids, and fails closed for missing/foreign/
ambiguous goals.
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


def _snap(title, status="active", progress=0, target=NOW + 86400):
    return {"id": "g1", "user_id": "u1", "title": title, "status": status,
            "progress": progress, "target_at": target,
            "description": "private description"}


class RecordingStore:
    def __init__(self):
        self.goals = [
            {"id": "g1", "title": "تعلم الإنجليزية", "status": "completed",
             "progress": 100, "target_at": NOW + 86400},
            {"id": "g2", "title": "تعلم الإنجليزية للأعمال", "status": "active",
             "progress": 10, "target_at": None},
        ]
        self.history = {("u1", "g1"): [
            {"id": 1, "action": "created", "created_at": NOW - 300,
             "before_snapshot": None, "after_snapshot": _snap("تعلم الإنجليزية")},
            {"id": 2, "action": "updated", "created_at": NOW - 200,
             "before_snapshot": _snap("تعلم الإنجليزية"),
             "after_snapshot": _snap("تعلم الإنجليزية", progress=40)},
            {"id": 3, "action": "completed", "created_at": NOW - 100,
             "before_snapshot": _snap("x" * 900, progress=40),
             "after_snapshot": _snap("تعلم الإنجليزية", "completed", 100)},
        ]}

    def get_goal(self, user_id, goal_id):
        if user_id != "u1":
            return None
        return next((g for g in self.goals if g["id"] == goal_id), None)

    def list_goals(self, user_id):
        return list(self.goals) if user_id == "u1" else []

    def list_goal_history(self, user_id, goal_id):
        rows = self.history.get((user_id, goal_id))
        if not rows:
            raise StoreError("goal history not found")
        return rows


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["goal.history"] == "read"
    assert "goal.history" in READ_ONLY_TOOLS
    assert "goal.history" not in WRITE_TOOLS


def test_normalize_selector_and_limit():
    assert normalize_tool_call(
        "goal.history", {"title": "تعلم الإنجليزية"}, NOW)[1] == {
        "title": "تعلم الإنجليزية", "limit": 20}
    assert normalize_tool_call(
        "goal.history", {"goal_id": "g1", "limit": 5}, NOW)[1] == {
        "goal_id": "g1", "limit": 5}


@pytest.mark.parametrize("args", [
    {}, {"goal_id": "g1", "title": "x"}, {"goal_id": "g1", "limit": 0},
    {"goal_id": "g1", "limit": 21}, {"goal_id": "g1", "limit": True},
    {"goal_id": "g1", "history_id": 3}, {"goal_id": "g1", "user_id": "u2"},
    {"title": ""}, {"goal_id": "g1", "extra": 1},
])
def test_normalize_rejects(args):
    with pytest.raises(ToolError):
        normalize_tool_call("goal.history", args, NOW)


def test_execute_latest_slice_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "goal.history", {"goal_id": "g1", "limit": 2}, NOW)["result"]
    assert result["total"] == 3 and result["truncated"] is True
    assert [i["action"] for i in result["items"]] == ["updated", "completed"]
    assert result["items"][0]["after"]["progress"] == 40
    assert len(result["items"][1]["before"]["title"]) == 500
    assert result["goal"]["status"] == "completed"
    blob = repr(result)
    assert "private description" not in blob
    assert "history_id" not in blob and "'id': 1" not in blob


def test_execute_by_exact_title_any_status():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "goal.history", {"title": "تعلم الإنجليزية"}, NOW)["result"]
    assert result["goal"]["id"] == "g1"
    assert result["total"] == 3 and result["truncated"] is False


def test_execute_ambiguous_title_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "goal.history", {"query": "تعلم"}, NOW)


def test_execute_foreign_and_missing_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u2", "goal.history", {"goal_id": "g1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.history", {"goal_id": "nope"}, NOW)


def test_execute_goal_without_history_fails_closed():
    store = RecordingStore()
    with pytest.raises(StoreError):
        execute_local_tool(store, "u1", "goal.history", {"goal_id": "g2"}, NOW)
