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
