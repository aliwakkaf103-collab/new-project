"""Synthetic tests for the approval-gated goal.complete local tool.

No network and no real keys. Covers exactly-one selector (known goal_id
or title/query as the user said it, never an invented id), unique
active-owned-goal resolution, fail-closed ambiguity / missing /
already-completed goals, execution through Store.complete_goal with the
caller's transaction control, and service review resolving the title to
the exact goal_id before any approval card is created.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [
            {"id": "g1", "title": "تعلم إنكليزي", "status": "active",
             "progress": 40},
            {"id": "g2", "title": "تعلم ألماني", "status": "active",
             "progress": 10},
            {"id": "g3", "title": "قراءة كتاب", "status": "completed",
             "progress": 100},
            {"id": "g4", "title": "هدف مؤرشف", "status": "archived",
             "progress": 0},
        ]
        self.calls = []

    def get_goal(self, user_id, goal_id):
        return next((r for r in self.rows if r["id"] == goal_id), None)

    def list_goals(self, user_id, status=None):
        return [r for r in self.rows
                if status is None or r["status"] == status]

    def complete_goal(self, user_id, goal_id, now=None,
                      _manage_transaction=True):
        self.calls.append({
            "user_id": user_id, "goal_id": goal_id, "now": now,
            "_manage_transaction": _manage_transaction,
        })
        row = self.get_goal(user_id, goal_id)
        return {**row, "status": "completed", "progress": 100}


def test_goal_complete_is_a_write_tool_in_catalog():
    assert "goal.complete" in WRITE_TOOLS
    entry = {item["id"]: item for item in tool_catalog()}["goal.complete"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


@pytest.mark.parametrize("arguments,expected", [
    ({"goal_id": " g1 "}, {"goal_id": "g1"}),
    ({"title": "تعلم إنكليزي"}, {"title": "تعلم إنكليزي"}),
    ({"query": "إنكليزي"}, {"query": "إنكليزي"}),
])
def test_normalize_accepts_exactly_one_selector(arguments, expected):
    assert normalize_tool_call("goal.complete", arguments, NOW) == (
        "goal.complete", expected)


@pytest.mark.parametrize("arguments", [
    {},
    {"goal_id": "g1", "title": "تعلم إنكليزي"},
    {"goal_id": ""},
    {"title": ""},
    {"status": "completed"},
    {"goal_id": "g1", "progress": 100},
    {"title": "x" * 501},
])
def test_normalize_rejects_invalid_arguments(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("goal.complete", arguments, NOW)


def test_complete_by_title_resolves_unique_active_goal():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "goal.complete", {"title": "تعلم إنكليزي"}, NOW,
        manage_transaction=False)
    assert envelope["result"]["status"] == "completed"
    assert envelope["result"]["progress"] == 100
    assert store.calls == [{
        "user_id": "u1", "goal_id": "g1", "now": NOW,
        "_manage_transaction": False,
    }]


def test_complete_by_known_id_and_unique_query():
    store = RecordingStore()
    execute_local_tool(store, "u1", "goal.complete", {"goal_id": "g2"}, NOW,
                       manage_transaction=False)
    execute_local_tool(store, "u1", "goal.complete", {"query": "إنكليزي"},
                       NOW, manage_transaction=False)
    assert [c["goal_id"] for c in store.calls] == ["g2", "g1"]


@pytest.mark.parametrize("arguments", [
    {"title": "تعلم"},            # ambiguous substring (g1 and g2)
    {"title": "غير موجود"},       # no match
    {"goal_id": "missing"},       # foreign/missing id
    {"goal_id": "g3"},            # already completed
    {"goal_id": "g4"},            # archived
    {"title": "قراءة كتاب"},      # completed, not active
    {"title": "هدف مؤرشف"},       # archived, not active
])
def test_execute_fails_closed_without_mutating(arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.complete", arguments, NOW,
                           manage_transaction=False)
    assert store.calls == []


def test_service_review_resolves_title_before_approval_card():
    from rex.model_brain import ToolProposal
    from rex.service import RexService

    class Store(RecordingStore):
        def __init__(self):
            super().__init__()
            self.approvals = []

        def create_approval(self, user_id, action, payload, now):
            row = {"id": "a1", "action": action, "payload": payload,
                   "status": "pending"}
            self.approvals.append(row)
            return row

    store = Store()
    service = RexService(store, clock=lambda: NOW, environ={})
    item, card = service._review_model_proposal(
        "u1", ToolProposal("goal.complete", {"title": "تعلم إنكليزي"}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"goal_id": "g1"}
    assert card["approval"]["payload"] == {
        "tool": "goal.complete", "arguments": {"goal_id": "g1"},
    }
    # Ambiguous and already-completed goals: rejected visibly, no card.
    for arguments in ({"title": "تعلم"}, {"goal_id": "g3"},
                      {"goal_id": "invented-id"}):
        item, card = service._review_model_proposal(
            "u1", ToolProposal("goal.complete", arguments), NOW)
        assert item["status"] == "rejected_local_review" and card is None
    assert len(store.approvals) == 1
