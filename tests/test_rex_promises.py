import copy

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.provenance import ProvenanceError
from rex.store import Store

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_overdue_promises_follow_up_and_neutral_actions(tmp_path):
    store = Store(tmp_path / "promises.db")
    first = make_user(store, "promise-first")
    second = make_user(store, "promise-second")
    overdue = store.create_promise(
        first["id"], "علاقات", "سأتصل بعلي", consent=True, now=NOW + 1, due_at=NOW - 100
    )
    store.create_promise(first["id"], "علاقات", "بدون موعد", consent=True, now=NOW + 1)
    other = store.create_promise(
        second["id"], "علاقات", "وعد آخر", consent=True, now=NOW + 1, due_at=NOW - 100
    )
    follow = store.follow_up(first["id"], days=7, now=NOW + 2)
    assert [row["id"] for row in follow["promises"]] == [overdue["id"]]
    assert follow["promises"][0]["overdue"] is True
    assert follow["counts"]["promises"] == 1
    assert len(store.follow_up(second["id"], days=7, now=NOW + 2)["promises"]) == 1

    with pytest.raises(ProvenanceError, match="confirmed"):
        store.reschedule_promise(first["id"], overdue["id"], NOW + 1000, NOW + 3)
    rescheduled = store.reschedule_promise(
        first["id"], overdue["id"], NOW + 1000, NOW + 3, confirm=True
    )
    assert rescheduled["due_at"] == NOW + 1000
    assert store.follow_up(first["id"], days=7, now=NOW + 4)["promises"] == []
    with pytest.raises(ProvenanceError, match="confirmed"):
        store.mark_promise_reminded(first["id"], overdue["id"], NOW + 5)
    reminded = store.mark_promise_reminded(first["id"], overdue["id"], NOW + 5, confirm=True)
    assert reminded["reminded_at"] == NOW + 5
    with pytest.raises(ProvenanceError, match="confirmed"):
        store.set_promise_status(first["id"], overdue["id"], "completed", NOW + 6)
    completed = store.set_promise_status(
        first["id"], overdue["id"], "completed", NOW + 6, confirm=True
    )
    assert completed["status"] == "completed"
    assert store.list_promises(second["id"])[0]["id"] == other["id"]

    dropped = store.create_promise(first["id"], "علاقات", "أسقط", consent=True, now=NOW + 7)
    store.set_promise_status(first["id"], dropped["id"], "cancelled", NOW + 8, confirm=True)
    assert store.list_promises(first["id"], status="cancelled")[0]["title"] == "أسقط"
    assert store.verify_audit(first["id"])


def test_promise_due_dates_and_reminder_timestamps_round_trip(tmp_path):
    source = Store(tmp_path / "promise-source.db")
    auth = make_user(source, "promise-source")
    promise = source.create_promise(
        auth["id"], "علاقات", "وعد مؤرخ", consent=True, now=NOW + 1, due_at=NOW + 100
    )
    source.mark_promise_reminded(auth["id"], promise["id"], NOW + 2, confirm=True)
    backup = source.export_data(auth["id"], now=NOW + 3)
    assert backup["personal_promises"][0]["due_at"] == NOW + 100
    assert backup["personal_promises"][0]["reminded_at"] == NOW + 2

    target = Store(tmp_path / "promise-target.db")
    target_auth = make_user(target, "promise-target")
    target.restore_data(target_auth["id"], backup, NOW + 4)
    restored = target.list_promises(target_auth["id"])[0]
    assert restored["due_at"] == NOW + 100
    assert restored["reminded_at"] == NOW + 2
    assert restored["id"] != promise["id"]

    legacy = copy.deepcopy(backup)
    legacy["personal_promises"][0].pop("due_at")
    legacy["personal_promises"][0].pop("reminded_at")
    legacy_target = Store(tmp_path / "promise-legacy.db")
    legacy_auth = make_user(legacy_target, "promise-legacy")
    legacy_target.restore_data(legacy_auth["id"], legacy, NOW + 5)
    legacy_promise = legacy_target.list_promises(legacy_auth["id"])[0]
    assert legacy_promise["due_at"] is None and legacy_promise["reminded_at"] is None


def test_promise_api_confirmation_csrf_and_follow_up(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "promise-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        payload = {
            "category": "علاقات", "title": "وعد API", "consent": True,
            "due_at": NOW - 100,
        }
        assert client.post("/api/promises", json=payload).status_code == 403
        created = client.post("/api/promises", json=payload, headers=headers)
        assert created.status_code == 201, created.text
        promise_id = created.json()["item"]["id"]
        follow = client.get("/api/follow-up?days=7")
        assert follow.status_code == 200
        assert [row["id"] for row in follow.json()["promises"]] == [promise_id]
        blocked = client.post(
            f"/api/promises/{promise_id}/reschedule",
            json={"due_at": NOW + 1000}, headers=headers,
        )
        assert blocked.status_code == 409
        rescheduled = client.post(
            f"/api/promises/{promise_id}/reschedule",
            json={"due_at": NOW + 1000, "confirm": True}, headers=headers,
        )
        assert rescheduled.status_code == 200, rescheduled.text
        reminded = client.post(
            f"/api/promises/{promise_id}/remind", json={"confirm": True}, headers=headers
        )
        assert reminded.status_code == 200
        assert reminded.json()["item"]["reminded_at"] == NOW
        completed = client.post(
            f"/api/promises/{promise_id}/complete", json={"confirm": True}, headers=headers
        )
        assert completed.status_code == 200
        assert completed.json()["item"]["status"] == "completed"
        assert completed.json()["external_action"] is False

        second = client.post("/api/promises", json={**payload, "title": "وعد إسقاط"}, headers=headers)
        second_id = second.json()["item"]["id"]
        dropped = client.post(
            f"/api/promises/{second_id}/drop", json={"confirm": True}, headers=headers
        )
        assert dropped.status_code == 200
        assert dropped.json()["item"]["status"] == "cancelled"
