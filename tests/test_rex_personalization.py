import copy

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.personalization import PersonalizationError
from rex.service import RexService
from rex.store import Store, StoreError

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_personalization_proposal_apply_rollback_and_tenant_isolation(tmp_path):
    store = Store(tmp_path / "personalization.db")
    first = make_user(store, "personalization-first")
    second = make_user(store, "personalization-second")
    with pytest.raises(PersonalizationError) as consent:
        store.create_personalization_proposal(
            first["id"], "personalization", "tone", "concise", now=NOW + 1
        )
    assert consent.value.code == "consent_required"
    proposal = store.create_personalization_proposal(
        first["id"], "personalization", "tone", "مختصرة", consent=True, now=NOW + 1
    )
    assert proposal["after_value"] == "concise"
    assert store.list_personal_preferences(first["id"]) == []
    with pytest.raises(PersonalizationError) as confirmation:
        store.apply_personalization_proposal(first["id"], proposal["id"], NOW + 2)
    assert confirmation.value.code == "confirmation_required"
    applied = store.apply_personalization_proposal(
        first["id"], proposal["id"], NOW + 2, confirm=True
    )
    assert applied["preference"]["value"] == "concise"
    assert applied["proposal"]["status"] == "applied"

    second_proposal = store.create_personalization_proposal(
        first["id"], "personalization", "tone", "detailed", consent=True, now=NOW + 3
    )
    assert second_proposal["before_value"] == "concise"
    store.apply_personalization_proposal(first["id"], second_proposal["id"], NOW + 4, confirm=True)
    rolled_back = store.rollback_personalization_proposal(
        first["id"], second_proposal["id"], NOW + 5, confirm=True
    )
    assert rolled_back["preference"]["value"] == "concise"
    assert rolled_back["proposal"]["status"] == "rolled_back"
    assert store.list_personalization_proposals(second["id"]) == []
    assert store.get_personalization_proposal(second["id"], proposal["id"]) is None
    assert store.verify_audit(first["id"])

    discarded = store.create_personalization_proposal(
        first["id"], "personalization", "language", "ar", consent=True, now=NOW + 6
    )
    store.discard_personalization_proposal(
        first["id"], discarded["id"], NOW + 7, confirm=True
    )
    assert store.get_personalization_proposal(first["id"], discarded["id"])["status"] == "rejected"
    assert store.list_personal_preferences(first["id"], "personalization")[0]["key"] == "tone"


def test_personalization_chat_does_not_learn_silently(tmp_path):
    store = Store(tmp_path / "personalization-chat.db")
    auth = make_user(store, "personalization-chat")
    store.set_conversation_preferences(auth["id"], True, 20, now=NOW)
    service = RexService(store, clock=lambda: NOW + 1)
    service.chat(auth["id"], "اقترح نبرة: concise")
    assert store.list_personalization_proposals(auth["id"]) == []
    assert store.list_personal_preferences(auth["id"], "personalization") == []


def test_personalization_api_backup_tamper_and_account_deletion(tmp_path):
    app = create_app(tmp_path / "personalization-api.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "personalization-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        payload = {"key": "tone", "value": "concise", "consent": True}
        assert client.post("/api/personalization/proposals", json=payload).status_code == 403
        created = client.post("/api/personalization/proposals", json=payload, headers=headers)
        assert created.status_code == 201, created.text
        proposal_id = created.json()["proposal"]["id"]
        assert client.post(
            f"/api/personalization/proposals/{proposal_id}/apply", json={}, headers=headers
        ).status_code == 409
        applied = client.post(
            f"/api/personalization/proposals/{proposal_id}/apply", json={"confirm": True}, headers=headers
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["preference"]["value"] == "concise"
        backup = client.get("/api/export").json()
        assert len(backup["personalization_proposals"]) == 1

        target_app = create_app(tmp_path / "personalization-target.db", clock=lambda: NOW + 1)
        with TestClient(target_app) as target:
            target_auth = target.post(
                "/api/auth/signup",
                json={"name": "personalization-target", "password": "synthetic-password"},
            ).json()
            target_headers = {"X-Rex-CSRF": target_auth["csrf"]}
            restored = target.post(
                "/api/restore", headers=target_headers, json={"data": backup, "confirm": True}
            )
            assert restored.status_code == 200, restored.text
            assert restored.json()["restored"]["personalization_proposals"] == 1
            restored_items = target.get("/api/personalization/proposals").json()["items"]
            assert len(restored_items) == 1
            assert restored_items[0]["id"] != proposal_id
            tampered = copy.deepcopy(backup)
            tampered["personalization_proposals"][0]["status"] = "applied"
            tampered["personalization_proposals"][0]["applied_at"] = None
            rejected = target.post(
                "/api/restore", headers=target_headers, json={"data": tampered, "confirm": True}
            )
            assert rejected.status_code == 400
            assert len(target.get("/api/personalization/proposals").json()["items"]) == 1

        rolled_back = client.post(
            f"/api/personalization/proposals/{proposal_id}/rollback",
            json={"confirm": True}, headers=headers,
        )
        assert rolled_back.status_code == 200
        assert rolled_back.json()["preference"] is None
        preview = client.get("/api/account/deletion-preview").json()
        assert preview["tables"]["personalization_proposals"] == 1


def test_personalization_backup_rejects_invalid_value_without_mutation(tmp_path):
    store = Store(tmp_path / "personalization-invalid.db")
    auth = make_user(store, "personalization-invalid")
    proposal = store.create_personalization_proposal(
        auth["id"], "personalization", "tone", "concise", consent=True, now=NOW + 1
    )
    backup = store.export_data(auth["id"], NOW + 2)
    backup["personalization_proposals"][0]["after_value"] = "not-a-tone"
    with pytest.raises(StoreError):
        store.restore_data(auth["id"], backup, NOW + 3)
    assert store.get_personalization_proposal(auth["id"], proposal["id"])["status"] == "proposed"
