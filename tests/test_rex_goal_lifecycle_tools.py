"""Synthetic tests for goal.progress / goal.archive / goal.reopen tools.

No network and no real keys. Covers exactly-one selector plus the exact
0-99 percentage for progress (100 is completion, never progress),
status-gated resolution (progress/complete: active; archive:
active/completed; reopen: completed/archived), fail-closed ambiguity /
missing / foreign / wrong-status goals, execution through
Store.update_goal with the caller's transaction control, reopen
progress rules, and service review resolving the title to the exact
goal_id (with current status/progress in findings) before any approval.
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
    """Owner-scoped in-memory goal rows; records update_goal calls."""

    def __init__(self):
        self.rows = [
            {"id": "g1", "user_id": "u1", "title": "تعلم إنكليزي",
             "status": "active", "progress": 40},
            {"id": "g2", "user_id": "u1", "title": "تعلم ألماني",
             "status": "active", "progress": 10},
            {"id": "g3", "user_id": "u1", "title": "قراءة كتاب",
             "status": "completed", "progress": 100},
            {"id": "g4", "user_id": "u1", "title": "هدف مؤرشف",
             "status": "archived", "progress": 30},
            {"id": "g9", "user_id": "u2", "title": "هدف غيري",
             "status": "active", "progress": 5},
        ]
        self.calls = []

    def get_goal(self, user_id, goal_id):
        return next((dict(r) for r in self.rows
                     if r["id"] == goal_id and r["user_id"] == user_id),
                    None)

    def list_goals(self, user_id, status=None):
        return [dict(r) for r in self.rows
                if r["user_id"] == user_id
                and (status is None or r["status"] == status)]

    def update_goal(self, user_id, goal_id, changes, now=None,
                    _manage_transaction=True):
        self.calls.append({
            "user_id": user_id, "goal_id": goal_id, "changes": changes,
            "now": now, "_manage_transaction": _manage_transaction,
        })
        row = next(r for r in self.rows
                   if r["id"] == goal_id and r["user_id"] == user_id)
        row.update(changes)
        return dict(row)


def test_lifecycle_tools_are_write_tools_in_catalog():
    catalog = {item["id"]: item for item in tool_catalog()}
    for tool in ("goal.progress", "goal.archive", "goal.reopen"):
        assert tool in WRITE_TOOLS
        assert catalog[tool]["kind"] == "write"
        assert catalog[tool]["live"] is False
        assert catalog[tool]["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": 55},
     {"title": "تعلم إنكليزي", "progress": 55}),
    ("goal.progress", {"goal_id": " g1 ", "progress": 0},
     {"goal_id": "g1", "progress": 0}),
    ("goal.progress", {"query": "إنكليزي", "progress": 99},
     {"query": "إنكليزي", "progress": 99}),
    ("goal.archive", {"goal_id": "g1"}, {"goal_id": "g1"}),
    ("goal.reopen", {"title": "قراءة كتاب"}, {"title": "قراءة كتاب"}),
])
def test_normalize_accepts_selector_forms(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("goal.progress", {"title": "تعلم إنكليزي"}),               # no progress
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": 100}),
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": -1}),
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": 40.5}),
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": True}),
    ("goal.progress", {"title": "تعلم إنكليزي", "progress": "40"}),
    ("goal.progress", {"goal_id": "g1", "title": "x", "progress": 1}),
    ("goal.progress", {"progress": 1}),                          # no selector
    ("goal.progress", {"title": "x", "progress": 1, "status": "completed"}),
    ("goal.archive", {}),
    ("goal.archive", {"goal_id": "g1", "progress": 0}),
    ("goal.reopen", {"goal_id": "g3", "status": "active"}),
    ("goal.reopen", {"title": ""}),
])
def test_normalize_rejects_invalid_arguments(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_progress_by_title_updates_active_goal_only():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "goal.progress",
        {"title": "تعلم إنكليزي", "progress": 55}, NOW,
        manage_transaction=False)
    assert envelope["result"]["progress"] == 55
    assert envelope["result"]["status"] == "active"
    assert store.calls == [{
        "user_id": "u1", "goal_id": "g1", "changes": {"progress": 55},
        "now": NOW, "_manage_transaction": False,
    }]


def test_archive_active_and_completed_goals():
    store = RecordingStore()
    execute_local_tool(store, "u1", "goal.archive", {"goal_id": "g1"}, NOW,
                       manage_transaction=False)
    execute_local_tool(store, "u1", "goal.archive",
                       {"title": "قراءة كتاب"}, NOW,
                       manage_transaction=False)
    assert [c["changes"] for c in store.calls] == [
        {"status": "archived"}, {"status": "archived"}]
    assert store.get_goal("u1", "g3")["status"] == "archived"


def test_reopen_completed_resets_progress_archived_keeps_it():
    store = RecordingStore()
    done = execute_local_tool(store, "u1", "goal.reopen",
                              {"goal_id": "g3"}, NOW,
                              manage_transaction=False)["result"]
    assert done["status"] == "active" and done["progress"] == 0
    archived = execute_local_tool(store, "u1", "goal.reopen",
                                  {"title": "هدف مؤرشف"}, NOW,
                                  manage_transaction=False)["result"]
    assert archived["status"] == "active" and archived["progress"] == 30


@pytest.mark.parametrize("tool,arguments", [
    ("goal.progress", {"title": "تعلم", "progress": 1}),   # ambiguous
    ("goal.progress", {"goal_id": "g3", "progress": 1}),   # completed
    ("goal.progress", {"goal_id": "g4", "progress": 1}),   # archived
    ("goal.progress", {"goal_id": "g9", "progress": 1}),   # foreign
    ("goal.progress", {"goal_id": "missing", "progress": 1}),
    ("goal.archive", {"goal_id": "g4"}),                   # already archived
    ("goal.archive", {"title": "تعلم"}),                   # ambiguous
    ("goal.archive", {"goal_id": "g9"}),                   # foreign
    ("goal.reopen", {"goal_id": "g1"}),                    # already active
    ("goal.reopen", {"title": "غير موجود"}),
    ("goal.reopen", {"goal_id": "missing"}),
])
def test_execute_fails_closed_without_mutating(tool, arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", tool, arguments, NOW,
                           manage_transaction=False)
    assert store.calls == []


def test_service_review_resolves_before_approval_card():
    from rex.model_brain import ToolProposal
    from rex.service import RexService

    class Store(RecordingStore):
        def __init__(self):
            super().__init__()
            self.approvals = []

        def create_approval(self, user_id, action, payload, now):
            row = {"id": f"a{len(self.approvals) + 1}", "action": action,
                   "payload": payload, "status": "pending"}
            self.approvals.append(row)
            return row

    store = Store()
    service = RexService(store, clock=lambda: NOW, environ={})
    item, card = service._review_model_proposal(
        "u1", ToolProposal("goal.progress",
                           {"title": "تعلم إنكليزي", "progress": 55}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"goal_id": "g1", "progress": 55}
    assert any("current status=active progress=40" in f
               for f in item["review"]["findings"])
    assert card["approval"]["payload"] == {
        "tool": "goal.progress",
        "arguments": {"goal_id": "g1", "progress": 55},
    }
    item, card = service._review_model_proposal(
        "u1", ToolProposal("goal.reopen", {"title": "قراءة كتاب"}), NOW)
    assert item["arguments"] == {"goal_id": "g3"}
    # Ambiguous, wrong-status, and invented ids: rejected, no card.
    for tool, arguments in (
            ("goal.progress", {"title": "تعلم", "progress": 1}),
            ("goal.progress", {"goal_id": "g3", "progress": 1}),
            ("goal.archive", {"goal_id": "invented-id"}),
            ("goal.reopen", {"goal_id": "g1"})):
        item, card = service._review_model_proposal(
            "u1", ToolProposal(tool, arguments), NOW)
        assert item["status"] == "rejected_local_review" and card is None
    assert len(store.approvals) == 2
