"""Local-only encrypted-backup failure drills with synthetic data.

Every drill uses an in-memory SQLCipher store or a pytest temporary directory.
No credential lookup, provider request, network synchronization, or real user
record is involved.
"""

from __future__ import annotations

import base64
import copy
import importlib.util
import json

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.storage_crypto import (
    ENCRYPTED_BACKUP_FORMAT,
    decrypt_backup,
    encrypt_backup,
)
from rex.store import Store, StoreError

NOW = 1_800_000_000.0
TEST_KEY = bytes(range(32))
OTHER_KEY = bytes(reversed(range(32)))
PASSWORD = "synthetic-password"
requires_sqlcipher = pytest.mark.skipif(
    importlib.util.find_spec("sqlcipher3") is None,
    reason="SQLCipher native module is not installed",
)


@pytest.fixture
def encrypted_store():
    store = Store(":memory:", storage_key=TEST_KEY)
    auth = store.create_user("synthetic-backup-owner", PASSWORD, now=NOW)
    store.save_memory(
        auth["id"], "private", "synthetic-original-value", now=NOW + 1
    )
    yield store, auth
    store.close()


def memory_values(store: Store, user_id: str) -> list[str]:
    return [item["value"] for item in store.list_memories(user_id)]


@requires_sqlcipher
def test_bd_01_envelope_authenticates_without_exposing_synthetic_plaintext(encrypted_store):
    store, auth = encrypted_store
    envelope = store.export_encrypted_data(auth["id"], NOW + 2)
    serialized = json.dumps(envelope)
    assert envelope["format"] == ENCRYPTED_BACKUP_FORMAT
    assert set(envelope) == {"format", "version", "algorithm", "nonce", "ciphertext"}
    assert "synthetic-original-value" not in serialized
    assert TEST_KEY.hex() not in serialized
    assert decrypt_backup(envelope, TEST_KEY)["format"] == "rex-v1-backup"


@requires_sqlcipher
def test_bd_02_tampered_and_malformed_envelopes_fail_without_mutation(encrypted_store):
    store, auth = encrypted_store
    envelope = store.export_encrypted_data(auth["id"], NOW + 2)
    raw = bytearray(base64.b64decode(envelope["ciphertext"]))
    raw[-1] ^= 1
    cases = []

    changed = copy.deepcopy(envelope)
    changed["ciphertext"] = base64.b64encode(raw).decode("ascii")
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["nonce"] = base64.b64encode(bytes(11)).decode("ascii")
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["algorithm"] = "AES-128-GCM"
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["version"] = True
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["unexpected"] = "synthetic-extra-field"
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["nonce"] = "not-valid-base64!"
    cases.append(changed)
    changed = copy.deepcopy(envelope)
    changed["ciphertext"] = ""
    cases.append(changed)

    for candidate in cases:
        with pytest.raises(StoreError):
            store.restore_encrypted_data(auth["id"], candidate, NOW + 3)
        assert memory_values(store, auth["id"]) == ["synthetic-original-value"]


@requires_sqlcipher
def test_bd_03_wrong_key_fails_closed_without_touching_target_state(encrypted_store):
    store, auth = encrypted_store
    envelope = store.export_encrypted_data(auth["id"], NOW + 2)
    other = Store(":memory:", storage_key=OTHER_KEY)
    try:
        other_auth = other.create_user("synthetic-other-owner", PASSWORD, now=NOW)
        other.save_memory(
            other_auth["id"], "private", "synthetic-other-value", now=NOW + 1
        )
        with pytest.raises(StoreError):
            other.restore_encrypted_data(other_auth["id"], envelope, NOW + 3)
        assert memory_values(other, other_auth["id"]) == ["synthetic-other-value"]
    finally:
        other.close()
    assert memory_values(store, auth["id"]) == ["synthetic-original-value"]


@requires_sqlcipher
def test_bd_04_authenticated_but_invalid_plaintext_is_rejected_before_mutation(encrypted_store):
    store, auth = encrypted_store
    plaintext = store.export_data(auth["id"], NOW + 2)
    plaintext["memories"] = [
        {
            **plaintext["memories"][0],
            "key": "replacement",
            "value": "synthetic-must-not-be-restored",
        }
    ]
    # The envelope authenticates, but the decrypted domain backup is invalid.
    # Validation must finish before the restore transaction deletes old rows.
    plaintext["goals"] = [{"title": "incomplete synthetic goal"}]
    plaintext.pop("manifest", None)
    envelope = encrypt_backup(plaintext, TEST_KEY)
    with pytest.raises(StoreError):
        store.restore_encrypted_data(auth["id"], envelope, NOW + 3)
    assert memory_values(store, auth["id"]) == ["synthetic-original-value"]


