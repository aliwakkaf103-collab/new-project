from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.store import MAX_BRIEF_OUTBOX, Store, StoreError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_scheduled_brief_claim_is_deduplicated_and_scoped(tmp_path):
    store = Store(tmp_path / "brief-schedule.db")
    auth = make_user(store, "brief-schedule")
    other = make_user(store, "brief-other")
    assert store.claim_due_briefs(auth["id"], NOW)["items"] == []
    store.set_brief_schedule(auth["id"], True, 60, NOW, NOW + 1)
    store.create_task(auth["id"], "overdue synthetic", NOW - 10, now=NOW + 1)

    claimed = store.claim_due_briefs(auth["id"], NOW + 2)
    assert len(claimed["items"]) == 1
    item = claimed["items"][0]
    assert item["brief"]["live"] is False
    assert claimed["external_delivery"] is False
    assert claimed["next_at"] == NOW + 3600
    assert any(row["kind"] == "overdue_task" for row in item["brief"]["proactive"])
    assert store.claim_due_briefs(auth["id"], NOW + 3)["items"] == []
    assert len(store.list_brief_outbox(auth["id"])) == 1
    assert store.list_brief_outbox(auth["id"])[0]["status"] == "claimed"
    assert store.claim_due_briefs(other["id"], NOW + 2)["items"] == []
    assert store.list_brief_outbox(other["id"]) == []
    assert store.verify_audit(auth["id"])


def test_brief_schedule_coalesces_missed_slots_and_generates_fresh_briefs(tmp_path):
    store = Store(tmp_path / "brief-coalesce.db")
    auth = make_user(store, "brief-coalesce")
    store.set_brief_schedule(auth["id"], True, 60, NOW, NOW + 1)
    store.create_task(auth["id"], "before first claim", NOW, now=NOW + 1)
    claim_time = NOW + 3 * 3600 + 2

    first = store.claim_due_briefs(auth["id"], claim_time)
    assert len(first["items"]) == 1
    assert first["next_at"] == NOW + 4 * 3600
    assert len(store.list_brief_outbox(auth["id"])) == 1
    first_titles = {
        item["title"] for item in first["items"][0]["brief"]["sections"][1]["items"]
    }
    assert "before first claim" in first_titles

    store.create_task(auth["id"], "after first claim", claim_time, now=claim_time + 1)
    second = store.claim_due_briefs(auth["id"], first["next_at"])
    assert len(second["items"]) == 1
    second_titles = {
        item["title"] for item in second["items"][0]["brief"]["sections"][1]["items"]
    }
    assert "after first claim" in second_titles
    assert "after first claim" not in first_titles
    assert len(store.list_brief_outbox(auth["id"])) == 2


def test_brief_schedule_honors_quiet_hours_then_delivers(tmp_path):
    store = Store(tmp_path / "brief-quiet.db")
    auth = make_user(store, "brief-quiet")
    store.update_notification_preferences(
        auth["id"], "Asia/Damascus", True, 11 * 60, 13 * 60, NOW
    )
    store.set_brief_schedule(auth["id"], True, 60, NOW, NOW + 1)
    quiet = store.notification_quiet_status(auth["id"], NOW + 2)
    assert quiet["quiet"] is True
    deferred = store.claim_due_briefs(auth["id"], NOW + 2)
    assert deferred["items"] == [] and deferred["quiet_hours"] is True
    assert deferred["deferred"][0]["deliver_at"] == quiet["deliver_at"]
    assert store.list_brief_outbox(auth["id"]) == []
    delivered = store.claim_due_briefs(auth["id"], quiet["deliver_at"])
    assert len(delivered["items"]) == 1
    assert delivered["quiet_hours"] is False


def test_brief_schedule_and_outbox_backup_round_trip_and_tamper(tmp_path):
    source = Store(tmp_path / "brief-source.db")
    auth = make_user(source, "brief-source")
    source.set_brief_schedule(auth["id"], True, 60, NOW, NOW + 1)
    source.claim_due_briefs(auth["id"], NOW + 2)
    backup = source.export_data(auth["id"], NOW + 3)
    assert backup["brief_schedule"]["enabled"] is True
    assert len(backup["brief_outbox"]) == 1

    target = Store(tmp_path / "brief-target.db")
    target_auth = make_user(target, "brief-target")
    other = make_user(target, "brief-target-other")
    counts = target.restore_data(target_auth["id"], backup, NOW + 4)
    assert counts["brief_outbox"] == 1
    assert target.get_brief_schedule(target_auth["id"])["enabled"] is True
    restored = target.list_brief_outbox(target_auth["id"])
    assert len(restored) == 1 and restored[0]["id"] != backup["brief_outbox"][0]["id"]
    assert target.list_brief_outbox(other["id"]) == []
    tampered = dict(backup)
    tampered["brief_outbox"] = [dict(backup["brief_outbox"][0], status="pending")]
    with pytest.raises(StoreError):
        target.restore_data(target_auth["id"], tampered, NOW + 5)
    assert len(target.list_brief_outbox(target_auth["id"])) == 1

    too_many = dict(backup)
    too_many["brief_outbox"] = [
        {
            "due_at": NOW + index, "status": "pending", "created_at": NOW,
            "claimed_at": None,
        }
        for index in range(MAX_BRIEF_OUTBOX + 1)
    ]
    with pytest.raises(StoreError):
        target.restore_data(target_auth["id"], too_many, NOW + 5)
    assert len(target.list_brief_outbox(target_auth["id"])) == 1


def test_brief_schedule_api_and_csrf(tmp_path):
    current = [NOW]
    app = create_app(tmp_path / "brief-api.db", clock=lambda: current[0])
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "brief-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        target = datetime.fromtimestamp(NOW + 60, ZoneInfo("Asia/Damascus")).isoformat()
        assert client.patch(
            "/api/briefs/schedule", json={"enabled": True, "interval_minutes": 60, "next_at": target}
        ).status_code == 403
        updated = client.patch(
            "/api/briefs/schedule", headers=headers,
            json={"enabled": True, "interval_minutes": 60, "next_at": target},
        )
        assert updated.status_code == 200 and updated.json()["item"]["next_at"] == NOW + 60
        assert client.post("/api/briefs/claim", headers=headers).json()["items"] == []
        current[0] = NOW + 61
        claimed = client.post("/api/briefs/claim", headers=headers)
        assert claimed.status_code == 200 and len(claimed.json()["items"]) == 1
        assert len(client.get("/api/briefs/outbox").json()["items"]) == 1
        cleared = client.delete("/api/briefs/outbox", headers=headers)
        assert cleared.status_code == 200
