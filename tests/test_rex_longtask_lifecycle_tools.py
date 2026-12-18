"""Synthetic tests for longtask.pause/resume/cancel tools.

No network and no real keys. Covers exactly-one selectors, status-gated
resolution (pause: running; resume: pending/paused/interrupted; cancel:
not completed/cancelled), ambiguous/missing/foreign/wrong-status
rejection, bounded result projection without step text, and service
review resolving titles to exact longtask_ids before any approval card.
The model changes status only; it never advances or runs steps.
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
    def __init__(self):
        self.long_tasks = [
            {"id": "l1", "user_id": "u1", "title": "بحث السوق",
             "steps": ["جمع", "تحليل"], "current_step": 1,
             "total_steps": 2, "progress": 0.5, "status": "running"},
            {"id": "l2", "user_id": "u1", "title": "بحث المنافسين",
             "steps": ["جمع"], "current_step": 0,
             "total_steps": 1, "progress": 0.0, "status": "paused"},
            {"id": "l3", "user_id": "u1", "title": "تقرير شهري",
             "steps": ["كتابة"], "current_step": 0,
             "total_steps": 1, "progress": 0.0, "status": "pending"},
            {"id": "l4", "user_id": "u1", "title": "أرشفة قديمة",
             "steps": ["نقل"], "current_step": 1,
             "total_steps": 1, "progress": 1.0, "status": "completed"},
            {"id": "l5", "user_id": "u1", "title": "خطة ملغاة",
             "steps": ["x"], "current_step": 0,
             "total_steps": 1, "progress": 0.0, "status": "cancelled"},
            {"id": "l6", "user_id": "u1", "title": "مزامنة منقطعة",
             "steps": ["x", "y"], "current_step": 1,
             "total_steps": 2, "progress": 0.5, "status": "interrupted"},
            {"id": "l9", "user_id": "u2", "title": "بحث السوق",
             "steps": ["جمع"], "current_step": 0,
             "total_steps": 1, "progress": 0.0, "status": "running"},
        ]
        self.calls = []

    def list_long_tasks(self, user_id):
        return [dict(r) for r in self.long_tasks if r["user_id"] == user_id]

    def get_long_task(self, user_id, task_id):
        return next((dict(r) for r in self.long_tasks
                     if r["id"] == task_id and r["user_id"] == user_id), None)

    def _change(self, name, status, user_id, task_id, now=None,
                _manage_transaction=True):
        self.calls.append((name, task_id))
        row = next(r for r in self.long_tasks if r["id"] == task_id)
        row["status"] = status
        return dict(row)

    def pause_long_task(self, user_id, task_id, now=None,
                        _manage_transaction=True):
        return self._change("pause", "paused", user_id, task_id)

    def start_long_task(self, user_id, task_id, now=None,
                        _manage_transaction=True):
        return self._change("start", "running", user_id, task_id)

    def cancel_long_task(self, user_id, task_id, now=None,
                         _manage_transaction=True):
        return self._change("cancel", "cancelled", user_id, task_id)


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    for tool in ("longtask.pause", "longtask.resume", "longtask.cancel"):
        assert kinds[tool] == "write"
        assert tool in WRITE_TOOLS


@pytest.mark.parametrize("tool", ["longtask.pause", "longtask.resume",
                                  "longtask.cancel"])
def test_selector_only(tool):
    _tool, args = normalize_tool_call(tool, {"title": "بحث السوق"}, NOW)
    assert args == {"title": "بحث السوق"}
    for bad in ({}, {"title": "x", "query": "y"},
                {"longtask_id": "l1", "title": "x"},
                {"title": "x", "user_id": "u2"},
                {"title": "x", "confirm": True},
                {"title": "x", "steps": ["a"]},
                {"longtask_id": ""}, {"title": "  "}):
        with pytest.raises(ToolError):
            normalize_tool_call(tool, bad, NOW)


def test_pause_running_by_title_exact_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "longtask.pause",
                             {"title": "بحث السوق"}, NOW)
    assert store.calls == [("pause", "l1")]
    assert out["result"]["status"] == "paused"
    assert set(out["result"]) == {"id", "title", "status", "current_step",
                                   "total_steps", "progress"}
    assert "steps" not in out["result"]


@pytest.mark.parametrize("selector", [
    {"longtask_id": "l2"},   # paused, not running
    {"longtask_id": "l3"},   # pending
    {"longtask_id": "l4"},   # completed
    {"longtask_id": "l9"},   # foreign
    {"longtask_id": "nope"},
    {"title": "غير موجود"},
])
def test_pause_wrong_status_fails_closed(selector):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.pause", selector, NOW)
    assert store.calls == []


@pytest.mark.parametrize("task_id", ["l2", "l3", "l6"])
def test_resume_eligible_statuses(task_id):
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "longtask.resume",
                             {"longtask_id": task_id}, NOW)
    assert out["result"]["status"] == "running"
    assert store.calls == [("start", task_id)]


@pytest.mark.parametrize("selector", [
    {"longtask_id": "l1"},   # already running
    {"longtask_id": "l4"},   # completed
    {"longtask_id": "l5"},   # cancelled
    {"longtask_id": "l9"},   # foreign
])
def test_resume_wrong_status_fails_closed(selector):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.resume", selector, NOW)
    assert store.calls == []


@pytest.mark.parametrize("task_id", ["l1", "l2", "l3", "l6"])
def test_cancel_eligible_statuses(task_id):
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "longtask.cancel",
                             {"longtask_id": task_id}, NOW)
    assert out["result"]["status"] == "cancelled"


@pytest.mark.parametrize("selector", [
    {"longtask_id": "l4"},   # completed: cannot cancel
    {"longtask_id": "l5"},   # already cancelled
    {"longtask_id": "l9"},   # foreign
    {"title": "بحث"},        # ambiguous across eligible
])
def test_cancel_fails_closed(selector):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.cancel", selector, NOW)
    assert store.calls == []


def test_service_review_resolves_and_rejects():
    from types import SimpleNamespace

    from rex.service import RexService

    store = RecordingStore()
    store.create_approval = lambda *a, **k: {"id": "ap1"}
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="longtask.pause", arguments={"title": "بحث السوق"},
        reason_ar="إيقاف")
    item, card = service._review_model_proposal("u1", proposal, NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"longtask_id": "l1"}
    assert card["arguments"] == {"longtask_id": "l1"}
    assert any("status=running" in f for f in item["review"]["findings"])
    bad = SimpleNamespace(
        tool="longtask.resume", arguments={"title": "بحث السوق"},
        reason_ar="استئناف")  # running: not resumable
    item, card = service._review_model_proposal("u1", bad, NOW)
    assert item["status"] == "rejected_local_review" and card is None
    ambiguous = SimpleNamespace(
        tool="longtask.cancel", arguments={"query": "بحث"},
        reason_ar="إلغاء")
    item, card = service._review_model_proposal("u1", ambiguous, NOW)
    assert item["status"] == "rejected_local_review" and card is None
