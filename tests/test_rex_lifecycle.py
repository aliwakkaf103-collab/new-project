import pytest

from rex.store import Store, StoreError, TaskError

NOW = 1_800_000_000.0
DAY = 86_400.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_task_creation_is_idempotent_and_lists_are_tenant_scoped(tmp_path):
    store = Store(tmp_path / "lifecycle.db")
    first = make_user(store, "lifecycle-first")
    second = make_user(store, "lifecycle-second")
    created = store.create_task(
        first["id"], "work task", NOW + 100, now=NOW + 1,
        list_name="work", priority=4, position=2, idempotency_key="request-1",
    )
    replay = store.create_task(
        first["id"], "work task", NOW + 100, now=NOW + 2,
        list_name="work", priority=4, position=2, idempotency_key="request-1",
    )
    assert replay["id"] == created["id"]
    assert replay["idempotent_replay"] is True
    assert len(store.list_tasks(first["id"])) == 1
    with pytest.raises(StoreError):
        store.create_task(
            first["id"], "different task", NOW + 100, now=NOW + 3,
            list_name="work", priority=4, position=2, idempotency_key="request-1",
        )
    store.create_task(
        first["id"], "personal task", NOW + 50, now=NOW + 1, list_name="personal"
    )
    other = store.create_task(
        second["id"], "private task", NOW - 1, now=NOW + 1, list_name="work"
    )
    assert [row["title"] for row in store.list_tasks(first["id"], list_name="work")] == [
        "work task"
    ]
    assert store.get_task(second["id"], created["id"]) is None
    assert store.get_task(first["id"], other["id"]) is None


def test_list_priority_manual_and_overdue_ordering_explain_ranks(tmp_path):
    store = Store(tmp_path / "ordering.db")
    auth = make_user(store, "ordering-user")
    overdue = store.create_task(auth["id"], "overdue", NOW - 1, now=NOW, priority=0)
    high = store.create_task(auth["id"], "high", NOW + 100, now=NOW, priority=8)
    later = store.create_task(auth["id"], "later", NOW + 200, now=NOW, priority=1)
    ranked = store.list_tasks(auth["id"], sort="priority", now=NOW)
    assert [row["id"] for row in ranked] == [overdue["id"], high["id"], later["id"]]
    assert ranked[0]["rank_reason"] == "overdue_first"
    assert ranked[1]["rank_reason"] == "priority_8"
    manual = store.list_tasks(auth["id"], sort="manual")
    assert [row["id"] for row in manual] == [overdue["id"], high["id"], later["id"]]
    assert [row["id"] for row in store.list_tasks(auth["id"], overdue=True, now=NOW)] == [
        overdue["id"]
    ]
    with pytest.raises(StoreError):
        store.list_tasks(auth["id"], sort="unknown")


def test_occurrence_completion_reschedule_cancel_and_one_time_undo(tmp_path):
    store = Store(tmp_path / "occurrences.db")
    auth = make_user(store, "occurrence-user")
    task = store.create_task(
        auth["id"], "daily occurrence", NOW, 1440, now=NOW,
        recurrence="daily", timezone_name="UTC",
    )
    store.deliver_due(auth["id"], NOW)
    occurrences = store.list_task_occurrences(auth["id"], task["id"])
    assert [row["status"] for row in occurrences] == ["fired", "pending"]
    first_key = occurrences[0]["occurrence_key"]
    completed = store.complete_occurrence(auth["id"], task["id"], first_key, NOW + 1)
    assert completed["series_preserved"] is True
    assert store.get_task(auth["id"], task["id"])["status"] == "pending"
    assert store.list_notifications(auth["id"])[0]["status"] == "read"

    next_occurrence = store.list_task_occurrences(auth["id"], task["id"])[-1]
    # Moving one occurrence stays before the next series slot;
    # at/past it would drop that occurrence and is rejected.
    moved = store.reschedule_occurrence(
        auth["id"], task["id"], next_occurrence["occurrence_key"],
        NOW + 2 * DAY - 3600, NOW + 2
    )
    assert moved["occurrence"]["due_at"] == NOW + 2 * DAY - 3600
    assert moved["task"]["due_at"] == NOW + 2 * DAY - 3600
    cancelled = store.cancel_occurrence(
        auth["id"], task["id"], next_occurrence["occurrence_key"], NOW + 3
    )
    assert cancelled["occurrence"]["status"] == "cancelled"
    assert cancelled["series_preserved"] is True
    assert store.get_task(auth["id"], task["id"])["status"] == "pending"

    once = store.create_task(auth["id"], "once", NOW - 1, now=NOW)
    store.deliver_due(auth["id"], NOW)
    once_occurrence = store.list_task_occurrences(auth["id"], once["id"])[0]
    store.complete_occurrence(auth["id"], once["id"], once_occurrence["occurrence_key"], NOW + 4)
    assert store.get_task(auth["id"], once["id"])["status"] == "done"
    undone = store.undo_task(auth["id"], once["id"], NOW + 5)
    assert undone["item"]["status"] == "fired"
    assert store.list_task_occurrences(auth["id"], once["id"])[0]["status"] == "fired"


