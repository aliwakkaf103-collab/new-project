from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("UTC")).timestamp()


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as test_client:
        response = test_client.post(
            "/api/auth/signup",
            json={"name": "lifecycle-api-user", "password": "synthetic-password"},
        )
        assert response.status_code == 200, response.text
        test_client.rex_csrf = response.json()["csrf"]
        yield test_client


def request(client: TestClient, method: str, path: str, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["X-Rex-CSRF"] = client.rex_csrf
    return client.request(method, path, headers=headers, **kwargs)


def test_task_idempotency_filtering_and_occurrence_routes(client):
    payload = {
        "title": "API lifecycle task",
        "due_at": NOW + 100,
        "list_name": "work",
        "priority": 5,
        "idempotency_key": "api-request-1",
    }
    first = request(client, "POST", "/api/tasks", json=payload)
    assert first.status_code == 201
    task = first.json()["item"]
    replay = request(client, "POST", "/api/tasks", json=payload)
    assert replay.status_code == 200
    assert replay.json()["item"]["id"] == task["id"]
    assert replay.json()["idempotent_replay"] is True
    conflict = request(client, "POST", "/api/tasks", json={**payload, "title": "changed"})
    assert conflict.status_code == 400

    filtered = client.get("/api/tasks?list_name=work&sort=priority")
    assert filtered.status_code == 200
    assert [row["id"] for row in filtered.json()["items"]] == [task["id"]]
    occurrences = client.get(f"/api/tasks/{task['id']}/occurrences")
    assert occurrences.status_code == 200
    occurrence_key = occurrences.json()["items"][0]["occurrence_key"]
    encoded_key = quote(occurrence_key, safe="")
    moved = request(
        client,
        "POST",
        f"/api/tasks/{task['id']}/occurrences/{encoded_key}/reschedule",
        json={"due_at": NOW + 200},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["occurrence"]["due_at"] == NOW + 200
    cancelled = request(
        client,
        "POST",
        f"/api/tasks/{task['id']}/occurrences/{encoded_key}/cancel",
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["occurrence"]["status"] == "cancelled"
    assert cancelled.json()["series_preserved"] is False


def test_occurrence_completion_undo_and_follow_up_api(client):
    created = request(
        client,
        "POST",
        "/api/tasks",
        json={"title": "overdue API task", "due_at": NOW - 1},
    )
    assert created.status_code == 201
    task = created.json()["item"]
    claimed = request(client, "POST", "/api/reminders/claim")
    assert claimed.status_code == 200
    occurrence = client.get(f"/api/tasks/{task['id']}/occurrences").json()["items"][0]
    encoded_key = quote(occurrence["occurrence_key"], safe="")
    completed = request(
        client, "POST", f"/api/tasks/{task['id']}/occurrences/{encoded_key}/complete"
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["task"]["status"] == "done"
    undone = request(client, "POST", f"/api/tasks/{task['id']}/undo")
    assert undone.status_code == 200
    assert undone.json()["item"]["status"] == "fired"
    follow_up = client.get("/api/follow-up?days=7")
    assert follow_up.status_code == 200
    assert follow_up.json()["counts"]["reminders"] == 1
    assert follow_up.json()["live"] is False
    assert client.get("/api/audit").json()["verified"] is True


def test_lifecycle_mutations_require_csrf(client):
    created = request(
        client,
        "POST",
        "/api/tasks",
        json={"title": "CSRF task", "due_at": NOW + 100},
    )
    task_id = created.json()["item"]["id"]
    response = client.post(f"/api/tasks/{task_id}/undo")
    assert response.status_code == 403
