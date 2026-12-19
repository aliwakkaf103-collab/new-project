"""Synthetic + real-SQLite tests for calendar.reschedule (approval-gated)."""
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
    resolve_reschedulable_calendar_event,
    tool_catalog,
)

NOW = 1_800_000_000.0
NEW_START = NOW + 90_000
NEW_END = NOW + 93_600


def make_event(store, user, title="اجتماع الفريق", start=NOW + 3600,
               end=NOW + 7200):
    return store.create_calendar_event(
        user, title, start, end, timezone_name="Asia/Damascus",
        location="المكتب", description="وصف خاص", now=NOW)["item"]


def pinned(item, new_start=NEW_START, new_end=NEW_END):
    return {"event_id": item["id"], "expected_title": item["title"],
            "expected_start_at": item["start_at"],
            "expected_end_at": item["end_at"],
            "expected_timezone": item["timezone"],
            "new_start_at": new_start, "new_end_at": new_end,
            "timezone": item["timezone"]}


def test_catalogued_write_everywhere():
    assert "calendar.reschedule" in WRITE_TOOLS
    assert "calendar.reschedule" not in READ_ONLY_TOOLS
    assert "calendar.reschedule" in BRAIN_WRITE_TOOLS
    assert "calendar.reschedule" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.reschedule"]
    assert entry and entry[0]["kind"] == "write"
    assert entry[0]["live"] is False


def test_normalize_proposal_and_pinned_forms():
    _, args = normalize_tool_call("calendar.reschedule", {
        "title": "اجتماع", "new_start_at": NEW_START,
        "new_end_at": NEW_END}, NOW)
    # Unstated timezone stays None so review preserves the event's own
    # timezone instead of silently rewriting it to a default.
    assert args == {"title": "اجتماع", "new_start_at": NEW_START,
                    "new_end_at": NEW_END, "timezone": None}
    _, args = normalize_tool_call("calendar.reschedule", {
        "event_id": "e1", "expected_title": "اجتماع",
        "expected_start_at": NOW + 3600, "expected_end_at": NOW + 7200,
        "expected_timezone": "Asia/Damascus",
        "new_start_at": NEW_START, "new_end_at": NEW_END,
        "timezone": "Asia/Damascus"}, NOW)
    assert args["new_start_at"] == NEW_START
    for bad in (
        {}, {"title": "x"},
        {"title": "x", "new_start_at": NEW_START},
        {"title": "x", "query": "y", "new_start_at": NEW_START,
         "new_end_at": NEW_END},
        {"user_id": "u2", "new_start_at": NEW_START, "new_end_at": NEW_END},
        {"title": "x", "new_start_at": NEW_END, "new_end_at": NEW_START},
        {"title": "x", "new_start_at": NOW - 7200, "new_end_at": NOW - 3600},
        {"title": "x", "new_start_at": NEW_START, "new_end_at": NEW_END,
         "status": "confirmed"},
        {"title": "x", "new_start_at": NEW_START, "new_end_at": NEW_END,
         "confirm_conflicts": True},
        {"title": "x", "new_start_at": True, "new_end_at": NEW_END},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": NOW, "expected_end_at": NOW + 1,
         "new_start_at": NEW_START, "new_end_at": NEW_END},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": float("inf"), "expected_end_at": NOW + 1,
         "expected_timezone": "Asia/Damascus",
         "new_start_at": NEW_START, "new_end_at": NEW_END,
         "timezone": "Asia/Damascus"},
        {"title": "x", "new_start_at": NEW_START, "new_end_at": NEW_END,
         "timezone": "Not/AZone"},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.reschedule", bad, NOW)