def test_delete_undo_and_backup_restore_preserve_lifecycle_history(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = make_user(source, "history-source")
    task = source.create_task(
        auth["id"], "original", NOW + 100, now=NOW + 1,
        list_name="work", priority=3, idempotency_key="history-key",
    )
    source.update_task(auth["id"], task["id"], title="changed", now=NOW + 2)
    assert source.delete_task(auth["id"], task["id"], NOW + 3)
    assert source.undo_task(auth["id"], task["id"], NOW + 4)["item"]["title"] == "changed"
    backup = source.export_data(auth["id"], NOW + 5)
    assert backup["tasks"][0]["list_name"] == "work"
    assert backup["tasks"][0]["priority"] == 3
    assert backup["task_history"]

    target = Store(tmp_path / "target.db")
    target_auth = make_user(target, "history-target")
    target.restore_data(target_auth["id"], backup, NOW + 6)
    restored = target.list_tasks(target_auth["id"])[0]
    assert restored["idempotency_key"] == "history-key"
    assert restored["list_name"] == "work"
    assert len(target.list_task_occurrences(target_auth["id"], restored["id"])) == 1
    assert target.undo_task(target_auth["id"], restored["id"], NOW + 7)["item"]["title"] == "original"
    assert target.verify_audit(target_auth["id"])


def test_follow_up_reports_overdue_tasks_and_local_reminders_only(tmp_path):
    store = Store(tmp_path / "follow-up.db")
    auth = make_user(store, "follow-up-user")
    other = make_user(store, "follow-up-other")
    overdue = store.create_task(auth["id"], "overdue follow-up", NOW - 10, now=NOW)
    store.create_task(auth["id"], "future", NOW + 10, now=NOW)
    store.create_task(other["id"], "other overdue", NOW - 10, now=NOW)
    result = store.follow_up(auth["id"], days=7, now=NOW)
    assert [row["id"] for row in result["tasks"]] == [overdue["id"]]
    assert result["counts"]["tasks"] == 1
    store.deliver_due(auth["id"], NOW)
    result = store.follow_up(auth["id"], days=7, now=NOW)
    assert result["counts"]["tasks"] == 1
    assert result["counts"]["reminders"] == 1
    assert result["reminders"][0]["task_id"] == overdue["id"]
    assert [row["id"] for row in store.list_tasks(auth["id"], overdue=True, now=NOW)] == [
        overdue["id"]
    ]
    assert result["live"] is False
    assert len(result["promises"]) == 1
    assert result["promises"][0]["task_id"] == overdue["id"]
    assert result["counts"]["promises"] == 1


def test_fired_occurrence_can_be_rescheduled_after_read(tmp_path):
    store = Store(tmp_path / "reschedule-fired.db")
    auth = make_user(store, "reschedule-fired-user")
    task = store.create_task(auth["id"], "fired once", NOW - 1, now=NOW)
    store.deliver_due(auth["id"], NOW)
    occurrence = store.list_task_occurrences(auth["id"], task["id"])[0]
    notification = store.list_notifications(auth["id"])[0]
    store.mark_notification_read(auth["id"], notification["id"], NOW + 1)
    moved = store.reschedule_occurrence(
        auth["id"], task["id"], occurrence["occurrence_key"], NOW + 100, NOW + 2
    )
    assert moved["task"]["status"] == "pending"
    assert moved["occurrence"]["status"] == "pending"
    # The fired one-time notification is deferred to the new time,
    # not unread immediately with a future due time; the scheduler
    # then delivers it exactly once at that time.
    restored_note = store.list_notifications(auth["id"])[0]
    assert restored_note["status"] == "snoozed"
    assert restored_note["due_at"] == NOW + 100
    assert store.count_unread_notifications(auth["id"]) == 0
    claimed = store.deliver_due(auth["id"], NOW + 100)
    assert len(claimed["claimed"]) == 1
    assert len(claimed["notifications"]) == 1
    assert claimed["notifications"][0]["status"] == "unread"
    assert len(store.list_notifications(auth["id"])) == 1


def test_occurrence_operations_reject_cross_user_access(tmp_path):
    store = Store(tmp_path / "occurrence-scope.db")
    first = make_user(store, "scope-first")
    second = make_user(store, "scope-second")
    task = store.create_task(first["id"], "private", NOW, now=NOW)
    with pytest.raises(TaskError) as error:
        store.complete_occurrence(second["id"], task["id"], "not-an-occurrence", NOW + 1)
    assert error.value.code == "not_found"
