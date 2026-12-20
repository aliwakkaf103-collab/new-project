from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from rex.app import create_app
from rex.service import RexService
from rex.store import Store

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_conversation_is_opt_in_bounded_scoped_and_clearable(tmp_path):
    store = Store(tmp_path / "conversation.db")
    first = make_user(store, "conversation-first")
    second = make_user(store, "conversation-second")
    service = RexService(store, clock=lambda: NOW)
    service.chat(first["id"], "تذكر اللغة: العربية")
    assert store.list_conversation(first["id"]) == []

    store.set_conversation_preferences(first["id"], True, 4, now=NOW + 1)
    service.chat(first["id"], "تذكر اللغة: العربية")
    service.chat(first["id"], "لا، English")
    service.chat(first["id"], "هدفي: تعلم العربية")
    assert len(store.list_conversation(first["id"])) == 4
    assert store.list_conversation(second["id"]) == []
    assert store.get_conversation_preferences(second["id"])["enabled"] is False
    assert store.verify_audit(first["id"])

    store.set_conversation_preferences(first["id"], False, 4, now=NOW + 2)
    service.chat(first["id"], "شو بتذكر عني")
    assert len(store.list_conversation(first["id"])) == 4
    assert store.clear_conversation(first["id"], now=NOW + 3) == 4
    assert store.list_conversation(first["id"]) == []
    assert store.get_conversation_preferences(first["id"])["enabled"] is False


def test_syrian_negation_correction_and_ordinal_clarification(tmp_path):
    store = Store(tmp_path / "followup.db")
    auth = make_user(store, "followup")
    service = RexService(store, clock=lambda: NOW)
    store.set_conversation_preferences(auth["id"], True, 20, now=NOW)
    service.chat(auth["id"], "تذكر اللغة: العربية")
    corrected = service.chat(auth["id"], "لا، English")
    assert corrected["followup"] is True
    assert store.list_memories(auth["id"])[0]["value"] == "English"

    service.chat(auth["id"], "هدفي: تعلم العربية")
    service.chat(auth["id"], "هدفي: قراءة القرآن")
    service.chat(auth["id"], "شو أهدافي")
    asked = service.chat(auth["id"], "الثاني")
    assert asked["clarification"] is True
    assert len([row for row in store.list_goals(auth["id"]) if row["status"] == "active"]) == 2
    completed = service.chat(auth["id"], "أنجز الأول")
    assert completed["goal"]["title"] == "تعلم العربية"
    assert store.get_goal(auth["id"], completed["goal"]["id"])["status"] == "completed"

    service.chat(auth["id"], "هدفي: هدف للتصحيح")
    changed = service.chat(auth["id"], "لا، هدف مصحح")
    assert changed["goal"]["title"] == "هدف مصحح"
    service.chat(auth["id"], "ذكّرني بعد ساعتين اشرب مي")
    before = len(store.list_tasks(auth["id"]))
    question = service.chat(auth["id"], "لا، بعد ساعة")
    assert question["clarification"] is True
    assert len(store.list_tasks(auth["id"])) == before


def test_conversation_api_export_clear_and_backup_round_trip(tmp_path):
    app = create_app(tmp_path / "conversation-api.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "conversation-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        assert client.get("/api/conversation").json()["enabled"] is False
        client.post("/api/chat", headers=headers, json={"text": "تذكر اللغة: العربية"})
        assert client.get("/api/conversation").json()["items"] == []
        enabled = client.patch(
            "/api/conversation/preferences", headers=headers,
            json={"enabled": True, "max_turns": 10},
        )
        assert enabled.status_code == 200 and enabled.json()["item"]["enabled"] is True
        client.post("/api/chat", headers=headers, json={"text": "تذكر اللغة: العربية"})
        history = client.get("/api/conversation").json()
        assert len(history["items"]) == 2 and history["items"][0]["role"] == "user"
        exported = client.get("/api/conversation/export").json()
        assert exported["format"] == "rex-conversation-v1" and len(exported["items"]) == 2
        backup = client.get("/api/export").json()
        assert backup["conversation_preferences"]["enabled"] is True
        assert len(backup["conversation_turns"]) == 2

        target_app = create_app(tmp_path / "conversation-target.db", clock=lambda: NOW)
        with TestClient(target_app) as target:
            target_auth = target.post(
                "/api/auth/signup", json={"name": "conversation-target", "password": "synthetic-password"}
            ).json()
            target_headers = {"X-Rex-CSRF": target_auth["csrf"]}
            restored = target.post(
                "/api/restore", headers=target_headers,
                json={"data": backup, "confirm": True},
            )
            assert restored.status_code == 200, restored.text
            assert restored.json()["restored"]["conversation_turns"] == 2
            assert len(target.get("/api/conversation").json()["items"]) == 2
            tampered = dict(backup)
            tampered["conversation_turns"] = [{"role": "system", "content": "bad", "created_at": NOW}]
            rejected = target.post(
                "/api/restore", headers=target_headers,
                json={"data": tampered, "confirm": True},
            )
            assert rejected.status_code == 400
            assert len(target.get("/api/conversation").json()["items"]) == 2
            legacy = dict(backup)
            legacy.pop("conversation_preferences")
            legacy.pop("manifest", None)
            legacy["conversation_turns"] = []
            legacy_restored = target.post(
                "/api/restore", headers=target_headers,
                json={"data": legacy, "confirm": True},
            )
            assert legacy_restored.status_code == 200
            assert target.get("/api/conversation").json()["enabled"] is False
            assert target.get("/api/conversation").json()["items"] == []
        cleared = client.delete("/api/conversation", headers=headers)
        assert cleared.status_code == 200 and cleared.json()["cleared"] == 2
        assert client.get("/api/conversation").json()["items"] == []
