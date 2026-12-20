"""Synthetic tests for longtask.attach.

longtask.attach records one allowlisted read-only tool on a
not-yet-run step of an owned not-completed long task, approval-gated.
The model proposes a selector plus attach_tool and optional
attach_arguments/step_index (omitted step means the current step);
local review pins longtask_id + step_index + tool + normalized nested
arguments before any approval card, execution requires that pinned
form, and attaching never executes the tool.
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
            {"id": "lt2", "user_id": "u1", "title": "بحث سفر",
             "status": "pending", "current_step": 0, "total_steps": 2,
             "steps": ["أ", "ب"], "progress": 0},
            {"id": "lt3", "user_id": "u1", "title": "بحث قديم",
             "status": "completed", "current_step": 1, "total_steps": 1,
             "steps": ["خطوة"], "progress": 1},
        ]
        self.attached = []
        self.approvals = []

    def get_long_task(self, user_id, task_id):
        if user_id != "u1":
            return None
        return next((r for r in self.tasks if r["id"] == task_id), None)

    def list_long_tasks(self, user_id):
        return list(self.tasks) if user_id == "u1" else []

    def list_long_task_tools(self, user_id, task_id):
        return [a for a in self.attached if a["task_id"] == task_id]

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}

    def attach_long_task_tool(self, user_id, task_id, step_index, tool,
                              arguments, now=None,
                              _manage_transaction=True):
        record = {"task_id": task_id, "step_index": step_index,
                  "tool": tool, "arguments": arguments,
                  "status": "pending", "manage": _manage_transaction}
        self.attached.append(record)
        return dict(record)


def run(store, args, user="u1", now=NOW, **kwargs):
    return execute_local_tool(
        store, user, "longtask.attach", args, now, **kwargs)["result"]


PINNED = {"longtask_id": "lt1", "step_index": 1,
          "attach_tool": "memory.search",
          "attach_arguments": {"query": "سوق"}}


def test_tool_is_write_and_catalogued_everywhere():
    assert "longtask.attach" in WRITE_TOOLS
    assert "longtask.attach" not in READ_ONLY_TOOLS
    assert "longtask.attach" in BRAIN_WRITE_TOOLS
    names = {entry["id"] for entry in tool_catalog()}
    assert "longtask.attach" in names


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call("longtask.attach", {
        "title": "بحث السوق", "attach_tool": "memory.search",
        "attach_arguments": {"query": "سوق"}}, NOW)[1] == {
        "title": "بحث السوق", "attach_tool": "memory.search",
        "attach_arguments": {"query": "سوق"}}
    assert normalize_tool_call("longtask.attach", PINNED, NOW)[1] == PINNED


def test_normalize_rejects_write_tools_and_bad_shapes():
    for bad in (
            {"title": "x", "attach_tool": "task.create",
             "attach_arguments": {"title": "y"}},
            {"title": "x", "attach_tool": "longtask.attach",
             "attach_arguments": {}},
            {"title": "x", "attach_tool": "shell"},
            {"title": "x"},
            {"title": "x", "attach_tool": "memory.search"},
            {"title": "x", "attach_tool": "memory.search",
             "attach_arguments": {"query": "y", "user_id": "u2"}},
            {"title": "x", "attach_tool": "memory.search",
             "attach_arguments": ["query"]},
            {"title": "x", "longtask_id": "lt1",
             "attach_tool": "task.list"},
            {"title": "x", "attach_tool": "task.list", "step_index": True},
            {"title": "x", "attach_tool": "task.list", "step_index": -1},
            {"title": "x", "attach_tool": "task.list", "step_index": 20},
            {"title": "x", "attach_tool": "task.list", "user_id": "u2"},
            {}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.attach", bad, NOW)


def test_bare_proposal_never_executes():
    store = RecordingStore()
    with pytest.raises(ToolError):
        run(store, {"title": "بحث السوق", "attach_tool": "task.list"})
    with pytest.raises(ToolError):
        run(store, {"longtask_id": "lt1", "attach_tool": "task.list"})
    assert store.attached == []


def test_pinned_attach_records_without_executing():
    store = RecordingStore()
    result = run(store, PINNED, manage_transaction=False)
    assert result["step_index"] == 1 and result["step_title"] == "تحليل"
    assert result["attached_tool"] == "memory.search"
    assert result["attachment_status"] == "pending"
    assert result["executed"] is False
    assert result["live"] is False and result["external_action"] is False
    assert store.attached[0]["manage"] is False
    assert store.attached[0]["arguments"] == {"query": "سوق"}


def test_future_step_attach_allowed_past_step_fails_closed():
    store = RecordingStore()
    result = run(store, {**PINNED, "step_index": 2})
    assert result["step_title"] == "تلخيص"
    with pytest.raises(ToolError):
        run(store, {**PINNED, "step_index": 0})  # already ran
    with pytest.raises(ToolError):
        run(store, {**PINNED, "step_index": 3})  # does not exist
    assert len(store.attached) == 1


def test_step_with_tool_completed_foreign_fail_closed():
    store = RecordingStore()
    run(store, PINNED)
    with pytest.raises(ToolError):
        run(store, PINNED)  # already carries a tool; never replaces
    for args, user in (({**PINNED, "longtask_id": "lt3",
                         "step_index": 0}, "u1"),
                       (PINNED, "u2"),
                       ({**PINNED, "longtask_id": "nope"}, "u1")):
        with pytest.raises(ToolError):
            run(store, args, user=user)
    assert len(store.attached) == 1


def _proposal(args):
    return types.SimpleNamespace(
        tool="longtask.attach", arguments=args, reason_ar="ربط أداة")


def test_review_pins_current_step_and_creates_card():
    store = RecordingStore()
    service = RexService(store, clock=lambda: NOW, environ={})
    item, card = service._review_model_proposal("u1", _proposal({
        "title": "بحث السوق", "attach_tool": "memory.search",
        "attach_arguments": {"query": "سوق"}}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == PINNED
    findings = " ".join(item["review"]["findings"])
    assert "step=1/3" in findings and "تحليل" in findings
    assert "attach_tool=memory.search" in findings
    assert card["approval"]["status"] == "pending"
    assert store.approvals[0][2] == {
        "tool": "longtask.attach", "arguments": PINNED}
    assert store.attached == []  # review never attaches


def test_review_pins_stated_future_step_on_pending_task():
    store = RecordingStore()
    service = RexService(store, clock=lambda: NOW, environ={})
    item, card = service._review_model_proposal("u1", _proposal({
        "title": "بحث سفر", "attach_tool": "memory.search",
        "attach_arguments": {"query": "سفر"}, "step_index": 1}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"]["longtask_id"] == "lt2"
    assert item["arguments"]["step_index"] == 1
    assert card is not None and store.attached == []


def test_review_rejects_dead_cards_without_approval():
    store = RecordingStore()
    run(store, PINNED)  # step 1 now carries a tool
    service = RexService(store, clock=lambda: NOW, environ={})
    for args in ({"title": "بحث السوق", "attach_tool": "memory.search",
                  "attach_arguments": {"query": "سوق"}},
                 {"title": "بحث قديم", "attach_tool": "memory.search",
                  "attach_arguments": {"query": "قديم"}},
                 {"title": "بحث", "attach_tool": "memory.search",
                  "attach_arguments": {"query": "بحث"}},
                 {"longtask_id": "nope", "attach_tool": "memory.search",
                  "attach_arguments": {"query": "x"}},
                 {"title": "بحث السوق", "attach_tool": "memory.search",
                  "attach_arguments": {"query": "سوق"},
                  "step_index": 0}):
        item, card = service._review_model_proposal(
            "u1", _proposal(args), NOW)
        assert item["status"] == "rejected_local_review", args
        assert card is None
    assert store.approvals == []
