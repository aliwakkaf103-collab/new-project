from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from rex.app import create_app
from rex.service import RexService
from rex.store import Store

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def enable(store: Store, user_id: str):
    store.set_conversation_preferences(user_id, True, 20, now=NOW)


def test_d2_negated_commands_are_noops_with_and_without_history(tmp_path):
    store = Store(tmp_path / "negation.db")
    auth = make_user(store, "negation")
    goal = store.create_goal(auth["id"], "حفظ الهدف", now=NOW)
    store.save_memory(auth["id"], "اللغة", "العربية", now=NOW)
    service = RexService(store, clock=lambda: NOW)
    commands = [
        "لا تحذف الهدف", "لا تنجز الهدف", "لا تحفظ اللغة",
        "don't delete it", "do not edit the memory", "لا، English",
    ]
    for command in commands:
        result = service.chat(auth["id"], command)
        assert result["live"] is False
        if command == "لا، English":
            assert result["clarification"] is True
        else:
            assert result["changed"] is False and result["negated_action"]
        assert store.get_goal(auth["id"], goal["id"])["status"] == "active"
        assert store.list_memories(auth["id"])[0]["value"] == "العربية"

    enable(store, auth["id"])
    for command in commands[:-1]:
        result = service.chat(auth["id"], command)
        assert result.get("changed") is False
    assert store.get_goal(auth["id"], goal["id"])["status"] == "active"
    assert len(store.list_memories(auth["id"])) == 1

    # Negation inside a fact is content, not a command to remove it.
    saved = service.chat(auth["id"], "تذكر Note: لا يحضر")
    assert saved["memory"]["value"] == "لا يحضر"


def test_d2_unique_pronouns_and_correction_keep_original_value(tmp_path):
    store = Store(tmp_path / "pronouns.db")
    auth = make_user(store, "pronouns")
    enable(store, auth["id"])
    service = RexService(store, clock=lambda: NOW)
    service.chat(auth["id"], "تذكر اللغة: العربية")
    service.chat(auth["id"], "شو بتذكر عني")
    corrected = service.chat(auth["id"], "صححها: English")
    assert corrected["followup"] is True
    assert corrected["memory"]["value"] == "English"
    assert store.list_memories(auth["id"])[0]["value"] == "English"

    service.chat(auth["id"], "هدفي: تعلم العربية")
    completed = service.chat(auth["id"], "أنجزها")
    assert completed["goal"]["status"] == "completed"

    service.chat(auth["id"], "ذكّرني بعد ساعتين اشرب مي")
    service.chat(auth["id"], "شو مهامي")
    task_done = service.chat(auth["id"], "complete it")
    assert task_done["task"]["status"] == "done"


def test_d2_multiple_candidates_require_choice_and_carry_context(tmp_path):
    store = Store(tmp_path / "ambiguity.db")
    auth = make_user(store, "ambiguity")
    enable(store, auth["id"])
    service = RexService(store, clock=lambda: NOW)
    service.chat(auth["id"], "تذكر اللغة: English")
    service.chat(auth["id"], "تذكر المدينة: دمشق")
    service.chat(auth["id"], "شو بتذكر عني")

    ambiguous = service.chat(auth["id"], "احذف")
    assert ambiguous["clarification"] is True
    assert ambiguous["ambiguity"]["reason"] == "multiple_candidates"
    assert ambiguous["ambiguity"]["candidate_count"] == 2
    assert len(store.list_memories(auth["id"])) == 2

    asked = service.chat(auth["id"], "الأول")
    assert asked["clarification"] is True
    assert asked["ambiguity"]["reason"] == "action_required"
    deleted = service.chat(auth["id"], "احذف الأول")
    assert deleted["followup"] is True
    assert [row["memory_key"] for row in store.list_memories(auth["id"])] == ["المدينة"]


def test_d2_direct_ambiguity_is_structured_and_selectable(tmp_path):
    store = Store(tmp_path / "direct-ambiguity.db")
    auth = make_user(store, "direct-ambiguity")
    enable(store, auth["id"])
    service = RexService(store, clock=lambda: NOW)
    service.chat(auth["id"], "هدفي: تعلم العربية")
    service.chat(auth["id"], "هدفي: تعلم الفرنسية")
    ambiguous = service.chat(auth["id"], "أنجز الهدف تعلم")
    assert ambiguous["clarification"] is True
    assert ambiguous["ambiguity"]["reason"] == "multiple_candidates"
    assert all(row["status"] == "active" for row in store.list_goals(auth["id"]))
    completed = service.chat(auth["id"], "أنجز الأول")
    assert completed["goal"]["status"] == "completed"
    assert len([row for row in store.list_goals(auth["id"]) if row["status"] == "active"]) == 1


def test_d2_stale_and_cross_owner_context_never_mutate(tmp_path):
    store = Store(tmp_path / "stale-context.db")
    first = make_user(store, "stale-first")
    second = make_user(store, "stale-second")
    enable(store, first["id"])
    enable(store, second["id"])
    service = RexService(store, clock=lambda: NOW)
    saved = service.chat(first["id"], "تذكر خاص: Value")
    key = saved["memory"]["memory_key"]
    service.chat(first["id"], "اكتب لي قصة")
    stale = service.chat(first["id"], "احذفها")
    assert stale["clarification"] is True
    assert store.list_memories(first["id"])[0]["memory_key"] == key

    # Even a manually injected context id cannot select another owner's row.
    store.append_conversation_turn(second["id"], "user", "قائمة", NOW + 1)
    store.append_conversation_turn(
        second["id"], "assistant", "قائمة", NOW + 1,
        context={"memories": [{"id": key, "memory_key": key, "title": key}]},
    )
    other = service.chat(second["id"], "احذفها")
    assert other["clarification"] is True
    assert store.list_memories(first["id"])[0]["memory_key"] == key
    assert store.list_memories(second["id"]) == []


def test_d2_negation_variants_and_api_ambiguity(tmp_path):
    store = Store(tmp_path / "negation-variants.db")
    auth = make_user(store, "negation-variants")
    enable(store, auth["id"])
    service = RexService(store, clock=lambda: NOW)
    service.chat(auth["id"], "تذكر اللغة: العربية")
    for command, expected in [
        ("ليس، French", "French"), ("غير صحيح: German", "German"),
        ("مش هيك: Spanish", "Spanish"), ("no: Italian", "Italian"),
    ]:
        result = service.chat(auth["id"], command)
        assert result["followup"] is True, (command, result)
        assert store.list_memories(auth["id"])[0]["value"] == expected
    before = store.list_memories(auth["id"])[0]["value"]
    standalone = service.chat(auth["id"], "ليس")
    assert standalone["clarification"] is True
    assert store.list_memories(auth["id"])[0]["value"] == before

    app = create_app(tmp_path / "d2-api.db", clock=lambda: NOW)
    with TestClient(app) as client:
        api_auth = client.post(
            "/api/auth/signup", json={"name": "d2-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": api_auth["csrf"]}
        client.patch(
            "/api/conversation/preferences", headers=headers,
            json={"enabled": True, "max_turns": 20},
        )
        for text in ["تذكر اللغة: English", "تذكر المدينة: دمشق", "شو بتذكر عني"]:
            assert client.post("/api/chat", headers=headers, json={"text": text}).status_code == 200
        response = client.post("/api/chat", headers=headers, json={"text": "احذف"})
        assert response.status_code == 200
        assert response.json()["ambiguity"]["candidate_count"] == 2
