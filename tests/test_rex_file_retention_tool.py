"""Synthetic + real-SQLite tests for approval-gated file.retention.set.

Gap: extracted-text retention could only be toggled through the API,
so a chat request («احتفظ بنص ملف كذا أسبوع») had no executor and
was rejected in local review. The tool pins the current retention
state at review, fails closed on stale cards and no-op disables,
runs inside the approval transaction, and never deletes the source
file or leaks retained text / user id.
"""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT, WRITE_TOOLS
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_file_retention_target,
    tool_catalog,
)
from rex.tools import WRITE_TOOLS as CATALOG_WRITE_TOOLS

NOW = 1_800_000_000.0
BODY = "عقد الشغل بيبدأ بشهر آذار. الراتب 5000 دولار."


def _store(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    user = store.create_user("owner@example.com", "pw", now=NOW)
    other = store.create_user("other@example.com", "pw", now=NOW)
    row = store.add_file(user["id"], "عقد الشغل.txt", "text/plain",
                         BODY, now=NOW)
    return store, user["id"], other["id"], row["id"]


def _pinned(store, uid, fid, retain, seconds):
    target = resolve_file_retention_target(store, uid, {"file_id": fid})
    return {"file_id": fid, "retain": retain,
            "retention_seconds": seconds,
            "expected_retain": target["expected_retain"],
            "expected_expires_at": target["expected_expires_at"]}


def test_catalog_and_brain_wiring():
    assert "file.retention.set" in CATALOG_WRITE_TOOLS
    assert "file.retention.set" not in READ_ONLY_TOOLS
    assert "file.retention.set" in WRITE_TOOLS
    assert WRITE_TOOLS == CATALOG_WRITE_TOOLS
    entry = next(e for e in tool_catalog()
                 if e["id"] == "file.retention.set")
    assert entry["kind"] == "write"
    assert "file.retention.set" in SYRIAN_SYSTEM_PROMPT


def test_normalize_proposal_defaults_and_fail_closed():
    _tool, args = normalize_tool_call(
        "file.retention.set", {"name": "عقد الشغل.txt", "retain": True},
        NOW)
    assert args == {"name": "عقد الشغل.txt", "retain": True,
                    "retention_seconds": 7 * 24 * 60 * 60}
    _tool, args = normalize_tool_call(
        "file.retention.set",
        {"file_id": "f1", "retain": False}, NOW)
    assert args["retention_seconds"] is None
    for bad in (
        {"name": "x"},  # retain is required, never assumed
        {"name": "x", "retain": "yes"},
        {"name": "x", "retain": True, "confirm": True},
        {"name": "x", "retain": True, "user_id": "u2"},
        {"name": "x", "retain": True, "retention_days": 0},
        {"name": "x", "retain": True, "retention_days": 366},
        {"name": "x", "retain": True, "retention_days": True},
        {"name": "x", "retain": False, "retention_days": 7},
        {"name": "x", "query": "y", "retain": True},
        {"retain": True},
        # pinned form with inconsistent expectation
        {"file_id": "f1", "retain": True, "retention_seconds": 60,
         "expected_retain": False, "expected_expires_at": 123.0},
        {"file_id": "f1", "retain": False, "retention_seconds": 60,
         "expected_retain": True, "expected_expires_at": 123.0},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("file.retention.set", bad, NOW)


def test_enable_then_disable_real_sqlite(tmp_path):
    store, uid, other, fid = _store(tmp_path)
    result = execute_local_tool(
        store, uid, "file.retention.set",
        _pinned(store, uid, fid, True, 7 * 24 * 60 * 60), NOW)["result"]
    assert result["retain_extracted_text"] is True
    assert result["retention_expires_at"] == NOW + 7 * 24 * 60 * 60
    assert result["source_file_deleted"] is False
    assert "user_id" not in result and "retained" not in str(result)
    assert store.get_retained_file_text(uid, fid, now=NOW) is not None
    # Foreign user cannot resolve or change it.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, other, "file.retention.set",
            _pinned(store, uid, fid, False, None), NOW)
    result = execute_local_tool(
        store, uid, "file.retention.set",
        _pinned(store, uid, fid, False, None), NOW + 60)["result"]
    assert result["retain_extracted_text"] is False
    assert result["retention_expires_at"] is None
    assert store.get_retained_file_text(uid, fid, now=NOW + 60) is None
    # Source file survives both transitions.
    assert store.get_file(uid, fid)["content"] == BODY


def test_bare_stale_and_noop_fail_closed(tmp_path):
    store, uid, _other, fid = _store(tmp_path)
    # Bare proposal never executes.
    with pytest.raises(ToolError):
        execute_local_tool(store, uid, "file.retention.set",
                           {"file_id": fid, "retain": True,
                            "retention_seconds": 3600}, NOW)
    # No-op disable fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(store, uid, "file.retention.set",
                           _pinned(store, uid, fid, False, None), NOW)
    # Stale card: state changed after review pinning.
    stale = _pinned(store, uid, fid, True, 3600)
    execute_local_tool(store, uid, "file.retention.set",
                       _pinned(store, uid, fid, True, 7200), NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, uid, "file.retention.set", stale,
                           NOW + 10)
    # Replay of the executed card also fails closed.
    replay = _pinned(store, uid, fid, False, None)
    execute_local_tool(store, uid, "file.retention.set", replay,
                       NOW + 20)
    with pytest.raises(ToolError):
        execute_local_tool(store, uid, "file.retention.set", replay,
                           NOW + 30)


def test_approval_transaction_rollback(tmp_path):
    store, uid, _other, fid = _store(tmp_path)
    args = _pinned(store, uid, fid, True, 3600)
    with store.lock:
        execute_local_tool(store, uid, "file.retention.set", args, NOW,
                           manage_transaction=False)
        store.db.rollback()
    row = store.get_file(uid, fid)
    assert not row.get("retain_extracted_text")
    assert store.get_retained_file_text(uid, fid, now=NOW) is None


def test_service_review_pins_state_rejects_noop(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, uid, _other, fid = _store(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args, when):
        return service._review_model_proposal(
            uid, SimpleNamespace(tool="file.retention.set",
                                 arguments=dict(args),
                                 reason_ar="احتفاظ"), when)

    # No-op disable: rejected visibly, no dead card.
    item, card = review({"name": "عقد الشغل.txt", "retain": False},
                        NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None
    # Enable: pending card, review itself changed nothing.
    item, card = review({"name": "عقد الشغل.txt", "retain": True,
                         "retention_days": 3}, NOW + 2)
    assert item["status"] == "pending_approval" and card is not None
    assert not store.get_file(uid, fid).get("retain_extracted_text")
    assert any("file.retention.set" in f
               for f in item["review"]["findings"])
