import sqlite3

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.service import RexService
from rex.store import Store, StoreError, TaskError

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_provenance_filters_and_audit_are_user_scoped(tmp_path):
    store = Store(tmp_path / "provenance.db")
    first = make_user(store, "memory-first")
    second = make_user(store, "memory-second")
    store.save_memory(
        first["id"], "language", "Arabic", now=NOW + 1,
        category="preference", person="self", source_turn="turn-1", origin="stated",
    )
    store.save_memory(
        second["id"], "language", "English", now=NOW + 1,
        category="preference", person="other", origin="imported",
    )
    assert store.list_memories(first["id"], person="SELF")[0]["value"] == "Arabic"
    assert store.list_memories(first["id"], category="preference", query="arab")[0]["revision"] == 1
    assert store.list_memories(second["id"], person="self") == []
    events = store.list_audit(first["id"])
    assert events[-1]["event"] == "memory.saved"
    assert all("Arabic" not in str(event["data"]) and "language" not in str(event["data"]) for event in events)
    assert store.verify_audit(first["id"])


def test_correction_history_supersedes_and_undo_is_exact(tmp_path):
    store = Store(tmp_path / "corrections.db")
    auth = make_user(store, "correction-user")
    first = store.save_memory(auth["id"], "language", "Arabic", now=NOW + 1)
    second = store.patch_memory(auth["id"], "language", {"value": "English"}, NOW + 2)
    third = store.patch_memory(auth["id"], "language", {"value": "French"}, NOW + 3)
    history = store.list_memory_history(auth["id"], "language")
    assert [row["action"] for row in history] == ["created", "corrected", "corrected"]
    assert history[1]["before_snapshot"]["value"] == "Arabic"
    assert history[2]["before_snapshot"]["value"] == "English"
    with pytest.raises(StoreError, match="changed"):
        store.undo_memory(auth["id"], second["history_id"], NOW + 4)
    restored = store.undo_memory(auth["id"], third["history_id"], NOW + 4)
    assert restored["memory"]["value"] == "English"
    assert store.list_memories(auth["id"])[0]["revision"] == 4
    assert store.list_memory_history(auth["id"], "language")[-1]["action"] == "undone"
    assert first["revision"] == 1
    assert store.verify_audit(auth["id"])


def test_derivative_preview_confirmation_and_history_survive_delete(tmp_path):
    store = Store(tmp_path / "derivatives.db")
    first = make_user(store, "derivative-first")
    second = make_user(store, "derivative-second")
    store.save_memory(first["id"], "language", "Arabic", now=NOW + 1)
    store.save_memory(second["id"], "language", "English", now=NOW + 1)
    task = store.create_task(first["id"], "practice language", NOW - 1, now=NOW + 1)
    store.deliver_due(first["id"], now=NOW + 2)
    notification = store.list_notifications(first["id"])[0]
    store.link_memory_derivative(first["id"], "language", "task", task["id"], task["title"], NOW + 2)
    store.link_memory_derivative(
        first["id"], "language", "notification", notification["id"], notification["title"], NOW + 2
    )
    preview = store.preview_memory_deletion(first["id"], "language")
    assert preview["derivative_count"] == 2
    before_status = store.get_task(first["id"], task["id"])["status"]
    with pytest.raises(StoreError, match="confirmation"):
        store.delete_memory(first["id"], "language", NOW + 3)
    assert store.get_task(first["id"], task["id"])["status"] == before_status
    assert store.delete_memory(first["id"], "language", NOW + 3, confirm=True)
    assert store.get_task(first["id"], task["id"])["status"] == "cancelled"
    with pytest.raises(TaskError):
        store.undo_task(first["id"], task["id"], NOW + 4)
    assert store.get_task(first["id"], task["id"])["status"] == "cancelled"
    assert store.get_notification(first["id"], notification["id"])["status"] == "cancelled"
    assert store.list_memories(first["id"]) == []
    assert len(store.list_memories(second["id"])) == 1
    history = store.list_memory_history(first["id"], "language")
    assert history[-1]["action"] == "deleted"
    assert history[-1]["before_snapshot"]["value"] == "Arabic"
    assert store.memory_derivatives(first["id"], "language", include_inactive=True)[0]["status"] == "invalidated"
    assert store.verify_audit(first["id"])


def test_correction_marks_linked_derivatives_for_review(tmp_path):
    store = Store(tmp_path / "review.db")
    auth = make_user(store, "review-user")
    store.save_memory(auth["id"], "language", "Arabic", now=NOW + 1)
    task = store.create_task(auth["id"], "practice", NOW + 100, now=NOW + 1)
    store.link_memory_derivative(auth["id"], "language", "task", task["id"], task["title"], NOW + 1)
    store.patch_memory(auth["id"], "language", {"value": "English"}, NOW + 2)
    derivatives = store.memory_derivatives(auth["id"], "language")
    assert [row["status"] for row in derivatives] == ["needs_review"]
    assert store.preview_memory_deletion(auth["id"], "language")["derivative_count"] == 1
    with pytest.raises(StoreError, match="confirmation"):
        store.delete_memory(auth["id"], "language", NOW + 3)
    assert store.get_task(auth["id"], task["id"])["status"] == "pending"


