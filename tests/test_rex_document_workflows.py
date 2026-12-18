import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.documents import (
    MAX_CREATED_DOCUMENT_BYTES,
    DocumentError,
    create_document,
)
from rex.store import Store, StoreError

NOW = 1_800_000_000.0


def test_create_editable_document_preserves_arabic_and_inert_boundary():
    result = create_document(
        "ملاحظات.md", "# عقد الإيجار\nالتأمين 100.", format_name="markdown"
    )
    assert result["format"] == "markdown"
    assert result["content"] == "# عقد الإيجار\nالتأمين 100."
    assert result["editable"] is True
    assert result["live"] is False and result["data_only"] is True
    assert result["instructions_executed"] is False
    assert result["safety_status"] == "safe"


def test_create_document_rejects_binary_active_and_oversized_content(tmp_path):
    with pytest.raises(DocumentError) as binary:
        create_document("report.pdf", b"%PDF-1.4\n/JavaScript", mime="application/pdf")
    assert binary.value.code in {"active_content", "editable_format_required"}
    with pytest.raises(DocumentError) as oversized:
        create_document("large.txt", "x" * (MAX_CREATED_DOCUMENT_BYTES + 1))
    assert oversized.value.code == "file_too_large"
    with pytest.raises(DocumentError):
        create_document("bad.json", "{not json", format_name="json")
    with pytest.raises(DocumentError):
        create_document("../escape.txt", "safe")


def test_document_creation_api_retention_expiry_and_backup(tmp_path):
    current = [NOW]
    app = create_app(tmp_path / "documents-c1.db", clock=lambda: current[0])
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "document-c1", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        payload = {
            "name": "note.md", "content": "# ملاحظة\nسطر ثاني", "format": "markdown",
            "retain_extracted_text": True, "retention_seconds": 60,
        }
        assert client.post("/api/documents/create", json=payload).status_code == 403
        created = client.post("/api/documents/create", json=payload, headers=headers)
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["format"] == "markdown" and item["mime"] == "text/markdown"
        assert item["retain_extracted_text"] is True
        assert item["retention_expires_at"] == NOW + 60
        file_id = item["id"]
        retained = client.get(f"/api/files/{file_id}/retained-text")
        assert retained.status_code == 200
        assert retained.json()["segments"][0]["text"] == "# ملاحظة"
        exported = client.get("/api/export").json()
        assert exported["files"][0]["retain_extracted_text"] is True
        assert "retained_text_json" not in exported["files"][0]

        target_app = create_app(tmp_path / "documents-c1-target.db", clock=lambda: NOW + 1)
        with TestClient(target_app) as target:
            target_auth = target.post(
                "/api/auth/signup", json={"name": "document-c1-target", "password": "synthetic-password"}
            ).json()
            restored = target.post(
                "/api/restore", headers={"X-Rex-CSRF": target_auth["csrf"]},
                json={"data": exported, "confirm": True},
            )
            assert restored.status_code == 200, restored.text
            restored_item = target.get("/api/files").json()["items"][0]
            assert restored_item["retain_extracted_text"] is True
            assert target.get(f"/api/files/{restored_item['id']}/retained-text").status_code == 200
            with TestClient(target_app) as other:
                other_auth = other.post(
                    "/api/auth/signup",
                    json={"name": "document-c1-other", "password": "synthetic-password"},
                ).json()
                assert other_auth["user"]["id"] != target_auth["user"]["id"]
                assert other.get(f"/api/files/{restored_item['id']}/retained-text").status_code == 404

        current[0] = NOW + 61
        assert client.get(f"/api/files/{file_id}/retained-text").status_code == 404
        assert client.get(f"/api/files/{file_id}").json()["item"]["retain_extracted_text"] is False
        assert client.get(f"/api/files/{file_id}").json()["item"]["content"]


def test_file_retention_requires_confirmation_and_is_owner_scoped(tmp_path):
    store = Store(tmp_path / "retention.db")
    first = store.create_user("retention-first", "synthetic-password", now=NOW)
    second = store.create_user("retention-second", "synthetic-password", now=NOW)
    row = store.add_file(first["id"], "note.txt", "text/plain", "hello", NOW)
    with pytest.raises(StoreError):
        store.set_file_retention(first["id"], row["id"], True, 60, NOW + 1)
    assert store.set_file_retention(
        first["id"], row["id"], True, 60, NOW + 1, confirm=True
    )["retain_extracted_text"] is True
    assert store.get_retained_file_text(second["id"], row["id"], NOW + 2) is None
    assert store.set_file_retention(
        first["id"], row["id"], False, now=NOW + 2, confirm=True
    )["retained_text_available"] is False


def test_retained_text_limit_does_not_register_file(tmp_path):
    store = Store(tmp_path / "retention-limit.db")
    auth = store.create_user("retention-limit", "synthetic-password", now=NOW)
    with pytest.raises(StoreError):
        store.add_file(
            auth["id"], "large.txt", "text/plain", "x" * 200_001, NOW,
            retention={"retain_extracted_text": True, "retention_seconds": 60},
        )
    assert store.list_files(auth["id"]) == []
