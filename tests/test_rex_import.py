import json

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.provenance import ProvenanceError
from rex.store import Store, StoreError

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def test_preview_deduplicates_and_apply_preserves_conflicts_and_arabic(tmp_path):
    store = Store(tmp_path / "import.db")
    auth = make_user(store, "import-user")
    store.save_memory(auth["id"], "language", "English", now=NOW, consent=True)
    content = dump({
        "memories": [
            {"key": "language", "value": "العربية", "consent": True},
            {"key": "city", "value": "دمشق", "consent": True},
            {"key": "city", "value": "دمشق", "consent": True},
            {"key": "private", "value": "لا", "consent": False},
        ],
        "tasks": [
            {"title": "تذكير", "due_at": NOW + 100},
            {"title": "تذكير", "due_at": NOW + 100},
        ],
    })
    preview = store.preview_import(auth["id"], content, now=NOW + 1)
    assert preview["counts"]["conflict"] == 1
    assert preview["counts"]["create"] == 2
    assert preview["counts"]["duplicate"] == 2
    assert preview["counts"]["blocked"] == 1
    assert store.list_memories(auth["id"])[0]["value"] == "English"
    assert store.list_tasks(auth["id"]) == []
    with pytest.raises(ProvenanceError, match="confirmed"):
        store.apply_import(auth["id"], preview["batch_id"], NOW + 2)
    applied = store.apply_import(auth["id"], preview["batch_id"], NOW + 2, confirm=True)
    assert applied["created_memories"] == 1
    assert applied["created_tasks"] == 1
    memories = {row["memory_key"]: row for row in store.list_memories(auth["id"])}
    assert memories["language"]["value"] == "English"
    assert memories["city"]["value"] == "دمشق"
    assert memories["city"]["origin"] == "imported"
    assert "private" not in memories
    assert [row["title"] for row in store.list_tasks(auth["id"])] == ["تذكير"]
    with pytest.raises(ProvenanceError, match="already applied"):
        store.apply_import(auth["id"], preview["batch_id"], NOW + 3, confirm=True)
    assert store.verify_audit(auth["id"])


def test_jsonl_round_trip_and_existing_task_conflict(tmp_path):
    store = Store(tmp_path / "jsonl.db")
    auth = make_user(store, "jsonl-user")
    store.create_task(
        auth["id"], "مهمة", NOW + 100, now=NOW, idempotency_key="sync-1"
    )
    rows = [
        {"type": "memory", "key": "اسم", "value": "علي", "consent": True},
        {"type": "task", "title": "مهمة", "due_at": NOW + 100, "priority": 1},
        {"type": "task", "title": "مهمة مختلفة", "due_at": NOW + 100, "idempotency_key": "sync-1"},
    ]
    content = "\n".join(dump(row) for row in rows)
    preview = store.preview_import(auth["id"], content, "jsonl", NOW + 1)
    assert preview["items"][0]["item"]["value"] == "علي"
    assert preview["counts"]["conflict"] == 2
    assert store.apply_import(auth["id"], preview["batch_id"], NOW + 2, confirm=True)["created_tasks"] == 0
    assert len(store.list_tasks(auth["id"])) == 1
    assert store.list_memories(auth["id"])[0]["value"] == "علي"


def test_import_is_tenant_scoped_and_rejects_malformed_or_oversized_input(tmp_path):
    store = Store(tmp_path / "bounds.db")
    first = make_user(store, "import-first")
    second = make_user(store, "import-second")
    preview = store.preview_import(
        first["id"], dump({"memories": [{"key": "x", "value": "أ", "consent": True}]}), now=NOW
    )
    with pytest.raises(ProvenanceError, match="not found"):
        store.apply_import(second["id"], preview["batch_id"], NOW + 1, confirm=True)
    assert store.list_memories(second["id"]) == []
    with pytest.raises(ProvenanceError):
        store.preview_import(first["id"], "not json", now=NOW)
    with pytest.raises(ProvenanceError):
        store.preview_import(first["id"], "x" * 1_000_001, now=NOW)
    with pytest.raises(ProvenanceError):
        store.preview_import(first["id"], dump([{"type": "memory"}] * 201), now=NOW)
    invalid_status = store.preview_import(
        first["id"], dump({"tasks": [{"title": "x", "due_at": NOW, "status": "done"}]}), now=NOW
    )
    assert invalid_status["counts"]["invalid"] == 1
    invalid_field = store.preview_import(
        first["id"], dump({"memories": [{"key": "x", "value": "y", "consent": True, "admin": True}]}),
        now=NOW,
    )
    assert invalid_field["counts"]["invalid"] == 1


def test_import_apply_rolls_back_when_store_validation_fails(tmp_path):
    store = Store(tmp_path / "atomic.db")
    auth = make_user(store, "atomic-user")
    content = dump({
        "memories": [{"key": "valid", "value": "محفوظ", "consent": True}],
        "tasks": [{"title": "bad recurrence", "due_at": NOW + 100, "recurrence": "interval", "repeat_minutes": 0}],
    })
    preview = store.preview_import(auth["id"], content, now=NOW + 1)
    assert preview["counts"]["create"] == 2
    with pytest.raises(StoreError):
        store.apply_import(auth["id"], preview["batch_id"], NOW + 2, confirm=True)
    assert store.list_memories(auth["id"]) == []
    assert store.list_tasks(auth["id"]) == []
    batch = store.db.execute(
        "SELECT status FROM import_batches WHERE id=?", (preview["batch_id"],)
    ).fetchone()
    assert batch["status"] == "preview"


def test_import_api_requires_csrf_and_explicit_apply_confirmation(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "import-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        content = dump({"memories": [{"key": "لغة", "value": "العربية", "consent": True}]})
        assert client.post("/api/import/preview", json={"content": content}).status_code == 403
        response = client.post("/api/import/preview", json={"content": content}, headers=headers)
        assert response.status_code == 200, response.text
        batch_id = response.json()["batch_id"]
        assert response.json()["items"][0]["item"]["value"] == "العربية"
        blocked = client.post(
            "/api/import/apply", json={"batch_id": batch_id}, headers=headers
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "confirmation_required"
        applied = client.post(
            "/api/import/apply", json={"batch_id": batch_id, "confirm": True}, headers=headers
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["created_memories"] == 1
        assert applied.json()["external_action"] is False
        assert client.get("/api/memories").json()["items"][0]["value"] == "العربية"
