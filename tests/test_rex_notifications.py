import pytest

from rex.store import NotificationError, Store

NOW = 1_700_000_000.0


def make_user(store: Store, name: str = "notification-user"):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_occurrence_is_persistent_and_not_duplicated_after_reopen(tmp_path):
    path = tmp_path / "notifications.db"
    store = Store(path)
    auth = make_user(store)
    once = store.create_task(auth["id"], "once", NOW - 1, now=NOW)
    recurring = store.create_task(auth["id"], "recurring", NOW - 1, 60, now=NOW)

    first = store.deliver_due(auth["id"], NOW)
    assert {row["id"] for row in first["claimed"]} == {once["id"], recurring["id"]}
    assert len(first["notifications"]) == 2
    assert store.deliver_due(auth["id"], NOW)["notifications"] == []
    assert len(store.list_notifications(auth["id"])) == 2
    store.close()

    reopened = Store(path)
    assert reopened.deliver_due(auth["id"], NOW)["notifications"] == []
    assert len(reopened.list_notifications(auth["id"])) == 2
    assert reopened.get_task(auth["id"], once["id"])["status"] == "fired"
    assert reopened.get_task(auth["id"], recurring["id"])["due_at"] > NOW
    assert reopened.verify_audit(auth["id"])


def test_snooze_retains_original_time_and_delivers_once(tmp_path):
    store = Store(tmp_path / "notifications.db")
    auth = make_user(store)
    task = store.create_task(auth["id"], "snooze me", NOW - 1, now=NOW)
    store.deliver_due(auth["id"], NOW)
    notification = store.list_notifications(auth["id"])[0]
    original = notification["original_due_at"]

    snoozed = store.snooze_notification(auth["id"], notification["id"], 15, NOW + 1)
    assert snoozed["status"] == "snoozed"
    assert snoozed["original_due_at"] == original
    assert snoozed["due_at"] == NOW + 901
    assert store.deliver_due(auth["id"], NOW + 2)["notifications"] == []
    delivered = store.deliver_due(auth["id"], NOW + 901)
    assert len(delivered["notifications"]) == 1
    assert delivered["notifications"][0]["status"] == "unread"
    assert store.deliver_due(auth["id"], NOW + 901)["notifications"] == []
    history = store.get_notification(auth["id"], notification["id"])["history"]
    assert [event["action"] for event in history] == ["snoozed", "snooze_delivered"]
    assert history[0]["original_due_at"] == original
    assert store.mark_notification_read(auth["id"], notification["id"], NOW + 902)["status"] == "read"
    with pytest.raises(NotificationError):
        store.snooze_notification(auth["id"], notification["id"], 15, NOW + 903)
    with pytest.raises(NotificationError) as invalid:
        store.snooze_notification(auth["id"], notification["id"], 7, NOW + 903)
    assert invalid.value.code == "invalid_snooze"
    assert task["id"] == notification["task_id"]


def test_notification_backup_restores_history_and_occurrence_deduplication(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = make_user(source, "source-notification")
    task = source.create_task(auth["id"], "backup reminder", NOW - 1, now=NOW)
    source.deliver_due(auth["id"], NOW)
    notification = source.list_notifications(auth["id"])[0]
    source.snooze_notification(auth["id"], notification["id"], 5, NOW + 1)
    backup = source.export_data(auth["id"], NOW + 2)
    assert backup["notifications"][0]["history"][0]["action"] == "snoozed"

    target = Store(tmp_path / "target.db")
    target_auth = make_user(target, "target-notification")
    counts = target.restore_data(target_auth["id"], backup, NOW + 3)
    assert counts["notifications"] == 1
    restored = target.list_notifications(target_auth["id"])[0]
    assert restored["status"] == "snoozed"
    assert restored["history"][0]["action"] == "snoozed"
    restored_task = target.get_task(target_auth["id"], restored["task_id"])
    assert restored_task["id"] == task["id"]

    # Simulate a retry of the same occurrence after restore.  The occurrence
    # ledger, rather than the mutable task status, prevents a second inbox row.
    target.update_task(
        target_auth["id"],
        restored_task["id"],
        status="pending",
        due_at=NOW - 1,
        now=NOW + 4,
    )
    result = target.deliver_due(target_auth["id"], NOW + 4)
    assert len(result["claimed"]) == 1
    assert result["notifications"] == []
    assert len(target.list_notifications(target_auth["id"])) == 1
    assert target.verify_audit(target_auth["id"])


def test_notifications_are_user_scoped(tmp_path):
    store = Store(tmp_path / "notifications.db")
    first = make_user(store, "notification-one")
    second = make_user(store, "notification-two")
    task = store.create_task(first["id"], "private reminder", NOW - 1, now=NOW)
    store.deliver_due(first["id"], NOW)
    notification = store.list_notifications(first["id"])[0]
    assert store.list_notifications(second["id"]) == []
    assert store.get_notification(second["id"], notification["id"]) is None
    with pytest.raises(NotificationError) as error:
        store.snooze_notification(second["id"], notification["id"], 5, NOW + 1)
    assert error.value.code == "not_found"
    assert store.get_task(first["id"], task["id"])["status"] == "fired"
