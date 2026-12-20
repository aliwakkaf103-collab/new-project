import json

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.security import (
    AUTH_RATE_LIMIT,
    MAX_AUTH_RATE_ENTRIES,
    AccountError,
    auth_rate_key,
)
from rex.store import Store

NOW = 1_800_000_000.0


def test_auth_rate_limit_is_hashed_persistent_and_expires(tmp_path):
    path = tmp_path / "auth-rate.db"
    store = Store(path)
    key = auth_rate_key("testclient", " synthetic-user ")
    assert len(key) == 64
    assert "synthetic-user" not in key
    assert key == auth_rate_key("testclient", "synthetic-user")
    assert key != auth_rate_key("other-host", "synthetic-user")
    assert key != auth_rate_key("testclient", "another-user")
    for _ in range(AUTH_RATE_LIMIT):
        store.record_auth_failure(key, NOW)
    assert store.auth_rate_retry_after(key, NOW) == 900
    assert store.auth_rate_retry_after(key, NOW + 100) == 800
    store.close()
    reopened = Store(path)
    assert reopened.auth_rate_retry_after(key, NOW + 100) == 800
    assert reopened.auth_rate_retry_after(key, NOW + 901) is None
    reopened.reset_auth_rate_limit(key)
    assert reopened.auth_rate_retry_after(key, NOW + 100) is None
    row = reopened.db.execute("SELECT key_hash FROM auth_rate_limits").fetchone()
    assert row is None or "synthetic-user" not in row["key_hash"]
    reopened.close()


def test_auth_rate_limit_prunes_expired_and_overflow_rows(tmp_path):
    store = Store(tmp_path / "auth-rate-bound.db")
    keys = [auth_rate_key("testclient", f"bound-user-{index}") for index in range(3)]
    store.record_auth_failure(keys[0], NOW, max_entries=2)
    store.record_auth_failure(keys[1], NOW + 1, max_entries=2)
    store.record_auth_failure(keys[2], NOW + 2, max_entries=2)
    rows = store.db.execute(
        "SELECT key_hash FROM auth_rate_limits ORDER BY key_hash"
    ).fetchall()
    assert len(rows) == 2
    assert keys[0] not in {row["key_hash"] for row in rows}
    assert store.prune_auth_rate_limits(NOW + 902, max_entries=2) == 2
    assert store.db.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0] == 0
    with pytest.raises(ValueError):
        store.prune_auth_rate_limits(NOW, max_entries=0)
    assert MAX_AUTH_RATE_ENTRIES >= 2
    store.close()


def test_auth_rate_limit_cap_protects_current_attempt(tmp_path):
    store = Store(tmp_path / "auth-rate-current.db")
    keys = [auth_rate_key("testclient", f"current-user-{index}") for index in range(3)]
    for key in keys:
        store.record_auth_failure(key, NOW, max_entries=2)
    rows = store.db.execute("SELECT key_hash FROM auth_rate_limits").fetchall()
    assert len(rows) == 2
    assert keys[-1] in {row["key_hash"] for row in rows}
    store.close()


