import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.store import LongTaskError, Store

NOW = 1_700_000_000.0


def make_user(store: Store, name: str = "long-user"):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_pause_resume_restart_recovery_and_single_effect(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    task = store.create_long_task(auth["id"], "تقرير تجريبي", ["أول", "ثانٍ"], NOW)
    store.start_long_task(auth["id"], task["id"], NOW + 1)
    assert store.pause_long_task(auth["id"], task["id"], NOW + 2)["status"] == "paused"
    assert store.start_long_task(auth["id"], task["id"], NOW + 3)["status"] == "running"
    first = store.advance_long_task(auth["id"], task["id"], NOW + 4)
    assert first["applied"] is True and first["task"]["current_step"] == 1

    assert store.recover_interrupted(NOW + 5) == 1
    assert store.get_long_task(auth["id"], task["id"])["status"] == "interrupted"
    store.start_long_task(auth["id"], task["id"], NOW + 6)
    second = store.advance_long_task(auth["id"], task["id"], NOW + 7)
    assert second["task"]["status"] == "completed"
    assert second["task"]["progress"] == 1.0
    with pytest.raises(LongTaskError):
        store.advance_long_task(auth["id"], task["id"], NOW + 8)
    assert store.db.execute("SELECT count(*) FROM long_task_effects").fetchone()[0] == 2
    assert store.verify_audit(auth["id"])


def test_existing_effect_is_recovered_without_duplicate(tmp_path):
    store = Store(tmp_path / "rex.db")
    auth = make_user(store)
    task = store.create_long_task(auth["id"], "idempotency", ["one", "two"], NOW)
    store.start_long_task(auth["id"], task["id"], NOW + 1)
    with store.lock, store.db:
        store.db.execute(
            "INSERT INTO long_task_effects(task_id,step_index,effect_id,created_at) VALUES(?,?,?,?)",
            (task["id"], 0, f"{task['id']}:0", NOW + 1),
        )
    result = store.advance_long_task(auth["id"], task["id"], NOW + 2)
    assert result["applied"] is False
    assert result["task"]["current_step"] == 1
    assert store.db.execute("SELECT count(*) FROM long_task_effects").fetchone()[0] == 1


def test_long_task_backup_restores_progress_and_effect_ledger(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = make_user(source, "source-long")
    task = source.create_long_task(auth["id"], "backup task", ["one", "two"], NOW)
    source.start_long_task(auth["id"], task["id"], NOW + 1)
    source.advance_long_task(auth["id"], task["id"], NOW + 2)
    backup = source.export_data(auth["id"], NOW + 3)
    assert backup["long_tasks"][0]["effects"] == [0]

    target = Store(tmp_path / "target.db")
    target_auth = make_user(target, "target-long")
    counts = target.restore_data(target_auth["id"], backup, NOW + 4)
    assert counts["long_tasks"] == 1
    restored = target.list_long_tasks(target_auth["id"])[0]
    assert restored["current_step"] == 1 and restored["status"] == "running"
    target.recover_interrupted(NOW + 5)
    target.start_long_task(target_auth["id"], restored["id"], NOW + 6)
    result = target.advance_long_task(target_auth["id"], restored["id"], NOW + 7)
    assert result["step_index"] == 1 and result["applied"] is True
    assert target.db.execute("SELECT count(*) FROM long_task_effects").fetchone()[0] == 2


def test_long_tasks_are_user_scoped(tmp_path):
    store = Store(tmp_path / "rex.db")
    first = make_user(store, "long-one")
    second = make_user(store, "long-two")
    task = store.create_long_task(first["id"], "private", ["step"], NOW)
    assert store.get_long_task(second["id"], task["id"]) is None
    with pytest.raises(LongTaskError) as error:
        store.advance_long_task(second["id"], task["id"], NOW + 1)
    assert error.value.code == "not_found"


def test_fastapi_startup_recovers_running_long_task(tmp_path):
    store = Store(tmp_path / "restart.db")
    app = create_app(store=store, clock=lambda: NOW)
    credentials = {"name": "restart-user", "password": "synthetic-password"}
    with TestClient(app) as client:
        signup = client.post("/api/auth/signup", json=credentials)
        csrf = signup.json()["csrf"]
        headers = {"X-Rex-CSRF": csrf}
        created = client.post(
            "/api/long-tasks",
            json={"title": "restart task", "steps": ["one", "two"]},
            headers=headers,
        )
        task_id = created.json()["item"]["id"]
        assert client.post(f"/api/long-tasks/{task_id}/start", headers=headers).status_code == 200

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json=credentials)
        assert login.status_code == 200
        tasks = client.get("/api/long-tasks").json()["items"]
        assert tasks[0]["status"] == "interrupted"
