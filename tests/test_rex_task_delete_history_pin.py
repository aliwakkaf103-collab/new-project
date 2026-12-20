"""L2: task.delete pins history/occurrence footprint (real SQLite)."""
import pytest

from rex.store import Store, StoreError
from rex.tools import ToolError, execute_local_tool

NOW = 1_800_000_000.0
DAY = 86_400.0


def _setup(tmp_path):
    store = Store(tmp_path / "l2.db")
    user = store.create_user("l2-user", "synthetic-password", now=NOW)
    other = store.create_user("l2-other", "synthetic-password", now=NOW)
    task = store.create_task(user["id"], "مهمة متكررة", NOW + DAY,
                             repeat_minutes=1440, now=NOW)
    return store, user, other, task


def _pinned(store, user_id, task):
    summary = store.task_delete_summary(user_id, task["id"])
    return {"task_id": task["id"], "expected_title": task["title"],
            "expected_status": task["status"],
            "expected_history_count": summary["history_count"],
            "expected_history_latest_id": summary["history_latest_id"],
            "expected_occurrence_counts": summary["occurrence_counts"]}


def test_summary_owner_scoped_and_delete_keeps_deleted_history(tmp_path):
    store, user, other, task = _setup(tmp_path)
    assert store.task_delete_summary(other["id"], task["id"]) is None
    summary = store.task_delete_summary(user["id"], task["id"])
    assert summary["history_count"] >= 1
    assert set(summary["occurrence_counts"]) == {
        "completed", "cancelled", "fired", "pending", "other"}
    result = execute_local_tool(store, user["id"], "task.delete",
                                _pinned(store, user["id"], task),
                                NOW + 10)["result"]
    assert result["deleted"] is True
    assert result["history_rows_kept"] == summary["history_count"] + 1
    assert store.get_task(user["id"], task["id"]) is None
    history = store.list_task_history(user["id"], task["id"])
    assert history[-1]["action"] == "deleted"
    assert len(history) == summary["history_count"] + 1


def test_history_change_after_pin_fails_closed(tmp_path):
    store, user, _other, task = _setup(tmp_path)
    pinned = _pinned(store, user["id"], task)
    store.rename_task(user["id"], task["id"], task["title"], now=NOW + 5) \
        if hasattr(store, "rename_task") else None
    # Force a new history row without changing title/status.
    with store.lock, store.db:
        store._record_task_history(user["id"], task["id"], "updated",
                                   None, None, NOW + 6)
    with pytest.raises(ToolError):
        execute_local_tool(store, user["id"], "task.delete", pinned, NOW + 10)
    assert store.get_task(user["id"], task["id"]) is not None


def test_store_expected_summary_mismatch_no_partial_delete(tmp_path):
    store, user, _other, task = _setup(tmp_path)
    summary = store.task_delete_summary(user["id"], task["id"])
    bad = {**summary, "history_count": summary["history_count"] + 1}
    with pytest.raises(StoreError):
        store.delete_task(user["id"], task["id"], now=NOW + 10,
                          expected_summary=bad)
    assert store.get_task(user["id"], task["id"]) is not None
    assert store.delete_task(user["id"], task["id"], now=NOW + 11,
                             expected_summary=summary) is True


def test_nonstandard_occurrence_status_bucketed_and_deletable(tmp_path):
    store, user, _other, task = _setup(tmp_path)
    # Simulate a legacy/corrupt row: restore validation rejects this
    # status, but an old database could already contain it. It must not
    # make the task permanently undeletable or leak the raw status into
    # the approval payload.
    with store.lock, store.db:
        store.db.execute(
            "INSERT INTO task_occurrences(task_id,occurrence_key,due_at,"
            "status,created_at,completed_at) VALUES(?,?,?,?,?,NULL)",
            (task["id"], "legacy-unknown", NOW + 2 * DAY,
             "legacy-unknown-status", NOW))
    summary = store.task_delete_summary(user["id"], task["id"])
    assert summary["occurrence_counts"]["other"] == 1
    assert "legacy-unknown-status" not in summary["occurrence_counts"]
    result = execute_local_tool(store, user["id"], "task.delete",
                                _pinned(store, user["id"], task),
                                NOW + 10)["result"]
    assert result["deleted"] is True
    assert result["deleted_occurrence_counts"]["other"] == 1
    assert store.get_task(user["id"], task["id"]) is None
