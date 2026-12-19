"""Synthetic tests for longtask.advance.

longtask.advance completes exactly one current step of a running
owned long task, approval-gated. The model proposes only a selector
(known longtask_id or title/query as the user said it), never a step
index; local review pins the exact current step_index before any
approval card, execution requires that pinned form, and a task that
paused or already advanced past the pinned step fails closed. A bare
text step stays an explicit simulation; an attached allowlisted
read-only tool result is projected bounded.
"""
import types

import pytest

from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.service import RexService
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
            {"id": "lt1", "user_id": "u1", "title": "بحث السوق",
             "status": "running", "current_step": 1, "total_steps": 3,
             "steps": ["جمع", "تحليل", "تلخيص"], "progress": 1 / 3},
            {"id": "lt2", "user_id": "u1", "title": "بحث المنافسين",
             "status": "paused", "current_step": 0, "total_steps": 2,
             "steps": ["أ", "ب"], "progress": 0},
            {"id": "lt3", "user_id": "u1", "title": "بحث الأسعار",
             "status": "running", "current_step": 0, "total_steps": 1,
             "steps": ["خطوة"], "progress": 0},
        ]
        self.advanced = []
        self.approvals = []
        self.attached = []
        self.tool_result = None

    def get_long_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((r for r in self.tasks if r["id"] == task_id), None)

    def list_long_tasks(self, user_id):
        return list(self.tasks) if user_id == "u1" else []

    def list_long_task_tools(self, user_id, task_id):
        return list(self.attached)

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}

    def advance_long_task(self, user_id, task_id, now=None,
                          expected_step_index=None,
                          _manage_transaction=True):
        self.advanced.append(
            (user_id, task_id, expected_step_index, _manage_transaction))
        row = self.get_long_task(user_id, task_id)
        assert row["current_step"] == expected_step_index
        row["current_step"] += 1
        if row["current_step"] >= row["total_steps"]:
            row["status"] = "completed"
        row["progress"] = row["current_step"] / row["total_steps"]
        return {
            "task": dict(row), "applied": True,
            "step_index": expected_step_index,
            "step_title": row["steps"][expected_step_index],
            "tool": "memory.search" if self.tool_result else None,
            "tool_result": self.tool_result,
            "simulation": self.tool_result is None,
            "live": False, "external_action": False,
            "executed": self.tool_result is not None,
        }


def run(store, args, user="u1", now=NOW, **kwargs):
    return execute_local_tool(
        store, user, "longtask.advance", args, now, **kwargs)["result"]


def test_tool_is_write_and_catalogued_everywhere():
    assert "longtask.advance" in WRITE_TOOLS
    assert "longtask.advance" not in READ_ONLY_TOOLS
    assert "longtask.advance" in BRAIN_WRITE_TOOLS
    names = {entry["id"] for entry in tool_catalog()}
    assert "longtask.advance" in names


def test_normalize_selector_and_pinned_forms_only():
    assert normalize_tool_call(
        "longtask.advance", {"title": "بحث السوق"}, NOW)[1] == {
        "title": "بحث السوق"}
    assert normalize_tool_call(
        "longtask.advance",
        {"longtask_id": "lt1", "step_index": 1}, NOW)[1] == {
        "longtask_id": "lt1", "step_index": 1}
    for bad in ({"title": "x", "step_index": 1},
                {"longtask_id": "lt1", "step_index": True},
                {"longtask_id": "lt1", "step_index": -1},
                {"longtask_id": "lt1", "step_index": 21},
                {"longtask_id": "lt1", "user_id": "u2"},
                {"longtask_id": "lt1", "title": "x"},
                {}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.advance", bad, NOW)


def test_bare_selector_never_executes():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, {"longtask_id": "lt1"})
    with pytest.raises(ToolError):
        run(store, {"title": "بحث السوق"})
    assert store.advanced == []


def test_pinned_advance_completes_one_step_simulation_honest():
    store = RecordingStore()
    result = run(store, {"longtask_id": "lt1", "step_index": 1},
                 manage_transaction=False)
    assert result["current_step"] == 2 and result["status"] == "running"
    assert result["step_index"] == 1 and result["step_title"] == "تحليل"
    assert result["simulation"] is True and result["executed"] is False
    assert result["live"] is False and result["external_action"] is False
    assert "tool_result" not in result
    assert store.advanced == [("u1", "lt1", 1, False)]


def test_stale_pinned_step_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, {"longtask_id": "lt1", "step_index": 0})
    assert store.advanced == []


def test_paused_foreign_missing_fail_closed():
    store = RecordingStore()
    for args, user in (({"longtask_id": "lt2", "step_index": 0}, "u1"),
                       ({"longtask_id": "lt1", "step_index": 1}, "u2"),
                       ({"longtask_id": "nope", "step_index": 0}, "u1")):
        with pytest.raises(ToolError):
            run(store, args, user=user)
    assert store.advanced == []


def test_attached_tool_result_projected_bounded():
    store = RecordingStore()
    store.tool_result = {"tool": "memory.search", "result": {"items": []}}
    result = run(store, {"longtask_id": "lt1", "step_index": 1})
    assert result["executed"] is True and result["simulation"] is False
    assert result["tool"] == "memory.search"
    assert result["tool_result"] == store.tool_result

    store = RecordingStore()
    store.tool_result = {"blob": "x" * 5000}
    result = run(store, {"longtask_id": "lt1", "step_index": 1})
    assert "tool_result" not in result
    assert result["tool_result_truncated"] is True


def _proposal(args):
    return types.SimpleNamespace(
        tool="longtask.advance", arguments=args, reason_ar="تقدّم خطوة")


def test_review_pins_current_step_and_creates_card():
    store = RecordingStore()
    service = RexService(store, clock=lambda: NOW, environ={})
    item, card = service._review_model_proposal(
        "u1", _proposal({"title": "بحث السوق"}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"longtask_id": "lt1", "step_index": 1}
    findings = " ".join(item["review"]["findings"])
    assert "step=1/3" in findings and "تحليل" in findings
    assert "simulation=true" in findings
    assert card["approval"]["status"] == "pending"
    assert store.approvals[0][2] == {
        "tool": "longtask.advance",
        "arguments": {"longtask_id": "lt1", "step_index": 1}}
    assert store.advanced == []  # review never advances


def test_review_rejects_paused_and_ambiguous_without_card():
    store = RecordingStore()
    service = RexService(store, clock=lambda: NOW, environ={})
    for args in ({"title": "بحث المنافسين"}, {"query": "بحث"},
                 {"longtask_id": "nope"}):
        item, card = service._review_model_proposal(
            "u1", _proposal(args), NOW)
        assert item["status"] == "rejected_local_review", args
        assert card is None
    assert store.approvals == []