def test_derivative_links_reject_cross_user_references(tmp_path):
    store = Store(tmp_path / "links.db")
    first = make_user(store, "link-first")
    second = make_user(store, "link-second")
    store.save_memory(first["id"], "private", "value", now=NOW + 1)
    other_task = store.create_task(second["id"], "other private task", NOW + 10, now=NOW + 1)
    with pytest.raises(StoreError, match="not found"):
        store.link_memory_derivative(
            first["id"], "private", "task", other_task["id"], "not mine", NOW + 2
        )
    assert store.memory_derivatives(first["id"], "private") == []


def test_v6_memory_is_backfilled_to_v7(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE users(id TEXT PRIMARY KEY,name TEXT NOT NULL UNIQUE,password TEXT NOT NULL,created_at REAL NOT NULL);
        CREATE TABLE memories(user_id TEXT NOT NULL,memory_key TEXT NOT NULL,value TEXT NOT NULL,source TEXT NOT NULL,confidence REAL NOT NULL,created_at REAL NOT NULL,updated_at REAL NOT NULL,PRIMARY KEY(user_id,memory_key));
        INSERT INTO users VALUES('old-user','old','not-a-password',1);
        INSERT INTO memories VALUES('old-user','language','Arabic','user',1,2,2);
        PRAGMA user_version=6;
        """
    )
    connection.close()
    store = Store(path)
    assert store.db.execute("PRAGMA user_version").fetchone()[0] == 7
    row = store.list_memories("old-user")[0]
    assert row["category"] == "fact" and row["origin"] == "stated"
    assert row["revision"] == 1 and row["consent"] is True


def test_memory_api_history_preview_and_confirmation(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "memory-api", "password": "synthetic-password"}
        ).json()
        client.rex_csrf = auth["csrf"]
        headers = {"X-Rex-CSRF": client.rex_csrf}
        created = client.post(
            "/api/memories",
            json={"key": "language", "value": "Arabic", "category": "preference", "person": "self"},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        assert created.json()["live"] is False
        corrected = client.patch(
            "/api/memories/language", json={"value": "English"}, headers=headers
        )
        assert corrected.status_code == 200, corrected.text
        history = client.get("/api/memories/language/history")
        assert history.status_code == 200
        correction = history.json()["items"][-1]
        undone = client.post(f"/api/memories/history/{correction['id']}/undo", json={}, headers=headers)
        assert undone.status_code == 200, undone.text
        assert undone.json()["memory"]["value"] == "Arabic"
        task = client.post(
            "/api/tasks", json={"title": "practice", "due_at": NOW + 100}, headers=headers
        ).json()["item"]
        linked = client.post(
            "/api/memories/language/derivatives",
            json={"kind": "task", "reference_id": task["id"], "title": task["title"]},
            headers=headers,
        )
        assert linked.status_code == 201, linked.text
        preview = client.get("/api/memories/language/deletion-preview")
        assert preview.json()["derivative_count"] == 1
        blocked = client.delete("/api/memories/language", headers=headers)
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "confirmation_required"
        confirmed = client.delete("/api/memories/language?confirm=true", headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert client.get("/api/memories").json()["items"] == []


def test_backup_round_trip_preserves_memory_history_and_remaps_links(tmp_path):
    source = Store(tmp_path / "memory-source.db")
    source_auth = make_user(source, "memory-source")
    source.save_memory(source_auth["id"], "language", "Arabic", now=NOW + 1, confirmed_at=None)
    source.patch_memory(source_auth["id"], "language", {"value": "English"}, NOW + 2)
    source_task = source.create_task(source_auth["id"], "practice", NOW + 100, now=NOW + 2)
    source.link_memory_derivative(
        source_auth["id"], "language", "task", source_task["id"], source_task["title"], NOW + 2
    )
    backup = source.export_data(source_auth["id"], NOW + 3)
    target = Store(tmp_path / "memory-target.db")
    target_auth = make_user(target, "memory-target")
    target.restore_data(target_auth["id"], backup, NOW + 4)
    restored = target.list_memories(target_auth["id"])[0]
    assert restored["value"] == "English" and restored["revision"] == 2
    assert restored["confirmed_at"] is None
    assert [row["action"] for row in target.list_memory_history(target_auth["id"], "language")] == [
        "created", "corrected"
    ]
    derivative = target.memory_derivatives(target_auth["id"], "language")[0]
    restored_task = target.get_task(target_auth["id"], derivative["reference_id"])
    assert restored_task is not None and restored_task["user_id"] == target_auth["id"]
    assert target.delete_memory(target_auth["id"], "language", NOW + 5, confirm=True)
    assert target.get_task(target_auth["id"], restored_task["id"])["status"] == "cancelled"
    assert source.get_task(source_auth["id"], source_task["id"])["status"] == "pending"


def test_local_chat_corrects_and_refuses_linked_forget(tmp_path):
    store = Store(tmp_path / "chat.db")
    auth = make_user(store, "chat-memory")
    service = RexService(store, clock=lambda: NOW)
    saved = service.chat(auth["id"], "تذكر اللغة: العربية")
    assert saved["live"] is False
    corrected = service.chat(auth["id"], "صحح اللغة: English")
    assert corrected["memory"]["value"] == "English"
    task = store.create_task(auth["id"], "practice", NOW + 100, now=NOW)
    store.link_memory_derivative(auth["id"], "اللغة", "task", task["id"], task["title"], NOW)
    forgotten = service.chat(auth["id"], "انسي اللغة")
    assert forgotten["live"] is False
    assert len(store.list_memories(auth["id"])) == 1
