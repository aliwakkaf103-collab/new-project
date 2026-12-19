"""Synthetic tests for the approval-gated longtask.create tool.

No network and no real keys. Creation is pending-only: the model may
propose a title plus 1-20 bounded step texts the user stated, the
approval card carries exactly that normalized payload, and execution
creates the plan without starting or advancing any step. The result
projection omits step texts, matching longtask.list/lifecycle.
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
        self.created = []
        self.approvals = []

    def create_long_task(self, user_id, title, steps, now=None,
                         _manage_transaction=True):
        self.created.append((user_id, title, list(steps),
                             _manage_transaction))
        return {"id": "l-new", "user_id": user_id, "title": title,
                "steps": list(steps), "current_step": 0,
                "total_steps": len(steps), "progress": 0.0,
                "status": "pending"}

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["longtask.create"] == "write"
    assert "longtask.create" in WRITE_TOOLS


def test_normalize_strips_and_bounds():
    _tool, args = normalize_tool_call(
        "longtask.create",
        {"title": "  خطة بحث  ", "steps": [" جمع ", "تحليل"]}, NOW)
    assert args == {"title": "خطة بحث", "steps": ["جمع", "تحليل"]}
    _tool, args = normalize_tool_call(
        "longtask.create",
        {"title": "x", "steps": [f"s{i}" for i in range(20)]}, NOW)
    assert len(args["steps"]) == 20


@pytest.mark.parametrize("bad", [
    {},
    {"title": "x"},
    {"steps": ["a"]},
    {"title": "x", "steps": []},
    {"title": "x", "steps": [f"s{i}" for i in range(21)]},
    {"title": "x", "steps": "جمع"},
    {"title": "x", "steps": [""]},
    {"title": "x", "steps": ["  "]},
    {"title": "x", "steps": [42]},
    {"title": "x", "steps": [None]},
    {"title": "x", "steps": ["a" * 201]},
    {"title": "", "steps": ["a"]},
    {"title": "  ", "steps": ["a"]},
    {"title": "t" * 201, "steps": ["a"]},
    {"title": 7, "steps": ["a"]},
    {"title": "x", "steps": ["a"], "status": "running"},
    {"title": "x", "steps": ["a"], "longtask_id": "l1"},
    {"title": "x", "steps": ["a"], "user_id": "u2"},
    {"title": "x", "steps": ["a"], "confirm": True},
    {"title": "x", "steps": ["a"], "tools": ["shell"]},
])
def test_normalize_rejects(bad):
    with pytest.raises(ToolError):
        normalize_tool_call("longtask.create", bad, NOW)


def test_execute_creates_pending_projection_without_steps():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "longtask.create",
        {"title": "خطة بحث", "steps": ["جمع", "تحليل", "كتابة"]}, NOW)
    assert store.created == [
        ("u1", "خطة بحث", ["جمع", "تحليل", "كتابة"], True)]
    assert out["result"] == {
        "id": "l-new", "title": "خطة بحث", "status": "pending",
        "current_step": 0, "total_steps": 3, "progress": 0.0}
    assert "steps" not in out["result"]
    assert out["external_action"] is False and out["live"] is False


def test_execute_invalid_creates_nothing():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "longtask.create",
                           {"title": "x", "steps": []}, NOW)
    assert store.created == []


def test_service_review_pending_approval_exact_payload():
    from types import SimpleNamespace

    from rex.service import RexService

    store = RecordingStore()
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="longtask.create",
        arguments={"title": " خطة بحث ", "steps": [" جمع", "تحليل "]},
        reason_ar="إنشاء خطة")
    item, card = service._review_model_proposal("u1", proposal, NOW)
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert item["arguments"] == {"title": "خطة بحث",
                                 "steps": ["جمع", "تحليل"]}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.created == []  # review never creates
    assert store.approvals[0][1] == "local_tool:longtask.create"
    bad = SimpleNamespace(
        tool="longtask.create",
        arguments={"title": "x", "steps": ["a"], "status": "running"},
        reason_ar="بدء فوري")
    item, card = service._review_model_proposal("u1", bad, NOW)
    assert item["status"] == "rejected_local_review" and card is None
    assert len(store.approvals) == 1  # no dead approval card
