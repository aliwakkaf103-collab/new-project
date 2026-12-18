import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.calendar import CalendarError
from rex.store import Store

NOW = 1_800_000_000.0
ZONE = "Asia/Damascus"


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def create_event(store: Store, user_id: str, title: str, start: str, end: str, **kwargs):
    return store.create_calendar_event(
        user_id, title, start, end, timezone_name=ZONE, now=NOW + 1, **kwargs
    )


def test_calendar_day_week_agenda_editing_and_tenant_isolation(tmp_path):
    store = Store(tmp_path / "calendar.db")
    first = make_user(store, "calendar-first")
    second = make_user(store, "calendar-second")
    created = create_event(store, first["id"], "اجتماع", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    create_event(store, second["id"], "اجتماع آخر", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    assert created["conflicts"] == []
    assert created["item"]["title"] == "اجتماع"
    day = store.list_calendar_events(first["id"], date="2026-12-18", view="day", now=NOW)
    assert [item["title"] for item in day["items"]] == ["اجتماع"]
    assert day["view"] == "day"
    week = store.list_calendar_events(first["id"], date="2026-12-18", view="week", now=NOW)
    assert len(week["items"]) == 1
    assert len(store.list_calendar_events(second["id"], date="2026-12-18", view="day", now=NOW)["items"]) == 1

    updated = store.update_calendar_event(
        first["id"], created["item"]["id"], {"title": "اجتماع محدث", "location": "دمشق"}, NOW + 2
    )
    assert updated["item"]["title"] == "اجتماع محدث"
    assert updated["item"]["location"] == "دمشق"
    assert store.get_calendar_event(second["id"], created["item"]["id"]) is None
    with pytest.raises(CalendarError, match="confirmed"):
        store.delete_calendar_event(first["id"], created["item"]["id"], NOW + 3)
    assert store.delete_calendar_event(first["id"], created["item"]["id"], NOW + 3, confirm=True)
    assert store.list_calendar_events(first["id"], date="2026-12-18", now=NOW)["items"] == []
    assert len(store.list_calendar_events(second["id"], date="2026-12-18", now=NOW)["items"]) == 1


def test_calendar_conflict_and_buffer_require_explicit_confirmation(tmp_path):
    store = Store(tmp_path / "conflicts.db")
    auth = make_user(store, "calendar-conflict")
    first = create_event(
        store, auth["id"], "أول", "2026-12-18T10:00:00", "2026-12-18T11:00:00",
        buffer_after_minutes=30,
    )
    with pytest.raises(CalendarError) as conflict:
        create_event(store, auth["id"], "ثان", "2026-12-18T11:15:00", "2026-12-18T12:00:00")
    assert conflict.value.code == "conflict"
    second = create_event(
        store, auth["id"], "ثان", "2026-12-18T11:15:00", "2026-12-18T12:00:00",
        confirm_conflicts=True,
    )
    assert len(second["conflicts"]) == 1
    assert second["conflicts"][0]["id"] == first["item"]["id"]
    # An update still reports the other confirmed overlap, not just itself.
    with pytest.raises(CalendarError) as update_conflict:
        store.update_calendar_event(
            auth["id"], first["item"]["id"], {"title": "أول محدث"}, NOW + 2
        )
    assert update_conflict.value.code == "conflict"
    store.update_calendar_event(
        auth["id"], second["item"]["id"], {"status": "cancelled"}, NOW + 2
    )
    # After cancellation, updating the same event does not report itself.
    updated = store.update_calendar_event(
        auth["id"], first["item"]["id"], {"title": "أول محدث"}, NOW + 3
    )
    assert updated["conflicts"] == []
    # Back-to-back events are allowed when no buffer overlaps.
    third = create_event(store, auth["id"], "ثالث", "2026-12-18T12:00:00", "2026-12-18T13:00:00")
    assert third["conflicts"] == []


def test_invitation_draft_is_unsent_and_audit_is_metadata_only(tmp_path):
    store = Store(tmp_path / "draft.db")
    auth = make_user(store, "calendar-draft")
    event = create_event(
        store, auth["id"], "لقاء", "2026-12-18T10:00:00", "2026-12-18T11:00:00",
        location="دمشق",
    )
    draft = store.invitation_draft(
        auth["id"], event["item"]["id"], "synthetic@example.invalid", "أرجو تأكيد الحضور", NOW + 2
    )
    assert draft["to"] == "synthetic@example.invalid"
    assert "لقاء" in draft["body"] and "دمشق" in draft["body"]
    assert draft["send"] is False and draft["live"] is False and draft["external_action"] is False
    audit = store.list_audit(auth["id"])[-1]
    assert audit["event"] == "calendar.invitation_drafted"
    assert "synthetic@example.invalid" not in audit["data"]
    assert "أرجو" not in audit["data"]
    assert store.verify_audit(auth["id"])


def test_calendar_backup_restore_and_account_deletion_include_events(tmp_path):
    source = Store(tmp_path / "calendar-source.db")
    source_auth = make_user(source, "calendar-source")
    event = create_event(source, source_auth["id"], "نسخة", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    backup = source.export_data(source_auth["id"], now=NOW + 2)
    assert backup["calendar_events"][0]["title"] == "نسخة"
    target = Store(tmp_path / "calendar-target.db")
    target_auth = make_user(target, "calendar-target")
    counts = target.restore_data(target_auth["id"], backup, NOW + 3)
    assert counts["calendar_events"] == 1
    restored = target.list_calendar_events(target_auth["id"], date="2026-12-18", now=NOW)["items"]
    assert restored[0]["title"] == "نسخة"
    assert restored[0]["id"] != event["item"]["id"]
    preview = target.preview_account_deletion(target_auth["id"])
    assert "calendar_events" in preview["tables"]
    target.delete_user(target_auth["id"], NOW + 4, confirm=True)
    assert target.list_calendar_events(target_auth["id"], date="2026-12-18", now=NOW)["items"] == []


def test_calendar_api_requires_csrf_and_owner(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "calendar-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        payload = {
            "title": "اجتماع API", "start_at": "2026-12-18T10:00:00",
            "end_at": "2026-12-18T11:00:00", "timezone": ZONE,
        }
        assert client.post("/api/calendar/events", json=payload).status_code == 403
        created = client.post("/api/calendar/events", json=payload, headers=headers)
        assert created.status_code == 201, created.text
        event_id = created.json()["item"]["id"]
        assert created.json()["external_action"] is False
        listed = client.get("/api/calendar/events?date=2026-12-18&view=day")
        assert listed.status_code == 200
        assert listed.json()["items"][0]["title"] == "اجتماع API"
        updated = client.patch(
            f"/api/calendar/events/{event_id}", json={"title": "محدث"}, headers=headers
        )
        assert updated.status_code == 200
        draft = client.post(
            f"/api/calendar/events/{event_id}/invitation-draft",
            json={"recipient": "synthetic@example.invalid"}, headers=headers,
        )
        assert draft.status_code == 200
        assert draft.json()["send"] is False
        blocked = client.delete(f"/api/calendar/events/{event_id}", headers=headers)
        assert blocked.status_code == 409
        deleted = client.delete(
            f"/api/calendar/events/{event_id}?confirm=true", headers=headers
        )
        assert deleted.status_code == 200
        assert client.get("/api/calendar/events?date=2026-12-18").json()["items"] == []
