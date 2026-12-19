"""Synthetic tests for approval-gated preference.set.

Consent-gated personal preferences could be saved only through the
API; a chat request («احفظ إني بفضل القهوة بدون سكر») had no executor
and was rejected in local review. Covers catalog/brain/prompt
wiring, fail-closed argument validation (no consent metadata from
the model), real SQLite save/replace with foreign isolation, no-op
fail-closed at review and execution, approval-transaction rollback,
and service review creating a pending card without saving at review
time. No network, no real keys, nobody contacted.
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
ARGS = {"category": "food", "key": "coffee", "value": "بدون سكر"}
PINNED = {**ARGS, "expected_existing_value": None}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "preference-set.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def test_preference_set_in_catalog_as_write():
    assert "preference.set" in WRITE_TOOLS
    assert "preference.set" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["preference.set"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_preference_set_brain_and_prompt_wiring():
    from rex import model_brain

    assert "preference.set" in model_brain.WRITE_TOOLS
    assert "preference.set" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_category_key_value():
    tool, args = normalize_tool_call("preference.set", dict(ARGS), NOW)
    assert tool == "preference.set" and args == ARGS
    tool, args = normalize_tool_call("preference.set", dict(PINNED), NOW)
    assert args == PINNED
    for bad in (
        {**ARGS, "consent": True},
        {**ARGS, "confirmed_at": NOW},
        {**ARGS, "user_id": "u2"},
        {"category": "food", "key": "coffee"},
        {**ARGS, "value": ""},
        {**ARGS, "value": "x" * 2001},
        {**ARGS, "key": "x" * 121},
        {**ARGS, "category": "x" * 81},
        {**ARGS, "value": "bad\x01value"},
        {**ARGS, "value": 3},
        {**PINNED, "expected_existing_value": 3},
        {**PINNED, "expected_existing_value": "x" * 10_001},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("preference.set", bad, NOW)


def test_execute_real_sqlite_save_replace_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    out = execute_local_tool(
        store, owner, "preference.set", dict(PINNED), NOW + 1)["result"]
    assert out["value"] == "بدون سكر" and out["consent"] is True
    assert out["confirmed_at"] == NOW + 1
    assert out["replaced_existing"] is False
    assert "user_id" not in out
    # Foreign user sees nothing and saves independently.
    assert store.list_personal_preferences(other) == []
    execute_local_tool(store, other, "preference.set",
                       {**PINNED, "value": "مع سكر"}, NOW + 2)
    # Replace with a different value works and is reported.
    out = execute_local_tool(
        store, owner, "preference.set",
        {**ARGS, "value": "سكر خفيف",
         "expected_existing_value": "بدون سكر"}, NOW + 3)["result"]
    assert out["replaced_existing"] is True
    rows = store.list_personal_preferences(owner)
    assert len(rows) == 1 and rows[0]["value"] == "سكر خفيف"
    assert store.list_personal_preferences(other)[0]["value"] == "مع سكر"


def test_execute_noop_replay_fails_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    execute_local_tool(store, owner, "preference.set", dict(PINNED), NOW + 1)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "preference.set", dict(PINNED), NOW + 2)


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "preference.set", dict(PINNED),
                               NOW + 1, manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert store.list_personal_preferences(owner) == []


def test_service_review_pending_noop_rejected_replace_noted(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="preference.set", arguments=dict(ARGS),
                               reason_ar="حفظ"), NOW + 1)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself saved nothing.
    assert store.list_personal_preferences(owner) == []
    execute_local_tool(store, owner, "preference.set", dict(PINNED), NOW + 2)
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="preference.set", arguments=dict(ARGS),
                               reason_ar="حفظ"), NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="preference.set",
            arguments={**ARGS, "value": "سكر خفيف"}, reason_ar="حفظ"),
        NOW + 4)
    assert item["status"] == "pending_approval" and card is not None
    assert any("replaces" in f for f in item["review"]["findings"])


def test_execute_bare_proposal_and_stale_pin_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "preference.set", dict(ARGS), NOW + 1)
    store.set_personal_preference(
        owner, "food", "coffee", "newer", consent=True,
        confirmed_at=NOW + 2, now=NOW + 2)
    # Card pinned to the older value must not overwrite the newer one.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "preference.set",
            {**ARGS, "expected_existing_value": "old"}, NOW + 3)
    assert store.list_personal_preferences(owner)[0]["value"] == "newer"


def test_service_review_pins_and_store_failure_rejected(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    store.set_personal_preference(
        owner, "food", "coffee", "old", consent=True,
        confirmed_at=NOW, now=NOW)
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="preference.set",
            arguments={**ARGS, "value": "سكر خفيف"}, reason_ar="حفظ"),
        NOW + 1)
    assert item["status"] == "pending_approval" and card is not None
    assert card["arguments"]["expected_existing_value"] == "old"

    def _boom(user_id):
        raise RuntimeError("synthetic store failure")

    store.list_personal_preferences = _boom
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(tool="preference.set", arguments=dict(ARGS),
                               reason_ar="حفظ"), NOW + 2)
    assert item["status"] == "rejected_local_review" and card is None
