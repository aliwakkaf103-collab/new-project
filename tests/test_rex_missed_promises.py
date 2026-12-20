import copy
import json

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.missed_promises import (
    MAX_MISSED_PROMISE_STATES,
    MissedPromiseError,
)
from rex.personal import build_local_brief
from rex.store import Store, StoreError

NOW = 1_700_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def overdue_task(store: Store, user_id: str, title: str = "overdue", **kwargs):
    return store.create_task(user_id, title, NOW - 10, now=NOW, **kwargs)


def seed_overdue_occurrences(
    store: Store, user_id: str, title: str, count: int, state_count: int = 0
):
    """Seed synthetic occurrence rows without thousands of API calls."""
    task = store.create_task(user_id, title, NOW + 10_000, now=NOW)
    # Keep the synthetic occurrence list isolated from the task-creation row and
    # its snapshot; the backup validator has its own per-task occurrence cap.
    store.db.execute("DELETE FROM task_occurrences WHERE task_id=?", (task["id"],))
    store.db.execute("DELETE FROM task_history WHERE task_id=?", (task["id"],))
    rows = []
    for index in range(count):
        due_at = NOW - 1_000 - index
        occurrence_key = f"{task['id']}:{due_at:.6f}"
        rows.append({
            "task_id": task["id"], "occurrence_key": occurrence_key,
            "due_at": due_at, "promise_id": store.missed_promise_id(occurrence_key),
        })
    store.db.executemany(
        """
        INSERT INTO task_occurrences(
            task_id,occurrence_key,due_at,status,created_at,completed_at
        ) VALUES(?,?,?,'fired',?,?)
        """,
        [
            (row["task_id"], row["occurrence_key"], row["due_at"], NOW, NOW)
            for row in rows
        ],
    )
    store.db.executemany(
        """
        INSERT INTO missed_promise_states(
            user_id,task_id,occurrence_key,due_at,acknowledged_at,
            snoozed_until,created_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?)
        """,
        [
            (
                user_id, row["task_id"], row["occurrence_key"], row["due_at"],
                NOW, None, NOW, NOW,
            )
            for row in rows[:state_count]
        ],
    )
    store.db.commit()
    return task, rows


def test_missed_promises_deduplicate_task_and_reminder_and_are_owner_scoped(tmp_path):
    store = Store(tmp_path / "missed-scope.db")
    first = make_user(store, "missed-first")
    second = make_user(store, "missed-second")
    task = overdue_task(store, first["id"], "private commitment")
    overdue_task(store, second["id"], "other commitment")
    store.create_task(first["id"], "future", NOW + 100, now=NOW)

    before = store.list_missed_promises(first["id"], NOW)
    assert len(before) == 1
    assert before[0]["source"] == "task"
    assert before[0]["task_id"] == task["id"]
    assert before[0]["prompt_visible"] is True
    promise_id = before[0]["id"]
    assert promise_id.startswith("missed:")

    store.deliver_due(first["id"], NOW)
    after = store.list_missed_promises(first["id"], NOW)
    assert len(after) == 1
    assert after[0]["id"] == promise_id
    assert after[0]["source"] == "reminder"
    assert after[0]["notification_id"] is not None
    follow = store.follow_up(first["id"], days=7, now=NOW)
    assert follow["counts"] == {"tasks": 1, "reminders": 1, "promises": 1}
    assert [item["id"] for item in follow["promises"]] == [promise_id]
    assert len(store.list_missed_promises(second["id"], NOW)) == 1
    with pytest.raises(MissedPromiseError) as error:
        store.acknowledge_missed_promise(second["id"], promise_id, NOW + 1)
    assert error.value.code == "not_found"
    assert store.list_missed_promises(first["id"], NOW)[0]["status"] == "pending"


