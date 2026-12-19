"""Synthetic + real-SQLite tests for calendar.create (approval-gated)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
ARGS = {"title": "اجتماع الفريق", "start_at": NOW + 3600,
        "end_at": NOW + 7200, "timezone": "Asia/Damascus",
        "location": "المكتب", "description": "وصف خاص"}


def run(store, args, user="u1"):
    return execute_local_tool(store, user, "calendar.create", args, NOW)


def test_catalogued_write_everywhere():
    assert "calendar.create" in WRITE_TOOLS
    assert "calendar.create" not in READ_ONLY_TOOLS
    assert "calendar.create" in BRAIN_WRITE_TOOLS
    assert "calendar.create" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.create"]
    assert entry and entry[0]["kind"] == "write"
    assert entry[0]["live"] is False


def test_normalize_bounds_and_rejections():
    tool, args = normalize_tool_call("calendar.create", dict(ARGS), NOW)
    assert tool == "calendar.create"
    assert args["start_at"] == NOW + 3600 and args["title"] == "اجتماع الفريق"
    for bad in (
        {**ARGS, "event_id": "x"}, {**ARGS, "user_id": "u2"},
        {**ARGS, "confirm_conflicts": True}, {**ARGS, "status": "cancelled"},
        {**ARGS, "provider": "google"},
        {"title": "x", "start_at": NOW + 3600},
        {**ARGS, "end_at": NOW + 3600},
        {**ARGS, "start_at": NOW - 7200, "end_at": NOW - 3600},
        {**ARGS, "timezone": "Not/AZone"},
        {**ARGS, "title": "  "}, {**ARGS, "title": "x" * 201},
        {**ARGS, "location": "x" * 501},
        {**ARGS, "description": "x" * 2001},
        {**ARGS, "start_at": True},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.create", bad, NOW)


def test_real_sqlite_create_conflict_replay_and_foreign():
    store = Store(":memory:")
    u1 = store.create_user("cal-create-first", "synthetic-password",
                           now=NOW)["id"]
    u2 = store.create_user("cal-create-second", "synthetic-password",
                           now=NOW)["id"]
    result = run(store, dict(ARGS), user=u1)["result"]
    item = result["item"]
    assert item["title"] == "اجتماع الفريق" and item["status"] == "confirmed"
    assert item["timezone"] == "Asia/Damascus" and item["location"] == "المكتب"
    assert result["conflicts"] == [] and result["live"] is False
    assert result["external_action"] is False
    assert "id" not in item and "description" not in item
    assert "user_id" not in item
    # Replaying the identical approved payload conflicts with itself:
    # it fails closed instead of creating a duplicate.
    with pytest.raises(ToolError):
        run(store, dict(ARGS), user=u1)
    # A different overlapping event also fails closed.
    with pytest.raises(ToolError):
        run(store, {**ARGS, "title": "آخر", "start_at": NOW + 5400,
                    "end_at": NOW + 9000}, user=u1)
    # Adjacent (touching) and foreign-owner events are fine.
    run(store, {**ARGS, "title": "بعده", "start_at": NOW + 7200,
                "end_at": NOW + 10800}, user=u1)
    run(store, dict(ARGS), user=u2)
    events = store.list_calendar_events(u1, now=NOW)["items"]
    assert [e["title"] for e in events] == ["اجتماع الفريق", "بعده"]
    assert len(store.list_calendar_events(u2, now=NOW)["items"]) == 1


def test_service_review_rejects_known_conflict_without_card():
    # Conflict confirmation is never carried, so a proposal already
    # overlapping a confirmed event can never execute: local review
    # must reject it visibly instead of issuing a dead approval card.
    from types import SimpleNamespace

    from rex.service import RexService

    store = Store(":memory:")
    u1 = store.create_user("cal-create-review", "synthetic-password",
                           now=NOW)["id"]
    run(store, dict(ARGS), user=u1)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args):
        return service._review_model_proposal(
            u1, SimpleNamespace(tool="calendar.create", arguments=args,
                                reason_ar="إنشاء"), NOW)

    clash, no_card = review({**ARGS, "title": "متعارض",
                             "start_at": NOW + 5400,
                             "end_at": NOW + 9000})
    assert clash["status"] == "rejected_local_review"
    assert no_card is None
    assert any("overlaps confirmed event" in f
               for f in clash["review"]["findings"])
    ok, card = review({**ARGS, "title": "بعده",
                       "start_at": NOW + 7200, "end_at": NOW + 10800})
    assert ok["status"] == "pending_approval"
    assert card is not None
    assert any("conflicts=0" in f for f in ok["review"]["findings"])


def test_create_is_atomic_with_approval_transaction():
    # Regression: create_calendar_event used to commit on its own
    # (with self.db) even inside execute_approval, so a failure after
    # the write left the event created while the approval stayed
    # approved. The write must roll back with the approval.
    store = Store(":memory:")
    u1 = store.create_user("cal-create-atomic", "synthetic-password",
                           now=NOW)["id"]
    _tool, args = normalize_tool_call("calendar.create", dict(ARGS), NOW)
    payload = {"tool": "calendar.create", "arguments": args}
    approval = store.create_approval(
        u1, "local_tool:calendar.create", payload, NOW)
    store.approve(u1, approval["id"], NOW)

    def failing_executor(_action, approved):
        execute_local_tool(
            store, u1, "calendar.create", approved["arguments"], NOW,
            manage_transaction=False)
        raise RuntimeError("simulated failure after tool write")

    with pytest.raises(RuntimeError):
        store.execute_approval(
            u1, approval["id"], payload, NOW, executor=failing_executor)
    assert store.list_calendar_events(
        u1, start_at=0, end_at=4102444800, now=NOW)["items"] == []
    assert store.get_approval(u1, approval["id"])["status"] == "approved"

    def executor(_action, approved):
        return execute_local_tool(
            store, u1, "calendar.create", approved["arguments"], NOW,
            manage_transaction=False)

    result = store.execute_approval(
        u1, approval["id"], payload, NOW, executor=executor)
    assert result["result"]["result"]["item"]["status"] == "confirmed"
    assert len(store.list_calendar_events(
        u1, start_at=0, end_at=4102444800, now=NOW)["items"]) == 1
