"""Synthetic + real-SQLite tests for approval.cancel (approval-gated)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import ApprovalError, Store
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_cancellable_approval,
    tool_catalog,
)

NOW = 1_800_000_000.0


def _store(tmp_path):
    store = Store(tmp_path / "approval-cancel.db")
    user = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    return store, user, other


def _pinned(row, status="pending"):
    return {"approval_id": row["id"], "expected_action": row["action"],
            "expected_created_at": float(row["created_at"]),
            "expected_status": status}


def test_catalog_prompt_and_normalize():
    assert "approval.cancel" in WRITE_TOOLS
    assert "approval.cancel" not in READ_ONLY_TOOLS
    assert "approval.cancel" in BRAIN_WRITE_TOOLS
    assert "approval.cancel" in SYRIAN_SYSTEM_PROMPT
    write_line = next(
        line for line in SYRIAN_SYSTEM_PROMPT.splitlines()
        if line.startswith("أدوات الكتابة (بدها موافقة):"))
    assert "approval.cancel" in {
        name.strip() for name in write_line.split(":", 1)[1].split(",")}
    entry = [t for t in tool_catalog() if t["id"] == "approval.cancel"]
    assert entry and entry[0]["kind"] == "write"
    assert normalize_tool_call("approval.cancel", {"query": "task.delete"}, NOW)
    assert normalize_tool_call("approval.cancel", {"approval_id": "x"}, NOW)
    for bad in ({}, {"approval_id": "x", "query": "y"},
                {"expected_action": "task.delete"},
                {"approval_id": "x", "expected_action": "a",
                 "expected_created_at": float("nan")},
                {"approval_id": "x", "expected_action": "a",
                 "expected_created_at": -1},
                {"approval_id": "x", "expected_action": "a",
                 "expected_created_at": 1, "expected_status": "used"},
                {"query": "x", "user_id": "u"}):
        with pytest.raises(ToolError):
            normalize_tool_call("approval.cancel", bad, NOW)


def test_resolver_pending_only_and_fail_closed(tmp_path):
    store, user, other = _store(tmp_path)
    old = store.create_approval(user["id"], "local_tool:task.delete",
                                {"tool": "task.delete", "arguments": {}}, NOW - 100)
    store.reject_approval(user["id"], old["id"], NOW - 90)
    pending = store.create_approval(user["id"], "local_tool:task.delete",
                                    {"tool": "task.delete", "arguments": {}}, NOW)
    # The rejected card with the same action does not create ambiguity.
    row = resolve_cancellable_approval(
        store, user["id"], {"query": "task.delete"}, NOW)
    assert row["id"] == pending["id"]
    # Foreign, already-rejected, and missing selectors fail closed.
    for selector in ({"approval_id": pending["id"]},):
        with pytest.raises(ToolError):
            resolve_cancellable_approval(store, other["id"], selector, NOW)
    with pytest.raises(ToolError):
        resolve_cancellable_approval(
            store, user["id"], {"approval_id": old["id"]}, NOW)
    with pytest.raises(ToolError):
        resolve_cancellable_approval(
            store, user["id"], {"query": "goal.delete"}, NOW)
    # Expired pending card is not cancellable.
    with pytest.raises(ToolError):
        resolve_cancellable_approval(
            store, user["id"], {"approval_id": pending["id"]}, NOW + 100000)


def test_pinned_execution_rejects_and_target_never_runs(tmp_path):
    store, user, _other = _store(tmp_path)
    target = store.create_approval(
        user["id"], "local_tool:task.delete",
        {"tool": "task.delete", "arguments": {"task_id": "t1"}}, NOW)
    # Bare selector never rejects.
    with pytest.raises(ToolError):
        execute_local_tool(store, user["id"], "approval.cancel",
                           {"approval_id": target["id"]}, NOW)
    assert store.get_approval(user["id"], target["id"])["status"] == "pending"
    # Stale pin fails closed.
    stale = {**_pinned(target), "expected_action": "local_tool:goal.delete"}
    with pytest.raises(ToolError):
        execute_local_tool(store, user["id"], "approval.cancel", stale, NOW)
    result = execute_local_tool(store, user["id"], "approval.cancel",
                                _pinned(target), NOW)["result"]
    assert result["status"] == "rejected" and result["executed"] is False
    assert store.get_approval(user["id"], target["id"])["status"] == "rejected"
    # A rejected card can neither be approved nor executed nor re-rejected.
    with pytest.raises(ApprovalError):
        store.approve(user["id"], target["id"], NOW)
    with pytest.raises(ApprovalError):
        store.reject_approval(user["id"], target["id"], NOW)
    # Replay of the pinned form fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(store, user["id"], "approval.cancel",
                           _pinned(target), NOW)


def test_rejection_rolls_back_with_approval_transaction(tmp_path):
    store, user, _other = _store(tmp_path)
    target = store.create_approval(user["id"], "local_tool:task.delete",
                                   {"tool": "task.delete", "arguments": {}}, NOW)
    card = store.create_approval(
        user["id"], "local_tool:approval.cancel",
        {"tool": "approval.cancel", "arguments": _pinned(target)}, NOW)
    store.approve(user["id"], card["id"], NOW)

    def failing_executor(_action, payload):
        execute_local_tool(store, user["id"], "approval.cancel",
                           payload["arguments"], NOW,
                           manage_transaction=False)
        raise RuntimeError("synthetic failure after rejection")

    with pytest.raises(RuntimeError):
        store.execute_approval(user["id"], card["id"],
                               {"tool": "approval.cancel",
                                "arguments": _pinned(target)},
                               NOW, executor=failing_executor)
    # Both the rejection and the card consumption rolled back.
    assert store.get_approval(user["id"], target["id"])["status"] == "pending"
    assert store.get_approval(user["id"], card["id"])["status"] == "approved"


def test_backup_round_trip_keeps_rejected(tmp_path):
    store, user, _other = _store(tmp_path)
    target = store.create_approval(user["id"], "local_tool:task.delete",
                                   {"tool": "task.delete", "arguments": {}}, NOW)
    store.reject_approval(user["id"], target["id"], NOW)
    exported = store.export_data(user["id"], NOW)
    restored = Store(tmp_path / "restored.db")
    restored_user = restored.create_user("owner2", "synthetic-password", now=NOW)
    restored.restore_data(restored_user["id"], exported, NOW)
    rows = restored.list_approvals(restored_user["id"])
    assert [r["status"] for r in rows] == ["rejected"]


def test_service_review_pins_target_and_rejects_missing(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, user, _other = _store(tmp_path)
    target = store.create_approval(user["id"], "local_tool:task.delete",
                                   {"tool": "task.delete", "arguments": {}}, NOW)
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool="approval.cancel",
                               arguments={"query": "task.delete"},
                               reason_ar="إلغاء")
    item, card = service._review_model_proposal(user["id"], proposal, NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == _pinned(target)
    assert card["arguments"] == _pinned(target)
    missing = SimpleNamespace(tool="approval.cancel",
                              arguments={"query": "goal.delete"},
                              reason_ar="إلغاء")
    item, card = service._review_model_proposal(user["id"], missing, NOW)
    assert item["status"] == "rejected_local_review" and card is None


def test_approved_unexecuted_card_is_cancellable(tmp_path):
    store, user, _other = _store(tmp_path)
    target = store.create_approval(
        user["id"], "local_tool:task.delete",
        {"tool": "task.delete", "arguments": {"task_id": "t1"}}, NOW)
    store.approve(user["id"], target["id"], NOW)
    # An approval given by mistake is still cancellable before execute.
    row = resolve_cancellable_approval(
        store, user["id"], {"approval_id": target["id"]}, NOW)
    assert row["status"] == "approved"
    # A pin taken while pending fails closed once the card is approved.
    with pytest.raises(ToolError):
        execute_local_tool(store, user["id"], "approval.cancel",
                           _pinned(target, "pending"), NOW)
    assert store.get_approval(user["id"], target["id"])["status"] == "approved"
    result = execute_local_tool(
        store, user["id"], "approval.cancel",
        _pinned(target, "approved"), NOW)["result"]
    assert result["status"] == "rejected" and result["executed"] is False
    # The rejected approved card can never execute.
    with pytest.raises(ApprovalError):
        store.execute_approval(
            user["id"], target["id"],
            {"tool": "task.delete", "arguments": {"task_id": "t1"}}, NOW)
    # Direct store rejection of an approved card works the same way.
    second = store.create_approval(
        user["id"], "local_tool:goal.delete",
        {"tool": "goal.delete", "arguments": {}}, NOW)
    store.approve(user["id"], second["id"], NOW)
    assert store.reject_approval(
        user["id"], second["id"], NOW)["status"] == "rejected"