def test_prompt_actions_do_not_mutate_task_or_notification(tmp_path):
    store = Store(tmp_path / "missed-actions.db")
    auth = make_user(store, "missed-actions")
    task = overdue_task(store, auth["id"])
    store.deliver_due(auth["id"], NOW)
    notification = store.list_notifications(auth["id"])[0]
    occurrence = store.list_task_occurrences(auth["id"], task["id"])[0]
    item = store.list_missed_promises(auth["id"], NOW)[0]

    snoozed = store.snooze_missed_promise(auth["id"], task["id"], 15, NOW + 1)
    assert snoozed["status"] == "snoozed"
    assert snoozed["snoozed_until"] == NOW + 901
    assert snoozed["external_action"] is False
    assert snoozed["external_delivery"] is False
    assert store.list_missed_promises(auth["id"], NOW + 2)[0]["status"] == "snoozed"
    assert not any(
        row.get("promise_id") == item["id"]
        for row in build_local_brief(store, auth["id"], NOW + 2)["proactive"]
    )
    assert store.get_task(auth["id"], task["id"])["status"] == "fired"
    assert store.get_task(auth["id"], task["id"])["due_at"] == task["due_at"]
    unchanged = store.get_notification(auth["id"], notification["id"])
    assert unchanged["status"] == notification["status"]
    assert unchanged["due_at"] == notification["due_at"]
    assert unchanged["read_at"] == notification["read_at"]
    assert store.list_task_occurrences(auth["id"], task["id"])[0]["due_at"] == occurrence["due_at"]

    assert store.list_missed_promises(auth["id"], NOW + 901)[0]["status"] == "pending"
    acknowledged = store.acknowledge_missed_promise(auth["id"], item["id"], NOW + 902)
    assert acknowledged["status"] == "acknowledged"
    assert acknowledged["acknowledged_at"] == NOW + 902
    assert acknowledged["snoozed_until"] is None
    assert store.list_missed_promises(auth["id"], NOW + 903)[0]["prompt_visible"] is False
    assert not build_local_brief(store, auth["id"], NOW + 903)["proactive"]
    assert store.get_notification(auth["id"], notification["id"])["status"] == "unread"
    assert store.get_task(auth["id"], task["id"])["status"] == "fired"
    with pytest.raises(MissedPromiseError) as error:
        store.snooze_missed_promise(auth["id"], item["id"], 5, NOW + 904)
    assert error.value.code == "invalid_state"
    with pytest.raises(MissedPromiseError) as error:
        store.snooze_missed_promise(auth["id"], item["id"], 7, NOW + 904)
    assert error.value.code == "invalid_snooze"
    assert store.verify_audit(auth["id"])


def test_reading_reminder_and_reminder_snooze_do_not_acknowledge_prompt(tmp_path):
    store = Store(tmp_path / "missed-separation.db")
    auth = make_user(store, "missed-separation")
    task = overdue_task(store, auth["id"])
    store.deliver_due(auth["id"], NOW)
    notification = store.list_notifications(auth["id"])[0]
    item = store.list_missed_promises(auth["id"], NOW)[0]

    store.snooze_notification(auth["id"], notification["id"], 15, NOW + 1)
    assert store.list_missed_promises(auth["id"], NOW + 2)[0]["id"] == item["id"]
    assert store.list_missed_promises(auth["id"], NOW + 2)[0]["status"] == "pending"
    store.deliver_due(auth["id"], NOW + 901)
    store.mark_notification_read(auth["id"], notification["id"], NOW + 902)
    assert store.list_missed_promises(auth["id"], NOW + 903)[0]["status"] == "pending"
    store.complete_occurrence(
        auth["id"], task["id"], item["occurrence_key"], NOW + 904
    )
    assert store.list_missed_promises(auth["id"], NOW + 905) == []


