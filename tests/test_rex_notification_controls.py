import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.notifications import NotificationControlError
from rex.store import MAX_BRIEF_OUTBOX, Store

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_grouped_inbox_and_task_opt_out_reenable(tmp_path):
    store = Store(tmp_path / "notification-groups.db")
    first = make_user(store, "notification-first")
    second = make_user(store, "notification-second")
    store.create_task(first["id"], "أول", NOW - 1, now=NOW)
    assert len(store.deliver_due(first["id"], NOW + 1)["notifications"]) == 1
    groups = store.group_notifications(first["id"])
    assert {group["kind"]: group["count"] for group in groups} == {"task": 1, "brief": 0}
    assert store.group_notifications(second["id"])[0]["count"] == 0

    store.update_notification_type_preference(first["id"], "task", False, now=NOW + 2)
    disabled_task = store.create_task(first["id"], "ثان", NOW - 1, now=NOW + 2)
    deferred = store.deliver_due(first["id"], NOW + 3)
    assert deferred["claimed"] == [] and deferred["notifications"] == []
    assert deferred["deferred"][0]["reason"] == "type_disabled"
    assert store.get_task(first["id"], disabled_task["id"])["status"] == "pending"
    assert len(store.list_notifications(first["id"])) == 1

    # Another tenant retains its own enabled controls and can deliver.
    store.create_task(second["id"], "آخر", NOW - 1, now=NOW + 2)
    assert len(store.deliver_due(second["id"], NOW + 3)["notifications"]) == 1
    store.update_notification_type_preference(first["id"], "task", True, now=NOW + 4)
    assert len(store.deliver_due(first["id"], NOW + 5)["notifications"]) == 1
    assert store.group_notifications(first["id"])[0]["count"] == 2


def test_brief_opt_out_defers_without_consuming_outbox(tmp_path):
    store = Store(tmp_path / "brief-control.db")
    auth = make_user(store, "brief-control")
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    store.update_notification_type_preference(auth["id"], "brief", False, now=NOW + 1)
    deferred = store.claim_due_briefs(auth["id"], NOW + 2)
    assert deferred["items"] == []
    assert deferred["deferred"][0]["reason"] == "type_disabled"
    assert store.list_brief_outbox(auth["id"]) == []
    store.update_notification_type_preference(auth["id"], "brief", True, now=NOW + 3)
    claimed = store.claim_due_briefs(auth["id"], NOW + 4)
    assert len(claimed["items"]) == 1
    assert claimed["external_delivery"] is False


def test_control_validation_and_portable_backup(tmp_path):
    source = Store(tmp_path / "control-source.db")
    source_auth = make_user(source, "control-source")
    saved = source.update_notification_type_preference(
        source_auth["id"], "task", True, digest_after_minutes=5,
        frequency_cap=2, window_minutes=30, now=NOW + 1,
    )
    assert saved["digest_after_minutes"] == 5
    assert saved["frequency_cap"] == 2
    with pytest.raises(NotificationControlError):
        source.update_notification_type_preference(
            source_auth["id"], "task", True, channel="telegram", now=NOW + 2
        )
    with pytest.raises(NotificationControlError):
        source.update_notification_type_preference(
            source_auth["id"], "task", True, channel_consent=False, now=NOW + 2
        )
    with pytest.raises(NotificationControlError):
        source.update_notification_type_preference(
            source_auth["id"], "task", True, frequency_cap=-1, now=NOW + 2
        )
    backup = source.export_data(source_auth["id"], now=NOW + 3)
    assert backup["notification_type_preferences"][0]["frequency_cap"] == 2
    target = Store(tmp_path / "control-target.db")
    target_auth = make_user(target, "control-target")
    counts = target.restore_data(target_auth["id"], backup, NOW + 4)
    assert counts["notification_type_preferences"] == 1
    restored = target.get_notification_type_preference(target_auth["id"], "task")
    assert restored["digest_after_minutes"] == 5
    assert restored["window_minutes"] == 30
    assert target.get_notification_type_preference(target_auth["id"], "brief")["enabled"] is True
    assert "notification_type_preferences" in target.preview_account_deletion(target_auth["id"])["tables"]


