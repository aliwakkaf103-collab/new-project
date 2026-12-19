"""Synthetic tests for approval-gated followup.snooze.

Missed-promise prompts could be snoozed only through the API; a chat
request («أجّل تنبيه كذا ربع ساعة») had no executor and was rejected
in local review. Covers catalog/brain/prompt wiring, fail-closed
argument validation (bounded minutes only, no promise/occurrence ids
or expected_* metadata from the model), real SQLite snooze with
foreign isolation (the underlying task stays open and unrescheduled),
review pinning exactly one visible prompt (missing/ambiguous/
acknowledged/snoozed rejected visibly, nothing snoozed at review
time), bare/stale/replayed execution failing closed, and
approval-transaction rollback. No network, no real keys, nobody
contacted.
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
ARGS = {"query": "أتصل بأمي", "minutes": 15}


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "followup-snooze.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed(store, user, title="أتصل بأمي", due=DUE):
    return store.create_task(user, title, due, now=due - 3600.0)


def _visible(store, user, when=NOW):
    return store.list_missed_promises(user, when, visible_only=True)


def _pinned(row):
    return {**ARGS, "promise_id": row["id"],
            "expected_title": row["title"],
            "expected_due_at": float(row["due_at"])}


def test_followup_snooze_in_catalog_as_write():
    assert "followup.snooze" in WRITE_TOOLS
    assert "followup.snooze" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["followup.snooze"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_followup_snooze_brain_and_prompt_wiring():
    from rex import model_brain

    assert "followup.snooze" in model_brain.WRITE_TOOLS
    assert "followup.snooze" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_accepts_only_query_minutes_proposal():
    tool, args = normalize_tool_call("followup.snooze", dict(ARGS), NOW)
    assert tool == "followup.snooze" and args == ARGS
    for bad in (
        {**ARGS, "promise_id": "missed:x"},
        {**ARGS, "occurrence_key": "x"},
        {**ARGS, "expected_title": "أتصل بأمي"},
        {**ARGS, "expected_due_at": DUE},
        {**ARGS, "user_id": "u2"},
        {"query": "أتصل بأمي"},
        {"minutes": 15},
        {**ARGS, "minutes": 10},
        {**ARGS, "minutes": 0},
        {**ARGS, "minutes": True},
        {**ARGS, "minutes": "15"},
        {"query": "ع" * 201, "minutes": 15},
        {"query": "أتصل\nبأمي", "minutes": 15},
        {**ARGS, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": "soon"},
        {**ARGS, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": True},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("followup.snooze", bad, NOW)


def test_execute_pinned_real_sqlite_isolation(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    _seed(store, owner)
    _seed(store, other)
    mine = _visible(store, owner)[0]
    foreign = _visible(store, other)[0]
    out = execute_local_tool(
        store, owner, "followup.snooze", _pinned(mine), NOW + 1
    )["result"]
    assert out["status"] == "snoozed"
    assert out["title"] == "أتصل بأمي" and out["due_at"] == DUE
    assert out["minutes"] == 15
    assert out["snoozed_until"] == NOW + 1 + 15 * 60
    assert "user_id" not in out and "occurrence_key" not in out
    assert "promise_id" not in out and "task_id" not in out
    # Prompt hidden for the owner until the snooze expires; the task
    # itself stays open at its original due time and the other
    # user's prompt is untouched.
    assert _visible(store, owner, NOW + 2) == []
    task = store.list_tasks(owner, now=NOW + 2)[0]
    assert task["status"] == "pending" and task["due_at"] == DUE
    assert len(_visible(store, other, NOW + 2)) == 1
    # The prompt returns once the bounded snooze expires.
    assert len(_visible(store, owner, NOW + 1 + 15 * 60 + 1)) == 1
    # A pinned foreign id cannot snooze the other user's prompt.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.snooze",
                           _pinned(foreign), NOW + 3)
    assert len(_visible(store, other, NOW + 4)) == 1


def test_execute_bare_stale_replay_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    row = _visible(store, owner)[0]
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.snooze",
                           dict(ARGS), NOW + 1)
    assert len(_visible(store, owner, NOW + 1)) == 1
    # Stale title/due pins fail closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "followup.snooze",
            {**_pinned(row), "expected_title": "غيره"}, NOW + 2)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "followup.snooze",
            {**_pinned(row), "expected_due_at": DUE - 60}, NOW + 2)
    execute_local_tool(store, owner, "followup.snooze",
                       _pinned(row), NOW + 3)
    # Replay of the same approved card cannot snooze twice.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "followup.snooze",
                           _pinned(row), NOW + 4)
    assert _visible(store, owner, NOW + 5) == []


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    row = _visible(store, owner)[0]
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, "followup.snooze",
                               _pinned(row), NOW + 1,
                               manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert len(_visible(store, owner, NOW + 2)) == 1


def test_service_review_pins_one_visible_rejects_rest(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args, when):
        return service._review_model_proposal(
            owner, SimpleNamespace(tool="followup.snooze",
                                   arguments=dict(args),
                                   reason_ar="تأجيل تنبيه فائت"), when)

    # Missing prompt: rejected visibly, no dead card.
    item, card = review(ARGS, NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None

    _seed(store, owner)
    item, card = review(ARGS, NOW + 2)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself snoozed nothing.
    assert len(_visible(store, owner, NOW + 2)) == 1

    # Ambiguous: a second visible twin blocks the card.
    _seed(store, owner, due=DUE - 3600.0)
    item, card = review(ARGS, NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None

    # Acknowledged/snoozed-only prompts do not resolve either.
    rows = _visible(store, owner, NOW + 4)
    store.acknowledge_missed_promise(owner, rows[0]["id"], now=NOW + 4)
    store.snooze_missed_promise(owner, rows[1]["id"], 60, now=NOW + 4)
    item, card = review(ARGS, NOW + 5)
    assert item["status"] == "rejected_local_review" and card is None