def test_recurring_occurrences_have_independent_stable_ids(tmp_path):
    store = Store(tmp_path / "missed-recurrence.db")
    auth = make_user(store, "missed-recurrence")
    task = overdue_task(store, auth["id"], "recurring", repeat_minutes=60)
    store.deliver_due(auth["id"], NOW)
    first = store.list_missed_promises(auth["id"], NOW)
    assert len(first) == 1
    next_due = store.get_task(auth["id"], task["id"])["due_at"]
    store.deliver_due(auth["id"], next_due)
    occurrence_time = next_due + 1
    occurrences = store.list_missed_promises(auth["id"], occurrence_time)
    assert len(occurrences) == 2
    assert len({item["id"] for item in occurrences}) == 2
    old = next(item for item in occurrences if item["id"] == first[0]["id"])
    store.acknowledge_missed_promise(auth["id"], old["id"], occurrence_time + 1)
    remaining = store.list_missed_promises(auth["id"], occurrence_time + 2)
    assert len(remaining) == 2
    assert {item["status"] for item in remaining} == {"acknowledged", "pending"}
    assert store.verify_audit(auth["id"])


def test_missed_promise_backup_restore_and_legacy_backup(tmp_path):
    source = Store(tmp_path / "missed-source.db")
    auth = make_user(source, "missed-source")
    overdue_task(source, auth["id"])
    source.deliver_due(auth["id"], NOW)
    item = source.list_missed_promises(auth["id"], NOW)[0]
    source.snooze_missed_promise(auth["id"], item["id"], 5, NOW + 1)
    backup = source.export_data(auth["id"], NOW + 2)
    assert len(backup["missed_promise_states"]) == 1
    assert "user_id" not in backup["missed_promise_states"][0]
    assert "synthetic-password" not in json.dumps(backup)

    target = Store(tmp_path / "missed-target.db")
    occupied = make_user(target, "missed-target-occupied")
    # Occupy the exported source IDs with another owner.  The destination
    # restore must allocate fresh task/occurrence IDs and remap prompt state.
    target.restore_data(occupied["id"], backup, NOW + 2)
    target_auth = make_user(target, "missed-target")
    counts = target.restore_data(target_auth["id"], backup, NOW + 3)
    assert counts["missed_promise_states"] == 1
    restored = target.list_missed_promises(target_auth["id"], NOW + 3)
    assert len(restored) == 1
    assert restored[0]["status"] == "snoozed"
    assert restored[0]["snoozed_until"] == NOW + 301
    assert restored[0]["task_id"] != item["task_id"]
    assert restored[0]["occurrence_key"] != item["occurrence_key"]
    restored_state = target.export_missed_promise_states(target_auth["id"])[0]
    assert restored_state["task_id"] == restored[0]["task_id"]
    assert restored_state["occurrence_key"] == restored[0]["occurrence_key"]
    assert len(target.list_missed_promises(occupied["id"], NOW + 3)) == 1
    assert target.verify_audit(target_auth["id"])

    legacy = copy.deepcopy(backup)
    legacy.pop("missed_promise_states")
    legacy.pop("manifest", None)
    legacy_target = Store(tmp_path / "missed-legacy-target.db")
    legacy_auth = make_user(legacy_target, "missed-legacy-target")
    legacy_counts = legacy_target.restore_data(legacy_auth["id"], legacy, NOW + 4)
    assert "missed_promise_states" not in legacy_counts
    assert legacy_target.export_missed_promise_states(legacy_auth["id"]) == []

    invalid = copy.deepcopy(backup)
    invalid["missed_promise_states"][0]["acknowledged_at"] = NOW + 2
    invalid["missed_promise_states"][0]["updated_at"] = NOW + 3
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], invalid, NOW + 5)
    assert len(target.export_missed_promise_states(target_auth["id"])) == 1


