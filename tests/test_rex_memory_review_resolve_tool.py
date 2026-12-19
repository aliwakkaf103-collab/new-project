"""Synthetic tests for memory.review.resolve (approval-gated)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
ARGS = {"key": "city", "kind": "task", "title": "مهمة السفر",
        "decision": "keep"}


class RecordingStore:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [
            {"id": "d1", "memory_key": "city", "kind": "task",
             "title": "مهمة السفر", "status": "needs_review",
             "reference_id": "t-secret"}]
        self.resolved = []

    def memory_derivatives(self, user_id, key, include_inactive=False):
        return [r for r in self.rows if r["memory_key"] == key]

    def resolve_memory_review(self, user_id, derivative_id, decision,
                              now=None, _manage_transaction=True):
        self.resolved.append((user_id, derivative_id, decision,
                              _manage_transaction))
        row = next(r for r in self.rows if r["id"] == derivative_id)
        return {"memory_key": row["memory_key"], "kind": row["kind"],
                "title": row["title"],
                "status": "active" if decision == "keep" else "invalidated",
                "decision": decision}


def test_catalogued_write_everywhere():
    assert "memory.review.resolve" in WRITE_TOOLS
    assert "memory.review.resolve" not in READ_ONLY_TOOLS
    assert "memory.review.resolve" in BRAIN_WRITE_TOOLS
    assert "memory.review.resolve" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["memory.review.resolve"] == "write"


def test_proposal_form_strict():
    assert normalize_tool_call("memory.review.resolve", ARGS, NOW)[1] == ARGS
    pinned = {**ARGS, "derivative_id": "d1"}
    assert normalize_tool_call(
        "memory.review.resolve", pinned, NOW)[1] == pinned
    for bad in ({**ARGS, "decision": "delete"},
                {**ARGS, "kind": "file"},
                {**ARGS, "user_id": "u2"},
                {k: v for k, v in ARGS.items() if k != "title"},
                {**ARGS, "reference_id": "t1"}):
        with pytest.raises(ToolError):
            normalize_tool_call("memory.review.resolve", bad, NOW)


def test_bare_proposal_never_executes():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "memory.review.resolve",
                           dict(ARGS), NOW)
    assert store.resolved == []


def test_pinned_keep_and_invalidate():
    for decision, status in (("keep", "active"),
                             ("invalidate", "invalidated")):
        store = RecordingStore()
        result = execute_local_tool(
            store, "u1", "memory.review.resolve",
            {**ARGS, "decision": decision, "derivative_id": "d1"}, NOW)["result"]
        assert result["status"] == status
        assert result["live"] is False
        assert "d1" not in str(result) and "t-secret" not in str(result)
        assert store.resolved[0][1:] == ("d1", decision, True)


def test_missing_ambiguous_stale_fail_closed():
    with pytest.raises(ToolError):
        execute_local_tool(RecordingStore(rows=[]), "u1",
                           "memory.review.resolve",
                           {**ARGS, "derivative_id": "d1"}, NOW)
    dup = RecordingStore(rows=[
        {"id": "d1", "memory_key": "city", "kind": "task",
         "title": "مهمة السفر", "status": "needs_review"},
        {"id": "d2", "memory_key": "city", "kind": "task",
         "title": "مهمة السفر", "status": "needs_review"}])
    with pytest.raises(ToolError):
        execute_local_tool(dup, "u1", "memory.review.resolve",
                           {**ARGS, "derivative_id": "d1"}, NOW)
    assert dup.resolved == []
    with pytest.raises(ToolError):
        execute_local_tool(RecordingStore(), "u1",
                           "memory.review.resolve",
                           {**ARGS, "derivative_id": "d-other"}, NOW)