def test_signup_and_login_share_rate_limit_without_storing_credentials(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        payload = {"name": "shared-window", "password": "synthetic-password"}
        assert client.post("/api/auth/signup", json=payload).status_code == 200
        for _ in range(AUTH_RATE_LIMIT):
            duplicate = client.post("/api/auth/signup", json=payload)
            assert duplicate.status_code == 400
        blocked = client.post(
            "/api/auth/login", json={"name": payload["name"], "password": payload["password"]}
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0
        store = app.state.store
        rows = store.db.execute("SELECT * FROM auth_rate_limits").fetchall()
        # Pair, account and host caps each keep one hashed row.
        assert len(rows) == 3
        for row in rows:
            assert payload["name"] not in row["key_hash"]
            assert payload["password"] not in row["key_hash"]


def test_login_rate_limit_returns_retry_after_and_expires(tmp_path):
    clock = [NOW]
    app = create_app(tmp_path, clock=lambda: clock[0])
    with TestClient(app) as client:
        signup = client.post(
            "/api/auth/signup", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert signup.status_code == 200
        for _ in range(AUTH_RATE_LIMIT):
            response = client.post(
                "/api/auth/login", json={"name": "rate-user", "password": "wrong-password"}
            )
            assert response.status_code == 401
        blocked = client.post(
            "/api/auth/login", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0
        clock[0] += 901
        allowed = client.post(
            "/api/auth/login", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert allowed.status_code == 200


def test_successful_login_resets_only_its_attempt_window(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.post(
            "/api/auth/signup", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200
        for _ in range(4):
            assert client.post(
                "/api/auth/login", json={"name": "reset-user", "password": "wrong-password"}
            ).status_code == 401
        assert client.post(
            "/api/auth/login", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200
        for _ in range(4):
            assert client.post(
                "/api/auth/login", json={"name": "reset-user", "password": "wrong-password"}
            ).status_code == 401
        assert client.post(
            "/api/auth/login", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200


def test_security_headers_csrf_and_no_cross_origin_cors(tmp_path):
    # Use an explicit app so this test remains independent of other API fixtures.
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "headers-user", "password": "synthetic-password"}
        ).json()
        response = client.get(
            "/api/me", headers={"Origin": "https://example.invalid"}
        )
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in response.headers
        mutation = client.post(
            "/api/memories",
            json={"key": "k", "value": "v"},
            headers={"Origin": "https://example.invalid"},
        )
        assert mutation.status_code == 403
        assert auth["csrf"]


def populate_account(store: Store, auth: dict):
    user_id = auth["id"]
    store.save_memory(user_id, "language", "العربية", now=NOW + 1, consent=True)
    task = store.create_task(user_id, "تذكير", NOW - 1, now=NOW + 1)
    store.deliver_due(user_id, now=NOW + 2)
    store.create_goal(user_id, "هدف", now=NOW + 2)
    store.create_approval(user_id, "local simulation", {"synthetic": True}, NOW + 2)
    store.create_long_task(user_id, "long", ["step"], now=NOW + 2)
    store.add_file(user_id, "note.txt", "text/plain", "أهلاً", now=NOW + 2)
    store.create_person(user_id, "علي", ["علاء"], now=NOW + 2)
    store.set_personal_preference(
        user_id, "تفضيل", "لغة", "العربية", consent=True, now=NOW + 2
    )
    store.create_promise(user_id, "تذكير", "سأتصل", consent=True, now=NOW + 2)
    store.set_conversation_preferences(user_id, True, now=NOW + 2)
    store.append_conversation_turn(user_id, "user", "مرحبا", now=NOW + 2)
    store.set_brief_schedule(user_id, True, next_at=NOW + 100, now=NOW + 2)
    store.preview_import(
        user_id,
        json.dumps({"memories": [{"key": "imported", "value": "نص", "consent": True}]}, ensure_ascii=False),
        now=NOW + 2,
    )
    assert store.get_task(user_id, task["id"]) is not None


def assert_no_owner_rows(store: Store, user_id: str):
    tables = store.db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    for table in tables:
        name = table["name"]
        quoted = name.replace('"', '""')
        columns = {row["name"] for row in store.db.execute(f'PRAGMA table_info("{quoted}")')}
        if "user_id" in columns:
            count = store.db.execute(
                f'SELECT COUNT(*) FROM "{quoted}" WHERE user_id=?', (user_id,)
            ).fetchone()[0]
            assert count == 0, name


def test_account_deletion_previews_and_removes_all_derived_rows(tmp_path):
    store = Store(tmp_path / "delete-account.db")
    first = store.create_user("delete-first", "synthetic-password", now=NOW)
    second = store.create_user("delete-second", "synthetic-password", now=NOW)
    populate_account(store, first)
    store.save_memory(second["id"], "private", "خاص", now=NOW + 1)
    store.create_person(second["id"], "شخص", [], now=NOW + 1)
    preview = store.preview_account_deletion(first["id"])
    assert preview["confirmation_required"] is True
    assert preview["external_action"] is False
    assert preview["total_rows"] > 10
    assert {"memories", "tasks", "files", "person_registry", "personal_promises", "import_batches"} <= set(preview["tables"])
    # file_metadata has no user_id; its cascade must be checked separately.
    assert store.db.execute("SELECT COUNT(*) FROM file_metadata").fetchone()[0] == 1
    with pytest.raises(AccountError, match="confirmed"):
        store.delete_user(first["id"], NOW + 3)
    result = store.delete_user(first["id"], NOW + 3, confirm=True)
    assert result["deleted"] is True
    assert result["remaining_rows"] == 0
    assert store.user(first["id"]) is None
    assert store.db.execute("SELECT COUNT(*) FROM file_metadata").fetchone()[0] == 0
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert_no_owner_rows(store, first["id"])
    assert store.user(second["id"]) is not None
    assert store.list_memories(second["id"])[0]["value"] == "خاص"
    assert len(store.list_people(second["id"])) == 1


def test_account_deletion_covers_goal_and_long_task_history(tmp_path):
    store = Store(tmp_path / "delete-history.db")
    first = store.create_user("history-first", "synthetic-password", now=NOW)
    second = store.create_user("history-second", "synthetic-password", now=NOW)
    for user in (first, second):
        goal = store.create_goal(user["id"], "هدف", now=NOW + 1)
        store.create_long_task(user["id"], "شغل طويل", ["خطوة"], now=NOW + 1)
        with store.lock, store.db:
            store.db.execute(
                "INSERT INTO goal_history(user_id,goal_id,action,created_at) VALUES(?,?,?,?)",
                (user["id"], goal["id"], "updated", NOW + 2),
            )
    preview = store.preview_account_deletion(first["id"])
    assert preview["tables"]["goal_history"] >= 1
    assert preview["tables"]["long_task_history"] >= 1
    result = store.delete_user(first["id"], NOW + 3, confirm=True)
    assert result["remaining_rows"] == 0
    for table in ("goal_history", "long_task_history"):
        rows = store.db.execute(
            f"SELECT user_id FROM {table}"
        ).fetchall()
        assert rows and {row["user_id"] for row in rows} == {second["id"]}
    assert store.preview_account_deletion(second["id"])["tables"]["goal_history"] >= 1


def test_account_deletion_api_requires_confirmation_and_clears_session(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "delete-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        assert client.post(
            "/api/memories", json={"key": "k", "value": "v"}, headers=headers
        ).status_code == 201
        preview = client.get("/api/account/deletion-preview")
        assert preview.status_code == 200
        assert preview.json()["total_rows"] > 0
        blocked = client.delete("/api/account", headers=headers)
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "confirmation_required"
        deleted = client.delete("/api/account?confirm=true", headers=headers)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["remaining_rows"] == 0
        assert deleted.json()["external_action"] is False
        assert client.get("/api/me").status_code == 401