def test_v7_additive_migration_and_account_deletion_include_prompt_state(tmp_path):
    path = tmp_path / "missed-migration.db"
    store = Store(path)
    auth = make_user(store, "missed-migration")
    other = make_user(store, "missed-migration-other")
    overdue_task(store, auth["id"])
    overdue_task(store, other["id"])
    first = store.list_missed_promises(auth["id"], NOW)[0]
    second = store.list_missed_promises(other["id"], NOW)[0]
    store.acknowledge_missed_promise(auth["id"], first["id"], NOW + 1)
    store.snooze_missed_promise(other["id"], second["id"], 5, NOW + 1)
    store.db.execute("DROP TABLE missed_promise_states")
    store.db.execute("PRAGMA user_version=7")
    store.close()

    migrated = Store(path)
    assert migrated.db.execute("PRAGMA user_version").fetchone()[0] == 8
    assert migrated.db.execute(
        "SELECT COUNT(*) FROM missed_promise_states"
    ).fetchone()[0] == 0
    # Recreate state after the additive migration and verify deletion ownership.
    first = migrated.list_missed_promises(auth["id"], NOW + 2)[0]
    second = migrated.list_missed_promises(other["id"], NOW + 2)[0]
    migrated.acknowledge_missed_promise(auth["id"], first["id"], NOW + 3)
    migrated.snooze_missed_promise(other["id"], second["id"], 5, NOW + 3)
    preview = migrated.preview_account_deletion(auth["id"])
    assert preview["tables"]["missed_promise_states"] == 1
    result = migrated.delete_user(auth["id"], NOW + 4, confirm=True)
    assert result["remaining_rows"] == 0
    assert migrated.db.execute(
        "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (auth["id"],)
    ).fetchone()[0] == 0
    assert migrated.db.execute(
        "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (other["id"],)
    ).fetchone()[0] == 1
    assert migrated.db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rescheduling_invalidates_prompt_decision_but_keeps_occurrence_id(tmp_path):
    store = Store(tmp_path / "missed-reschedule.db")
    auth = make_user(store, "missed-reschedule")
    task = overdue_task(store, auth["id"])
    store.deliver_due(auth["id"], NOW)
    item = store.list_missed_promises(auth["id"], NOW)[0]
    store.acknowledge_missed_promise(auth["id"], item["id"], NOW + 1)

    store.reschedule_occurrence(
        auth["id"], task["id"], item["occurrence_key"], NOW + 100, NOW + 2
    )
    assert store.list_missed_promises(auth["id"], NOW + 3) == []
    store.reschedule_occurrence(
        auth["id"], task["id"], item["occurrence_key"], NOW - 5, NOW + 3
    )
    reappeared = store.list_missed_promises(auth["id"], NOW + 4)
    assert len(reappeared) == 1
    assert reappeared[0]["id"] == item["id"]
    assert reappeared[0]["status"] == "pending"
    assert reappeared[0]["prompt_visible"] is True
    # The old due-bound state is not exported as active state either.
    assert store.export_missed_promise_states(auth["id"]) == []
    store.acknowledge_missed_promise(auth["id"], item["id"], NOW + 5)
    assert store.list_missed_promises(auth["id"], NOW + 6)[0]["status"] == "acknowledged"


def test_store_and_backup_validation_reject_invalid_values(tmp_path):
    store = Store(tmp_path / "missed-validation.db")
    auth = make_user(store, "missed-validation")
    overdue_task(store, auth["id"])
    store.deliver_due(auth["id"], NOW)
    item = store.list_missed_promises(auth["id"], NOW)[0]
    with pytest.raises(MissedPromiseError) as error:
        store.snooze_missed_promise(auth["id"], item["id"], 5.0, NOW + 1)
    assert error.value.code == "invalid_snooze"
    store.acknowledge_missed_promise(auth["id"], item["id"], NOW + 1)
    backup = store.export_data(auth["id"], NOW + 2)
    target = Store(tmp_path / "missed-validation-target.db")
    target_auth = make_user(target, "missed-validation-target")

    extra = copy.deepcopy(backup)
    extra["missed_promise_states"][0]["unexpected"] = True
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], extra, NOW + 3)

    bad_order = copy.deepcopy(backup)
    bad_order["missed_promise_states"][0]["created_at"] = NOW + 5
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], bad_order, NOW + 3)

    future_ack = copy.deepcopy(backup)
    future_ack["missed_promise_states"][0]["acknowledged_at"] = NOW + 100
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], future_ack, NOW + 3)
    assert target.export_missed_promise_states(target_auth["id"]) == []


