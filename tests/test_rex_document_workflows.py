import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.documents import (
    MAX_COMPARISON_TEXT_CHARS,
    MAX_CONVERTED_DOCUMENT_BYTES,
    MAX_CREATED_DOCUMENT_BYTES,
    DocumentError,
    compare_documents,
    convert_document,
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


def test_convert_document_round_trips_csv_and_preserves_arabic_data():
    source = "name,value\nالتأمين,100\nملاحظة,نص"
    as_json = convert_document("rows.csv", "text/csv", source, "json")
    assert as_json["source_format"] == "csv" and as_json["target_format"] == "json"
    assert "التأمين" in as_json["content"]
    assert as_json["live"] is False and as_json["instructions_executed"] is False
    round_trip = convert_document(
        "rows.json", "application/json", as_json["content"], "csv"
    )
    assert round_trip["content"].rstrip("\n") == source
    as_text = convert_document("rows.csv", "text/csv", source, "text")
    assert "row 1: name | value" in as_text["content"]


def test_convert_document_rejects_unsupported_shapes_and_bounds():
    with pytest.raises(DocumentError) as binary:
        convert_document("report.pdf", "application/pdf", b"%PDF-1.4", "text")
    assert binary.value.code in {"conversion_unsupported", "active_content", "invalid_pdf"}
    with pytest.raises(DocumentError) as target:
        convert_document("note.txt", "text/plain", "hello", "pdf")
    assert target.value.code == "conversion_unsupported"
    with pytest.raises(DocumentError) as shape:
        convert_document("value.json", "application/json", '{"a": 1}', "csv")
    assert shape.value.code == "conversion_unsupported"
    with pytest.raises(DocumentError) as oversized:
        convert_document(
            "large.txt", "text/plain", "x" * MAX_CONVERTED_DOCUMENT_BYTES, "json"
        )
    assert oversized.value.code == "file_too_large"


def test_compare_documents_returns_bounded_cited_diff_and_truncation():
    report = compare_documents(
        "left.txt", "text/plain", "same\nold\nremove",
        "right.txt", "text/plain", "same\nnew\ninsert", limit=1,
    )
    assert report["change_count"] >= 2
    assert report["returned_changes"] <= 1
    assert report["truncated"] is True
    assert report["live"] is False and report["instructions_executed"] is False
    assert all(change["left_locator"] or change["right_locator"] for change in report["changes"])
    identical = compare_documents(
        "same.txt", "text/plain", "أهلاً", "copy.txt", "text/plain", "أهلاً"
    )
    assert identical["identical"] is True and identical["text_identical"] is True
    long_report = compare_documents(
        "left.txt", "text/plain", "x" * (MAX_COMPARISON_TEXT_CHARS + 1),
        "right.txt", "text/plain", "y", limit=10,
    )
    assert long_report["changes"][0]["left_text_truncated"] is True
    assert len(long_report["changes"][0]["left_text"]) == MAX_COMPARISON_TEXT_CHARS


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
            "retain_extracted_text": True, "retention_seconds": 60, "confirm": True,
        }
        assert client.post("/api/documents/create", json=payload).status_code == 403
        unconfirmed = client.post(
            "/api/documents/create", headers=headers, json={**payload, "confirm": False}
        )
        assert unconfirmed.status_code == 409
        assert client.get("/api/files").json()["items"] == []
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
        unconfirmed_clear = client.post(
            f"/api/files/{file_id}/retention", headers=headers,
            json={"retain_extracted_text": False, "confirm": False},
        )
        assert unconfirmed_clear.status_code == 409
        assert client.get(f"/api/files/{file_id}/retained-text").status_code == 200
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


def test_document_conversion_api_creates_new_inert_file(tmp_path):
    app = create_app(tmp_path / "documents-c2.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "document-c2", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        source = client.post(
            "/api/documents/create",
            headers=headers,
            json={"name": "rows.csv", "content": "name,value\nالتأمين,100", "format": "csv"},
        )
        assert source.status_code == 201, source.text
        source_id = source.json()["item"]["id"]
        payload = {
            "file_id": source_id, "target_format": "json",
            "retain_extracted_text": True, "retention_seconds": 60, "confirm": True,
        }
        assert client.post("/api/documents/convert", json=payload).status_code == 403
        unconfirmed = client.post(
            "/api/documents/convert", headers=headers, json={**payload, "confirm": False}
        )
        assert unconfirmed.status_code == 409
        assert len(client.get("/api/files").json()["items"]) == 1
        converted = client.post("/api/documents/convert", json=payload, headers=headers)
        assert converted.status_code == 201, converted.text
        result = converted.json()
        output_id = result["item"]["id"]
        assert output_id != source_id and result["item"]["format"] == "json"
        assert result["source"]["file_id"] == source_id
        assert result["conversion"]["semantic_preservation"] == "not_assessed"
        assert result["external_action"] is False
        output = client.get(f"/api/files/{output_id}").json()["item"]
        assert "التأمين" in output["content"]
        assert client.get(f"/api/files/{source_id}").json()["item"]["content"] == "name,value\nالتأمين,100"
        assert client.get(f"/api/files/{output_id}/retained-text").status_code == 200
        assert len(client.get("/api/export").json()["files"]) == 2


def test_document_comparison_api_is_bounded_and_owner_scoped(tmp_path):
    app = create_app(tmp_path / "documents-c3.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "document-c3", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        left = client.post(
            "/api/documents/create", headers=headers,
            json={"name": "left.txt", "content": "same\nold"},
        ).json()["item"]
        right = client.post(
            "/api/documents/create", headers=headers,
            json={"name": "right.txt", "content": "same\nnew"},
        ).json()["item"]
        payload = {"left_file_id": left["id"], "right_file_id": right["id"], "limit": 1}
        assert client.post("/api/documents/compare", json=payload).status_code == 403
        compared = client.post("/api/documents/compare", json=payload, headers=headers)
        assert compared.status_code == 200, compared.text
        result = compared.json()
        assert result["left"]["file_id"] == left["id"]
        assert result["right"]["file_id"] == right["id"]
        assert result["change_count"] == 1 and result["returned_changes"] == 1
        assert result["changes"][0]["left_locator"] == "line 2"
        assert result["changes"][0]["right_locator"] == "line 2"
        assert result["external_action"] is False and result["live"] is False
        assert client.post(
            "/api/documents/compare", headers=headers, json={**payload, "limit": 0}
        ).status_code == 422
        assert client.get("/api/audit").json()["verified"] is True
        with TestClient(app) as other:
            other_auth = other.post(
                "/api/auth/signup",
                json={"name": "document-c3-other", "password": "synthetic-password"},
            ).json()
            rejected = other.post(
                "/api/documents/compare",
                headers={"X-Rex-CSRF": other_auth["csrf"]}, json=payload,
            )
            assert rejected.status_code == 404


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
    with pytest.raises(StoreError):
        store.set_file_retention(first["id"], row["id"], False, now=NOW + 2)
    assert store.get_file(first["id"], row["id"])["retain_extracted_text"] is True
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
    with pytest.raises(StoreError):
        store.add_file(
            auth["id"], "large.txt", "text/plain", "x" * 200_001, NOW,
            retention={"retain_extracted_text": True, "retention_seconds": 60},
            confirm_retention=True,
        )
    assert store.list_files(auth["id"]) == []
