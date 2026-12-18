import pytest

from rex.store import ApprovalError, Store, StoreError

NOW = 1_700_000_000.0


def make_user(store: Store, name: str = "synthetic-user"):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_memory_is_scoped_corrected_and_deleted(tmp_path):
    store = Store(tmp_path / "rex.db")
    first = make_user(store, "first-user")
    second = make_user(store, "second-user")

    store.save_memory(first["id"], "اللغة", "العربية", now=NOW + 1)
    store.save_memory(second["id"], "اللغة", "English", now=NOW + 1)
    assert store.list_memories(second["id"])[0]["value"] == "English"

    corrected = store.update_memory(first["id"], "اللغة", "الشامية", "user", 0.8, NOW + 2)
    assert corrected["value"] == "الشامية"
    assert len(store.list_memories(first["id"])) == 1

    assert store.delete_memory(first["id"], "اللغة", NOW + 3)
    assert store.list_memories(first["id"]) == []
    assert len(store.list_memories(second["id"])) == 1
    assert store.verify_audit(first["id"])
    assert store.verify_audit(second["id"])


def test_password_and_session_tokens_are_not_stored_in_cleartext(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    row = store.db.execute("SELECT password FROM users WHERE id=?", (auth["id"],)).fetchone()
    assert "synthetic-password" not in row["password"]
    session = store.session(auth["token"], NOW + 1)
    assert session["user_id"] == auth["id"]
    assert store.db.execute("SELECT token_hash FROM sessions").fetchone()[0] != auth["token"]
    store.drop_session(auth["token"])
    assert store.session(auth["token"], NOW + 1) is None


def test_due_claim_is_single_effect_and_recurring_advances(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    once = store.create_task(auth["id"], "once", NOW - 1, now=NOW)
    recurring = store.create_task(auth["id"], "recurring", NOW - 1, 60, now=NOW)

    claimed = store.claim_due(auth["id"], NOW)
    assert {row["id"] for row in claimed} == {once["id"], recurring["id"]}
    assert store.claim_due(auth["id"], NOW) == []
    assert store.get_task(auth["id"], once["id"])["status"] == "fired"
    assert store.get_task(auth["id"], recurring["id"])["due_at"] > NOW


def test_approval_binding_expiry_and_single_use(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    approval = store.create_approval(auth["id"], "simulate send", {"to": "synthetic"}, NOW)
    store.approve(auth["id"], approval["id"], NOW + 1)

    with pytest.raises(ApprovalError) as changed:
        store.execute_approval(auth["id"], approval["id"], {"to": "changed"}, NOW + 2)
    assert changed.value.code == "payload_changed"

    fresh = store.create_approval(auth["id"], "simulate send", {"to": "synthetic"}, NOW + 3)
    store.approve(auth["id"], fresh["id"], NOW + 4)
    result = store.execute_approval(auth["id"], fresh["id"], {"to": "synthetic"}, NOW + 5)
    assert result["simulation"] is True and result["executed"] is False
    with pytest.raises(ApprovalError) as duplicate:
        store.execute_approval(auth["id"], fresh["id"], {"to": "synthetic"}, NOW + 6)
    assert duplicate.value.code == "invalid_state"

    expired = store.create_approval(auth["id"], "simulate send", {}, NOW + 7)
    store.approve(auth["id"], expired["id"], NOW + 8)
    with pytest.raises(ApprovalError) as expiry:
        store.execute_approval(auth["id"], expired["id"], {}, NOW + 7 + 901)
    assert expiry.value.code == "expired"


def test_v7_file_rows_receive_additive_document_metadata(tmp_path):
    import sqlite3

    path = tmp_path / "old-files.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE users(id TEXT PRIMARY KEY,name TEXT NOT NULL UNIQUE,password TEXT NOT NULL,created_at REAL NOT NULL);
        INSERT INTO users VALUES('old-user','old','not-a-password',1);
        CREATE TABLE files(
            id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,mime TEXT NOT NULL,content TEXT NOT NULL,created_at REAL NOT NULL
        );
        INSERT INTO files VALUES('old-file','old-user','notes.txt','text/plain','أهلاً',1);
        CREATE TABLE file_metadata(
            file_id TEXT PRIMARY KEY,format TEXT NOT NULL DEFAULT 'text',
            content_encoding TEXT NOT NULL DEFAULT 'utf8',size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT,safety_status TEXT NOT NULL DEFAULT 'safe'
        );
        PRAGMA user_version=7;
        """
    )
    connection.close()
    store = Store(path)
    row = store.get_file("old-user", "old-file")
    assert row["format"] == "text" and row["content_encoding"] == "utf8"
    assert row["size_bytes"] == len("أهلاً".encode("utf-8"))
    assert row["overview"] == {} and len(row["sha256"]) == 64


def test_file_storage_byte_limit_is_enforced(tmp_path, monkeypatch):
    import rex.store as store_module

    monkeypatch.setattr(store_module, "MAX_USER_FILE_BYTES", 10)
    store = Store(tmp_path / "limits.db")
    auth = make_user(store, "limited-user")
    store.add_file(auth["id"], "first.txt", "text/plain", "12345", now=NOW)
    with pytest.raises(StoreError, match="storage limit"):
        store.add_file(auth["id"], "second.txt", "text/plain", "123456", now=NOW + 1)
    assert len(store.list_files(auth["id"])) == 1


def test_backup_restore_round_trip_does_not_touch_other_users(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = make_user(source, "source-user")
    source.save_memory(auth["id"], "pref", "value", now=NOW + 1)
    source.create_task(auth["id"], "task", NOW + 100, now=NOW + 1)
    source.create_approval(auth["id"], "simulation", {"x": 1}, NOW + 1)
    backup = source.export_data(auth["id"], NOW + 2)

    target = Store(tmp_path / "target.db")
    target_auth = make_user(target, "target-user")
    other = make_user(target, "other-user")
    target.save_memory(other["id"], "keep", "untouched", now=NOW + 1)
    counts = target.restore_data(target_auth["id"], backup, NOW + 3)

    assert counts == {"memories": 1, "tasks": 1, "approvals": 1, "long_tasks": 0, "notifications": 0, "files": 0, "goals": 0, "conversation_turns": 0, "brief_outbox": 0}
    assert target.list_memories(target_auth["id"])[0]["value"] == "value"
    assert target.list_tasks(target_auth["id"])[0]["title"] == "task"
    assert target.list_approvals(target_auth["id"])[0]["payload"] == {"x": 1}
    assert target.list_memories(other["id"])[0]["value"] == "untouched"
    assert len(source.list_memories(auth["id"])) == 1


def test_audit_detects_tampering(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    store.save_memory(auth["id"], "key", "value", now=NOW + 1)
    assert store.verify_audit(auth["id"])
    with store.lock, store.db:
        store.db.execute("UPDATE audit SET event='forged' WHERE user_id=?", (auth["id"],))
    assert not store.verify_audit(auth["id"])