def test_missed_promise_pages_are_bounded_and_actions_use_indexed_lookup(tmp_path):
    store = Store(tmp_path / "missed-pages.db")
    auth = make_user(store, "missed-pages")
    task, rows = seed_overdue_occurrences(
        store, auth["id"], "page backlog", MAX_MISSED_PROMISE_STATES + 5
    )
    page = store.missed_promise_page(auth["id"], NOW, limit=100)
    assert page["total"] == MAX_MISSED_PROMISE_STATES + 5
    assert len(page["items"]) == 100
    assert page["has_more"] is True
    assert len(store.list_missed_promises(auth["id"], NOW)) == MAX_MISSED_PROMISE_STATES

    # This occurrence is beyond the first page; lookup must not scan/materialize
    # the complete backlog or require a task-id ambiguity fallback.
    target = rows[-1]
    acknowledged = store.acknowledge_missed_promise(
        auth["id"], target["promise_id"], NOW + 1
    )
    assert acknowledged["status"] == "acknowledged"
    assert len(store.export_missed_promise_states(auth["id"])) == 1
    with pytest.raises(MissedPromiseError) as error:
        store.acknowledge_missed_promise(auth["id"], task["id"], NOW + 2)
    assert error.value.code == "not_found"


def test_brief_does_not_let_backlog_starve_other_prompt_categories(tmp_path):
    store = Store(tmp_path / "missed-brief-fairness.db")
    auth = make_user(store, "missed-brief-fairness")
    seed_overdue_occurrences(store, auth["id"], "brief backlog", 25)
    store.create_goal(auth["id"], "nearby goal", target_at=NOW + 60, now=NOW)
    brief = build_local_brief(store, auth["id"], NOW)
    assert len(brief["proactive"]) <= 20
    assert any(row["kind"] == "goal_due" for row in brief["proactive"])
    assert sum(bool(row.get("missed_promise")) for row in brief["proactive"]) <= 20


def test_state_cap_is_enforced_at_and_above_backup_boundary(tmp_path):
    source = Store(tmp_path / "missed-cap-source.db")
    auth = make_user(source, "missed-cap-source")
    seed_overdue_occurrences(
        source, auth["id"], "cap backlog", MAX_MISSED_PROMISE_STATES,
        state_count=MAX_MISSED_PROMISE_STATES,
    )
    _, overflow_rows = seed_overdue_occurrences(source, auth["id"], "overflow", 1)
    with pytest.raises(MissedPromiseError) as error:
        source.acknowledge_missed_promise(
            auth["id"], overflow_rows[0]["promise_id"], NOW + 1
        )
    assert error.value.code == "storage_limit"

    # Exactly at the cap, export and a fresh-store restore both succeed.
    cap_backup = source.export_data(auth["id"], NOW + 2)
    assert len(cap_backup["missed_promise_states"]) == MAX_MISSED_PROMISE_STATES
    target = Store(tmp_path / "missed-cap-target.db")
    target_auth = make_user(target, "missed-cap-target")
    counts = target.restore_data(target_auth["id"], cap_backup, NOW + 3)
    assert counts["missed_promise_states"] == MAX_MISSED_PROMISE_STATES
    assert len(target.export_missed_promise_states(target_auth["id"])) == MAX_MISSED_PROMISE_STATES

    # Simulate legacy/direct SQL overflow.  Export must fail closed rather than
    # emit a backup that restore rejects, and restore must leave data untouched.
    row = overflow_rows[0]
    source.db.execute(
        """
        INSERT INTO missed_promise_states(
            user_id,task_id,occurrence_key,due_at,acknowledged_at,
            snoozed_until,created_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?)
        """,
        (
            auth["id"], row["task_id"], row["occurrence_key"], row["due_at"],
            NOW + 1, None, NOW + 1, NOW + 1,
        ),
    )
    source.db.commit()
    with pytest.raises(MissedPromiseError) as error:
        source.export_missed_promise_states(auth["id"])
    assert error.value.code == "storage_limit"
    with pytest.raises(StoreError, match="storage limit"):
        source.export_data(auth["id"], NOW + 4)

    overflow_backup = copy.deepcopy(cap_backup)
    overflow_backup["missed_promise_states"].append({
        "id": row["promise_id"], "task_id": row["task_id"],
        "occurrence_key": row["occurrence_key"], "due_at": row["due_at"],
        "acknowledged_at": NOW + 1, "snoozed_until": None,
        "created_at": NOW + 1, "updated_at": NOW + 1,
    })
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], overflow_backup, NOW + 5)
    assert len(target.export_missed_promise_states(target_auth["id"])) == MAX_MISSED_PROMISE_STATES


