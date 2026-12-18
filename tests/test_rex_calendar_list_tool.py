"""Synthetic + real-SQLite tests for calendar.list (read-only)."""
import pytest

from rex.model_brain import READ_TOOLS as BRAIN_READ_TOOLS
from rex.model_brain import SYRIAN_SYSTEM_PROMPT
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


class RecordingStore:
    def __init__(self):
        self.calls = []
        self.approvals = []

    def list_calendar_events(self, user_id, start_at=None, end_at=None,
                             now=None):
        self.calls.append((user_id, start_at, end_at, now))
        items = [] if user_id != "u1" else [{
            "id": "ev1", "user_id": "u1", "title": "اجتماع الفريق",
            "start_at": NOW + 3600, "end_at": NOW + 7200,
            "start_local": "2027-01-15T10:00:00+03:00",
            "end_local": "2027-01-15T11:00:00+03:00",
            "timezone": "Asia/Damascus", "location": "المكتب",
            "description": "وصف خاص", "status": "confirmed",
            "buffer_before_minutes": 0, "buffer_after_minutes": 0,
            "created_at": NOW, "updated_at": NOW,
        }]
        return {"items": items, "view": "agenda",
                "timezone": "Asia/Damascus",
                "start_at": start_at, "end_at": end_at}

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def run(store, args, user="u1"):
    return execute_local_tool(store, user, "calendar.list", args, NOW)


def test_catalogued_read_only_everywhere():
    assert "calendar.list" in READ_ONLY_TOOLS
    assert "calendar.list" not in WRITE_TOOLS
    assert "calendar.list" in BRAIN_READ_TOOLS
    assert "calendar.list" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.list"]
    assert entry and entry[0]["kind"] == "read"
    assert entry[0]["live"] is False


def test_defaults_window_and_projection_no_ids_or_description():
    store = RecordingStore()
    res = run(store, {})["result"]
    assert store.calls == [("u1", NOW, NOW + 7 * 86400, NOW)]
    assert res["total"] == 1 and res["truncated"] is False
    assert res["items"][0]["title"] == "اجتماع الفريق"
    assert res["items"][0]["location"] == "المكتب"
    assert res["live"] is False and res["external_delivery"] is False
    blob = repr(res)
    for leak in ("ev1", "u1", "وصف خاص", "buffer"):
        assert leak not in blob
    assert store.approvals == []


def test_bounds_and_strict_arguments():
    assert normalize_tool_call("calendar.list", {"days": 90, "limit": 50}, NOW)
    for bad in ({"days": 0}, {"days": 91}, {"days": True},
                {"limit": 0}, {"limit": 51}, {"user_id": "u2"},
                {"event_id": "ev1"}, {"days": "7"}):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.list", bad, NOW)


def test_foreign_user_empty():
    store = RecordingStore()
    res = run(store, {"days": 30}, user="u2")["result"]
    assert res["total"] == 0 and res["items"] == []


def test_real_sqlite_window_ongoing_cancelled_and_isolation(tmp_path):
    store = Store(tmp_path / "calendar-list.db")
    first = store.create_user("cal-first", "synthetic-password", now=NOW)
    second = store.create_user("cal-second", "synthetic-password", now=NOW)

    def event(user, title, start, end, **kwargs):
        return store.create_calendar_event(
            user["id"], title, start, end,
            timezone_name="Asia/Damascus", now=NOW, **kwargs)["item"]

    # Already running at NOW, one inside the week, one beyond it,
    # one cancelled inside it, and a foreign user's event.
    event(first, "جاري الآن", NOW - 1800, NOW + 1800,
          description="سرّي")
    soon = event(first, "قريب", NOW + 86400, NOW + 90000,
                 location="دمشق")
    event(first, "بعيد", NOW + 30 * 86400, NOW + 30 * 86400 + 3600)
    cancelled = event(first, "ملغي", NOW + 2 * 86400, NOW + 2 * 86400 + 3600)
    store.update_calendar_event(
        first["id"], cancelled["id"], {"status": "cancelled"}, NOW)
    event(second, "أجنبي", NOW + 3600, NOW + 7200)

    res = execute_local_tool(
        store, first["id"], "calendar.list", {}, NOW)["result"]
    assert [i["title"] for i in res["items"]] == ["جاري الآن", "قريب"]
    assert res["total"] == 2 and res["truncated"] is False
    assert res["items"][1]["location"] == "دمشق"
    assert soon["id"] not in repr(res) and "سرّي" not in repr(res)

    wide = execute_local_tool(
        store, first["id"], "calendar.list",
        {"days": 90, "limit": 1}, NOW)["result"]
    assert wide["total"] == 3 and wide["truncated"] is True
    assert len(wide["items"]) == 1

    foreign = execute_local_tool(
        store, second["id"], "calendar.list", {}, NOW)["result"]
    assert [i["title"] for i in foreign["items"]] == ["أجنبي"]
