"""Synthetic tests for approval-gated task.undo / memory.undo.

No network and no real keys. The model proposes only a task selector
or an exact memory key -- never a history row. Local review pins the
exact history_id the card would undo, so a newer change after the
card fails closed instead of being undone instead. Undoing a task's
creation (which would delete it) is never offered.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_undoable_memory,
    resolve_undoable_task,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.tasks = [
            {"id": "t1", "title": "دفع الفاتورة", "status": "done",
             "due_at": NOW + 3600},
            {"id": "t2", "title": "اجتماع", "status": "pending",
             "due_at": NOW + 7200},
        ]
        self.peeks = {"t1": {"history_id": 41, "action": "updated",
                             "created_at": NOW - 60}}
        self.memory_peeks = {"المدينة": {"history_id": 7,
                                         "action": "corrected",
                                         "created_at": NOW - 60}}
        self.undone_tasks = []
        self.undone_memories = []
        self.approvals = []

    def get_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((t for t in self.tasks if t["id"] == task_id), None)

    def list_tasks(self, user_id, now=None):
        return list(self.tasks) if user_id == "u1" else []

    def peek_task_undo(self, user_id, task_id):
        return self.peeks.get(task_id) if user_id == "u1" else None

    def peek_memory_undo(self, user_id, key):
        return self.memory_peeks.get(key) if user_id == "u1" else None

    def undo_task(self, user_id, task_id, now=None, *,
                  expected_history_id=None, allowed_actions=None,
                  _manage_transaction=True):
        self.undone_tasks.append(
            (user_id, task_id, expected_history_id,
             sorted(allowed_actions or []), _manage_transaction))
        row = self.get_task(user_id, task_id)
        return {"item": {**row, "status": "pending",
                         "idempotency_key": "secret-ish"},
                "undone": True, "action": "updated"}

    def undo_memory(self, user_id, history_id, now=None, *,
                    expected_key=None, _manage_transaction=True):
        self.undone_memories.append(
            (user_id, history_id, expected_key, _manage_transaction))
        return {"undone": True,
                "memory": {"memory_key": expected_key, "value": "دمشق",
                           "source": "user", "revision": 3}}

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["task.undo"] == "write"
    assert kinds["memory.undo"] == "write"
    assert {"task.undo", "memory.undo"} <= WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call(
        "task.undo", {"title": " دفع الفاتورة "}, NOW)[1] == {
        "title": "دفع الفاتورة"}
    assert normalize_tool_call(
        "task.undo", {"task_id": "t1", "history_id": 41}, NOW)[1] == {
        "task_id": "t1", "history_id": 41}
    assert normalize_tool_call(
        "memory.undo", {"key": " المدينة "}, NOW)[1] == {"key": "المدينة"}
    assert normalize_tool_call(
        "memory.undo", {"key": "المدينة", "history_id": 7}, NOW)[1] == {
        "key": "المدينة", "history_id": 7}


@pytest.mark.parametrize("tool,bad", [
    ("task.undo", {}),
    ("task.undo", {"task_id": "t1", "title": "x"}),
    ("task.undo", {"title": "x", "history_id": 41}),
    ("task.undo", {"task_id": "t1", "history_id": 0}),
    ("task.undo", {"task_id": "t1", "history_id": -3}),
    ("task.undo", {"task_id": "t1", "history_id": True}),
    ("task.undo", {"task_id": "t1", "history_id": "41"}),
    ("task.undo", {"task_id": "t1", "confirm": True}),
    ("task.undo", {"title": "x", "user_id": "u2"}),
    ("memory.undo", {}),
    ("memory.undo", {"query": "المدينة"}),
    ("memory.undo", {"key": "المدينة", "value": "حلب"}),
    ("memory.undo", {"key": "المدينة", "history_id": 0}),
    ("memory.undo", {"key": "المدينة", "history_id": True}),
    ("memory.undo", {"key": "", "history_id": 7}),
    ("memory.undo", {"key": "k" * 121}),
])
def test_normalize_rejects(tool, bad):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, bad, NOW)


def test_resolve_pins_history_and_rejects_no_undo():
    store = RecordingStore()
    resolved = resolve_undoable_task(store, "u1", {"title": "دفع الفاتورة"})
    assert resolved["task"]["id"] == "t1"
    assert resolved["undo"]["history_id"] == 41
    # t2 has no undoable change (e.g. only its creation): fail closed.
    with pytest.raises(ToolError):
        resolve_undoable_task(store, "u1", {"task_id": "t2"})
    with pytest.raises(ToolError):
        resolve_undoable_task(store, "u2", {"task_id": "t1"})
    with pytest.raises(ToolError):
        resolve_undoable_task(store, "u1", {"task_id": "missing"})
    assert resolve_undoable_memory(store, "u1", "المدينة")["history_id"] == 7
    with pytest.raises(ToolError):
        resolve_undoable_memory(store, "u1", "غير موجود")
    with pytest.raises(ToolError):
        resolve_undoable_memory(store, "u2", "المدينة")


def test_execute_requires_pinned_form_and_trims_projection():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "task.undo", {"task_id": "t1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "memory.undo", {"key": "المدينة"}, NOW)
    assert store.undone_tasks == [] and store.undone_memories == []

    out = execute_local_tool(
        store, "u1", "task.undo", {"task_id": "t1", "history_id": 41}, NOW)
    assert store.undone_tasks[0][:3] == ("u1", "t1", 41)
    assert "created" not in store.undone_tasks[0][3]
    assert "deleted" not in store.undone_tasks[0][3]
    assert out["result"] == {
        "id": "t1", "title": "دفع الفاتورة", "status": "pending",
        "due_at": NOW + 3600, "undone": True, "undone_action": "updated"}
    assert out["external_action"] is False and out["live"] is False

    out = execute_local_tool(
        store, "u1", "memory.undo",
        {"key": "المدينة", "history_id": 7}, NOW)
    assert store.undone_memories == [("u1", 7, "المدينة", True)]
    assert out["result"] == {"memory_key": "المدينة", "value": "دمشق",
                             "undone": True}


def _review(store, tool, arguments):
    from types import SimpleNamespace

    from rex.service import RexService

    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool=tool, arguments=arguments,
                               reason_ar="تراجع")
    return service._review_model_proposal("u1", proposal, NOW)


def test_service_review_pins_history_id():
    store = RecordingStore()
    item, card = _review(store, "task.undo", {"title": "دفع الفاتورة"})
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert item["arguments"] == {"task_id": "t1", "history_id": 41}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.undone_tasks == []  # review never undoes
    assert store.approvals[0][1] == "local_tool:task.undo"
    assert any("updated" in f for f in item["review"]["findings"])

    item, card = _review(store, "memory.undo", {"key": "المدينة"})
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"key": "المدينة", "history_id": 7}
    assert store.undone_memories == []
    assert store.approvals[1][1] == "local_tool:memory.undo"
    # No memory value leaks into findings.
    assert not any("دمشق" in f for f in item["review"]["findings"])


def test_service_review_rejects_dead_cards():
    store = RecordingStore()
    for tool, arguments in [
        ("task.undo", {"task_id": "t2"}),          # nothing undoable
        ("task.undo", {"title": "غير موجودة"}),
        ("memory.undo", {"key": "غير موجود"}),
        ("memory.undo", {"key": "المدينة", "value": "حلب"}),
    ]:
        item, card = _review(store, tool, arguments)
        assert item["status"] == "rejected_local_review", (tool, arguments)
        assert card is None
    assert store.approvals == []