def test_due_binding_migration_preserves_existing_prompt_state(tmp_path):
    path = tmp_path / "missed-due-migration.db"
    store = Store(path)
    auth = make_user(store, "missed-due-migration")
    overdue_task(store, auth["id"])
    store.deliver_due(auth["id"], NOW)
    item = store.list_missed_promises(auth["id"], NOW)[0]
    store.acknowledge_missed_promise(auth["id"], item["id"], NOW + 1)
    store.db.execute("ALTER TABLE missed_promise_states DROP COLUMN due_at")
    store.close()

    migrated = Store(path)
    state = migrated.export_missed_promise_states(auth["id"])[0]
    assert state["due_at"] == item["due_at"]
    assert migrated.list_missed_promises(auth["id"], NOW + 2)[0]["status"] == "acknowledged"


def test_missed_promise_api_requires_auth_csrf_and_preserves_local_boundary(tmp_path):
    current = [NOW]
    app = create_app(tmp_path, clock=lambda: current[0])
    with TestClient(app) as client:
        assert client.get("/api/missed-promises").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "missed-api", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        auth = signup.json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        created = client.post(
            "/api/tasks",
            json={"title": "API missed promise", "due_at": NOW - 10},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        listed = client.get("/api/missed-promises")
        assert listed.status_code == 200
        item = listed.json()["items"][0]
        assert listed.json()["external_delivery"] is False
        assert listed.json()["counts"]["pending"] == 1
        paged = client.get("/api/missed-promises?limit=1&offset=0")
        assert paged.status_code == 200
        assert paged.json()["total"] == 1
        assert paged.json()["counts"]["returned"] == 1
        assert paged.json()["has_more"] is False
        assert client.get("/api/missed-promises?limit=0").status_code == 422
        assert client.post(
            f"/api/missed-promises/{item['id']}/acknowledge"
        ).status_code == 403
        invalid = client.post(
            f"/api/missed-promises/{item['id']}/snooze",
            json={"minutes": 7}, headers=headers,
        )
        assert invalid.status_code == 400
        assert invalid.json()["code"] == "invalid_snooze"
        snoozed = client.post(
            f"/api/missed-promises/{item['id']}/snooze",
            json={"minutes": 5}, headers=headers,
        )
        assert snoozed.status_code == 200, snoozed.text
        assert snoozed.json()["item"]["status"] == "snoozed"
        assert snoozed.json()["external_action"] is False
        assert not any(
            row.get("promise_id") == item["id"]
            for row in client.get("/api/briefs/proactive").json()["proactive"]
        )
        current[0] = NOW + 301
        assert client.get("/api/missed-promises").json()["items"][0]["status"] == "pending"
        acknowledged = client.post(
            f"/api/promises/{item['id']}/acknowledge", headers=headers
        )
        assert acknowledged.status_code == 200, acknowledged.text
        assert acknowledged.json()["item"]["status"] == "acknowledged"
        assert not client.get("/api/briefs/proactive").json()["proactive"]
        # The pre-existing consent-based promise collection is not repurposed.
        assert client.get("/api/promises").json()["items"] == []
