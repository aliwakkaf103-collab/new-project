"""Synthetic tests for occurrence.list/complete/cancel/reschedule.

No network and no real keys. The model proposes one task selector plus
an optional exact occurrence_due_at (omitted = current occurrence);
local review pins task_id + occurrence_key + due_at, so an approval
card changes exactly one occurrence and never the whole series.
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
DUE = NOW + 86_400
NEXT = DUE + 86_400
MOVED = DUE + 172_800


class RecordingStore:
    def __init__(self):
        self.tasks = {
            "u1": [
                {"id": "t1", "title": "دوا الضغط", "status": "pending",
                 "due_at": DUE, "recurrence": "daily"},
                {"id": "t2", "title": "موعد طبيب", "status": "pending",
                 "due_at": DUE, "recurrence": "none"},
            ],
            "u2": [
                {"id": "t9", "title": "دوا الضغط", "status": "pending",
                 "due_at": DUE, "recurrence": "daily"},
            ],
        }
        self.occurrences = {
            "t1": [
                {"occurrence_key": "k0", "due_at": DUE - 86_400,
                 "status": "completed", "completed_at": DUE - 80_000},
                {"occurrence_key": "k1", "due_at": DUE,
                 "status": "pending", "completed_at": None},
                {"occurrence_key": "k2", "due_at": NEXT,
                 "status": "pending", "completed_at": None},
            ],
            "t2": [
                {"occurrence_key": "k3", "due_at": DUE,
                 "status": "pending", "completed_at": None},
            ],
            "t9": [
                {"occurrence_key": "k9", "due_at": DUE,
                 "status": "pending", "completed_at": None},
            ],
        }
        self.calls = []
        self.approvals = []

    def get_task(self, user_id, task_id):
        for row in self.tasks.get(user_id, []):
            if row["id"] == task_id:
                return dict(row)
        return None

    def list_tasks(self, user_id, now=None):
        return [dict(r) for r in self.tasks.get(user_id, [])]

    def list_task_occurrences(self, user_id, task_id):
        if self.get_task(user_id, task_id) is None:
            raise ToolError("task not found", "not_found")
        return [dict(r) for r in self.occurrences[task_id]]

    def _apply(self, user_id, task_id, key, status=None, due_at=None,
               now=None, manage=True):
        self.calls.append((user_id, task_id, key, status, due_at, manage))
        task = self.get_task(user_id, task_id)
        occ = next(o for o in self.occurrences[task_id]
                   if o["occurrence_key"] == key)
        if status:
            occ["status"] = status
            occ["completed_at"] = now
        if due_at:
            occ["due_at"] = due_at
            occ["status"] = "pending"
        return {"task": task, "occurrence": dict(occ),
                "series_preserved": True}

    def complete_occurrence(self, user_id, task_id, key, now=None,
                            _manage_transaction=True):
        return self._apply(user_id, task_id, key, "completed",
                           now=now, manage=_manage_transaction)

    def cancel_occurrence(self, user_id, task_id, key, now=None,
                          _manage_transaction=True):
        return self._apply(user_id, task_id, key, "cancelled",
                           now=now, manage=_manage_transaction)

    def check_occurrence_reschedule(self, user_id, task_id, key, due_at):
        return True

    def reschedule_occurrence(self, user_id, task_id, key, due_at,
                              now=None, _manage_transaction=True):
        return self._apply(user_id, task_id, key, due_at=due_at,
                           now=now, manage=_manage_transaction)

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["occurrence.list"] == "read"
    for tool in ("occurrence.complete", "occurrence.cancel",
                 "occurrence.reschedule"):
        assert kinds[tool] == "write"
        assert tool in WRITE_TOOLS
    assert "occurrence.list" in READ_ONLY_TOOLS


def test_normalize_proposal_pinned_and_list_forms():
    assert normalize_tool_call(
        "occurrence.list", {"title": "دوا الضغط"}, NOW)[1] == {
        "title": "دوا الضغط", "status": "all", "limit": 20}
    assert normalize_tool_call(
        "occurrence.complete", {"title": "دوا الضغط"}, NOW)[1] == {
        "title": "دوا الضغط"}
    assert normalize_tool_call(
        "occurrence.cancel",
        {"task_id": "t1", "occurrence_due_at": NEXT}, NOW)[1] == {
        "task_id": "t1", "occurrence_due_at": NEXT}
    assert normalize_tool_call(
        "occurrence.reschedule",
        {"title": "دوا الضغط", "new_due_at": MOVED}, NOW)[1] == {
        "title": "دوا الضغط", "new_due_at": MOVED}
    assert normalize_tool_call(
        "occurrence.complete",
        {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE},
        NOW)[1] == {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE}


@pytest.mark.parametrize("tool,bad", [
    ("occurrence.list", {}),
    ("occurrence.list", {"title": "x", "user_id": "u2"}),
    ("occurrence.list", {"title": "x", "status": "open"}),
    ("occurrence.list", {"title": "x", "limit": 0}),
    ("occurrence.list", {"title": "x", "occurrence_key": "k1"}),
    ("occurrence.complete", {}),
    ("occurrence.complete", {"title": "x", "task_id": "t1"}),
    ("occurrence.complete", {"title": "x", "occurrence_key": "k1"}),
    ("occurrence.complete", {"title": "x", "confirm": True}),
    ("occurrence.complete", {"title": "x", "occurrence_due_at": True}),
    ("occurrence.cancel", {"title": "x", "new_due_at": MOVED}),
    ("occurrence.reschedule", {"title": "x"}),
    ("occurrence.reschedule", {"title": "x", "new_due_at": NOW - 1}),
    ("occurrence.reschedule",
     {"title": "x", "occurrence_due_at": MOVED, "new_due_at": MOVED}),
    ("occurrence.reschedule",
     {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE,
      "new_due_at": DUE}),
])
def test_normalize_rejects(tool, bad):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, bad, NOW)


def test_list_is_owner_scoped_and_hides_keys():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "occurrence.list", {"title": "دوا الضغط"}, NOW)
    result = out["result"]
    assert result["task"]["id"] == "t1"
    assert result["total"] == 3
    assert [i["status"] for i in result["items"]] == [
        "completed", "pending", "pending"]
    assert "k1" not in str(result)
    assert "occurrence_key" not in str(result)
    # Foreign task id resolves to nothing for this user.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.list", {"task_id": "t9"}, NOW)


def test_execute_requires_pinned_occurrence():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.complete",
            {"title": "دوا الضغط"}, NOW)
    assert store.calls == []


def test_execute_pinned_complete_cancel_reschedule():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "occurrence.complete",
        {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE}, NOW)
    assert out["result"]["occurrence"]["status"] == "completed"
    assert out["result"]["series_preserved"] is True
    assert "k1" not in str(out["result"])

    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "occurrence.cancel",
        {"task_id": "t1", "occurrence_key": "k2", "due_at": NEXT}, NOW)
    assert out["result"]["occurrence"]["status"] == "cancelled"

    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "occurrence.reschedule",
        {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE,
         "new_due_at": MOVED}, NOW)
    assert out["result"]["occurrence"]["due_at"] == MOVED
    assert store.calls[0][-1] is True  # manage_transaction default


def test_execute_stale_conflict_and_one_time_fail_closed():
    store = RecordingStore()
    # Already completed occurrence cannot be completed again.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.complete",
            {"task_id": "t1", "occurrence_key": "k0",
             "due_at": DUE - 86_400}, NOW)
    # Pinned due no longer matches the occurrence (moved after card).
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.cancel",
            {"task_id": "t1", "occurrence_key": "k1", "due_at": NEXT}, NOW)
    # Reschedule onto another occurrence's date conflicts.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.reschedule",
            {"task_id": "t1", "occurrence_key": "k1", "due_at": DUE,
             "new_due_at": NEXT}, NOW)
    # One-time task: occurrence tools refuse, series tools apply.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "occurrence.complete",
            {"task_id": "t2", "occurrence_key": "k3", "due_at": DUE}, NOW)
    assert store.calls == []


def _review(store, tool, arguments, user_id="u1"):
    from types import SimpleNamespace

    from rex.service import RexService

    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool=tool, arguments=arguments,
                               reason_ar="حدث واحد")
    return service._review_model_proposal(user_id, proposal, NOW)


def test_service_review_pins_current_occurrence():
    store = RecordingStore()
    item, card = _review(store, "occurrence.complete",
                         {"title": "دوا الضغط"})
    assert item["status"] == "pending_approval"
    # Omitted occurrence_due_at pins the current occurrence (k1/DUE).
    assert item["arguments"] == {
        "task_id": "t1", "occurrence_key": "k1", "due_at": DUE}
    assert card["executed"] is False
    assert store.calls == []  # review never mutates
    findings = " ".join(item["review"]["findings"])
    assert "k1" not in findings
    assert "recurrence=daily" in findings


def test_service_review_pins_exact_date_and_reschedule():
    store = RecordingStore()
    item, _card = _review(
        store, "occurrence.reschedule",
        {"title": "دوا الضغط", "occurrence_due_at": NEXT,
         "new_due_at": MOVED})
    assert item["arguments"] == {
        "task_id": "t1", "occurrence_key": "k2", "due_at": NEXT,
        "new_due_at": MOVED}


def test_service_review_rejects_resolved_one_time_and_conflict():
    store = RecordingStore()
    for tool, args in [
        ("occurrence.complete",
         {"title": "دوا الضغط", "occurrence_due_at": DUE - 86_400}),
        ("occurrence.complete", {"title": "موعد طبيب"}),
        ("occurrence.reschedule",
         {"title": "دوا الضغط", "new_due_at": NEXT}),
        ("occurrence.cancel", {"title": "ما في هيك مهمة"}),
    ]:
        item, card = _review(store, tool, args)
        assert item["status"] == "rejected_local_review", (tool, args)
        assert card is None
    assert store.approvals == []
    assert store.calls == []


def test_service_review_read_tool_needs_no_approval():
    store = RecordingStore()
    item, card = _review(store, "occurrence.list",
                         {"title": "دوا الضغط"})
    assert item["status"] == "read_only"
    assert card is None
    assert store.approvals == []
