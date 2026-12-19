"""Synthetic + real-SQLite tests for calendar.update (approval-gated)."""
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
    resolve_updatable_calendar_event,
    tool_catalog,
)

NOW = 1_800_000_000.0


def make_event(store, user, title="اجتماع الفريق", start=NOW + 3600,
               end=NOW + 7200, **kw):
    return store.create_calendar_event(
        user, title, start, end, timezone_name="Asia/Damascus",
        location="المكتب", description="وصف خاص", now=NOW, **kw)["item"]


def pinned(item, new_title="اجتماع التخطيط", new_location="الكافيه"):
    return {"event_id": item["id"], "expected_title": item["title"],
            "expected_location": item["location"],
            "expected_start_at": item["start_at"],
            "expected_end_at": item["end_at"],
            "expected_timezone": item["timezone"],
            "new_title": new_title, "new_location": new_location}


def test_catalogued_write_everywhere():
    assert "calendar.update" in WRITE_TOOLS
    assert "calendar.update" not in READ_ONLY_TOOLS
    assert "calendar.update" in BRAIN_WRITE_TOOLS
    assert "calendar.update" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.update"]
    assert entry and entry[0]["kind"] == "write"
    assert entry[0]["live"] is False


def test_normalize_proposal_and_pinned_forms():
    _, args = normalize_tool_call("calendar.update", {
        "title": "اجتماع الفريق", "new_location": "الكافيه"}, NOW)
    assert args == {"title": "اجتماع الفريق", "new_location": "الكافيه"}
    # Empty new_location is a stated clear, kept as "".
    _, args = normalize_tool_call("calendar.update", {
        "title": "اجتماع الفريق", "new_location": "  "}, NOW)
    assert args == {"title": "اجتماع الفريق", "new_location": ""}
    _, args = normalize_tool_call("calendar.update", {
        "event_id": "e1", "expected_title": "اجتماع",
        "expected_location": "المكتب",
        "expected_start_at": NOW + 3600, "expected_end_at": NOW + 7200,
        "expected_timezone": "Asia/Damascus",
        "new_title": "اجتماع جديد", "new_location": ""}, NOW)
    assert args["new_title"] == "اجتماع جديد"
    assert args["new_location"] == ""
    for bad in (
        {}, {"title": "x"},
        {"title": "x", "query": "y", "new_title": "z"},
        {"user_id": "u2", "new_title": "z"},
        {"title": "x", "new_title": "  "},
        {"title": "x", "new_title": "z" * 201},
        {"title": "x", "new_location": "z" * 501},
        {"title": "x", "new_title": "z", "start_at": NOW + 3600},
        {"title": "x", "new_title": "z", "status": "cancelled"},
        {"title": "x", "new_title": "z", "description": "d"},
        {"title": "x", "new_title": "z", "confirm_conflicts": True},
        {"event_id": "e", "expected_title": "x",
         "expected_start_at": NOW, "expected_end_at": NOW + 1,
         "new_title": "z", "new_location": "y"},
        {"event_id": "e", "expected_title": "x",
         "expected_location": "y",
         "expected_start_at": float("inf"), "expected_end_at": NOW + 1,
         "expected_timezone": "Asia/Damascus",
         "new_title": "z", "new_location": "y"},
        # Pinned form without / with an invalid timezone is rejected:
        # the card shows local labels, so timezone is pinned state.
        {"event_id": "e", "expected_title": "x",
         "expected_location": "y",
         "expected_start_at": NOW, "expected_end_at": NOW + 1,
         "new_title": "z", "new_location": "y"},
        {"event_id": "e", "expected_title": "x",
         "expected_location": "y",
         "expected_start_at": NOW, "expected_end_at": NOW + 1,
         "expected_timezone": "Not/AZone",
         "new_title": "z", "new_location": "y"},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.update", bad, NOW)


def test_real_sqlite_update_pinned_only_stale_noop_foreign():
    store = Store(":memory:")
    u1 = store.create_user("cal-update-first", "synthetic-password",
                           now=NOW)["id"]
    u2 = store.create_user("cal-update-second", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    # A bare selector never edits: execution needs the pinned form.
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.update",
                           {"title": "اجتماع الفريق",
                            "new_title": "غيره"}, NOW)
    # Foreign owner cannot resolve or edit it.
    with pytest.raises(ToolError):
        resolve_updatable_calendar_event(
            store, u2, {"event_id": item["id"]}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, u2, "calendar.update", pinned(item), NOW)
    # Stale pin (renamed/relocated/moved after the card) fails closed.
    for stale in ({"expected_title": "غيره"},
                  {"expected_location": "غيره"},
                  {"expected_start_at": item["start_at"] + 60},
                  {"expected_timezone": "America/New_York"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, u1, "calendar.update",
                               {**pinned(item), **stale}, NOW)
    # No-op edit fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.update",
            pinned(item, item["title"], item["location"]), NOW)
    kept = store.get_calendar_event(u1, item["id"])
    assert kept["title"] == item["title"]
    assert kept["location"] == item["location"]
    # Pinned form edits title+location; times/description/status
    # untouched, no id/description in the projection.
    result = execute_local_tool(
        store, u1, "calendar.update", pinned(item), NOW)["result"]
    assert result["item"]["title"] == "اجتماع التخطيط"
    assert result["item"]["location"] == "الكافيه"
    assert result["item"]["start_at"] == item["start_at"]
    assert result["previous_title"] == item["title"]
    assert result["previous_location"] == item["location"]
    assert result["live"] is False and result["external_action"] is False
    assert "id" not in result["item"] and "description" not in result["item"]
    edited = store.get_calendar_event(u1, item["id"])
    assert edited["description"] == "وصف خاص"
    assert edited["status"] == "confirmed"
    assert edited["timezone"] == item["timezone"]
    # Replay of the same pinned form fails closed (target changed).
    with pytest.raises(ToolError):
        execute_local_tool(store, u1, "calendar.update", pinned(item), NOW)


def test_title_edit_fails_closed_on_preexisting_overlap():
    # Same contract as the store/API update path: an update of an
    # event overlapping another confirmed event needs explicit
    # conflict confirmation, which this tool never carries, so it
    # fails closed instead of silently keeping a double-booking.
    store = Store(":memory:")
    u1 = store.create_user("cal-update-overlap", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    make_event(store, u1, title="موعد متداخل",
               start=NOW + 5400, end=NOW + 9000,
               confirm_conflicts=True)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, u1, "calendar.update",
            pinned(item, new_location=item["location"]), NOW)
    assert store.get_calendar_event(u1, item["id"])["title"] == item["title"]


def test_resolver_ambiguous_ended_cancelled_and_running():
    store = Store(":memory:")
    u1 = store.create_user("cal-update-third", "synthetic-password",
                           now=NOW)["id"]
    make_event(store, u1, title="اجتماع أ", start=NOW + 3600, end=NOW + 7200)
    make_event(store, u1, title="اجتماع ب", start=NOW + 10800,
               end=NOW + 14400)
    with pytest.raises(ToolError):  # ambiguous substring
        resolve_updatable_calendar_event(store, u1, {"query": "اجتماع"}, NOW)
    row = resolve_updatable_calendar_event(
        store, u1, {"title": "اجتماع أ"}, NOW)
    assert row["title"] == "اجتماع أ"
    past = make_event(store, u1, title="قديم", start=NOW - 7200,
                      end=NOW - 3600)
    with pytest.raises(ToolError):  # already ended
        resolve_updatable_calendar_event(
            store, u1, {"event_id": past["id"]}, NOW)
    cancelled = make_event(store, u1, title="ملغي", start=NOW + 20000,
                           end=NOW + 23600)
    store.update_calendar_event(u1, cancelled["id"],
                                {"status": "cancelled"}, NOW)
    with pytest.raises(ToolError):  # already cancelled
        resolve_updatable_calendar_event(
            store, u1, {"event_id": cancelled["id"]}, NOW)
    running = make_event(store, u1, title="جاري", start=NOW - 1800,
                         end=NOW + 1800)
    assert resolve_updatable_calendar_event(
        store, u1, {"title": "جاري"}, NOW)["id"] == running["id"]


def test_service_review_pins_event_and_rejects_noop_and_missing():
    from types import SimpleNamespace

    from rex.service import RexService

    store = Store(":memory:")
    u1 = store.create_user("cal-update-review", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args):
        return service._review_model_proposal(
            u1, SimpleNamespace(tool="calendar.update", arguments=args,
                                reason_ar="تعديل"), NOW)

    # Only new_location stated: new_title pins the current title, so
    # nothing is cleared or renamed by omission.
    reviewed, card = review({"title": "اجتماع الفريق",
                             "new_location": "الكافيه"})
    assert reviewed["status"] == "pending_approval"
    assert reviewed["requires_approval"] is True
    assert card is not None
    assert card["arguments"] == pinned(
        item, new_title=item["title"], new_location="الكافيه")
    assert any("calendar.update" in f and "deleted=false" in f
               and "new_location=الكافيه" in f
               and "timezone=Asia/Damascus" in f
               for f in reviewed["review"]["findings"])
    noop, no_card = review({"title": "اجتماع الفريق",
                            "new_title": item["title"],
                            "new_location": item["location"]})
    assert noop["status"] == "rejected_local_review"
    assert no_card is None
    missing, no_card = review({"title": "ما في هيك حدث",
                               "new_title": "جديد"})
    assert missing["status"] == "rejected_local_review"
    assert no_card is None
    # An event overlapping another confirmed event can never execute
    # (conflict confirmation is never carried), so review rejects it
    # visibly instead of issuing a dead approval card.
    make_event(store, u1, title="موعد متداخل", start=NOW + 5400,
               end=NOW + 9000, confirm_conflicts=True)
    overlap, no_card = review({"title": "اجتماع الفريق",
                               "new_title": "اجتماع جديد"})
    assert overlap["status"] == "rejected_local_review"
    assert no_card is None
    assert any("overlaps" in f
               for f in overlap["review"]["findings"])


def test_update_is_atomic_with_approval_transaction():
    # The calendar write must roll back with the approval when a later
    # step fails, instead of committing on its own inside
    # execute_approval.
    store = Store(":memory:")
    u1 = store.create_user("cal-update-atomic", "synthetic-password",
                           now=NOW)["id"]
    item = make_event(store, u1)
    payload = {"tool": "calendar.update", "arguments": pinned(item)}
    approval = store.create_approval(
        u1, "local_tool:calendar.update", payload, NOW)
    store.approve(u1, approval["id"], NOW)

    def failing_executor(_action, approved):
        execute_local_tool(
            store, u1, "calendar.update", approved["arguments"], NOW,
            manage_transaction=False)
        raise RuntimeError("simulated failure after tool write")

    with pytest.raises(RuntimeError):
        store.execute_approval(
            u1, approval["id"], payload, NOW, executor=failing_executor)
    assert store.get_calendar_event(u1, item["id"])["title"] == item["title"]
    assert store.get_approval(u1, approval["id"])["status"] == "approved"

    def executor(_action, approved):
        return execute_local_tool(
            store, u1, "calendar.update", approved["arguments"], NOW,
            manage_transaction=False)

    result = store.execute_approval(
        u1, approval["id"], payload, NOW, executor=executor)
    assert result["result"]["result"]["item"]["title"] == "اجتماع التخطيط"
    assert store.get_calendar_event(u1, item["id"])["title"] == \
        "اجتماع التخطيط"
