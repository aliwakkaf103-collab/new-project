import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.provenance import ProvenanceError
from rex.store import Store

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_people_aliases_confirmed_merge_and_tenant_isolation(tmp_path):
    store = Store(tmp_path / "people.db")
    first = make_user(store, "people-first")
    second = make_user(store, "people-second")
    target = store.create_person(first["id"], "علي", ["علاء"], NOW + 1)
    source = store.create_person(first["id"], "علاء الدين", ["أبو علي"], NOW + 2)
    other = store.create_person(second["id"], "علاء", [], NOW + 2)
    store.save_memory(
        first["id"], "friend", "صديق", now=NOW + 3, person="علاء"
    )
    store.save_memory(
        second["id"], "friend", "خاص", now=NOW + 3, person="علاء"
    )

    with pytest.raises(ProvenanceError, match="confirmed"):
        store.merge_people(first["id"], target["id"], [source["id"]], NOW + 4)
    with pytest.raises(ProvenanceError, match="not found"):
        store.merge_people(
            first["id"], target["id"], [other["id"]], NOW + 4, confirm=True
        )

    merged = store.merge_people(
        first["id"], target["id"], [source["id"]], NOW + 4, confirm=True
    )
    assert merged["merged_count"] == 1
    assert merged["updated_memory_count"] == 1
    assert merged["item"]["name"] == "علي"
    assert set(merged["item"]["aliases"]) == {"علاء", "أبو علي", "علاء الدين"}
    memory = store.list_memories(first["id"])[0]
    assert memory["person"] == "علي"
    assert memory["revision"] == 2
    assert store.list_memory_history(first["id"], "friend")[-1]["action"] == "corrected"
    assert [row["name"] for row in store.list_people(first["id"])] == ["علي"]
    assert store.list_memories(second["id"])[0]["person"] == "علاء"
    assert [row["id"] for row in store.list_people(second["id"])] == [other["id"]]
    with pytest.raises(ProvenanceError, match="already exists"):
        store.create_person(first["id"], "علاء", [], NOW + 5)
    assert store.verify_audit(first["id"])
    assert store.verify_audit(second["id"])


def test_people_query_uses_arabic_aliases_without_rewriting_them(tmp_path):
    store = Store(tmp_path / "aliases.db")
    auth = make_user(store, "alias-user")
    store.create_person(auth["id"], "علي", ["علاء", "أبو علي"], NOW + 1)
    assert store.list_people(auth["id"], query="  عَلاء ") == []
    # Comparison is Unicode-normalized but does not invent diacritic removal.
    assert len(store.list_people(auth["id"], query="علاء")) == 1
    assert store.list_people(auth["id"], query="أبو علي")[0]["name"] == "علي"
    assert store.list_people(auth["id"], query="غير موجود") == []


def test_consented_preferences_and_promises_are_filtered_and_confirmed(tmp_path):
    store = Store(tmp_path / "consent.db")
    first = make_user(store, "consent-first")
    second = make_user(store, "consent-second")
    with pytest.raises(ProvenanceError, match="consent"):
        store.set_personal_preference(
            first["id"], "تفضيل", "لغة", "العربية", consent=False, now=NOW + 1
        )
    preference = store.set_personal_preference(
        first["id"], "تفضيل", "لغة", "  العربية\n", consent=True, now=NOW + 1
    )
    assert preference["value"] == "  العربية\n"
    assert preference["consent"] is True
    assert store.list_personal_preferences(first["id"], category="تفضيل")[0]["value"] == "  العربية\n"
    assert store.list_personal_preferences(second["id"]) == []
    with pytest.raises(ProvenanceError, match="confirmed"):
        store.delete_personal_preference(
            first["id"], "تفضيل", "لغة", NOW + 2
        )
    assert store.delete_personal_preference(
        first["id"], "تفضيل", "لغة", NOW + 2, confirm=True
    )

    with pytest.raises(ProvenanceError, match="consent"):
        store.create_promise(first["id"], "تذكير", "سأتصل", consent=False, now=NOW + 3)
    promise = store.create_promise(
        first["id"], "تذكير", "سأتصل", consent=True, now=NOW + 3
    )
    assert promise["status"] == "pending"
    assert store.list_promises(first["id"], category="تذكير", status="pending")[0]["title"] == "سأتصل"
    assert store.list_promises(second["id"]) == []
    with pytest.raises(ProvenanceError, match="confirmed"):
        store.set_promise_status(first["id"], promise["id"], "completed", NOW + 4)
    completed = store.set_promise_status(
        first["id"], promise["id"], "completed", NOW + 4, confirm=True
    )
    assert completed["status"] == "completed"
    assert completed["completed_at"] == NOW + 4
    assert store.verify_audit(first["id"])
    assert "  العربية\n" not in str(store.list_audit(first["id"]))


def test_provenance_api_requires_csrf_consent_and_confirmation(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/people").status_code == 401
        auth = client.post(
            "/api/auth/signup",
            json={"name": "provenance-api", "password": "synthetic-password"},
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        created = client.post(
            "/api/people",
            json={"name": "علي", "aliases": ["علاء"]},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        target = created.json()["item"]
        source = client.post(
            "/api/people", json={"name": "علاء الدين"}, headers=headers
        ).json()["item"]
        assert client.get("/api/people", params={"query": "علاء"}).json()["items"]
        blocked = client.post(
            "/api/people/merge",
            json={"target_id": target["id"], "source_ids": [source["id"]]},
            headers=headers,
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "confirmation_required"
        merged = client.post(
            "/api/people/merge",
            json={
                "target_id": target["id"], "source_ids": [source["id"]], "confirm": True
            },
            headers=headers,
        )
        assert merged.status_code == 200, merged.text
        assert merged.json()["external_action"] is False

        no_consent = client.post(
            "/api/preferences",
            json={"category": "تفضيل", "key": "لغة", "value": "العربية"},
            headers=headers,
        )
        assert no_consent.status_code == 409
        assert no_consent.json()["code"] == "consent_required"
        preference = client.post(
            "/api/preferences",
            json={
                "category": "تفضيل", "key": "لغة", "value": "العربية", "consent": True
            },
            headers=headers,
        )
        assert preference.status_code == 201, preference.text
        assert client.get("/api/preferences", params={"category": "تفضيل"}).json()["items"]
        promise = client.post(
            "/api/promises",
            json={"category": "تذكير", "title": "سأتصل", "consent": True},
            headers=headers,
        )
        assert promise.status_code == 201, promise.text
        promise_id = promise.json()["item"]["id"]
        updated = client.patch(
            f"/api/promises/{promise_id}", json={"status": "completed", "confirm": True},
            headers=headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["item"]["status"] == "completed"
        assert client.post(
            "/api/preferences",
            json={"category": "تفضيل", "key": "x", "value": "y", "consent": True},
        ).status_code == 403


def test_provenance_validation_rejects_unsafe_shapes(tmp_path):
    store = Store(tmp_path / "validation.db")
    auth = make_user(store, "validation-user")
    with pytest.raises(ProvenanceError):
        store.create_person(auth["id"], "", [])
    with pytest.raises(ProvenanceError):
        store.create_person(auth["id"], "name", ["x"] * 21)
    with pytest.raises(ProvenanceError):
        store.set_personal_preference(
            auth["id"], "category", "key", "value\x00bad", consent=True
        )
    with pytest.raises(ProvenanceError):
        store.merge_people(auth["id"], "missing", [{}], confirm=True)
