from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from rex.scheduling import ScheduleError, parse_clock, quiet_info, resolve_local
from rex.store import Store, StoreError


def test_overnight_quiet_window_releases_at_next_local_end():
    zone = ZoneInfo("Asia/Damascus")
    now = datetime(2026, 12, 18, 23, 30, tzinfo=zone).timestamp()
    expected = datetime(2026, 12, 19, 6, 0, tzinfo=zone).timestamp()
    result = quiet_info(now, "Asia/Damascus", 22 * 60, 6 * 60)
    assert result == {"quiet": True, "deliver_at": expected}
    assert quiet_info(expected, "Asia/Damascus", 22 * 60, 6 * 60) == {
        "quiet": False,
        "deliver_at": None,
    }


def test_dst_gap_and_fold_are_resolved_deterministically():
    zone = ZoneInfo("America/New_York")
    gap = resolve_local(datetime(2026, 3, 8, 2, 30), zone)
    assert gap.replace(tzinfo=None) == datetime(2026, 3, 8, 3, 0)
    assert datetime.fromtimestamp(gap.timestamp(), zone).replace(tzinfo=None) == gap.replace(tzinfo=None)

    fold = resolve_local(datetime(2026, 11, 1, 1, 30), zone)
    assert fold.fold == 0
    assert fold.utcoffset().total_seconds() == -4 * 60 * 60
    with pytest.raises(ScheduleError):
        parse_clock("25:00")
    with pytest.raises(ScheduleError):
        parse_clock("22")


def test_quiet_hours_defer_task_without_claiming_it(tmp_path):
    zone = ZoneInfo("Asia/Damascus")
    now = datetime(2026, 12, 18, 23, 30, tzinfo=zone).timestamp()
    release = datetime(2026, 12, 19, 6, 0, tzinfo=zone).timestamp()
    store = Store(tmp_path / "quiet.db")
    auth = store.create_user("quiet-user", "synthetic-password", now=now)
    store.update_notification_preferences(
        auth["id"], "Asia/Damascus", True, 22 * 60, 6 * 60, now
    )
    task = store.create_task(auth["id"], "night reminder", now - 1, now=now)

    deferred = store.deliver_due(auth["id"], now)
    assert deferred["claimed"] == []
    assert deferred["notifications"] == []
    assert deferred["quiet_hours"] is True
    assert len(deferred["deferred"]) == 1
    assert deferred["deferred"][0]["deliver_at"] == release
    assert store.get_task(auth["id"], task["id"])["status"] == "pending"
    assert store.list_notifications(auth["id"]) == []

    delivered = store.deliver_due(auth["id"], release)
    assert delivered["quiet_hours"] is False
    assert len(delivered["notifications"]) == 1
    assert store.get_task(auth["id"], task["id"])["status"] == "fired"
    assert store.deliver_due(auth["id"], release)["notifications"] == []
    assert store.verify_audit(auth["id"])


def test_snoozed_notification_is_also_deferred_during_quiet_hours(tmp_path):
    zone = ZoneInfo("Asia/Damascus")
    daytime = datetime(2026, 12, 18, 12, 0, tzinfo=zone).timestamp()
    night = datetime(2026, 12, 18, 23, 0, tzinfo=zone).timestamp()
    release = datetime(2026, 12, 19, 6, 0, tzinfo=zone).timestamp()
    store = Store(tmp_path / "quiet-snooze.db")
    auth = store.create_user("quiet-snooze-user", "synthetic-password", now=daytime)
    store.update_notification_preferences(
        auth["id"], "Asia/Damascus", True, 22 * 60, 6 * 60, daytime
    )
    store.create_task(auth["id"], "snoozed reminder", daytime - 1, now=daytime)
    store.deliver_due(auth["id"], daytime)
    notification = store.list_notifications(auth["id"])[0]
    # Snooze from 22:55 for five minutes, landing inside the quiet window.
    snooze_at = datetime(2026, 12, 18, 22, 55, tzinfo=zone).timestamp()
    store.snooze_notification(auth["id"], notification["id"], 5, snooze_at)

    deferred = store.deliver_due(auth["id"], night)
    assert deferred["notifications"] == []
    assert len(deferred["deferred"]) == 1
    assert deferred["deferred"][0]["kind"] == "notification"
    delivered = store.deliver_due(auth["id"], release)
    assert len(delivered["notifications"]) == 1
    assert store.get_notification(auth["id"], notification["id"])["status"] == "unread"


def test_preferences_are_validated_and_user_scoped(tmp_path):
    store = Store(tmp_path / "preferences.db")
    first = store.create_user("preference-one", "synthetic-password", now=0)
    second = store.create_user("preference-two", "synthetic-password", now=0)
    store.update_notification_preferences(
        first["id"], "UTC", True, 22 * 60, 6 * 60, now=1
    )
    assert store.get_notification_preferences(second["id"])["quiet_enabled"] is False
    with pytest.raises(StoreError):
        store.update_notification_preferences(
            first["id"], "Not/A_Zone", True, 22 * 60, 6 * 60, now=2
        )
    with pytest.raises(StoreError):
        store.update_notification_preferences(
            first["id"], "UTC", True, 22 * 60, 22 * 60, now=2
        )
    assert store.verify_audit(first["id"])


def test_notification_preferences_round_trip_in_backup(tmp_path):
    source = Store(tmp_path / "source.db")
    auth = source.create_user("preference-backup", "synthetic-password", now=0)
    source.update_notification_preferences(
        auth["id"], "Europe/Berlin", True, 21 * 60, 7 * 60, now=1
    )
    backup = source.export_data(auth["id"], now=2)
    assert backup["notification_preferences"]["timezone"] == "Europe/Berlin"

    target = Store(tmp_path / "target.db")
    target_auth = target.create_user("preference-target", "synthetic-password", now=0)
    target.restore_data(target_auth["id"], backup, now=3)
    restored = target.get_notification_preferences(target_auth["id"])
    assert restored["timezone"] == "Europe/Berlin"
    assert restored["quiet_enabled"] is True
    assert restored["quiet_start"] == 21 * 60
    assert restored["quiet_end"] == 7 * 60
