import copy
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.personal import build_local_brief
from rex.store import GoalError, Store, StoreError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_goal_crud_is_validated_scoped_and_audited(tmp_path):
    store = Store(tmp_path / "goals.db")
    first = make_user(store, "goal-first")
    second = make_user(store, "goal-second")
    goal = store.create_goal(
        first["id"], "تعلم العربية", "هدف شخصي", NOW + 3600, now=NOW + 1
    )
    other = store.create_goal(second["id"], "هدف آخر", now=NOW + 1)
    assert store.get_goal(second["id"], goal["id"]) is None
    assert store.get_goal(first["id"], other["id"]) is None

    updated = store.update_goal(first["id"], goal["id"], {"progress": 45}, NOW + 2)
    assert updated["progress"] == 45 and updated["status"] == "active"
    completed = store.complete_goal(first["id"], goal["id"], NOW + 3)
    assert completed["status"] == "completed" and completed["progress"] == 100
    assert completed["completed_at"] == NOW + 3
    assert store.get_goal(second["id"], other["id"])["status"] == "active"
    with pytest.raises(GoalError):
        store.update_goal(first["id"], goal["id"], {"progress": 101}, NOW + 4)
    with pytest.raises(GoalError) as cross_user:
        store.update_goal(second["id"], goal["id"], {"title": "not mine"}, NOW + 4)
    assert cross_user.value.code == "not_found"
    assert store.delete_goal(first["id"], goal["id"], NOW + 5) is True
    assert store.get_goal(second["id"], other["id"]) is not None
    assert store.verify_audit(first["id"]) and store.verify_audit(second["id"])


def test_goal_backup_restores_with_new_ids_and_rejects_tampering(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = make_user(source, "goal-source")
    active = source.create_goal(auth["id"], "هدف نشط", target_at=NOW + 100, now=NOW + 1)
    completed = source.create_goal(auth["id"], "هدف مكتمل", now=NOW + 1)
    source.complete_goal(auth["id"], completed["id"], NOW + 2)
    backup = source.export_data(auth["id"], NOW + 3)
    assert {row["title"] for row in backup["goals"]} == {"هدف نشط", "هدف مكتمل"}

    target = Store(tmp_path / "target.db")
    target_auth = make_user(target, "goal-target")
    other = make_user(target, "goal-other")
    keep = target.create_goal(other["id"], "احتفظ بهذا", now=NOW + 1)
    counts = target.restore_data(target_auth["id"], backup, NOW + 4)
    assert counts["goals"] == 2
    restored = target.list_goals(target_auth["id"])
    assert len(restored) == 2 and all(row["id"] != active["id"] for row in restored)
    assert target.get_goal(other["id"], keep["id"])["title"] == "احتفظ بهذا"
    assert target.verify_audit(target_auth["id"])

    tampered = copy.deepcopy(backup)
    completed_backup = next(row for row in tampered["goals"] if row["title"] == "هدف مكتمل")
    completed_backup["progress"] = 50
    with pytest.raises(StoreError):
        target.restore_data(target_auth["id"], tampered, NOW + 5)
    assert len(target.list_goals(target_auth["id"])) == 2


def test_local_brief_combines_only_owned_personal_data(tmp_path):
    store = Store(tmp_path / "brief.db")
    first = make_user(store, "brief-first")
    second = make_user(store, "brief-second")
    store.create_goal(first["id"], "هدف قريب", target_at=NOW + 3600, now=NOW)
    store.create_goal(second["id"], "هدف سري", now=NOW)
    store.create_task(first["id"], "مهمة متأخرة", NOW - 10, now=NOW)
    store.create_task(second["id"], "مهمة سرية", NOW - 10, now=NOW)
    store.claim_due(first["id"], NOW)
    # Keep a separate pending overdue task; the claimed task is already fired.
    store.create_task(first["id"], "مهمة متأخرة جديدة", NOW - 10, now=NOW + 1)
    long_task = store.create_long_task(first["id"], "مشروع طويل", ["أ", "ب"], now=NOW)
    store.start_long_task(first["id"], long_task["id"], NOW + 1)
    store.pause_long_task(first["id"], long_task["id"], NOW + 2)
    store.add_file(first["id"], "ملاحظاتي.txt", "text/plain", "نص محلي", now=NOW)

    brief = build_local_brief(store, first["id"], NOW)
    assert brief["live"] is False and brief["completeness"] == "local_only"
    assert len(brief["sections"]) == 5
    assert any(item["kind"] == "overdue_task" for item in brief["proactive"])
    assert any(item["kind"] == "goal_due" for item in brief["proactive"])
    assert any(item["kind"] == "reminder" for item in brief["proactive"])
    assert any(item["kind"] == "paused_long_task" for item in brief["proactive"])
    serialized = json.dumps(brief, ensure_ascii=False)
    assert "هدف قريب" in serialized and "ملاحظاتي.txt" in serialized
    assert "هدف سري" not in serialized and "مهمة سرية" not in serialized
    assert all(section["live"] is False for section in brief["sections"])


def test_goal_and_proactive_brief_api_with_iso_target(tmp_path):
    app = create_app(tmp_path / "goal-api.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "goal-api", "password": "synthetic-password"}
        ).json()
        csrf = auth["csrf"]

        def write(path, **kwargs):
            kwargs.setdefault("headers", {})["X-Rex-CSRF"] = csrf
            return client.post(path, **kwargs)

        target = datetime.fromtimestamp(NOW + 86400, ZoneInfo("Asia/Damascus")).isoformat()
        created = write("/api/goals", json={"title": "هدف API", "target_at": target})
        assert created.status_code == 201, created.text
        goal = created.json()["item"]
        assert goal["target_at"] == NOW + 86400
        patched = client.patch(
            f"/api/goals/{goal['id']}", headers={"X-Rex-CSRF": csrf}, json={"progress": 40}
        )
        assert patched.status_code == 200 and patched.json()["item"]["progress"] == 40
        brief = write("/api/briefs/proactive")
        assert brief.status_code == 200 and brief.json()["live"] is False
        assert brief.json()["sections"][0]["items"][0]["title"] == "هدف API"
        assert client.get("/api/audit").json()["verified"] is True
        assert write(f"/api/goals/{goal['id']}/complete").status_code == 200
        assert client.delete(
            f"/api/goals/{goal['id']}", headers={"X-Rex-CSRF": csrf}
        ).status_code == 200


def test_syrian_chat_goal_commands_and_local_brief(tmp_path):
    app = create_app(tmp_path / "goal-chat.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "goal-chat", "password": "synthetic-password"}
        ).json()
        csrf = auth["csrf"]

        def chat(text):
            return client.post("/api/chat", headers={"X-Rex-CSRF": csrf}, json={"text": text})

        created = chat("هدفي: تعلم العربية")
        assert created.status_code == 200 and created.json()["goal"]["title"] == "تعلم العربية"
        listed = chat("شو أهدافي")
        assert listed.status_code == 200 and listed.json()["goals"][0]["title"] == "تعلم العربية"
        brief = chat("شو بدك تعمل هلق")
        assert brief.status_code == 200 and brief.json()["brief"]["live"] is False
        completed = chat("أنجز هدف تعلم العربية")
        assert completed.status_code == 200 and completed.json()["goal"]["status"] == "completed"
        deleted = chat("احذف هدف تعلم العربية")
        assert deleted.status_code == 200 and "حذفت" in deleted.json()["text"]
        assert client.get("/api/goals").json()["items"] == []
