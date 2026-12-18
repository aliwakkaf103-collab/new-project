import base64
import copy
import importlib.util
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.storage_crypto import (
    ENCRYPTED_BACKUP_FORMAT,
    StorageError,
    database_kind,
    decrypt_backup,
    encrypt_backup,
    migrate_plaintext_database,
    parse_storage_key,
)
from rex.store import Store, StoreError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()
TEST_KEY = bytes(range(32))
OTHER_KEY = bytes(reversed(range(32)))
requires_sqlcipher = pytest.mark.skipif(
    importlib.util.find_spec("sqlcipher3") is None,
    reason="SQLCipher native module is not installed",
)


def test_key_parsing_and_authenticated_backup_round_trip():
    assert parse_storage_key(TEST_KEY.hex()) == TEST_KEY
    encoded = base64.urlsafe_b64encode(TEST_KEY).decode("ascii")
    assert parse_storage_key(encoded) == TEST_KEY
    with pytest.raises(StorageError):
        parse_storage_key("not-a-32-byte-key")

    backup = {"format": "rex-v1-backup", "value": "synthetic-private-value"}
    envelope = encrypt_backup(backup, TEST_KEY)
    assert envelope["format"] == ENCRYPTED_BACKUP_FORMAT
    assert "synthetic-private-value" not in json.dumps(envelope)
    assert decrypt_backup(envelope, TEST_KEY) == backup

    tampered = copy.deepcopy(envelope)
    raw = bytearray(base64.b64decode(tampered["ciphertext"]))
    raw[-1] ^= 1
    tampered["ciphertext"] = base64.b64encode(raw).decode("ascii")
    with pytest.raises(StorageError):
        decrypt_backup(tampered, TEST_KEY)
    with pytest.raises(StorageError):
        decrypt_backup(envelope, OTHER_KEY)
    with pytest.raises(StorageError):
        encrypt_backup(backup, None)


@requires_sqlcipher
def test_sqlcipher_database_round_trip_and_key_fail_closed(tmp_path):
    path = tmp_path / "encrypted.db"
    store = Store(path, storage_key=TEST_KEY)
    auth = store.create_user("encrypted-user", "synthetic-password", now=NOW)
    store.save_memory(auth["id"], "private", "synthetic-private-value", now=NOW + 1)
    store.close()

    assert database_kind(path) == "encrypted"
    assert not path.read_bytes().startswith(b"SQLite format 3\x00")
    assert b"synthetic-private-value" not in path.read_bytes()

    reopened = Store(path, storage_key=TEST_KEY)
    assert reopened.list_memories(auth["id"])[0]["value"] == "synthetic-private-value"
    reopened.close()
    with pytest.raises(StoreError):
        Store(path, storage_key=OTHER_KEY)
    with pytest.raises(StoreError):
        Store(path)


@requires_sqlcipher
def test_plaintext_database_requires_offline_migration(tmp_path):
    path = tmp_path / "plain.db"
    store = Store(path)
    auth = store.create_user("migration-user", "synthetic-password", now=NOW)
    store.save_memory(auth["id"], "private", "synthetic-migration-value", now=NOW + 1)
    store.close()

    with pytest.raises(StoreError):
        Store(path, storage_key=TEST_KEY)
    plaintext_check = Store(path)
    assert plaintext_check.list_memories(auth["id"])[0]["value"] == "synthetic-migration-value"
    plaintext_check.close()

    migrate_plaintext_database(path, TEST_KEY)
    assert database_kind(path) == "encrypted"
    migrated = Store(path, storage_key=TEST_KEY)
    assert migrated.list_memories(auth["id"])[0]["value"] == "synthetic-migration-value"
    assert migrated.db.execute("PRAGMA user_version").fetchone()[0] == 7
    migrated.close()
    assert b"synthetic-migration-value" not in path.read_bytes()


@requires_sqlcipher
def test_encrypted_store_backup_rejects_tampering(tmp_path):
    store = Store(tmp_path / "backup.db", storage_key=TEST_KEY)
    auth = store.create_user("backup-user", "synthetic-password", now=NOW)
    store.save_memory(auth["id"], "pref", "synthetic-backup-value", now=NOW + 1)
    envelope = store.export_encrypted_data(auth["id"], NOW + 2)
    assert envelope["format"] == ENCRYPTED_BACKUP_FORMAT
    assert "synthetic-backup-value" not in json.dumps(envelope)

    store.delete_memory(auth["id"], "pref", now=NOW + 3)
    store.restore_encrypted_data(auth["id"], envelope, NOW + 4)
    assert store.list_memories(auth["id"])[0]["value"] == "synthetic-backup-value"

    tampered = copy.deepcopy(envelope)
    tampered["nonce"] = base64.b64encode(bytes(12)).decode("ascii")
    with pytest.raises(StoreError):
        store.restore_encrypted_data(auth["id"], tampered, NOW + 5)
    assert len(store.list_memories(auth["id"])) == 1
    store.close()


@requires_sqlcipher
def test_encrypted_api_export_restore_and_csrf(monkeypatch):
    monkeypatch.setenv("REX_STORAGE_KEY", TEST_KEY.hex())
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/signup",
            json={"name": "encrypted-api", "password": "synthetic-password"},
        )
        assert response.status_code == 200
        assert response.json()["backup_encrypted"] is True
        headers = {"X-Rex-CSRF": response.json()["csrf"]}
        assert client.get("/api/health").json()["storage"] == "sqlcipher"
        saved = client.post(
            "/api/memories",
            headers=headers,
            json={"key": "pref", "value": "synthetic-api-value"},
        )
        assert saved.status_code == 201

        exported = client.get("/api/export")
        assert exported.status_code == 200
        envelope = exported.json()
        assert envelope["format"] == ENCRYPTED_BACKUP_FORMAT
        assert "synthetic-api-value" not in json.dumps(envelope)
        assert client.get("/api/export/encrypted").status_code == 200

        assert client.delete("/api/memories/pref", headers=headers).status_code == 200
        rejected = client.post(
            "/api/restore",
            headers=headers,
            json={"data": envelope, "confirm": False},
        )
        assert rejected.status_code == 400
        restored = client.post(
            "/api/restore",
            headers=headers,
            json={"data": envelope, "confirm": True},
        )
        assert restored.status_code == 200
        assert client.get("/api/memories").json()["items"][0]["value"] == "synthetic-api-value"

        tampered = copy.deepcopy(envelope)
        tampered["algorithm"] = "AES-128-GCM"
        invalid = client.post(
            "/api/restore",
            headers=headers,
            json={"data": tampered, "confirm": True},
        )
        assert invalid.status_code == 400
        assert len(client.get("/api/memories").json()["items"]) == 1