def test_real_sqlite_reschedule_pinned_only_stale_conflict_noop():
    store = Store(":memory:")
    u1 = store.create_user("cal-resched-first", "synthetic-password",
                           now=NOW)["id"]
    u2 = store.create_user("cal-resched-second", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    other = make_event(store, u1, title="موعد تاني",
                       start=NEW_START, end=NEW_END)
    # A bare selector never moves: execution needs the pinned form.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.reschedule",
                           {"title": "اجتماع الفريق",
                            "new_start_at": NOW + 180_000,
                            "new_end_at": NOW + 183_600}, NOW)
    # Foreign owner cannot resolve or move it.
    with pytest.raises(ToolError):
        resolve_reschedulable_calendar_event(
            store, u2, {"event_id": item["id"]}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, u2, "calendar.reschedule",
                           pinned(item, NOW + 180_000, NOW + 183_600), NOW)
    # Stale pin (renamed/moved after the card) fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.reschedule",
            {**pinned(item, NOW + 180_000, NOW + 183_600),
             "expected_title": "غيره"}, NOW)
    # Conflict with another confirmed event fails closed, no double-book.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.reschedule",
                           pinned(item), NOW)
    # No-op move fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.reschedule",
            pinned(item, item["start_at"], item["end_at"]), NOW)
    kept = store.get_calendar_event(u1, item["id"])
    assert kept["start_at"] == item["start_at"]
    assert kept["status"] == "confirmed"
    # Pinned form moves it; title/location/description/status untouched,
    # no id/description in the projection.
    result = execute_local_tool(
        store, u1, "calendar.reschedule",
        pinned(item, NOW + 180_000, NOW + 183_600), NOW)["result"]
    assert result["item"]["start_at"] == NOW + 180_000
    assert result["item"]["status"] == "confirmed"
    assert result["previous_start_at"] == item["start_at"]
    assert result["conflicts"] == [] and result["live"] is False
    assert result["external_action"] is False
    assert "id" not in result["item"] and "description" not in result["item"]
    moved = store.get_calendar_event(u1, item["id"])
    assert moved["title"] == "اجتماع الفريق"
    assert moved["location"] == "المكتب"
    assert moved["description"] == "وصف خاص"
    assert store.get_calendar_event(u1, other["id"])["start_at"] == NEW_START
    # Replay of the same pinned form fails closed (target moved).
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.reschedule",
            pinned(item, NOW + 180_000, NOW + 183_600), NOW)


def test_resolver_ambiguous_ended_and_running():
    store = Store(":memory:")
    u1 = store.create_user("cal-resched-third", "synthetic-password",
                           now=NOW)["id"]
    make_event(store, u1, title="اجتماع أ", start=NOW + 3600, end=NOW + 7200)
    make_event(store, u1, title="اجتماع ب", start=NOW + 10800,
               end=NOW + 14400)
    with pytest.raises(ToolError):  # ambiguous substring
        resolve_reschedulable_calendar_event(store, u1, {"query": "اجتماع"}, NOW)
    row = resolve_reschedulable_calendar_event(
        store, u1, {"title": "اجتماع أ"}, NOW)
    assert row["title"] == "اجتماع أ"
    past = make_event(store, u1, title="قديم", start=NOW - 7200,
                      end=NOW - 3600)
    with pytest.raises(ToolError):  # already ended
        resolve_reschedulable_calendar_event(
            store, u1, {"event_id": past["id"]}, NOW)
    running = make_event(store, u1, title="جاري", start=NOW - 1800,
                         end=NOW + 1800)
    assert resolve_reschedulable_calendar_event(
        store, u1, {"title": "جاري"}, NOW)["id"] == running["id"]


def test_service_review_pins_event_and_rejects_noop_and_missing():
    from types import SimpleNamespace

    from rex.service import RexService

    store = Store(":memory:")
    u1 = store.create_user("cal-resched-review", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args):
        return service._review_model_proposal(
            u1, SimpleNamespace(tool="calendar.reschedule", arguments=args,
                                reason_ar="تأجيل"), NOW)

    reviewed, card = review({"title": "اجتماع الفريق",
                             "new_start_at": NEW_START,
                             "new_end_at": NEW_END})
    assert reviewed["status"] == "pending_approval"
    assert reviewed["requires_approval"] is True
    assert card is not None
    assert card["arguments"] == pinned(item)
    assert any("calendar.reschedule" in f and "deleted=false" in f
               for f in reviewed["review"]["findings"])
    noop, no_card = review({"title": "اجتماع الفريق",
                            "new_start_at": item["start_at"],
                            "new_end_at": item["end_at"]})
    assert noop["status"] == "rejected_local_review"
    assert no_card is None
    missing, no_card = review({"title": "ما في هيك حدث",
                               "new_start_at": NEW_START,
                               "new_end_at": NEW_END})
    assert missing["status"] == "rejected_local_review"
    assert no_card is None