@requires_sqlcipher
def test_bd_05_restore_requires_confirmation_and_csrf_before_decryption():
    app = create_app(":memory:", storage_key=TEST_KEY, clock=lambda: NOW)
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/signup",
            json={"name": "synthetic-restore-api", "password": PASSWORD},
        )
        assert response.status_code == 200
        auth = response.json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        assert client.post(
            "/api/memories",
            headers=headers,
            json={"key": "private", "value": "synthetic-api-original"},
        ).status_code == 201
        envelope = client.get("/api/export").json()
        assert client.delete("/api/memories/private", headers=headers).status_code == 200

        for request_headers, confirmation, expected in (
            (headers, False, 400),
            ({}, True, 403),
            ({"X-Rex-CSRF": "synthetic-wrong"}, True, 403),
        ):
            rejected = client.post(
                "/api/restore",
                headers=request_headers,
                json={"data": envelope, "confirm": confirmation},
            )
            assert rejected.status_code == expected, rejected.text
            assert client.get("/api/memories").json()["items"] == []

        restored = client.post(
            "/api/restore",
            headers=headers,
            json={"data": envelope, "confirm": True},
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["live"] is False
        assert client.get("/api/memories").json()["items"][0]["value"] == (
            "synthetic-api-original"
        )


@requires_sqlcipher
def test_bd_06_restore_is_portable_but_cannot_target_another_owner(encrypted_store):
    store, first = encrypted_store
    second = store.create_user("synthetic-backup-owner-b", PASSWORD, now=NOW)
    store.save_memory(second["id"], "private", "synthetic-second-value", now=NOW + 1)
    envelope = store.export_encrypted_data(first["id"], NOW + 2)

    # Import intentionally replaces only the authenticated target's rows.  The
    # source owner's rows remain untouched; no user id is accepted from the envelope.
    store.restore_encrypted_data(second["id"], envelope, NOW + 3)
    assert memory_values(store, first["id"]) == ["synthetic-original-value"]
    assert memory_values(store, second["id"]) == ["synthetic-original-value"]
    assert store.db.execute(
        "SELECT COUNT(*) FROM memories WHERE user_id=?", (first["id"],)
    ).fetchone()[0] == 1


@requires_sqlcipher
def test_bd_07_write_stage_fault_rolls_back_the_entire_restore(
    encrypted_store, monkeypatch
):
    store, auth = encrypted_store
    store.add_file(
        auth["id"],
        "synthetic-note.txt",
        "text/plain",
        "synthetic-file-content",
        now=NOW + 2,
        retention={
            "retain_extracted_text": True,
            "retained_text": {"segments": [{"text": "synthetic retained text"}]},
            "retention_expires_at": NOW + 10_000,
        },
        confirm_retention=True,
    )
    plaintext = store.export_data(auth["id"], NOW + 3)
    plaintext["memories"] = [
        {
            **plaintext["memories"][0],
            "key": "replacement",
            "value": "synthetic-must-roll-back",
        }
    ]
    plaintext.pop("manifest", None)
    envelope = encrypt_backup(plaintext, TEST_KEY)

    def fail_local_extraction(*_args, **_kwargs):
        raise RuntimeError("synthetic local extraction failure")

    monkeypatch.setattr("rex.documents.extract_document", fail_local_extraction)
    with pytest.raises(StoreError, match="could not restore retained document text"):
        store.restore_encrypted_data(auth["id"], envelope, NOW + 4)

    # The restore deleted and reinserted rows before this fault.  The transaction
    # must restore the original owner state, including the source file.
    assert memory_values(store, auth["id"]) == ["synthetic-original-value"]
    files = store.list_files(auth["id"], now=NOW + 4)
    assert len(files) == 1
    restored_file = store.get_file(auth["id"], files[0]["id"], now=NOW + 4)
    assert restored_file["content"] == "synthetic-file-content"


@requires_sqlcipher
def test_bd_08_sqlcipher_wrong_or_missing_key_never_falls_back_to_plaintext(tmp_path):
    path = tmp_path / "synthetic-encrypted.db"
    store = Store(path, storage_key=TEST_KEY)
    auth = store.create_user("synthetic-sqlcipher-owner", PASSWORD, now=NOW)
    store.save_memory(
        auth["id"], "private", "synthetic-sqlcipher-value", now=NOW + 1
    )
    store.close()
    original_bytes = path.read_bytes()
    assert not original_bytes.startswith(b"SQLite format 3\x00")
    assert b"synthetic-sqlcipher-value" not in original_bytes

    with pytest.raises(StoreError):
        Store(path, storage_key=OTHER_KEY)
    with pytest.raises(StoreError):
        Store(path)
    assert path.read_bytes() == original_bytes
