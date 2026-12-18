from datetime import datetime, timezone

from rex.store import Store

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_digest_delay_releases_once_and_survives_backup(tmp_path):
    source = Store(tmp_path / "digest-source.db")
    auth = make_user(source, "digest-source")
    source.update_notification_type_preference(
        auth["id"], "task", True, digest_after_minutes=5, now=NOW + 1
    )
    task = source.create_task(auth["id"], "digest", NOW - 1, now=NOW + 1)
    created = source.deliver_due(auth["id"], NOW + 2)
    assert len(created["claimed"]) == 1
    assert created["notifications"] == []
    assert created["deferred"][0]["reason"] == "digest"
    row = source.list_notifications(auth["id"])[0]
    assert row["status"] == "digest"
    assert row["due_at"] == NOW + 302
    assert source.get_task(auth["id"], task["id"])["status"] == "fired"

    target = Store(tmp_path / "digest-target.db")
    target_auth = make_user(target, "digest-target")
    target.restore_data(target_auth["id"], source.export_data(auth["id"], NOW + 3), NOW + 4)
    assert target.list_notifications(target_auth["id"])[0]["status"] == "digest"
    assert target.deliver_due(target_auth["id"], NOW + 301)["notifications"] == []
    released = target.deliver_due(target_auth["id"], NOW + 302)
    assert len(released["notifications"]) == 1
    assert released["notifications"][0]["status"] == "unread"
    assert target.deliver_due(target_auth["id"], NOW + 303)["notifications"] == []
    history = target.get_notification(target_auth["id"], row["id"])["history"]
    assert [event["action"] for event in history] == ["digest_delivered"]
    assert target.verify_audit(target_auth["id"])


def test_frequency_cap_defers_task_and_releases_after_window(tmp_path):
    store = Store(tmp_path / "frequency.db")
    auth = make_user(store, "frequency-user")
    store.update_notification_type_preference(
        auth["id"], "task", True, frequency_cap=1, window_minutes=60, now=NOW + 1
    )
    first = store.create_task(auth["id"], "first", NOW - 1, now=NOW + 1)
    assert len(store.deliver_due(auth["id"], NOW + 2)["notifications"]) == 1
    second = store.create_task(auth["id"], "second", NOW - 1, now=NOW + 2)
    capped = store.deliver_due(auth["id"], NOW + 3)
    assert capped["claimed"] == [] and capped["notifications"] == []
    assert capped["deferred"][0]["reason"] == "frequency_cap"
    assert capped["deferred"][0]["deliver_at"] == NOW + 3603
    assert store.get_task(auth["id"], second["id"])["status"] == "pending"
    assert len(store.list_notifications(auth["id"])) == 1
    released = store.deliver_due(auth["id"], NOW + 3603)
    assert len(released["notifications"]) == 1
    assert released["notifications"][0]["task_id"] == second["id"]
    assert store.get_task(auth["id"], first["id"])["status"] == "fired"
    assert len(store.list_notifications(auth["id"])) == 2
    assert store.verify_audit(auth["id"])


def test_digest_is_deferred_during_quiet_hours(tmp_path):
    zone = timezone.utc
    day = datetime(2026, 12, 18, 12, 0, tzinfo=zone).timestamp()
    night = datetime(2026, 12, 18, 23, 0, tzinfo=zone).timestamp()
    release = datetime(2026, 12, 19, 6, 0, tzinfo=zone).timestamp()
    store = Store(tmp_path / "digest-quiet.db")
    auth = store.create_user("digest-quiet", "synthetic-password", now=day)
    store.update_notification_preferences(auth["id"], "UTC", True, 22 * 60, 6 * 60, day)
    store.update_notification_type_preference(
        auth["id"], "task", True, digest_after_minutes=5, now=day + 1
    )
    store.create_task(auth["id"], "quiet digest", day - 1, now=day + 1)
    assert len(store.deliver_due(auth["id"], day + 2)["deferred"]) == 1
    deferred = store.deliver_due(auth["id"], night)
    assert deferred["notifications"] == []
    assert deferred["deferred"][0]["reason"] == "quiet_hours"
    assert store.list_notifications(auth["id"])[0]["status"] == "digest"
    released = store.deliver_due(auth["id"], release)
    assert len(released["notifications"]) == 1
    assert released["notifications"][0]["status"] == "unread"


def test_disabled_type_retains_due_digest_until_reenabled(tmp_path):
    store = Store(tmp_path / "digest-disabled.db")
    auth = make_user(store, "digest-disabled")
    store.update_notification_type_preference(
        auth["id"], "task", True, digest_after_minutes=5, now=NOW + 1
    )
    store.create_task(auth["id"], "held digest", NOW - 1, now=NOW + 1)
    store.deliver_due(auth["id"], NOW + 2)
    store.update_notification_type_preference(auth["id"], "task", False, now=NOW + 3)
    deferred = store.deliver_due(auth["id"], NOW + 302)
    assert deferred["notifications"] == []
    assert deferred["deferred"][0]["reason"] == "type_disabled"
    assert store.list_notifications(auth["id"])[0]["status"] == "digest"
    store.update_notification_type_preference(auth["id"], "task", True, now=NOW + 303)
    assert len(store.deliver_due(auth["id"], NOW + 304)["notifications"]) == 1
