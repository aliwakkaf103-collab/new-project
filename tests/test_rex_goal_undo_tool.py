"""Synthetic tests for approval-gated goal.undo.

No network and no real keys. The model proposes only a goal selector
-- never a history row. Local review pins the exact history_id the
card would undo, so a newer change after the card fails closed
instead of being undone instead. Undoing a goal's creation (which
would delete it) is never offered.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_undoable_goal,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.goals = [
            {"id": "g1", "title": "تعلّم الإنجليزية", "status": "completed",
             "progress": 100, "target_at": NOW + 86400,
             "description": "وصف خاص"},
            {"id": "g2", "title": "رياضة", "status": "active",
             "progress": 0, "target_at": None, "description": ""},
        ]
        self.peeks = {"g1": {"history_id": 51, "action": "completed",
                             "created_at": NOW - 60}}
        self.undone_goals = []
        self.approvals = []

    def get_goal(self, user_id, goal_id):
        if user_id != "u1":
            return None
        return next((g for g in self.goals if g["id"] == goal_id), None)

    def list_goals(self, user_id, status=None):
        if user_id != "u1":
            return []
        return [g for g in self.goals
                if status is None or g["status"] == status]

    def peek_goal_undo(self, user_id, goal_id):
        return self.peeks.get(goal_id) if user_id == "u1" else None

    def undo_goal(self, user_id, goal_id, now=None, *,
                  expected_history_id=None, _manage_transaction=True):
        self.undone_goals.append(
            (user_id, goal_id, expected_history_id, _manage_transaction))
        row = self.get_goal(user_id, goal_id)
        return {"item": {**row, "status": "active", "progress": 40},
                "undone": True, "action": "completed"}


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["goal.undo"] == "write"
    assert "goal.undo" in WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call(
        "goal.undo", {"title": " تعلّم الإنجليزية "}, NOW)[1] == {
        "title": "تعلّم الإنجليزية"}
    assert normalize_tool_call(
        "goal.undo", {"goal_id": "g1", "history_id": 51}, NOW)[1] == {
        "goal_id": "g1", "history_id": 51}


@pytest.mark.parametrize("bad", [
    {},
    {"goal_id": "g1", "title": "x"},
    {"title": "x", "history_id": 51},
    {"goal_id": "g1", "history_id": 0},
    {"goal_id": "g1", "history_id": -3},
    {"goal_id": "g1", "history_id": True},
    {"goal_id": "g1", "history_id": "51"},
    {"goal_id": "g1", "confirm": True},
    {"title": "x", "user_id": "u2"},
    {"goal_id": ""},
])
def test_normalize_rejects(bad):
    with pytest.raises(ToolError):
        normalize_tool_call("goal.undo", bad, NOW)


def test_resolve_pins_history_id():
    store = RecordingStore()
    resolved = resolve_undoable_goal(
        store, "u1", {"title": "تعلّم الإنجليزية"})
    assert resolved["goal"]["id"] == "g1"
    assert resolved["undo"]["history_id"] == 51
    assert resolved["undo"]["action"] == "completed"


def test_resolve_no_undoable_change_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        resolve_undoable_goal(store, "u1", {"goal_id": "g2"})


def test_resolve_foreign_goal_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        resolve_undoable_goal(store, "u2", {"goal_id": "g1"})


def test_execute_pinned_form_trims_projection():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "goal.undo",
        {"goal_id": "g1", "history_id": 51}, NOW)
    assert store.undone_goals == [("u1", "g1", 51, True)]
    result = envelope["result"]
    assert result == {
        "id": "g1", "title": "تعلّم الإنجليزية", "status": "active",
        "progress": 40, "target_at": NOW + 86400,
        "undone": True, "undone_action": "completed",
    }
    assert "description" not in result
    assert envelope["live"] is False
    assert envelope["external_action"] is False


def test_execute_bare_selector_never_guesses():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "goal.undo", {"title": "تعلّم الإنجليزية"}, NOW)
    assert store.undone_goals == []


def test_service_review_pins_history_id():
    from types import SimpleNamespace

    from rex.service import RexService

    store = RecordingStore()
    store.create_approval = lambda user_id, action, payload, now: (
        store.approvals.append((user_id, action, payload)),
        {"id": "ap1"})[1]
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="goal.undo", arguments={"title": "تعلّم الإنجليزية"},
        reason_ar="تراجع")
    item, card = service._review_model_proposal("u1", proposal, NOW)
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert item["arguments"] == {"goal_id": "g1", "history_id": 51}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.undone_goals == []  # review never undoes
    assert store.approvals[0][1] == "local_tool:goal.undo"
    assert any("completed" in f for f in item["review"]["findings"])
    # No description leaks into findings.
    assert not any("وصف خاص" in f for f in item["review"]["findings"])


def test_service_review_rejects_no_undoable_change():
    from types import SimpleNamespace

    from rex.service import RexService

    store = RecordingStore()
    store.create_approval = lambda *a: {"id": "ap1"}
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="goal.undo", arguments={"goal_id": "g2"}, reason_ar="تراجع")
    item, card = service._review_model_proposal("u1", proposal, NOW)
    assert card is None
    assert item["status"] != "pending_approval"
    assert store.undone_goals == []
