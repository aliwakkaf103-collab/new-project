"""Synthetic + real-SQLite tests for calendar.detail (read-only)."""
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
ZONE = "Asia/Damascus"


def run(store, user_id, args):
    return execute_local_tool(store, user_id, "calendar.detail", args, NOW)["result"]


def test_catalog_and_prompt_wiring():
    assert "calendar.detail" in READ_ONLY_TOOLS
    assert "calendar.detail" not in WRITE_TOOLS
    assert "calendar.detail" in BRAIN_READ_TOOLS
    assert "calendar.detail" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "calendar.detail"]
    assert len(entry) == 1 and entry[0]["kind"] == "read"


def test_normalize_selector_only():
    assert normalize_tool_call(
        "calendar.detail", {"title": "اجتماع"}, NOW)[1] == {"title": "اجتماع"}
    assert normalize_tool_call(
        "calendar.detail", {"event_id": "ev1"}, NOW)[1] == {"event_id": "ev1"}
    for bad in ({}, {"title": "x", "query": "y"}, {"user_id": "u2"},
                {"title": "x", "status": "cancelled"}, {"title": "  "},
                {"event_id": 7}):
        with pytest.raises(ToolError):
            normalize_tool_call("calendar.detail", bad, NOW)


def test_detail_real_sqlite_any_status_owner_scoped(tmp_path):
    store = Store(tmp_path / "detail.db")
    first = store.create_user("detail-first", "synthetic-password", now=NOW)
    second = store.create_user("detail-second", "synthetic-password", now=NOW)
    created = store.create_calendar_event(
        first["id"], "اجتماع الدكتور", "2027-01-10T10:00:00",
        "2027-01-10T11:00:00", timezone_name=ZONE, location="عيادة الشام",
        description="و" * 2500, now=NOW + 1)
    event_id = created["item"]["id"]
    store.create_calendar_event(
        second["id"], "اجتماع الدكتور", "2027-01-10T10:00:00",
        "2027-01-10T11:00:00", timezone_name=ZONE, now=NOW + 1)

    result = run(store, first["id"], {"title": "اجتماع الدكتور"})
    assert result["id"] == event_id
    assert result["status"] == "confirmed"
    assert result["location"] == "عيادة الشام"
    assert len(result["description"]) == 2000
    assert result["description_truncated"] is True
    assert result["timezone"] == ZONE
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert "user_id" not in result

    # Cancelled events stay readable (any status), by id and by title.
    store.update_calendar_event(
        first["id"], event_id, {"status": "cancelled"}, NOW + 2)
    assert run(store, first["id"], {"event_id": event_id})["status"] == "cancelled"
    assert run(store, first["id"], {"query": "الدكتور"})["id"] == event_id

    # Foreign and missing selectors fail closed.
    with pytest.raises(ToolError):
        run(store, second["id"], {"event_id": event_id})
    with pytest.raises(ToolError):
        run(store, first["id"], {"title": "حدث غير موجود"})


def test_detail_ambiguous_title_fails_closed(tmp_path):
    store = Store(tmp_path / "ambiguous.db")
    user = store.create_user("detail-amb", "synthetic-password", now=NOW)
    for day in ("2027-01-10", "2027-01-12"):
        store.create_calendar_event(
            user["id"], "اجتماع الفريق", f"{day}T10:00:00",
            f"{day}T11:00:00", timezone_name=ZONE, now=NOW + 1)
    with pytest.raises(ToolError):
        run(store, user["id"], {"title": "اجتماع الفريق"})


def test_detail_over_cap_title_scan_fails_closed(tmp_path):
    # Legacy over-cap data: a duplicate title beyond the scan cap must
    # not make the in-cap copy look unique; title reads fail closed
    # while exact-id reads stay available.
    store = Store(tmp_path / "overcap.db")
    user = store.create_user("detail-overcap", "synthetic-password", now=NOW)
    with store.lock, store.db:
        for i in range(501):
            title = "اجتماع مكرر" if i in (0, 500) else f"حدث {i}"
            store.db.execute(
                "INSERT INTO calendar_events(id,user_id,title,start_at,"
                "end_at,timezone,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (f"ev{i}", user["id"], title, NOW + i * 3600,
                 NOW + i * 3600 + 60, ZONE, NOW, NOW))
    with pytest.raises(ToolError):
        run(store, user["id"], {"title": "اجتماع مكرر"})
    assert run(store, user["id"], {"event_id": "ev500"})["id"] == "ev500"
