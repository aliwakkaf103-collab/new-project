"""Synthetic tests for approval-gated followup.unsnooze.

A snoozed missed-promise prompt could not be brought back early
anywhere (no store method, no chat executor), so a chat request
(«رجّع تنبيه كذا هلق») had no path and the prompt stayed hidden
until its snooze expired. Covers catalog/brain/prompt wiring,
fail-closed argument validation (query only, no promise/occurrence
ids or expected_* metadata from the model), real SQLite unsnooze
with foreign isolation (the underlying task stays open and
unrescheduled), review pinning exactly one snoozed prompt
(missing/ambiguous/pending/acknowledged rejected visibly, nothing
changed at review time), bare/stale/replayed execution failing
closed (incl. a newer snooze not being cancelled by an old card),
and approval-transaction rollback. No network, no real keys,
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
DUE = NOW - 3600.0
ARGS = {"query": "أتصل بأمي"}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "followup-unsnooze.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed_snoozed(store, user, title="أتصل بأمي", due=DUE, minutes=60):
    store.create_task(user, title, due, now=due - 3600.0)
    row = store.list_missed_promises(user, NOW, visible_only=True)[0]
    return store.snooze_missed_promise(user, row["id"], minutes, now=NOW)


def _visible(store, user, when=NOW):
    return store.list_missed_promises(user, when, visible_only=True)


def _pinned(row):
    return {**ARGS, "promise_id": row["id"],
            "expected_title": row["title"],
            "expected_due_at": float(row["due_at"]),
            "expected_snoozed_until": float(row["snoozed_until"])}


def test_followup_unsnooze_in_catalog_as_write():
    assert "followup.unsnooze" in WRITE_TOOLS
    assert "followup.unsnooze" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["followup.unsnooze"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_followup_unsnooze_brain_and_prompt_wiring():
    from rex import model_brain

    assert "followup.unsnooze" in model_brain.WRITE_TOOLS
    assert "followup.unsnooze" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_query_proposal():
    tool, args = normalize_tool_call("followup.unsnooze", dict(ARGS), NOW)
    assert tool == "followup.unsnooze" and args == ARGS
    for bad in (
        {**ARGS, "promise_id": "missed:x"},
        {**ARGS, "occurrence_key": "x"},
        {**ARGS, "expected_title": "أتصل بأمي"},
        {**ARGS, "expected_snoozed_until": NOW + 3600},
        {**ARGS, "user_id": "u2"},
        {},
        {"query": "ع" * 201},
        {"query": "أتصل\nبأمي"},
        {**ARGS, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": DUE,
         "expected_snoozed_until": "soon"},
        {**ARGS, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": True,
         "expected_snoozed_until": NOW + 3600},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("followup.unsnooze", bad, NOW)


def test_execute_pinned_real_sqlite_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    mine = _seed_snoozed(store, owner)
    foreign = _seed_snoozed(store, other)
    assert _visible(store, owner, NOW + 1) == []
    out = execute_local_tool(
        store, owner, "followup.unsnooze", _pinned(mine), NOW + 2
    )["result"]
    assert out["status"] == "pending"
    assert out["title"] == "أتصل بأمي" and out["due_at"] == DUE
    assert out["snoozed_until"] is None
    assert "user_id" not in out and "occurrence_key" not in out
    assert "promise_id" not in out and "task_id" not in out
    # Prompt visible again for the owner; the task itself stays
    # open at its original due time and the other user's snoozed
    # prompt is untouched.
    assert len(_visible(store, owner, NOW + 3)) == 1
    task = store.list_tasks(owner, now=NOW + 3)[0]
    assert task["status"] == "pending" and task["due_at"] == DUE
    assert _visible(store, other, NOW + 3) == []
    # A pinned foreign id cannot unsnooze the other user's prompt.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.unsnooze",
                           _pinned(foreign), NOW + 4)
    assert _visible(store, other, NOW + 5) == []


def test_execute_bare_stale_replay_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed_snoozed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.unsnooze",
                           dict(ARGS), NOW + 1)
    assert _visible(store, owner, NOW + 1) == []
    # Stale title/due/snoozed_until pins fail closed.
    for stale in ({"expected_title": "غيره"},
                  {"expected_due_at": DUE - 60},
                  {"expected_snoozed_until": NOW + 7200}):
        with pytest.raises(ToolError):
            execute_local_tool(
                store, owner, "followup.unsnooze",
                {**_pinned(row), **stale}, NOW + 2)
    assert _visible(store, owner, NOW + 2) == []
    execute_local_tool(store, owner, "followup.unsnooze",
                       _pinned(row), NOW + 3)
    # Replay of the same approved card cannot unsnooze twice, and
    # an old card cannot cancel a newer snooze.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.unsnooze",
                           _pinned(row), NOW + 4)
    store.snooze_missed_promise(owner, row["id"], 30, now=NOW + 5)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.unsnooze",
                           _pinned(row), NOW + 6)
    assert _visible(store, owner, NOW + 7) == []


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    row = _seed_snoozed(store, owner)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "followup.unsnooze",
                               _pinned(row), NOW + 1,
                               manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert _visible(store, owner, NOW + 2) == []


def test_service_review_pins_one_snoozed_rejects_rest(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def review(when):
        return service._review_model_proposal(
            owner, SimpleNamespace(tool="followup.unsnooze",
                                   arguments=dict(ARGS),
                                   reason_ar="إلغاء تأجيل تنبيه فائت"),
            when)

    # Missing prompt: rejected visibly, no dead card.
    item, card = review(NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None

    # Pending (visible, not snoozed) prompt does not resolve.
    store.create_task(owner, "أتصل بأمي", DUE, now=DUE - 3600.0)
    item, card = review(NOW + 2)
    assert item["status"] == "rejected_local_review" and card is None

    row = _visible(store, owner, NOW + 3)[0]
    store.snooze_missed_promise(owner, row["id"], 60, now=NOW + 3)
    item, card = review(NOW + 4)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself unsnoozed nothing.
    assert _visible(store, owner, NOW + 4) == []

    # Ambiguous: a second snoozed twin blocks the card.
    store.create_task(owner, "أتصل بأمي", DUE - 3600.0,
                      now=DUE - 7200.0)
    twin = [r for r in _visible(store, owner, NOW + 5)
            if r["due_at"] == DUE - 3600.0][0]
    store.snooze_missed_promise(owner, twin["id"], 60, now=NOW + 5)
    item, card = review(NOW + 6)
    assert item["status"] == "rejected_local_review" and card is None

    # Acknowledged-only prompts do not resolve either.
    rows = store.list_missed_promises(owner, NOW + 7, limit=1000)
    for r in rows:
        store.acknowledge_missed_promise(owner, r["id"], now=NOW + 7)
    item, card = review(NOW + 8)
    assert item["status"] == "rejected_local_review" and card is None