def test_reschedule_is_atomic_with_approval_transaction():
    # Regression (same class as calendar.create/cancel): the calendar
    # write must roll back with the approval when a later step fails,
    # instead of committing on its own inside execute_approval.
    store = Store(":memory:")
    u1 = store.create_user("cal-resched-atomic", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    payload = {"tool": "calendar.reschedule", "arguments": pinned(item)}
    approval = store.create_approval(
        u1, "local_tool:calendar.reschedule", payload, NOW)
    store.approve(u1, approval["id"], NOW)

    def failing_executor(_action, approved):
        execute_local_tool(
            store, u1, "calendar.reschedule", approved["arguments"], NOW,
            manage_transaction=False)
        raise RuntimeError("simulated failure after tool write")

    with pytest.raises(RuntimeError):
        store.execute_approval(
            u1, approval["id"], payload, NOW, executor=failing_executor)
    assert store.get_calendar_event(u1, item["id"])["start_at"] == \
        item["start_at"]
    assert store.get_approval(u1, approval["id"])["status"] == "approved"

    def executor(_action, approved):
        return execute_local_tool(
            store, u1, "calendar.reschedule", approved["arguments"], NOW,
            manage_transaction=False)

    result = store.execute_approval(
        u1, approval["id"], payload, NOW, executor=executor)
    assert result["result"]["result"]["item"]["start_at"] == NEW_START
    assert store.get_calendar_event(u1, item["id"])["start_at"] == NEW_START


def test_unstated_timezone_preserves_event_timezone():
    # Regression: a proposal without timezone used to pin the default
    # Asia/Damascus, silently rewriting a non-default event timezone
    # (and same-times moves were not recognised as no-ops).
    from types import SimpleNamespace

    from rex.service import RexService

    store = Store(":memory:")
    u1 = store.create_user("cal-resched-tz", "synthetic-password",
                           now=NOW)["id"]
    item = store.create_calendar_event(
        u1, "اجتماع نيويورك", NOW + 3600, NOW + 7200,
        timezone_name="America/New_York", now=NOW)["item"]
    service = RexService.__new__(RexService)
    service.store = store

    def review(args):
        return service._review_model_proposal(
            u1, SimpleNamespace(tool="calendar.reschedule", arguments=args,
                                reason_ar="تأجيل"), NOW)

    reviewed, card = review({"title": "اجتماع نيويورك",
                             "new_start_at": NEW_START,
                             "new_end_at": NEW_END})
    assert reviewed["status"] == "pending_approval"
    assert card["arguments"]["timezone"] == "America/New_York"
    assert card["arguments"]["expected_timezone"] == "America/New_York"
    # Same times with no stated timezone is a no-op, rejected visibly.
    noop, no_card = review({"title": "اجتماع نيويورك",
                            "new_start_at": item["start_at"],
                            "new_end_at": item["end_at"]})
    assert noop["status"] == "rejected_local_review"
    assert no_card is None
    # An explicitly stated timezone is honoured.
    _, card = review({"title": "اجتماع نيويورك",
                      "new_start_at": NEW_START, "new_end_at": NEW_END,
                      "timezone": "Europe/London"})
    assert card["arguments"]["timezone"] == "Europe/London"
    # Execution fails closed if the event timezone changed after the card.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.reschedule",
            {**pinned(item), "expected_timezone": "Europe/London"}, NOW)
    result = execute_local_tool(
        store, u1, "calendar.reschedule", pinned(item), NOW)["result"]
    assert result["item"]["timezone"] == "America/New_York"
