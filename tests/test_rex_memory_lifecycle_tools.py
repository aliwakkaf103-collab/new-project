"""Synthetic tests for approval-gated memory.remember / memory.forget.

No network and no real keys. Remember must only create a new key (an
existing key is a correction, never a silent overwrite); forget must
only delete an existing owned key by its exact key, with the linked
derivative count surfaced in review. The model can never set
provenance/consent/confidence or a confirm flag: the approval card is
the confirmation. Execution here stands for the post-approval path.
"""
import pytest

from rex.store import StoreError
from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self, rows=None, derivatives=0):
        self.rows = rows if rows is not None else [
            {"memory_key": "المشروب", "value": "شاي", "user_id": "u1"},
        ]
        self.derivatives = derivatives
        self.calls = []
        self.approvals = []

    def list_memories(self, user_id, query=None):
        return [dict(r) for r in self.rows
                if r["user_id"] == user_id
                and (query is None or query in r["memory_key"]
                     or query in r["value"])]

    def save_memory(self, user_id, key, value, source="user",
                    confidence=1.0, now=None, _manage_transaction=True):
        self.calls.append({
            "op": "save", "user_id": user_id, "key": key, "value": value,
            "source": source, "confidence": confidence, "now": now,
            "_manage_transaction": _manage_transaction,
        })
        return {"memory_key": key, "value": value, "revision": 1,
                "history_id": 3}

    def preview_memory_deletion(self, user_id, key):
        if not any(r["memory_key"] == key and r["user_id"] == user_id
                   for r in self.rows):
            raise StoreError("memory not found")
        return {"memory_key": key, "derivative_count": self.derivatives,
                "expected_version": "mfv1:fictional", "history_count": 1,
                "disclosure": "سجل التاريخ يبقى محفوظاً محلياً"}

    def delete_memory(self, user_id, key, now=None, confirm=False,
                      _manage_transaction=True, _expected_version=None):
        self.calls.append({
            "op": "delete", "user_id": user_id, "key": key, "now": now,
            "confirm": confirm,
            "_manage_transaction": _manage_transaction,
            "_expected_version": _expected_version,
        })
        return True

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload, now))
        return {"id": "a1", "action": action, "status": "pending"}


def test_both_are_write_tools_in_catalog():
    for tool in ("memory.remember", "memory.forget"):
        assert tool in WRITE_TOOLS
        entry = {i["id"]: i for i in tool_catalog()}[tool]
        assert entry["kind"] == "write"
        assert entry["live"] is False and entry["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("memory.remember", {"key": " اللون ", "value": " أزرق "},
     {"key": "اللون", "value": "أزرق"}),
    ("memory.forget", {"key": " المشروب "}, {"key": "المشروب"}),
])
def test_normalize_trims(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("memory.remember", {}),
    ("memory.remember", {"key": "اللون"}),
    ("memory.remember", {"key": "", "value": "أزرق"}),
    ("memory.remember", {"key": "اللون", "value": "  "}),
    ("memory.remember", {"key": "اللون", "value": "أزرق", "consent": True}),
    ("memory.remember", {"key": "اللون", "value": "أزرق", "source": "user"}),
    ("memory.remember", {"key": "x" * 121, "value": "أزرق"}),
    ("memory.forget", {}),
    ("memory.forget", {"key": ""}),
    ("memory.forget", {"key": "المشروب", "confirm": True}),
    ("memory.forget", {"query": "مشروب"}),
    ("memory.forget", {"key": "المشروب", "value": "شاي"}),
])
def test_normalize_rejects_invalid(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_remember_new_key_executes_with_fixed_provenance():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "memory.remember",
        {"key": "اللون", "value": "أزرق"}, NOW, manage_transaction=False)
    assert out["result"]["memory_key"] == "اللون"
    assert store.calls == [{
        "op": "save", "user_id": "u1", "key": "اللون", "value": "أزرق",
        "source": "user_approved_proposal", "confidence": 1.0, "now": NOW,
        "_manage_transaction": False,
    }]


def test_remember_existing_key_fails_closed_without_mutating():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "memory.remember",
            {"key": "المشروب", "value": "قهوة"}, NOW)
    assert store.calls == []


def test_forget_existing_key_reports_derivatives():
    store = RecordingStore(derivatives=2)
    out = execute_local_tool(
        store, "u1", "memory.forget",
        {"key": "المشروب", "expected_version": "mfv1:fictional",
         "derivatives_count": 2, "history_count": 1}, NOW,
        manage_transaction=False)
    assert out["result"] == {
        "memory_key": "المشروب", "deleted": True,
        "derivatives_invalidated": 2, "history_retained": 2,
        "erasure": False, "forgotten": True}
    assert store.calls == [{
        "op": "delete", "user_id": "u1", "key": "المشروب", "now": NOW,
        "confirm": True, "_manage_transaction": False,
        "_expected_version": "mfv1:fictional",
    }]


def test_forget_missing_or_foreign_key_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "memory.forget", {"key": "غير موجود"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u2", "memory.forget", {"key": "المشروب"}, NOW)
    assert store.calls == []


def test_service_review_gates_both_before_approval_card():
    from rex.model_brain import ToolProposal
    from rex.service import RexService

    store = RecordingStore(derivatives=1)
    service = RexService(store, clock=lambda: NOW, environ={})

    item, card = service._review_model_proposal(
        "u1", ToolProposal(
            "memory.remember", {"key": "اللون", "value": "أزرق"}), NOW)
    assert item["status"] == "pending_approval" and card is not None

    item, card = service._review_model_proposal(
        "u1", ToolProposal(
            "memory.remember", {"key": "المشروب", "value": "قهوة"}), NOW)
    assert item["status"] == "rejected_local_review" and card is None

    item, card = service._review_model_proposal(
        "u1", ToolProposal("memory.forget", {"key": "المشروب"}), NOW)
    assert item["status"] == "pending_approval" and card is not None
    assert any("derivative_count=1" in f
               for f in item["review"]["findings"])

    item, card = service._review_model_proposal(
        "u1", ToolProposal("memory.forget", {"key": "غير موجود"}), NOW)
    assert item["status"] == "rejected_local_review" and card is None

    # Exactly the two valid proposals became approval cards.
    assert [a[1] for a in store.approvals] == [
        "local_tool:memory.remember", "local_tool:memory.forget"]


def test_brain_allowlist_and_prompt_cover_both():
    from rex.model_brain import SYRIAN_SYSTEM_PROMPT
    from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE

    assert {"memory.remember", "memory.forget"} <= BRAIN_WRITE
    assert "memory.remember" in SYRIAN_SYSTEM_PROMPT
    assert "memory.forget" in SYRIAN_SYSTEM_PROMPT
