"""Synthetic + real-SQLite tests for calendar.cancel (approval-gated)."""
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
    resolve_cancellable_calendar_event,
    tool_catalog,
)

NOW = 1_800_000_000.0


def make_event(store, user, title="اجتماع الفريق", start=NOW + 3600,
               end=NOW + 7200):
    return store.create_calendar_event(
        user, title, start, end, timezone_name="Asia/Damascus",
        location="المكتب", description="وصف خاص", now=NOW)["item"]


def pinned(item):
    return {"event_id": item["id"], "expected_title": item["title"],
            "expected_start_at": item["start_at"]}


def test_catalogued_write_everywhere():
    assert "calendar.cancel" in WRITE_TOOLS
    assert "calendar.cancel" not in READ_ONLY_TOOLS
    assert "calendar.cancel" in BRAIN_WRITE_TOOLS
    assert "calendar.cancel" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.cancel"]
    assert entry and entry[0]["kind"] == "write"
    assert entry[0]["live"] is False


def test_normalize_selector_and_pinned_forms():
    assert normalize_tool_call(
        "calendar.cancel", {"title": "اجتماع"}, NOW)[1] == {"title": "اجتماع"}
    tool, args = normalize_tool_call("calendar.cancel", {
        "event_id": "e1", "expected_title": "اجتماع",
        "expected_start_at": NOW + 3600}, NOW)
    assert tool == "calendar.cancel"
    assert args["expected_start_at"] == NOW + 3600
    for bad in (
        {}, {"title": "x", "query": "y"}, {"event_id": "e", "title": "x"},
        {"user_id": "u2"}, {"title": "  "}, {"title": "x" * 501},
        {"event_id": "e", "expected_title": "x"},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": "soon"},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": True},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": float("inf")},
        {"title": "x", "status": "cancelled"},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.cancel", bad, NOW)


def test_real_sqlite_cancel_pinned_only_and_stale_fails_closed():
    store = Store(":memory:")
    u1 = store.create_user("cal-cancel-first", "synthetic-password",
                           now=NOW)["id"]
    u2 = store.create_user("cal-cancel-second", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    # A bare selector never cancels: execution needs the pinned form.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.cancel",
                           {"title": "اجتماع الفريق"}, NOW)
    # Foreign owner cannot resolve or cancel it.
    with pytest.raises(ToolError):
        resolve_cancellable_calendar_event(
            store, u2, {"event_id": item["id"]}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, u2, "calendar.cancel", pinned(item), NOW)
    # Stale pin (renamed/moved after the card) fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.cancel",
                           {**pinned(item), "expected_title": "غيره"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.cancel",
            {**pinned(item), "expected_start_at": NOW + 9999}, NOW)
    assert store.get_calendar_event(u1, item["id"])["status"] == "confirmed"
    # Pinned form cancels: status change, not deletion, no id/description.
    result = execute_local_tool(
        store, u1, "calendar.cancel", pinned(item), NOW)["result"]
    assert result["item"]["status"] == "cancelled"
    assert result["item"]["title"] == "اجتماع الفريق"
    assert result["deleted"] is False and result["live"] is False
    assert result["external_action"] is False
    assert "id" not in result["item"] and "description" not in result["item"]
    kept = store.get_calendar_event(u1, item["id"])
    assert kept is not None and kept["status"] == "cancelled"
    # Already-cancelled and replay both fail closed.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.cancel", pinned(item), NOW)


def test_resolver_ambiguous_ended_and_running():
    store = Store(":memory:")
    u1 = store.create_user("cal-cancel-third", "synthetic-password",
                           now=NOW)["id"]
    make_event(store, u1, title="اجتماع أ", start=NOW + 3600, end=NOW + 7200)
    make_event(store, u1, title="اجتماع ب", start=NOW + 10800,
               end=NOW + 14400)
    with pytest.raises(ToolError):  # ambiguous substring
        resolve_cancellable_calendar_event(store, u1, {"query": "اجتماع"}, NOW)
    row = resolve_cancellable_calendar_event(
        store, u1, {"title": "اجتماع أ"}, NOW)
    assert row["title"] == "اجتماع أ"
    past = make_event(store, u1, title="قديم", start=NOW - 7200,
                      end=NOW - 3600)
    with pytest.raises(ToolError):  # already ended
        resolve_cancellable_calendar_event(
            store, u1, {"event_id": past["id"]}, NOW)
    running = make_event(store, u1, title="جاري", start=NOW - 1800,
                         end=NOW + 1800)
    assert resolve_cancellable_calendar_event(
        store, u1, {"title": "جاري"}, NOW)["id"] == running["id"]


def test_service_review_pins_event_and_rejects_ambiguous():
    from types import SimpleNamespace

    from rex.service import RexService

    store = Store(":memory:")
    u1 = store.create_user("cal-cancel-review", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args):
        return service._review_model_proposal(
            u1, SimpleNamespace(tool="calendar.cancel", arguments=args,
                                reason_ar="إلغاء"), NOW)

    reviewed, card = review({"title": "اجتماع الفريق"})
    assert reviewed["status"] == "pending_approval"
    assert reviewed["requires_approval"] is True
    assert card is not None
    assert card["arguments"] == pinned(item)
    assert any("calendar.cancel" in f and "deleted=false" in f
               for f in reviewed["review"]["findings"])
    missing, no_card = review({"title": "ما في هيك حدث"})
    assert missing["status"] == "rejected_local_review"
    assert no_card is None


def test_cancel_is_atomic_with_approval_transaction():
    # Regression: update_calendar_event used to commit on its own
    # (with self.db) even inside execute_approval, so a failure after
    # the write left the event cancelled while the approval stayed
    # approved. The write must roll back with the approval.
    store = Store(":memory:")
    u1 = store.create_user("cal-cancel-atomic", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    payload = {"tool": "calendar.cancel", "arguments": pinned(item)}
    approval = store.create_approval(
        u1, "local_tool:calendar.cancel", payload, NOW)
    store.approve(u1, approval["id"], NOW)

    def failing_executor(_action, approved):
        execute_local_tool(
            store, u1, "calendar.cancel", approved["arguments"], NOW,
            manage_transaction=False)
        raise RuntimeError("simulated failure after tool write")

    with pytest.raises(RuntimeError):
        store.execute_approval(
            u1, approval["id"], payload, NOW, executor=failing_executor)
    assert store.get_calendar_event(u1, item["id"])["status"] == "confirmed"
    assert store.get_approval(u1, approval["id"])["status"] == "approved"

    def executor(_action, approved):
        return execute_local_tool(
            store, u1, "calendar.cancel", approved["arguments"], NOW,
            manage_transaction=False)

    result = store.execute_approval(
        u1, approval["id"], payload, NOW, executor=executor)
    assert result["result"]["result"]["item"]["status"] == "cancelled"
    assert store.get_calendar_event(u1, item["id"])["status"] == "cancelled"
