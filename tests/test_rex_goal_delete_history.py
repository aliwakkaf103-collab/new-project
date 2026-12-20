"""goal.delete pins progress + history count; history survives deletion."""
import pytest

from rex.store import Store
from rex.tools import ToolError, execute_local_tool, normalize_tool_call

NOW = 1_800_000_000.0


def _store():
    store = Store(":memory:")
    store.db.execute(
        "INSERT INTO users(id,name,password,created_at) VALUES"
        "('u1','أ','x',0),('u2','ب','x',0)")
    store.db.commit()
    return store


def _goal(store, user="u1"):
    goal = store.create_goal(user, "هدف تجريبي", now=NOW)
    store.update_goal(user, goal["id"], {"progress": 40}, now=NOW + 1)
    return store.get_goal(user, goal["id"])


def _pinned(store, goal, user="u1"):
    return {
        "goal_id": goal["id"],
        "expected_title": goal["title"],
        "expected_status": goal["status"],
        "expected_progress": goal["progress"],
        "expected_history_count": len(
            store.list_goal_history(user, goal["id"])),
    }


def test_delete_keeps_history_and_adds_deleted_row():
    store = _store()
    goal = _goal(store)
    args = _pinned(store, goal)
    result = execute_local_tool(
        store, "u1", "goal.delete", args, now=NOW + 2)
    assert result["result"]["deleted"] is True
    history = store.list_goal_history("u1", goal["id"])
    assert len(history) == args["expected_history_count"] + 1
    assert history[-1]["action"] == "deleted"


def test_progress_change_after_card_fails_closed():
    store = _store()
    goal = _goal(store)
    args = _pinned(store, goal)
    store.update_goal("u1", goal["id"], {"progress": 55}, now=NOW + 2)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.delete", args, now=NOW + 3)
    assert store.get_goal("u1", goal["id"]) is not None


def test_history_change_after_card_fails_closed():
    store = _store()
    goal = _goal(store)
    args = _pinned(store, goal)
    store.update_goal(
        "u1", goal["id"], {"description": "وصف جديد"}, now=NOW + 2)
    # description change adds a history row; progress unchanged
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.delete", args, now=NOW + 3)
    assert store.get_goal("u1", goal["id"]) is not None


def test_foreign_owner_cannot_delete():
    store = _store()
    goal = _goal(store)
    args = _pinned(store, goal)
    with pytest.raises(Exception):
        execute_local_tool(store, "u2", "goal.delete", args, now=NOW + 2)
    assert store.get_goal("u1", goal["id"]) is not None


def test_pinned_form_validation():
    base = {"goal_id": "g1", "expected_title": "هدف",
            "expected_status": "active", "expected_progress": 40,
            "expected_history_count": 2}
    tool, args = normalize_tool_call("goal.delete", dict(base), NOW)
    assert args == base
    for bad in ({"expected_progress": 101}, {"expected_progress": True},
                {"expected_history_count": -1},
                {"expected_history_count": "2"}):
        with pytest.raises(ToolError):
            normalize_tool_call(
                "goal.delete", {**base, **bad}, NOW)


def test_zero_history_goal_still_deletable():
    # A goal restored from an older backup may have no history rows;
    # review pins 0 and execution must accept it, not reject forever.
    store = _store()
    goal = _goal(store)
    store.db.execute(
        "DELETE FROM goal_history WHERE user_id='u1' AND goal_id=?",
        (goal["id"],))
    store.db.commit()
    args = {"goal_id": goal["id"], "expected_title": goal["title"],
            "expected_status": goal["status"],
            "expected_progress": goal["progress"],
            "expected_history_count": 0}
    result = execute_local_tool(
        store, "u1", "goal.delete", args, now=NOW + 2)
    assert result["result"]["deleted"] is True
    history = store.list_goal_history("u1", goal["id"])
    assert [row["action"] for row in history] == ["deleted"]