def test_notification_control_api_requires_csrf_and_preserves_flat_items(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "control-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        response = client.get("/api/notification-type-preferences")
        assert response.status_code == 200
        assert {item["kind"] for item in response.json()["items"]} == {"task", "brief"}
        updated = client.post(
            "/api/notification-type-preferences",
            json={"kind": "task", "enabled": False}, headers=headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["item"]["enabled"] is False
        assert updated.json()["external_action"] is False
        rejected = client.post(
            "/api/notification-type-preferences",
            json={"kind": "task", "enabled": True, "channel": "telegram"}, headers=headers,
        )
        assert rejected.status_code == 400
        created = client.post(
            "/api/tasks", json={"title": "تذكير", "due_at": NOW - 1}, headers=headers
        )
        assert created.status_code == 201
        claimed = client.post("/api/reminders/claim", headers=headers)
        assert claimed.status_code == 200
        assert claimed.json()["deferred"][0]["reason"] == "type_disabled"
        inbox = client.get("/api/notifications")
        assert inbox.status_code == 200
        assert isinstance(inbox.json()["items"], list)
        assert {group["kind"] for group in inbox.json()["groups"]} == {"task", "brief"}


def test_brief_digest_delay_holds_slot_until_due_plus_delay(tmp_path):
    store = Store(tmp_path / "brief-digest.db")
    auth = make_user(store, "brief-digest")
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    store.update_notification_type_preference(
        auth["id"], "brief", True, digest_after_minutes=10, now=NOW + 1
    )
    deferred = store.claim_due_briefs(auth["id"], NOW + 2)
    assert deferred["items"] == []
    assert deferred["deferred"][0]["reason"] == "digest"
    assert deferred["deferred"][0]["deliver_at"] == NOW - 1 + 600
    outbox = store.list_brief_outbox(auth["id"])
    assert len(outbox) == 1 and outbox[0]["status"] == "pending"
    # Still held one second before the digest instant; claimed exactly once at it.
    assert store.claim_due_briefs(auth["id"], NOW + 598)["items"] == []
    claimed = store.claim_due_briefs(auth["id"], NOW + 599)
    assert len(claimed["items"]) == 1
    assert claimed["deferred"] == []
    assert store.claim_due_briefs(auth["id"], NOW + 600)["items"] == []


def test_brief_frequency_cap_holds_until_window_ages_out(tmp_path):
    store = Store(tmp_path / "brief-frequency.db")
    auth = make_user(store, "brief-frequency")
    other = make_user(store, "brief-frequency-other")
    store.update_notification_type_preference(
        auth["id"], "brief", True, frequency_cap=1, window_minutes=60, now=NOW
    )
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(auth["id"], NOW + 2)["items"]) == 1
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW + 60, now=NOW + 3
    )
    deferred = store.claim_due_briefs(auth["id"], NOW + 61)
    assert deferred["items"] == []
    assert deferred["deferred"][0]["reason"] == "frequency_cap"
    assert deferred["deferred"][0]["deliver_at"] == NOW + 2 + 3600
    assert [row["status"] for row in store.list_brief_outbox(auth["id"])] == [
        "pending", "claimed",
    ]
    # Another tenant has its own controls and is not capped by this claim.
    store.set_brief_schedule(
        other["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(other["id"], NOW + 61)["items"]) == 1
    # Once the oldest claim ages out of the window the held slot claims once.
    claimed = store.claim_due_briefs(auth["id"], NOW + 2 + 3600)
    assert len(claimed["items"]) == 1
    assert store.claim_due_briefs(auth["id"], NOW + 3 + 3600)["items"] == []


def test_brief_long_digest_coalesces_instead_of_filling_outbox(tmp_path):
    store = Store(tmp_path / "brief-long-digest.db")
    auth = make_user(store, "brief-long-digest")
    other = make_user(store, "brief-long-digest-other")
    store.update_notification_type_preference(
        auth["id"], "brief", True, digest_after_minutes=7 * 24 * 60, now=NOW
    )
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=1, next_at=NOW - 1, now=NOW
    )
    # A due slot every minute for longer than the whole ledger bound: each
    # one coalesces into the earliest deferred slot instead of allocating a
    # row, so the pending work is preserved without filling the outbox.
    for step in range(MAX_BRIEF_OUTBOX + 50):
        result = store.claim_due_briefs(auth["id"], NOW + step * 60)
        assert result["items"] == []
        assert result["deferred"][0]["reason"] == "digest"
        assert result["deferred"][0]["deliver_at"] == NOW - 1 + 7 * 24 * 3600
    outbox = store.list_brief_outbox(auth["id"], MAX_BRIEF_OUTBOX)
    assert len(outbox) == 1 and outbox[0]["status"] == "pending"
    # Another owner is unaffected and claims on its own schedule/controls.
    store.set_brief_schedule(
        other["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(other["id"], NOW + 2)["items"]) == 1
    assert len(store.list_brief_outbox(auth["id"], MAX_BRIEF_OUTBOX)) == 1
    # At the digest instant the coalesced slot drains before the then-due
    # schedule slot is allocated; that new slot starts its own digest hold.
    claimed = store.claim_due_briefs(auth["id"], NOW - 1 + 7 * 24 * 3600)
    assert len(claimed["items"]) == 1
    assert claimed["deferred"][0]["reason"] == "digest"
    statuses = [
        row["status"]
        for row in store.list_brief_outbox(auth["id"], MAX_BRIEF_OUTBOX)
    ]
    assert sorted(statuses) == ["claimed", "pending"]


def test_brief_full_outbox_drains_ready_and_retains_capped_slot(tmp_path):
    store = Store(tmp_path / "brief-full-outbox.db")
    auth = make_user(store, "brief-full-outbox")
    other = make_user(store, "brief-full-outbox-other")
    # Seed a full ledger of ready pending work (synthetic rows, real SQLite).
    with store.lock, store.db:
        store.db.executemany(
            """
            INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
            VALUES(?,?,?,'pending',?,NULL)
            """,
            [
                (f"synthetic-pending-{index}", auth["id"], NOW - 1000 + index, NOW)
                for index in range(MAX_BRIEF_OUTBOX)
            ],
        )
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    # Ready work drains first; allocating the due slot must not raise or
    # leave the ready briefs stuck behind a full ledger.
    drained = store.claim_due_briefs(auth["id"], NOW + 2)
    assert len(drained["items"]) == 20
    assert store.count_brief_outbox(auth["id"]) == MAX_BRIEF_OUTBOX
    pending = [
        row for row in store.list_brief_outbox(auth["id"], MAX_BRIEF_OUTBOX)
        if row["status"] == "pending"
    ]
    assert len(pending) == MAX_BRIEF_OUTBOX - 20
    # The other owner's ledger and claim are untouched by the full outbox.
    store.set_brief_schedule(
        other["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(other["id"], NOW + 2)["items"]) == 1
    assert store.count_brief_outbox(auth["id"]) == MAX_BRIEF_OUTBOX

    # A ledger full of claims still inside the frequency window retains the
    # due slot in the schedule instead of dropping or raising; once the
    # oldest claim ages out, retention prunes it and the slot claims once.
    capped = make_user(store, "brief-full-capped")
    store.update_notification_type_preference(
        capped["id"], "brief", True, frequency_cap=1, window_minutes=60, now=NOW
    )
    with store.lock, store.db:
        store.db.executemany(
            """
            INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
            VALUES(?,?,?,'claimed',?,?)
            """,
            [
                (
                    f"synthetic-claimed-{index}", capped["id"],
                    NOW - 1000 + index, NOW, NOW,
                )
                for index in range(MAX_BRIEF_OUTBOX)
            ],
        )
    store.set_brief_schedule(
        capped["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    retained = store.claim_due_briefs(capped["id"], NOW + 2)
    assert retained["items"] == []
    assert retained["deferred"][0]["reason"] == "frequency_cap"
    assert retained["deferred"][0]["deliver_at"] == NOW + 3600
    assert store.get_brief_schedule(capped["id"])["next_at"] == NOW - 1
    assert store.count_brief_outbox(capped["id"]) == MAX_BRIEF_OUTBOX
    claimed = store.claim_due_briefs(capped["id"], NOW + 3600)
    assert len(claimed["items"]) == 1
    assert store.count_brief_outbox(capped["id"]) == MAX_BRIEF_OUTBOX
    assert store.claim_due_briefs(capped["id"], NOW + 3601)["items"] == []


def test_brief_pending_claimed_once_after_long_idle_gap(tmp_path):
    store = Store(tmp_path / "brief-idle-gap.db")
    auth = make_user(store, "brief-idle-gap")
    other = make_user(store, "brief-idle-gap-other")
    store.update_notification_type_preference(
        auth["id"], "brief", True, frequency_cap=1, window_minutes=60, now=NOW
    )
    with store.lock, store.db:
        store.db.execute(
            """
            INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
            VALUES(?,?,?,'pending',?,NULL)
            """,
            ("synthetic-idle-pending", auth["id"], NOW - 60, NOW),
        )
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=1, next_at=NOW, now=NOW
    )
    # Idle far beyond any bounded catch-up loop (20,000 missed minutes):
    # the ready pending brief must claim exactly once, not roll back when
    # the schedule catch-up is computed, and next_at lands in the future.
    idle_now = NOW + 20_000 * 60
    claimed = store.claim_due_briefs(auth["id"], idle_now)
    assert [item["id"] for item in claimed["items"]] == ["synthetic-idle-pending"]
    schedule = store.get_brief_schedule(auth["id"])
    assert idle_now < schedule["next_at"] <= idle_now + 60
    assert store.claim_due_briefs(auth["id"], idle_now)["items"] == []
    # Another owner is unaffected by this owner's idle gap and cap.
    store.set_brief_schedule(
        other["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(other["id"], idle_now)["items"]) == 1


def test_brief_cap_lowered_below_claim_count_defers_to_real_expiry(tmp_path):
    store = Store(tmp_path / "brief-cap-lowered.db")
    auth = make_user(store, "brief-cap-lowered")
    other = make_user(store, "brief-cap-lowered-other")
    store.update_notification_type_preference(
        auth["id"], "brief", True, frequency_cap=5, window_minutes=60, now=NOW
    )
    with store.lock, store.db:
        store.db.executemany(
            """
            INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
            VALUES(?,?,?,'claimed',?,?)
            """,
            [
                (f"synthetic-claim-{index}", auth["id"], NOW + index * 600,
                 NOW, NOW + index * 600)
                for index in range(3)
            ],
        )
        store.db.execute(
            """
            INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
            VALUES(?,?,?,'pending',?,NULL)
            """,
            ("synthetic-cap-pending", auth["id"], NOW + 1300, NOW),
        )
    # Lower the cap below the in-window count (3 claims, cap 1): delivery
    # is allowed only when the last of the three claims ages out.
    store.update_notification_type_preference(
        auth["id"], "brief", True, frequency_cap=1, window_minutes=60, now=NOW + 1300
    )
    store.set_brief_schedule(
        auth["id"], True, interval_minutes=60, next_at=NOW + 100_000, now=NOW
    )
    deferred = store.claim_due_briefs(auth["id"], NOW + 1300)
    assert deferred["items"] == []
    assert deferred["deferred"][0]["reason"] == "frequency_cap"
    assert deferred["deferred"][0]["deliver_at"] == NOW + 1200 + 3600
    # The oldest claim expiring is not enough while the count stays >= cap.
    still = store.claim_due_briefs(auth["id"], NOW + 3600)
    assert still["items"] == []
    assert still["deferred"][0]["deliver_at"] == NOW + 1200 + 3600
    # Another owner claims on its own controls meanwhile.
    store.set_brief_schedule(
        other["id"], True, interval_minutes=60, next_at=NOW - 1, now=NOW
    )
    assert len(store.claim_due_briefs(other["id"], NOW + 3600)["items"]) == 1
    # At the real expiry the held slot claims exactly once.
    claimed = store.claim_due_briefs(auth["id"], NOW + 1200 + 3600)
    assert [item["id"] for item in claimed["items"]] == ["synthetic-cap-pending"]
    assert store.claim_due_briefs(auth["id"], NOW + 1201 + 3600)["items"] == []
