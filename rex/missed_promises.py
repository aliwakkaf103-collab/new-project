"""Owner-scoped, local missed-promise prompts derived from task occurrences.

A missed promise is a read-only projection of an overdue pending/fired occurrence.
Acknowledgement and snooze persist only prompt state.  They never complete or
reschedule a task, read or snooze its notification, or perform external delivery.
"""
from __future__ import annotations

import math
import time
from contextlib import nullcontext
from typing import Any

MISSED_PROMISE_SNOOZE_OPTIONS = (5, 15, 30, 60)
MAX_MISSED_PROMISE_STATES = 1000
MAX_MISSED_PROMISE_LIST_ITEMS = 1000
DEFAULT_MISSED_PROMISE_LIST_LIMIT = 100
MISSED_PROMISE_ID_PREFIX = "missed:"

_MISSED_PROMISE_FROM = """
FROM task_occurrences o
JOIN tasks t ON t.id=o.task_id
LEFT JOIN notifications n
  ON n.user_id=t.user_id AND n.task_id=o.task_id
 AND n.occurrence_key=o.occurrence_key
LEFT JOIN missed_promise_states s
  ON s.user_id=t.user_id AND s.occurrence_key=o.occurrence_key
"""
_MISSED_PROMISE_COLUMNS = """
SELECT o.task_id,o.occurrence_key,o.due_at AS occurrence_due_at,
       o.status AS occurrence_status,t.title,t.status AS task_status,
       n.id AS notification_id,n.status AS notification_status,
       n.due_at AS notification_due_at,n.original_due_at,
       n.snoozed_until AS notification_snoozed_until,
       s.due_at AS state_due_at,
       s.acknowledged_at AS state_acknowledged_at,
       s.snoozed_until AS state_snoozed_until
"""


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
    def _missed_promise_page_values(limit: int, offset: int) -> tuple[int, int]:
        if (
            isinstance(limit, bool) or not isinstance(limit, int)
            or not 1 <= limit <= MAX_MISSED_PROMISE_LIST_ITEMS
            or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
        ):
            raise MissedPromiseError("invalid missed-promise page bounds", "invalid_window")
        return limit, offset

    @staticmethod
    def missed_promise_id(occurrence_key: str) -> str:
        return f"{MISSED_PROMISE_ID_PREFIX}{occurrence_key}"

    def _missed_promise_rows(
        self,
        user_id: str,
        current: float,
        start: float | None,
        *,
        occurrence_key: str | None = None,
        task_id: str | None = None,
        notification_id: str | None = None,
        visible_only: bool = False,
        limit: int = DEFAULT_MISSED_PROMISE_LIST_LIMIT,
        offset: int = 0,
        with_total: bool = True,
    ) -> tuple[list[Any], int | None]:
        """Fetch a bounded page using the occurrence/state indexes.

        The caller holds ``self.lock``.  ``visible_only`` is evaluated in SQL so
        acknowledged/snoozed rows do not consume a brief's page slots.
        """
        clauses = [
            "t.user_id=?", "o.status IN ('pending','fired')",
            "t.status IN ('pending','fired')", "o.due_at<?",
        ]
        params: list[Any] = [user_id, current]
        if start is not None:
            clauses.extend(["o.due_at>=?", "o.due_at<?"])
            params.extend([start, current])
        if occurrence_key is not None:
            clauses.append("o.occurrence_key=?")
            params.append(occurrence_key)
        if task_id is not None:
            clauses.append("o.task_id=?")
            params.append(task_id)
        if notification_id is not None:
            clauses.append("n.id=?")
            params.append(notification_id)
        if visible_only:
            clauses.append(
                """
                (s.occurrence_key IS NULL OR s.due_at IS NULL OR s.due_at<>o.due_at
                 OR (s.acknowledged_at IS NULL
                     AND (s.snoozed_until IS NULL OR s.snoozed_until<=?)))
                """
            )
            params.append(current)
        where = " WHERE " + " AND ".join(clauses)
        total: int | None = None
        if with_total:
            total = int(self.db.execute(
                "SELECT COUNT(*) " + _MISSED_PROMISE_FROM + where, params
            ).fetchone()[0])
        rows = self.db.execute(
            _MISSED_PROMISE_COLUMNS + _MISSED_PROMISE_FROM + where
            + " ORDER BY o.due_at,o.occurrence_key LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        return rows, total

    @staticmethod
    def _missed_promise_item(row: Any, current: float) -> dict[str, Any]:
        occurrence_key = row["occurrence_key"]
        occurrence_due_at = float(row["occurrence_due_at"])
        # A state belongs to one scheduling of an occurrence.  Rescheduling
        # changes due_at and therefore makes the old prompt decision inactive,
        # while the occurrence key (and public promise id) remains stable.
        state_matches = (
            row["state_due_at"] is not None
            and float(row["state_due_at"]) == occurrence_due_at
        )
        acknowledged_at = row["state_acknowledged_at"] if state_matches else None
        snoozed_until = row["state_snoozed_until"] if state_matches else None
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
        promise_id = MissedPromiseMixin.missed_promise_id(occurrence_key)
        return {
            "id": promise_id,
            "promise_id": promise_id,
            "kind": "missed_promise",
            "prompt_kind": "missed_promise",
            "overdue": True,
            "source": "reminder" if notification_id is not None else "task",
            "source_id": notification_id if notification_id is not None else row["task_id"],
            "reference_id": row["task_id"],
            "task_id": row["task_id"],
            "occurrence_key": occurrence_key,
            "title": row["title"],
            "due_at": occurrence_due_at,
            "original_due_at": (
                float(original_due_at) if original_due_at is not None else occurrence_due_at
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

    def missed_promise_page(
        self,
        user_id: str,
        now: float | None = None,
        *,
        days: int | None = None,
        limit: int = DEFAULT_MISSED_PROMISE_LIST_LIMIT,
        offset: int = 0,
        visible_only: bool = False,
    ) -> dict[str, Any]:
        """Return a bounded page and the total number of matching occurrences."""
        current = self._missed_promise_time(time.time() if now is None else now)
        window = self._missed_promise_window(days)
        start = current - window if window is not None else None
        limit, offset = self._missed_promise_page_values(limit, offset)
        with self.lock:
            rows, total = self._missed_promise_rows(
                user_id, current, start, visible_only=visible_only,
                limit=limit, offset=offset, with_total=True,
            )
        items = [self._missed_promise_item(row, current) for row in rows]
        if total is None:
            raise MissedPromiseError("missing missed-promise total")
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < total,
        }

    def list_missed_promises(
        self,
        user_id: str,
        now: float | None = None,
        *,
        days: int | None = None,
        limit: int = MAX_MISSED_PROMISE_LIST_ITEMS,
        offset: int = 0,
        visible_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Project overdue occurrences without changing any source row.

        Results are bounded by ``limit`` (at most 1,000).  Use
        :meth:`missed_promise_page` when the total and pagination metadata are
        needed.  Task occurrences are canonical, so a task and its notification
        produce one item; occurrence keys remain stable across reminder snooze
        and recurrence.  ``days`` uses follow-up's inclusive-start/exclusive-end
        window.
        """
        return self.missed_promise_page(
            user_id, now, days=days, limit=limit, offset=offset,
            visible_only=visible_only,
        )["items"]

    def _missed_promise_for_action(
        self, user_id: str, promise_id: Any, now: float
    ) -> dict[str, Any]:
        if not isinstance(promise_id, str) or not promise_id:
            raise MissedPromiseError("missed promise not found", "not_found")
        # Canonical ids and occurrence keys use a single indexed lookup.  Source
        # ids are a convenience only when they identify one current occurrence;
        # never materialize or guess across a recurring task's full history.
        occurrence_key = (
            promise_id[len(MISSED_PROMISE_ID_PREFIX):]
            if promise_id.startswith(MISSED_PROMISE_ID_PREFIX) else promise_id
        )
        with self.lock:
            rows, _ = self._missed_promise_rows(
                user_id, now, None, occurrence_key=occurrence_key,
                limit=1, with_total=False,
            )
            if not rows and not promise_id.startswith(MISSED_PROMISE_ID_PREFIX):
                rows, _ = self._missed_promise_rows(
                    user_id, now, None, task_id=promise_id,
                    limit=2, with_total=False,
                )
            if not rows and not promise_id.startswith(MISSED_PROMISE_ID_PREFIX):
                rows, _ = self._missed_promise_rows(
                    user_id, now, None, notification_id=promise_id,
                    limit=2, with_total=False,
                )
        if len(rows) != 1:
            raise MissedPromiseError("missed promise not found", "not_found")
        return self._missed_promise_item(rows[0], now)

    def _prune_missed_promise_states_locked(self, user_id: str, now: float) -> int:
        """Remove resolved, rescheduled, or expired prompt decisions."""
        before = self.db.execute(
            "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        self.db.execute(
            """
            DELETE FROM missed_promise_states
            WHERE user_id=? AND (
                NOT EXISTS (
                    SELECT 1 FROM task_occurrences o
                    JOIN tasks t ON t.id=o.task_id
                    WHERE o.task_id=missed_promise_states.task_id
                      AND o.occurrence_key=missed_promise_states.occurrence_key
                      AND t.user_id=missed_promise_states.user_id
                      AND o.status IN ('pending','fired')
                      AND t.status IN ('pending','fired')
                      AND o.due_at=missed_promise_states.due_at
                )
                OR (acknowledged_at IS NULL AND snoozed_until IS NOT NULL
                    AND snoozed_until<=?)
            )
            """,
            (user_id, now),
        )
        after = self.db.execute(
            "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (user_id,)
        ).fetchone()[0]
        return int(before - after)

    def _ensure_missed_promise_capacity_locked(
        self, user_id: str, occurrence_key: str, now: float
    ) -> None:
        # Updating an existing decision does not grow the table and does not
        # need a global prune.  New states below the cap likewise avoid an O(n)
        # cleanup; pruning is only necessary at the boundary or for legacy
        # overflow, where stale rows can make room deterministically.
        exists = self.db.execute(
            """
            SELECT 1 FROM missed_promise_states
            WHERE user_id=? AND occurrence_key=?
            """,
            (user_id, occurrence_key),
        ).fetchone()
        if exists is not None:
            return
        count = int(self.db.execute(
            "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (user_id,)
        ).fetchone()[0])
        if count < MAX_MISSED_PROMISE_STATES:
            return
        self._prune_missed_promise_states_locked(user_id, now)
        count = int(self.db.execute(
            "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?", (user_id,)
        ).fetchone()[0])
        if count > MAX_MISSED_PROMISE_STATES:
            raise MissedPromiseError(
                "missed-promise state storage limit exceeded", "storage_limit"
            )
        if count >= MAX_MISSED_PROMISE_STATES:
            raise MissedPromiseError(
                "missed-promise state storage limit reached", "storage_limit"
            )

    def acknowledge_missed_promise(
        self, user_id: str, promise_id: str, now: float | None = None,
        *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Acknowledge only the local prompt, never the underlying commitment."""
        current = self._missed_promise_time(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            item = self._missed_promise_for_action(user_id, promise_id, current)
            if item["status"] != "acknowledged":
                self._ensure_missed_promise_capacity_locked(
                    user_id, item["occurrence_key"], current
                )
                self.db.execute(
                    """
                    INSERT INTO missed_promise_states(
                        user_id,task_id,occurrence_key,due_at,acknowledged_at,
                        snoozed_until,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(user_id,occurrence_key) DO UPDATE SET
                        task_id=excluded.task_id,due_at=excluded.due_at,
                        acknowledged_at=excluded.acknowledged_at,
                        snoozed_until=NULL,updated_at=excluded.updated_at
                    """,
                    (
                        user_id, item["task_id"], item["occurrence_key"], item["due_at"],
                        current, None, current, current,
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
        self, user_id: str, promise_id: str, minutes: int, now: float | None = None,
        *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Defer only the local prompt using the established bounded options."""
        if (
            isinstance(minutes, bool) or not isinstance(minutes, int)
            or minutes not in MISSED_PROMISE_SNOOZE_OPTIONS
        ):
            raise MissedPromiseError("choose a bounded snooze option", "invalid_snooze")
        current = self._missed_promise_time(time.time() if now is None else now)
        snoozed_until = current + minutes * 60
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            item = self._missed_promise_for_action(user_id, promise_id, current)
            if item["status"] == "acknowledged":
                raise MissedPromiseError(
                    "acknowledged missed promise cannot be snoozed", "invalid_state"
                )
            self._ensure_missed_promise_capacity_locked(
                user_id, item["occurrence_key"], current
            )
            self.db.execute(
                """
                INSERT INTO missed_promise_states(
                    user_id,task_id,occurrence_key,due_at,acknowledged_at,
                    snoozed_until,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id,occurrence_key) DO UPDATE SET
                    task_id=excluded.task_id,due_at=excluded.due_at,
                    acknowledged_at=NULL,snoozed_until=excluded.snoozed_until,
                    updated_at=excluded.updated_at
                """,
                (
                    user_id, item["task_id"], item["occurrence_key"], item["due_at"],
                    None, snoozed_until, current, current,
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

    def unsnooze_missed_promise(
        self, user_id: str, promise_id: str, now: float | None = None,
        *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Return a snoozed local prompt to visible, nothing else.

        Only a currently snoozed prompt may be unsnoozed: a pending
        or acknowledged prompt fails closed instead of being
        silently resurrected, and the underlying task/reminder is
        never completed, cancelled, or rescheduled.
        """
        current = self._missed_promise_time(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            item = self._missed_promise_for_action(user_id, promise_id, current)
            if item["status"] != "snoozed":
                raise MissedPromiseError(
                    "missed promise is not snoozed", "invalid_state"
                )
            self.db.execute(
                """
                DELETE FROM missed_promise_states
                WHERE user_id=? AND occurrence_key=?
                  AND acknowledged_at IS NULL AND snoozed_until>?
                """,
                (user_id, item["occurrence_key"], current),
            )
            self._audit_locked(
                user_id,
                "missed_promise.unsnoozed",
                {
                    "promise_id": item["id"], "task_id": item["task_id"],
                    "occurrence_key": item["occurrence_key"],
                },
                current,
            )
            return self._missed_promise_for_action(user_id, item["id"], current)

    def export_missed_promise_states(self, user_id: str) -> list[dict[str, Any]]:
        """Export only current, restorable states and never exceed the restore cap."""
        with self.lock:
            rows = self.db.execute(
                """
                SELECT s.task_id,s.occurrence_key,s.due_at,s.acknowledged_at,
                       s.snoozed_until,s.created_at,s.updated_at
                FROM missed_promise_states s
                JOIN task_occurrences o
                  ON o.task_id=s.task_id AND o.occurrence_key=s.occurrence_key
                JOIN tasks t ON t.id=o.task_id AND t.user_id=s.user_id
                WHERE s.user_id=? AND o.due_at=s.due_at
                  AND o.status IN ('pending','fired')
                  AND t.status IN ('pending','fired')
                ORDER BY s.occurrence_key
                """,
                (user_id,),
            ).fetchall()
            if len(rows) > MAX_MISSED_PROMISE_STATES:
                raise MissedPromiseError(
                    "missed-promise state storage limit exceeded", "storage_limit"
                )
            states = [
                {
                    "id": self.missed_promise_id(row["occurrence_key"]),
                    "task_id": row["task_id"],
                    "occurrence_key": row["occurrence_key"],
                    "due_at": row["due_at"],
                    "acknowledged_at": row["acknowledged_at"],
                    "snoozed_until": row["snoozed_until"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ]
            # Use the exact restore validator on export as well.  A database
            # manually edited outside the store can therefore never produce a
            # syntactically valid but unrestorable prompt-state section.
            self.validate_missed_promise_states_backup(states)
            return states

    @classmethod
    def validate_missed_promise_states_backup(cls, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list) or len(items) > MAX_MISSED_PROMISE_STATES:
            raise MissedPromiseError("invalid missed-promise state backup")
        allowed = {
            "id", "task_id", "occurrence_key", "due_at", "acknowledged_at",
            "snoozed_until", "created_at", "updated_at",
        }
        result = []
        seen = set()
        for item in items:
            if not isinstance(item, dict) or set(item) - allowed:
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
                ("due_at", True), ("acknowledged_at", True), ("snoozed_until", True),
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
            if values["created_at"] > values["updated_at"]:
                raise MissedPromiseError("invalid missed-promise timestamp ordering")
            if (
                values["acknowledged_at"] is not None
                and values["acknowledged_at"] > values["updated_at"]
            ):
                raise MissedPromiseError("invalid missed-promise acknowledgement time")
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
        """Restore current prompt state after remapping its occurrence."""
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
            occurrence = self.db.execute(
                """
                SELECT due_at FROM task_occurrences
                WHERE task_id=? AND occurrence_key=?
                """,
                (new_task_id, new_occurrence_key),
            ).fetchone()
            if occurrence is None:
                continue
            # Legacy state backups did not carry due_at.  Bind those to the
            # restored occurrence; newer stale states are not restored.
            if item["due_at"] is not None and float(item["due_at"]) != float(occurrence["due_at"]):
                continue
            if new_occurrence_key in seen:
                raise MissedPromiseError("duplicate remapped missed-promise occurrence")
            seen.add(new_occurrence_key)
            self.db.execute(
                """
                INSERT INTO missed_promise_states(
                    user_id,task_id,occurrence_key,due_at,acknowledged_at,
                    snoozed_until,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (
                    user_id, new_task_id, new_occurrence_key, occurrence["due_at"],
                    item["acknowledged_at"], item["snoozed_until"],
                    item["created_at"], item["updated_at"],
                ),
            )
            restored += 1
        return restored


__all__ = [
    "DEFAULT_MISSED_PROMISE_LIST_LIMIT",
    "MAX_MISSED_PROMISE_LIST_ITEMS",
    "MAX_MISSED_PROMISE_STATES",
    "MISSED_PROMISE_ID_PREFIX",
    "MISSED_PROMISE_SNOOZE_OPTIONS",
    "MissedPromiseError",
    "MissedPromiseMixin",
]
