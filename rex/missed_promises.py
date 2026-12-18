"""Owner-scoped, local missed-promise prompts derived from task occurrences.

A missed promise is a read-only projection of an overdue pending/fired occurrence.
Acknowledgement and snooze persist only prompt state.  They never complete or
reschedule a task, read or snooze its notification, or perform external delivery.
"""
from __future__ import annotations

import math
import time
from typing import Any

MISSED_PROMISE_SNOOZE_OPTIONS = (5, 15, 30, 60)
MAX_MISSED_PROMISE_STATES = 1000
MISSED_PROMISE_ID_PREFIX = "missed:"


class MissedPromiseError(ValueError):
    def __init__(self, message: str, code: str = "invalid_missed_promise"):
        super().__init__(message)
        self.code = code


class MissedPromiseMixin:
    @staticmethod
    def _missed_promise_time(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MissedPromiseError("invalid tracking time")
        result = float(value)
        if not math.isfinite(result) or result < 0:
            raise MissedPromiseError("invalid tracking time")
        return result

    @staticmethod
    def _missed_promise_window(days: int | None) -> float | None:
        if days is None:
            return None
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise MissedPromiseError("invalid follow-up window", "invalid_window")
        return float(days * 86_400)

    @staticmethod
    def missed_promise_id(occurrence_key: str) -> str:
        return f"{MISSED_PROMISE_ID_PREFIX}{occurrence_key}"

    def list_missed_promises(
        self,
        user_id: str,
        now: float | None = None,
        *,
        days: int | None = None,
    ) -> list[dict[str, Any]]:
        """Project current overdue occurrences without changing any source row.

        Task occurrences are canonical, so a task and its notification produce
        one item.  The occurrence key, rather than a mutable notification id or
        due date, is the stable identity used by acknowledgement and snooze.
        ``days`` applies the same inclusive start/exclusive end window as
        :meth:`Store.follow_up`; the proactive brief leaves it unbounded and
        applies its own output cap.
        """
        current = self._missed_promise_time(time.time() if now is None else now)
        window = self._missed_promise_window(days)
        start = current - window if window is not None else None
        with self.lock:
            if start is None:
                rows = self.db.execute(
                    """
                    SELECT o.task_id,o.occurrence_key,o.due_at AS occurrence_due_at,
                           o.status AS occurrence_status,t.title,t.status AS task_status,
                           n.id AS notification_id,n.status AS notification_status,
                           n.due_at AS notification_due_at,n.original_due_at,
                           n.snoozed_until AS notification_snoozed_until
                    FROM task_occurrences o
                    JOIN tasks t ON t.id=o.task_id AND t.user_id=?
                    LEFT JOIN notifications n
                      ON n.user_id=t.user_id AND n.task_id=o.task_id
                     AND n.occurrence_key=o.occurrence_key
                    WHERE o.status IN ('pending','fired')
                      AND t.status IN ('pending','fired') AND o.due_at<?
                    ORDER BY o.due_at,o.occurrence_key
                    """,
                    (user_id, current),
                ).fetchall()
            else:
                rows = self.db.execute(
                    """
                    SELECT o.task_id,o.occurrence_key,o.due_at AS occurrence_due_at,
                           o.status AS occurrence_status,t.title,t.status AS task_status,
                           n.id AS notification_id,n.status AS notification_status,
                           n.due_at AS notification_due_at,n.original_due_at,
                           n.snoozed_until AS notification_snoozed_until
                    FROM task_occurrences o
                    JOIN tasks t ON t.id=o.task_id AND t.user_id=?
                    LEFT JOIN notifications n
                      ON n.user_id=t.user_id AND n.task_id=o.task_id
                     AND n.occurrence_key=o.occurrence_key
                    WHERE o.status IN ('pending','fired')
                      AND t.status IN ('pending','fired')
                      AND o.due_at>=? AND o.due_at<?
                    ORDER BY o.due_at,o.occurrence_key
                    """,
                    (user_id, start, current),
                ).fetchall()
            state_rows = self.db.execute(
                """
                SELECT occurrence_key,acknowledged_at,snoozed_until
                FROM missed_promise_states WHERE user_id=?
                """,
                (user_id,),
            ).fetchall()
        states = {row["occurrence_key"]: dict(row) for row in state_rows}
        result: list[dict[str, Any]] = []
        for row in rows:
            occurrence_key = row["occurrence_key"]
            state = states.get(occurrence_key)
            acknowledged_at = state["acknowledged_at"] if state else None
            snoozed_until = state["snoozed_until"] if state else None
            if acknowledged_at is not None:
                status = "acknowledged"
                prompt_snoozed_until = None
            elif snoozed_until is not None and float(snoozed_until) > current:
                status = "snoozed"
                prompt_snoozed_until = float(snoozed_until)
            else:
                status = "pending"
                prompt_snoozed_until = None
            notification_id = row["notification_id"]
            original_due_at = row["original_due_at"]
            item = {
                "id": self.missed_promise_id(occurrence_key),
                "promise_id": self.missed_promise_id(occurrence_key),
                "kind": "missed_promise",
                "prompt_kind": "missed_promise",
                "overdue": True,
                "source": "reminder" if notification_id is not None else "task",
                "source_id": notification_id if notification_id is not None else row["task_id"],
                "reference_id": row["task_id"],
                "task_id": row["task_id"],
                "occurrence_key": occurrence_key,
                "title": row["title"],
                "due_at": float(row["occurrence_due_at"]),
                "original_due_at": (
                    float(original_due_at) if original_due_at is not None
                    else float(row["occurrence_due_at"])
                ),
                "status": status,
                "prompt_visible": status == "pending",
                "acknowledged": status == "acknowledged",
                "acknowledged_at": (
                    float(acknowledged_at) if status == "acknowledged" else None
                ),
                "snoozed": status == "snoozed",
                "snoozed_until": prompt_snoozed_until,
                "notification_id": notification_id,
                "reminder_id": notification_id,
                "notification_status": row["notification_status"],
                "reminder_status": row["notification_status"],
                "reminder_due_at": (
                    float(row["notification_due_at"])
                    if row["notification_due_at"] is not None else None
                ),
                "reminder_snoozed_until": (
                    float(row["notification_snoozed_until"])
                    if row["notification_snoozed_until"] is not None else None
                ),
                "external_action": False,
                "external_delivery": False,
                "data_only": True,
                "live": False,
            }
            result.append(item)
        return result

    def _missed_promise_for_action(
        self, user_id: str, promise_id: Any, now: float
    ) -> dict[str, Any]:
        if not isinstance(promise_id, str) or not promise_id:
            raise MissedPromiseError("missed promise not found", "not_found")
        items = self.list_missed_promises(user_id, now)
        matches = [
            item for item in items
            if promise_id in {item["id"], item["occurrence_key"]}
        ]
        if not matches:
            # Source IDs are convenient for a single occurrence, but a recurring
            # task can have several overdue occurrences and must not be guessed.
            matches = [
                item for item in items
                if promise_id in {item["task_id"], item["notification_id"]}
            ]
        if len(matches) != 1:
            raise MissedPromiseError("missed promise not found", "not_found")
        return matches[0]

    def acknowledge_missed_promise(
        self, user_id: str, promise_id: str, now: float | None = None
    ) -> dict[str, Any]:
        """Acknowledge only the local prompt, never the underlying commitment."""
        current = self._missed_promise_time(time.time() if now is None else now)
        with self.lock, self.db:
            item = self._missed_promise_for_action(user_id, promise_id, current)
            if item["status"] != "acknowledged":
                self.db.execute(
                    """
                    INSERT INTO missed_promise_states(
                        user_id,task_id,occurrence_key,acknowledged_at,
                        snoozed_until,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(user_id,occurrence_key) DO UPDATE SET
                        task_id=excluded.task_id,acknowledged_at=excluded.acknowledged_at,
                        snoozed_until=NULL,updated_at=excluded.updated_at
                    """,
                    (
                        user_id, item["task_id"], item["occurrence_key"], current,
                        None, current, current,
                    ),
                )
                self._audit_locked(
                    user_id,
                    "missed_promise.acknowledged",
                    {
                        "promise_id": item["id"], "task_id": item["task_id"],
                        "occurrence_key": item["occurrence_key"],
                    },
                    current,
                )
            return self._missed_promise_for_action(user_id, item["id"], current)

    def snooze_missed_promise(
        self, user_id: str, promise_id: str, minutes: int, now: float | None = None
    ) -> dict[str, Any]:
        """Defer only the local prompt using the established bounded options."""
        if isinstance(minutes, bool) or minutes not in MISSED_PROMISE_SNOOZE_OPTIONS:
            raise MissedPromiseError("choose a bounded snooze option", "invalid_snooze")
        current = self._missed_promise_time(time.time() if now is None else now)
        snoozed_until = current + minutes * 60
        with self.lock, self.db:
            item = self._missed_promise_for_action(user_id, promise_id, current)
            if item["status"] == "acknowledged":
                raise MissedPromiseError(
                    "acknowledged missed promise cannot be snoozed", "invalid_state"
                )
            self.db.execute(
                """
                INSERT INTO missed_promise_states(
                    user_id,task_id,occurrence_key,acknowledged_at,
                    snoozed_until,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(user_id,occurrence_key) DO UPDATE SET
                    task_id=excluded.task_id,acknowledged_at=NULL,
                    snoozed_until=excluded.snoozed_until,updated_at=excluded.updated_at
                """,
                (
                    user_id, item["task_id"], item["occurrence_key"], None,
                    snoozed_until, current, current,
                ),
            )
            self._audit_locked(
                user_id,
                "missed_promise.snoozed",
                {
                    "promise_id": item["id"], "task_id": item["task_id"],
                    "occurrence_key": item["occurrence_key"], "minutes": minutes,
                },
                current,
            )
            return self._missed_promise_for_action(user_id, item["id"], current)

    def export_missed_promise_states(self, user_id: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                """
                SELECT task_id,occurrence_key,acknowledged_at,snoozed_until,
                       created_at,updated_at
                FROM missed_promise_states WHERE user_id=? ORDER BY occurrence_key
                """,
                (user_id,),
            ).fetchall()
            return [
                {
                    "id": self.missed_promise_id(row["occurrence_key"]),
                    "task_id": row["task_id"],
                    "occurrence_key": row["occurrence_key"],
                    "acknowledged_at": row["acknowledged_at"],
                    "snoozed_until": row["snoozed_until"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ]

    @classmethod
    def validate_missed_promise_states_backup(cls, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list) or len(items) > MAX_MISSED_PROMISE_STATES:
            raise MissedPromiseError("invalid missed-promise state backup")
        result = []
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                raise MissedPromiseError("invalid missed-promise state backup")
            task_id = item.get("task_id")
            occurrence_key = item.get("occurrence_key")
            if (
                not isinstance(task_id, str) or not task_id or len(task_id) > 180
                or not isinstance(occurrence_key, str) or not occurrence_key
                or len(occurrence_key) > 300
            ):
                raise MissedPromiseError("invalid missed-promise source backup")
            if occurrence_key in seen:
                raise MissedPromiseError("duplicate missed-promise occurrence in backup")
            seen.add(occurrence_key)
            promise_id = item.get("id", cls.missed_promise_id(occurrence_key))
            if promise_id != cls.missed_promise_id(occurrence_key):
                raise MissedPromiseError("missed-promise id does not match occurrence")
            values: dict[str, float | None] = {}
            for key, optional in (
                ("acknowledged_at", True), ("snoozed_until", True),
                ("created_at", False), ("updated_at", False),
            ):
                value = item.get(key)
                if value is None and optional:
                    values[key] = None
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise MissedPromiseError(f"invalid missed-promise backup {key}")
                if not math.isfinite(float(value)) or float(value) < 0:
                    raise MissedPromiseError(f"invalid missed-promise backup {key}")
                values[key] = float(value)
            if values["acknowledged_at"] is not None and values["snoozed_until"] is not None:
                raise MissedPromiseError("conflicting missed-promise state in backup")
            result.append({
                "id": promise_id, "task_id": task_id, "occurrence_key": occurrence_key,
                **values,
            })
        return result

    def restore_missed_promise_states_locked(
        self,
        user_id: str,
        items: list[dict[str, Any]],
        task_id_map: dict[str, str],
        occurrence_key_map: dict[tuple[str, str], str],
    ) -> int:
        """Restore prompt state after remapping its occurrence to the new task."""
        restored = 0
        seen = set()
        for item in items:
            old_task_id = item["task_id"]
            old_occurrence_key = item["occurrence_key"]
            new_task_id = task_id_map.get(old_task_id)
            if new_task_id is None:
                continue
            new_occurrence_key = occurrence_key_map.get((old_task_id, old_occurrence_key))
            if new_occurrence_key is None:
                candidate = self._remap_occurrence_key(old_occurrence_key, task_id_map)
                exists = self.db.execute(
                    """
                    SELECT 1 FROM task_occurrences
                    WHERE task_id=? AND occurrence_key=?
                    """,
                    (new_task_id, candidate),
                ).fetchone()
                if exists is None:
                    continue
                new_occurrence_key = candidate
            if new_occurrence_key in seen:
                raise MissedPromiseError("duplicate remapped missed-promise occurrence")
            seen.add(new_occurrence_key)
            self.db.execute(
                """
                INSERT INTO missed_promise_states(
                    user_id,task_id,occurrence_key,acknowledged_at,
                    snoozed_until,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)
                """,
                (
                    user_id, new_task_id, new_occurrence_key,
                    item["acknowledged_at"], item["snoozed_until"],
                    item["created_at"], item["updated_at"],
                ),
            )
            restored += 1
        return restored


__all__ = [
    "MAX_MISSED_PROMISE_STATES",
    "MISSED_PROMISE_ID_PREFIX",
    "MISSED_PROMISE_SNOOZE_OPTIONS",
    "MissedPromiseError",
    "MissedPromiseMixin",
]
