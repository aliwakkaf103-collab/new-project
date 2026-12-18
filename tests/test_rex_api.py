from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as test_client:
        response = test_client.post(
            "/api/auth/signup", json={"name": "api-user", "password": "synthetic-password"}
        )
        assert response.status_code == 200, response.text
        test_client.rex_csrf = response.json()["csrf"]
        yield test_client


def write(client: TestClient, path: str, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["X-Rex-CSRF"] = client.rex_csrf
    return client.request("POST", path, headers=headers, **kwargs)


def test_health_and_arabic_pwa_shell(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["live"] is False
    assert health.json()["egress"] == "disabled"
    page = client.get("/")
    assert page.status_code == 200
    assert 'lang="ar"' in page.text and 'dir="rtl"' in page.text
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/sw.js").status_code == 200


def test_auth_and_csrf_are_required(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/memories").status_code == 401
        signup = anonymous.post(
            "/api/auth/signup", json={"name": "csrf-user", "password": "synthetic-password"}
        )
        assert signup.status_code == 200
        assert "HttpOnly" in signup.headers["set-cookie"]
        assert anonymous.post("/api/memories", json={"key": "k", "value": "v"}).status_code == 403
        csrf = signup.json()["csrf"]
        response = anonymous.post(
            "/api/memories",
            json={"key": "k", "value": "v"},
            headers={"X-Rex-CSRF": csrf},
        )
        assert response.status_code == 201


def test_memory_crud_and_chat(client):
    response = write(client, "/api/memories", json={"key": "language", "value": "English"})
    assert response.status_code == 201
    assert client.get("/api/memories").json()["items"][0]["value"] == "English"
    corrected = client.patch(
        "/api/memories/language",
        json={"value": "Arabic"},
        headers={"X-Rex-CSRF": client.rex_csrf},
    )
    assert corrected.status_code == 200
    assert corrected.json()["item"]["value"] == "Arabic"
    chat = write(client, "/api/chat", json={"text": "شو بتذكر عني"})
    assert chat.status_code == 200
    assert chat.json()["live"] is False
    assert "language" in chat.json()["text"]
    deleted = client.delete(
        "/api/memories/language", headers={"X-Rex-CSRF": client.rex_csrf}
    )
    assert deleted.status_code == 200
    assert client.get("/api/memories").json()["items"] == []


def test_reminder_parse_and_local_claim(client):
    parsed = write(client, "/api/reminders/parse", json={"text": "ذكّرني بعد ساعتين اشرب مي"})
    assert parsed.status_code == 200
    reminder = parsed.json()["reminder"]
    assert reminder["title"] == "اشرب مي"
    created = write(
        client,
        "/api/tasks",
        json={"title": reminder["title"], "due_at": reminder["due_at"], "repeat_minutes": 0},
    )
    assert created.status_code == 201
    claimed = write(client, "/api/reminders/claim")
    # The parsed reminder is two hours in the future, so nothing is due yet.
    assert claimed.json()["items"] == []
    assert claimed.json()["delivery"] == "local_only"


def test_task_recurrence_api_and_reschedule_anchor(client):
    created = write(
        client,
        "/api/tasks",
        json={
            "title": "daily API reminder",
            "due_at": NOW,
            "repeat_minutes": 1440,
            "recurrence": "daily",
            "timezone": "America/New_York",
        },
    )
    assert created.status_code == 201
    task = created.json()["item"]
    assert task["recurrence"] == "daily"
    assert task["timezone"] == "America/New_York"
    assert task["recurrence_anchor"]
    rescheduled = client.patch(
        f"/api/tasks/{task['id']}",
        json={"due_at": NOW + 86_400},
        headers={"X-Rex-CSRF": client.rex_csrf},
    )
    assert rescheduled.status_code == 200
    assert rescheduled.json()["item"]["recurrence_anchor"] != task["recurrence_anchor"]
    invalid = write(
        client,
        "/api/tasks",
        json={"title": "bad recurrence", "due_at": NOW, "recurrence": "sometimes"},
    )
    assert invalid.status_code == 400


def test_in_app_notifications_snooze_read_and_validation(client):
    for title in ("first reminder", "second reminder"):
        created = write(
            client,
            "/api/tasks",
            json={"title": title, "due_at": NOW - 1, "repeat_minutes": 0},
        )
        assert created.status_code == 201
    claimed = write(client, "/api/reminders/claim")
    assert claimed.status_code == 200
    assert len(claimed.json()["notifications"]) == 2
    assert claimed.json()["channel"] == "in_app"
    assert claimed.json()["external_delivery"] is False
    notes = client.get("/api/notifications").json()["items"]
    assert len(notes) == 2
    snoozed = write(
        client,
        f"/api/notifications/{notes[0]['id']}/snooze",
        json={"minutes": 15},
    )
    assert snoozed.status_code == 200
    assert snoozed.json()["item"]["status"] == "snoozed"
    assert snoozed.json()["options"] == [5, 15, 30, 60]
    invalid = write(
        client,
        f"/api/notifications/{notes[0]['id']}/snooze",
        json={"minutes": 7},
    )
    assert invalid.status_code == 409
    assert invalid.json()["code"] == "invalid_snooze"
    read = write(client, f"/api/notifications/{notes[1]['id']}/read")
    assert read.status_code == 200
    assert read.json()["item"]["status"] == "read"
    assert client.get("/api/audit").json()["verified"] is True


def test_notification_preferences_and_quiet_deferral(client):
    preferences = write(
        client,
        "/api/notification-preferences",
        json={
            "timezone": "Asia/Damascus",
            "quiet_enabled": True,
            "quiet_start": "11:00",
            "quiet_end": "13:00",
        },
    )
    assert preferences.status_code == 200
    assert preferences.json()["item"]["quiet_enabled"] is True
    assert preferences.json()["quiet"]["quiet"] is True
    created = write(
        client,
        "/api/tasks",
        json={"title": "quiet API reminder", "due_at": NOW - 1, "repeat_minutes": 0},
    )
    assert created.status_code == 201
    claimed = write(client, "/api/reminders/claim")
    assert claimed.status_code == 200
    assert claimed.json()["quiet_hours"] is True
    assert len(claimed.json()["deferred"]) == 1
    assert claimed.json()["notifications"] == []
    assert client.get("/api/notifications").json()["items"] == []
    invalid = write(
        client,
        "/api/notification-preferences",
        json={
            "timezone": "Asia/Damascus",
            "quiet_enabled": True,
            "quiet_start": "11:00",
            "quiet_end": "11:00",
        },
    )
    assert invalid.status_code == 400


def test_approval_tamper_and_simulation(client):
    created = write(
        client,
        "/api/approvals",
        json={"action": "simulate send", "payload": {"to": "synthetic"}},
    )
    approval_id = created.json()["item"]["id"]
    approved = write(client, f"/api/approvals/{approval_id}/approve")
    assert approved.status_code == 200
    changed = write(
        client,
        f"/api/approvals/{approval_id}/execute",
        json={"payload": {"to": "changed"}},
    )
    assert changed.status_code == 409
    assert changed.json()["code"] == "payload_changed"

    fresh = write(
        client,
        "/api/approvals",
        json={"action": "simulate send", "payload": {"to": "synthetic"}},
    ).json()["item"]
    write(client, f"/api/approvals/{fresh['id']}/approve")
    executed = write(
        client,
        f"/api/approvals/{fresh['id']}/execute",
        json={"payload": {"to": "synthetic"}},
    )
    assert executed.status_code == 200
    assert executed.json()["simulation"] is True
    assert executed.json()["executed"] is False
    duplicate = write(
        client,
        f"/api/approvals/{fresh['id']}/execute",
        json={"payload": {"to": "synthetic"}},
    )
    assert duplicate.status_code == 409
    assert client.get("/api/audit").json()["verified"] is True


def test_backup_restore_and_inert_files(client):
    write(client, "/api/memories", json={"key": "pref", "value": "saved"})
    exported = client.get("/api/export")
    assert exported.status_code == 200
    backup = exported.json()
    assert backup["format"] == "rex-v1-backup"
    client.delete("/api/memories/pref", headers={"X-Rex-CSRF": client.rex_csrf})
    assert client.get("/api/memories").json()["items"] == []
    rejected = write(client, "/api/restore", json={"data": backup, "confirm": False})
    assert rejected.status_code == 400
    restored = write(client, "/api/restore", json={"data": backup, "confirm": True})
    assert restored.status_code == 200
    assert client.get("/api/memories").json()["items"][0]["value"] == "saved"

    file_response = write(
        client,
        "/api/files",
        json={"name": "notes.txt", "content": "<script>alert(1)</script>", "mime": "text/plain"},
    )
    assert file_response.status_code == 201
    file_id = file_response.json()["item"]["id"]
    fetched = client.get(f"/api/files/{file_id}")
    assert fetched.json()["data_only"] is True
    assert fetched.json()["item"]["content"] == "<script>alert(1)</script>"
    hostile = write(
        client,
        "/api/files",
        json={"name": "hostile.zip", "content": "PK\x03\x04", "mime": "application/zip"},
    )
    assert hostile.status_code == 415


def test_logout_invalidates_session(client):
    response = write(client, "/api/auth/logout")
    assert response.status_code == 200
    assert client.get("/api/me").status_code == 401


def test_simulated_integrations_and_honest_briefing(client):
    providers = client.get("/api/integrations")
    assert providers.status_code == 200
    assert providers.json()["live"] is False
    assert len(providers.json()["providers"]) == 3
    partial = client.get("/api/integrations/calendar?scenario=partial")
    assert partial.status_code == 200
    assert partial.json()["status"] == "partial"
    assert partial.json()["live"] is False

    briefing = write(client, "/api/briefing", json={"scenario": "rate_limited"})
    assert briefing.status_code == 200
    payload = briefing.json()
    assert payload["live"] is False
    assert payload["completeness"] == "partial_simulation"
    assert all(section["items"] == [] for section in payload["sections"][:3])
    assert payload["sections"][-1]["provider"] == "local_tasks"
    assert client.get("/api/audit").json()["verified"] is True
    invalid = write(client, "/api/briefing", json={"scenario": "not-a-scenario"})
    assert invalid.status_code == 422


def test_long_task_api_and_idempotent_advance(client):
    created = write(
        client,
        "/api/long-tasks",
        json={"title": "api long task", "steps": ["first", "second"]},
    )
    assert created.status_code == 201
    task_id = created.json()["item"]["id"]
    assert write(client, f"/api/long-tasks/{task_id}/start").status_code == 200
    first = write(client, f"/api/long-tasks/{task_id}/advance")
    assert first.status_code == 200
    assert first.json()["applied"] is True
    assert first.json()["live"] is False
    assert write(client, f"/api/long-tasks/{task_id}/pause").status_code == 200
    assert write(client, f"/api/long-tasks/{task_id}/resume").status_code == 200
    second = write(client, f"/api/long-tasks/{task_id}/advance")
    assert second.json()["task"]["status"] == "completed"
    duplicate = write(client, f"/api/long-tasks/{task_id}/advance")
    assert duplicate.status_code == 409
    assert len(client.get("/api/long-tasks").json()["items"]) == 1
    invalid = write(client, "/api/long-tasks", json={"title": "bad", "steps": []})
    assert invalid.status_code == 422


def test_document_analysis_and_unsupported_upload(client):
    created = write(
        client,
        "/api/files",
        json={"name": "data.csv", "content": "name,value\n=1+1,safe", "mime": "text/csv"},
    )
    assert created.status_code == 201
    file_id = created.json()["item"]["id"]
    analysis = write(client, f"/api/files/{file_id}/analyse")
    assert analysis.status_code == 200
    assert analysis.json()["formula_cells_inert"] == 1
    assert analysis.json()["instructions_executed"] is False
    assert analysis.json()["live"] is False
    assert client.get("/api/audit").json()["verified"] is True

    unsupported = write(
        client,
        "/api/files",
        json={"name": "report.pdf", "content": "not a real pdf", "mime": "application/pdf"},
    )
    assert unsupported.status_code == 415
    wrong_mime = write(
        client,
        "/api/files",
        json={"name": "notes.txt", "content": "text", "mime": "application/pdf"},
    )
    assert wrong_mime.status_code == 415
