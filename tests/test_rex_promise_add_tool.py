"""Synthetic tests for approval-gated promise.add.

Consent-gated personal promises could be recorded only through the
API; a chat request («سجّل إني وعدت أتصل بأمي») had no executor and was
rejected in local review. Covers catalog/brain/prompt wiring,
fail-closed argument validation (no consent/status/id metadata from
the model), real SQLite recording with foreign isolation, duplicate
pending fail-closed at review and execution (replay included), a
completed twin not blocking re-recording, approval-transaction
rollback, and service review creating a pending card without
recording at review time. No network, no real keys, nobody contacted.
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
ARGS = {"category": "عيلة", "title": "أتصل بأمي"}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "promise-add.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def test_promise_add_in_catalog_as_write():
    assert "promise.add" in WRITE_TOOLS
    assert "promise.add" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["promise.add"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_promise_add_brain_and_prompt_wiring():
    from rex import model_brain

    assert "promise.add" in model_brain.WRITE_TOOLS
    assert "promise.add" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_category_title():
    tool, args = normalize_tool_call("promise.add", dict(ARGS), NOW)
    assert tool == "promise.add" and args == ARGS
    for bad in (
        {**ARGS, "consent": True},
        {**ARGS, "confirmed_at": NOW},
        {**ARGS, "status": "pending"},
        {**ARGS, "id": "p1"},
        {**ARGS, "user_id": "u2"},
        {"category": "عيلة"},
        {**ARGS, "title": ""},
        {**ARGS, "title": "x" * 501},
        {**ARGS, "category": "x" * 81},
        {**ARGS, "title": "bad\x01title"},
        {**ARGS, "title": 3},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("promise.add", bad, NOW)


def test_execute_real_sqlite_record_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    out = execute_local_tool(
        store, owner, "promise.add", dict(ARGS), NOW + 1)["result"]
    assert out["category"] == "عيلة" and out["title"] == "أتصل بأمي"
    assert out["status"] == "pending" and out["consent"] is True
    assert out["confirmed_at"] == NOW + 1 and out["id"]
    assert "user_id" not in out
    # Foreign user sees nothing and records independently.
    assert store.list_promises(other) == []
    execute_local_tool(store, other, "promise.add", dict(ARGS), NOW + 2)
    assert len(store.list_promises(owner)) == 1
    assert len(store.list_promises(other)) == 1


def test_execute_duplicate_pending_replay_fails_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    execute_local_tool(store, owner, "promise.add", dict(ARGS), NOW + 1)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.add", dict(ARGS), NOW + 2)
    # Normalised twin (hamza/whitespace) is still a duplicate.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "promise.add",
            {"category": " عيلة ", "title": "اتصل  بأمي"}, NOW + 3)
    assert len(store.list_promises(owner)) == 1


def test_completed_twin_does_not_block_recording_again(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    first = execute_local_tool(
        store, owner, "promise.add", dict(ARGS), NOW + 1)["result"]
    store.set_promise_status(
        owner, first["id"], "completed", NOW + 2, confirm=True)
    out = execute_local_tool(
        store, owner, "promise.add", dict(ARGS), NOW + 3)["result"]
    assert out["status"] == "pending" and out["id"] != first["id"]
    assert len(store.list_promises(owner)) == 2


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "promise.add", dict(ARGS),
                               NOW + 1, manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert store.list_promises(owner) == []


def test_service_review_pending_duplicate_rejected(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="promise.add", arguments=dict(ARGS),
                               reason_ar="تسجيل وعد"), NOW + 1)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself recorded nothing.
    assert store.list_promises(owner) == []
    execute_local_tool(store, owner, "promise.add", dict(ARGS), NOW + 2)
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="promise.add", arguments=dict(ARGS),
                               reason_ar="تسجيل وعد"), NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None
    assert any("duplicates" in f for f in item["review"]["findings"])
