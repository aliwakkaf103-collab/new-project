"""Synthetic tests for approval-gated promise.cancel.

Consent-gated personal promises could be cancelled only through the
API; a chat request («ألغي وعدي إني أتصل بأمي») had no executor and
was rejected in local review. Covers catalog/brain/prompt wiring,
fail-closed argument validation (no promise_id/status/confirm metadata
from the model), real SQLite cancellation with foreign isolation,
review pinning exactly one pending promise (missing/completed/
cancelled/ambiguous rejected visibly, nothing cancelled at review
time), bare/stale/replayed execution failing closed, and approval-
transaction rollback. No network, no real keys, nobody contacted.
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

    store = Store(tmp_path / "promise-cancel.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed(store, user, category="عيلة", title="أتصل بأمي"):
    return store.create_promise(
        user, category, title, consent=True, confirmed_at=NOW, now=NOW)


def _pinned(row):
    return {**ARGS, "promise_id": row["id"],
            "expected_category": row["category"],
            "expected_title": row["title"]}


def test_promise_cancel_in_catalog_as_write():
    assert "promise.cancel" in WRITE_TOOLS
    assert "promise.cancel" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["promise.cancel"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_promise_cancel_brain_and_prompt_wiring():
    from rex import model_brain

    assert "promise.cancel" in model_brain.WRITE_TOOLS
    assert "promise.cancel" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_category_title_proposal():
    tool, args = normalize_tool_call("promise.cancel", dict(ARGS), NOW)
    assert tool == "promise.cancel" and args == ARGS
    for bad in (
        {**ARGS, "promise_id": "p1"},
        {**ARGS, "status": "cancelled"},
        {**ARGS, "confirm": True},
        {**ARGS, "user_id": "u2"},
        {"category": "عيلة"},
        {"category": "ع" * 81, "title": "أتصل بأمي"},
        {"category": "عيلة", "title": "أتصل\nبأمي"},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("promise.cancel", bad, NOW)


def test_execute_pinned_real_sqlite_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    mine = _seed(store, owner)
    foreign = _seed(store, other)
    out = execute_local_tool(
        store, owner, "promise.cancel", _pinned(mine), NOW + 1)["result"]
    assert out["status"] == "cancelled" and out["id"] == mine["id"]
    assert out["completed_at"] is None
    assert "user_id" not in out
    assert store.list_promises(owner)[0]["status"] == "cancelled"
    assert store.list_promises(other)[0]["status"] == "pending"
    # A pinned foreign id cannot cancel the other user's promise.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.cancel",
                           _pinned(foreign), NOW + 2)
    assert store.list_promises(other)[0]["status"] == "pending"


def test_execute_bare_stale_replay_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.cancel",
                           dict(ARGS), NOW + 1)
    assert store.list_promises(owner)[0]["status"] == "pending"
    execute_local_tool(store, owner, "promise.cancel",
                       _pinned(row), NOW + 2)
    # Replay of the same approved card cannot cancel twice.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.cancel",
                           _pinned(row), NOW + 3)
    assert store.list_promises(owner)[0]["status"] == "cancelled"
    assert store.list_promises(owner)[0]["updated_at"] == NOW + 2


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed(store, owner)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "promise.cancel",
                               _pinned(row), NOW + 1,
                               manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert store.list_promises(owner)[0]["status"] == "pending"


def test_service_review_pins_one_pending_rejects_rest(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args, when):
        return service._review_model_proposal(
            owner, SimpleNamespace(tool="promise.cancel",
                                   arguments=dict(args),
                                   reason_ar="إلغاء وعد"), when)

    # Missing promise: rejected visibly, no dead card.
    item, card = review(ARGS, NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None

    row = _seed(store, owner)
    item, card = review(ARGS, NOW + 2)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself cancelled nothing.
    assert store.list_promises(owner)[0]["status"] == "pending"

    # Ambiguous: a second pending twin blocks the card.
    _seed(store, owner)
    item, card = review(ARGS, NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None

    # Closed-only twins do not resolve either.
    rows = store.list_promises(owner)
    store.set_promise_status(owner, rows[0]["id"], "completed",
                             NOW + 4, confirm=True)
    store.set_promise_status(owner, rows[1]["id"], "cancelled",
                             NOW + 4, confirm=True)
    item, card = review(ARGS, NOW + 5)
    assert item["status"] == "rejected_local_review" and card is None
    assert row["id"]
