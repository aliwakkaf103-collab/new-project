import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from rex.scheduling import make_recurrence_anchor, next_occurrence
from rex.store import Store


def test_v4_task_schema_migrates_without_losing_interval_defaults(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE users(id TEXT PRIMARY KEY,name TEXT NOT NULL UNIQUE,password TEXT NOT NULL,created_at REAL NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,title TEXT NOT NULL,due_at REAL NOT NULL,status TEXT NOT NULL,repeat_minutes INTEGER NOT NULL DEFAULT 0,created_at REAL NOT NULL,updated_at REAL NOT NULL,last_fired_at REAL);
        INSERT INTO tasks VALUES('once','user','once',1,'pending',0,0,0,NULL);
        INSERT INTO tasks VALUES('interval','user','interval',1,'pending',60,0,0,NULL);
        PRAGMA user_version=4;
        """
    )
    connection.close()
    store = Store(path)
    columns = {row["name"] for row in store.db.execute("PRAGMA table_info(tasks)")}
    assert {"recurrence", "timezone", "recurrence_anchor"} <= columns
    assert store.db.execute("PRAGMA user_version").fetchone()[0] == 8
    assert store.db.execute("SELECT COUNT(*) FROM task_occurrences").fetchone()[0] == 2
    assert store.db.execute("SELECT recurrence FROM tasks WHERE id='once'").fetchone()[0] == "none"
    assert store.db.execute("SELECT recurrence FROM tasks WHERE id='interval'").fetchone()[0] == "interval"


def test_daily_task_keeps_local_time_across_spring_forward(tmp_path):
    zone = ZoneInfo("America/New_York")
    initial = datetime(2026, 3, 7, 9, 0, tzinfo=zone).timestamp()
    expected_next = datetime(2026, 3, 8, 9, 0, tzinfo=zone).timestamp()
    following = datetime(2026, 3, 9, 9, 0, tzinfo=zone).timestamp()
    store = Store(tmp_path / "dst.db")
    auth = store.create_user("dst-user", "synthetic-password", now=initial - 1)
    task = store.create_task(
        auth["id"],
        "daily standup",
        initial,
        1440,
        now=initial - 1,
        recurrence="daily",
        timezone_name="America/New_York",
    )
    assert task["recurrence"] == "daily"
    assert task["recurrence_anchor"] == "2026-03-07T09:00:00"

    first = store.deliver_due(auth["id"], initial)
    assert len(first["notifications"]) == 1
    updated = store.get_task(auth["id"], task["id"])
    assert updated["due_at"] == expected_next
    assert updated["recurrence_anchor"] == "2026-03-08T09:00:00"
    assert datetime.fromtimestamp(updated["due_at"], zone).hour == 9

    second = store.deliver_due(auth["id"], expected_next)
    assert len(second["notifications"]) == 1
    assert store.get_task(auth["id"], task["id"])["due_at"] == following
    assert len(store.list_notifications(auth["id"])) == 2
    assert store.deliver_due(auth["id"], expected_next)["notifications"] == []
    assert store.verify_audit(auth["id"])


def test_nonexistent_local_occurrence_does_not_drift_following_days(tmp_path):
    zone = ZoneInfo("America/New_York")
    initial = datetime(2026, 3, 7, 2, 30, tzinfo=zone).timestamp()
    gap_occurrence = datetime(2026, 3, 8, 3, 0, tzinfo=zone).timestamp()
    following = datetime(2026, 3, 9, 2, 30, tzinfo=zone).timestamp()
    store = Store(tmp_path / "gap.db")
    auth = store.create_user("gap-user", "synthetic-password", now=initial - 1)
    task = store.create_task(
        auth["id"],
        "gap reminder",
        initial,
        1440,
        now=initial - 1,
        recurrence="daily",
        timezone_name="America/New_York",
    )
    store.deliver_due(auth["id"], initial)
    updated = store.get_task(auth["id"], task["id"])
    assert updated["due_at"] == gap_occurrence
    # The actual occurrence moved to 03:00, but the intended anchor stayed 02:30.
    assert updated["recurrence_anchor"] == "2026-03-08T02:30:00"
    store.deliver_due(auth["id"], gap_occurrence)
    following_task = store.get_task(auth["id"], task["id"])
    assert following_task["due_at"] == following
    assert datetime.fromtimestamp(following_task["due_at"], zone).hour == 2
    assert datetime.fromtimestamp(following_task["due_at"], zone).minute == 30


def test_weekly_and_interval_rules_have_distinct_dst_semantics():
    zone = ZoneInfo("America/New_York")
    october = datetime(2026, 10, 31, 9, 0, tzinfo=zone).timestamp()
    anchor = make_recurrence_anchor(october, "America/New_York")
    weekly_due, weekly_anchor = next_occurrence(
        october, "weekly", "America/New_York", anchor, 10_080
    )
    assert datetime.fromtimestamp(weekly_due, zone).isoformat() == "2026-11-07T09:00:00-05:00"
    assert weekly_anchor == "2026-11-07T09:00:00"

    interval_due, interval_anchor = next_occurrence(
        october, "interval", "America/New_York", None, 1440
    )
    assert interval_due == october + 86_400
    assert interval_anchor is None
    # Elapsed 24 hours ends at 08:00 local after the fall-back transition.
    assert datetime.fromtimestamp(interval_due, zone).hour == 8


def test_overdue_occurrences_remain_queued_and_fire_once_each(tmp_path):
    zone = ZoneInfo("UTC")
    first = datetime(2026, 1, 1, 9, 0, tzinfo=zone).timestamp()
    now = datetime(2026, 1, 3, 9, 0, tzinfo=zone).timestamp()
    store = Store(tmp_path / "queue.db")
    auth = store.create_user("queue-user", "synthetic-password", now=first - 1)
    task = store.create_task(
        auth["id"], "queued daily", first, 1440, now=first - 1,
        recurrence="daily", timezone_name="UTC",
    )
    first_result = store.deliver_due(auth["id"], now)
    assert first_result["remaining_due"] == 1
    second_result = store.deliver_due(auth["id"], now)
    assert second_result["remaining_due"] == 1
    third_result = store.deliver_due(auth["id"], now)
    assert third_result["remaining_due"] == 0
    assert len(store.list_notifications(auth["id"])) == 3
    assert store.deliver_due(auth["id"], now)["notifications"] == []
    assert store.get_task(auth["id"], task["id"])["due_at"] > now


def test_recurrence_metadata_survives_backup_restore(tmp_path):
    zone = ZoneInfo("America/New_York")
    initial = datetime(2026, 3, 7, 9, 0, tzinfo=zone).timestamp()
    source = Store(tmp_path / "source.db")
    auth = source.create_user("recurrence-source", "synthetic-password", now=initial - 1)
    task = source.create_task(
        auth["id"], "backup daily", initial, 1440, now=initial - 1,
        recurrence="daily", timezone_name="America/New_York",
    )
    backup = source.export_data(auth["id"], now=initial)
    assert backup["tasks"][0]["recurrence"] == "daily"
    assert backup["tasks"][0]["recurrence_anchor"] == task["recurrence_anchor"]

    target = Store(tmp_path / "target.db")
    target_auth = target.create_user("recurrence-target", "synthetic-password", now=initial - 1)
    target.restore_data(target_auth["id"], backup, now=initial)
    restored = target.list_tasks(target_auth["id"])[0]
    assert restored["recurrence"] == "daily"
    assert restored["timezone"] == "America/New_York"
    assert restored["recurrence_anchor"] == task["recurrence_anchor"]
    target.deliver_due(target_auth["id"], initial)
    assert datetime.fromtimestamp(
        target.get_task(target_auth["id"], restored["id"])["due_at"], zone
    ).isoformat() == "2026-03-08T09:00:00-04:00"
