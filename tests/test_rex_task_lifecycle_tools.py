"""Synthetic tests for approval-gated task lifecycle local tools.

No network and no real keys. Covers task.complete, task.reschedule and
reminder.cancel: exactly-one selector (known task_id or title/query as the
user said it), unique open-owned-task resolution, fail-closed ambiguity /
missing / finished tasks, future-only reschedule, and execution through
Store.update_task with the caller's transaction control.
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
FUTURE = NOW + 86_400


class RecordingStore:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [
            {"id": "t1", "title": "الاتصال بأمي", "status": "pending",
             "due_at": FUTURE},
            {"id": "t2", "title": "تقرير الشغل", "status": "pending",
             "due_at": FUTURE},
            {"id": "t4", "title": "تقرير المدرسة", "status": "pending",
             "due_at": FUTURE},
            {"id": "t3", "title": "تقرير قديم", "status": "done",
             "due_at": NOW - 10},
        ]
        self.calls = []

    def get_task(self, user_id, task_id):
        return next((r for r in self.rows if r["id"] == task_id), None)

    def list_tasks(self, user_id):
        return list(self.rows)

    def update_task(self, user_id, task_id, *, now=None,
                    _manage_transaction=True, **changes):
        self.calls.append({
            "user_id": user_id, "task_id": task_id, "now": now,
            "_manage_transaction": _manage_transaction, **changes,
        })
        row = self.get_task(user_id, task_id)
        return {**row, **changes} if row else None


def test_lifecycle_tools_are_write_tools_in_catalog():
    catalog = {item["id"]: item for item in tool_catalog()}
    for tool in ("task.complete", "task.reschedule", "reminder.cancel"):
        assert tool in WRITE_TOOLS
        assert catalog[tool]["kind"] == "write"
        assert catalog[tool]["live"] is False
        assert catalog[tool]["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("task.complete", {"task_id": " t1 "}, {"task_id": "t1"}),
    ("task.complete", {"title": "الاتصال بأمي"}, {"title": "الاتصال بأمي"}),
    ("reminder.cancel", {"query": "الاتصال"}, {"query": "الاتصال"}),
    ("task.reschedule", {"title": "تقرير الشغل", "due_at": FUTURE},
     {"title": "تقرير الشغل", "due_at": FUTURE}),
])
def test_normalize_accepts_exactly_one_selector(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("task.complete", {}),
    ("task.complete", {"task_id": "t1", "title": "x"}),
    ("task.complete", {"task_id": ""}),
    ("task.complete", {"status": "done"}),
    ("reminder.cancel", {"task_id": "t1", "delete": True}),
    ("task.reschedule", {"task_id": "t1"}),
    ("task.reschedule", {"task_id": "t1", "due_at": NOW - 1}),
    ("task.reschedule", {"task_id": "t1", "due_at": True}),
    ("task.reschedule", {"due_at": FUTURE}),
])
def test_normalize_rejects_invalid_arguments(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_complete_by_title_resolves_unique_open_task():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "task.complete", {"title": "الاتصال بأمي"}, NOW,
        manage_transaction=False)
    assert envelope["result"]["status"] == "done"
    assert store.calls == [{
        "user_id": "u1", "task_id": "t1", "now": NOW,
        "_manage_transaction": False, "status": "done",
    }]


def test_cancel_and_reschedule_execute_through_update_task():
    store = RecordingStore()
    execute_local_tool(store, "u1", "reminder.cancel",
                       {"task_id": "t1"}, NOW, manage_transaction=False)
    execute_local_tool(store, "u1", "task.reschedule",
                       {"query": "تقرير الشغل", "due_at": FUTURE + 60}, NOW,
                       manage_transaction=False)
    assert [c["task_id"] for c in store.calls] == ["t1", "t2"]
    assert store.calls[0]["status"] == "cancelled"
    assert store.calls[1]["due_at"] == FUTURE + 60


@pytest.mark.parametrize("tool,arguments", [
    ("task.complete", {"title": "تقرير"}),          # ambiguous substring
    ("task.complete", {"title": "غير موجود"}),       # no match
    ("task.complete", {"task_id": "missing"}),       # foreign/missing id
    ("task.complete", {"task_id": "t3"}),            # already done
    ("reminder.cancel", {"title": "تقرير قديم"}),    # finished, not open
])
def test_execute_fails_closed_without_mutating(tool, arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", tool, arguments, NOW,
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
        "u1", ToolProposal("task.reschedule",
                           {"title": "تقرير الشغل", "due_at": FUTURE}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"task_id": "t2", "due_at": FUTURE}
    assert card["approval"]["payload"] == {
        "tool": "task.reschedule",
        "arguments": {"task_id": "t2", "due_at": FUTURE},
    }
    # Ambiguous title: rejected visibly, no second approval card.
    item, card = service._review_model_proposal(
        "u1", ToolProposal("task.complete", {"title": "تقرير"}), NOW)
    assert item["status"] == "rejected_local_review" and card is None
    assert len(store.approvals) == 1
