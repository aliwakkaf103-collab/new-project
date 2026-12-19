"""Synthetic tests for approval-gated preference.delete.

Consent-saved personal preferences could be deleted only through the
API; a chat request («احذف تفضيل القهوة عندك») had no executor and was
rejected in local review. Covers catalog/brain/prompt wiring,
fail-closed argument validation (no confirm flag or value from the
model), real SQLite delete with foreign isolation, bare-proposal and
stale-pin fail-closed at execution, missing rejected at review,
approval-transaction rollback, and service review pinning the stored
value without deleting at review time. No network, no real keys,
nobody contacted.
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
ARGS = {"category": "food", "key": "coffee"}
PINNED = {**ARGS, "expected_value": "بدون سكر"}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "preference-delete.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    store.set_personal_preference(
        owner, "food", "coffee", "بدون سكر", consent=True,
        confirmed_at=NOW, now=NOW)
    store.set_personal_preference(
        other, "food", "coffee", "مع سكر", consent=True,
        confirmed_at=NOW, now=NOW)
    return store, owner, other


def test_preference_delete_in_catalog_as_write():
    assert "preference.delete" in WRITE_TOOLS
    assert "preference.delete" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["preference.delete"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_preference_delete_brain_and_prompt_wiring():
    from rex import model_brain

    assert "preference.delete" in model_brain.WRITE_TOOLS
    assert "preference.delete" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_category_key_and_pinned_form():
    tool, args = normalize_tool_call("preference.delete", dict(ARGS), NOW)
    assert tool == "preference.delete" and args == ARGS
    tool, args = normalize_tool_call("preference.delete", dict(PINNED), NOW)
    assert args == PINNED
    for bad in (
        {**ARGS, "confirm": True},
        {**ARGS, "value": "بدون سكر"},
        {**ARGS, "user_id": "u2"},
        {"category": "food"},
        {**ARGS, "key": ""},
        {**ARGS, "key": "x" * 121},
        {**ARGS, "category": "x" * 81},
        {**ARGS, "key": "bad\x01key"},
        {**ARGS, "key": 3},
        {**PINNED, "expected_value": ""},
        {**PINNED, "expected_value": 3},
        {**PINNED, "expected_value": "x" * 10_001},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("preference.delete", bad, NOW)


def test_execute_real_sqlite_delete_isolation_replay(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    out = execute_local_tool(
        store, owner, "preference.delete", dict(PINNED), NOW + 1)["result"]
    assert out == {"category": "food", "key": "coffee", "deleted": True,
                   "live": False, "external_delivery": False}
    assert store.list_personal_preferences(owner) == []
    # Foreign user's same category/key is untouched.
    rows = store.list_personal_preferences(other)
    assert len(rows) == 1 and rows[0]["value"] == "مع سكر"
    # Replaying the same approved card fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "preference.delete", dict(PINNED), NOW + 2)


def test_execute_bare_proposal_and_stale_pin_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "preference.delete", dict(ARGS),
                           NOW + 1)
    # Card pinned to an older value must not delete the newer one.
    store.set_personal_preference(
        owner, "food", "coffee", "سكر خفيف", consent=True,
        confirmed_at=NOW + 2, now=NOW + 2)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "preference.delete", dict(PINNED), NOW + 3)
    rows = store.list_personal_preferences(owner)
    assert len(rows) == 1 and rows[0]["value"] == "سكر خفيف"


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "preference.delete",
                               dict(PINNED), NOW + 1,
                               manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    rows = store.list_personal_preferences(owner)
    assert len(rows) == 1 and rows[0]["value"] == "بدون سكر"


def test_service_review_pins_missing_rejected_no_delete(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="preference.delete",
                               arguments=dict(ARGS), reason_ar="حذف"),
        NOW + 1)
    assert item["status"] == "pending_approval" and card is not None
    assert card["arguments"]["expected_value"] == "بدون سكر"
    assert any("preference.delete" in f
               for f in item["review"]["findings"])
    # Review itself deleted nothing.
    assert len(store.list_personal_preferences(owner)) == 1
    # Missing preference is rejected visibly, no dead card.
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="preference.delete",
            arguments={"category": "food", "key": "tea"},
            reason_ar="حذف"), NOW + 2)
    assert item["status"] == "rejected_local_review" and card is None


def test_service_review_store_failure_rejected(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def _boom(user_id):
        raise RuntimeError("synthetic store failure")

    store.list_personal_preferences = _boom
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="preference.delete",
                               arguments=dict(ARGS), reason_ar="حذف"),
        NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None
