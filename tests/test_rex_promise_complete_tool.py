"""Synthetic tests for approval-gated promise.complete.

Consent-gated personal promises could be completed only through the
API; a chat request («وفّيت بوعدي إني أتصل بأمي») had no executor and
was rejected in local review. Covers catalog/brain/prompt wiring,
fail-closed argument validation (no promise_id/status/confirm metadata
from the model), real SQLite completion with foreign isolation,
review pinning exactly one pending promise (missing/completed/
ambiguous rejected visibly, nothing completed at review time),
bare/stale/replayed execution failing closed, and approval-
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

    store = Store(tmp_path / "promise-complete.db")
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


def test_promise_complete_in_catalog_as_write():
    assert "promise.complete" in WRITE_TOOLS
    assert "promise.complete" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["promise.complete"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_promise_complete_brain_and_prompt_wiring():
    from rex import model_brain

    assert "promise.complete" in model_brain.WRITE_TOOLS
    assert "promise.complete" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_category_title_proposal():
    tool, args = normalize_tool_call("promise.complete", dict(ARGS), NOW)
    assert tool == "promise.complete" and args == ARGS
    for bad in (
        {**ARGS, "promise_id": "p1"},
        {**ARGS, "status": "completed"},
        {**ARGS, "confirm": True},
        {**ARGS, "user_id": "u2"},
        {"category": "عيلة"},
        {"category": "ع" * 81, "title": "أتصل بأمي"},
        {"category": "عيلة", "title": "أتصل\nبأمي"},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("promise.complete", bad, NOW)


def test_execute_pinned_real_sqlite_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    mine = _seed(store, owner)
    foreign = _seed(store, other)
    out = execute_local_tool(
        store, owner, "promise.complete", _pinned(mine), NOW + 1)["result"]
    assert out["status"] == "completed" and out["id"] == mine["id"]
    assert out["completed_at"] == NOW + 1
    assert "user_id" not in out
    assert store.list_promises(owner)[0]["status"] == "completed"
    assert store.list_promises(other)[0]["status"] == "pending"
    # A pinned foreign id cannot complete the other user's promise.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.complete",
                           _pinned(foreign), NOW + 2)
    assert store.list_promises(other)[0]["status"] == "pending"


def test_execute_bare_stale_replay_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.complete",
                           dict(ARGS), NOW + 1)
    assert store.list_promises(owner)[0]["status"] == "pending"
    execute_local_tool(store, owner, "promise.complete",
                       _pinned(row), NOW + 2)
    # Replay of the same approved card cannot complete twice.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "promise.complete",
                           _pinned(row), NOW + 3)
    assert store.list_promises(owner)[0]["completed_at"] == NOW + 2


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed(store, owner)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "promise.complete",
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
            owner, SimpleNamespace(tool="promise.complete",
                                   arguments=dict(args),
                                   reason_ar="إكمال وعد"), when)

    # Missing promise: rejected visibly, no dead card.
    item, card = review(ARGS, NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None

    row = _seed(store, owner)
    item, card = review(ARGS, NOW + 2)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself completed nothing.
    assert store.list_promises(owner)[0]["status"] == "pending"

    # Ambiguous: a second pending twin blocks the card.
    _seed(store, owner)
    item, card = review(ARGS, NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None

    # Completed-only twin does not resolve either.
    for promise in store.list_promises(owner):
        store.set_promise_status(owner, promise["id"], "completed",
                                 NOW + 4, confirm=True)
    item, card = review(ARGS, NOW + 5)
    assert item["status"] == "rejected_local_review" and card is None
    assert row["id"]
