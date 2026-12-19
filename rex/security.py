"""Small, offline authentication rate-limit primitives for Rex."""
from __future__ import annotations

import hashlib
import math
import time
import unicodedata
from typing import Any

AUTH_RATE_LIMIT = 5
AUTH_RATE_WINDOW_SECONDS = 15 * 60
MAX_AUTH_RATE_ENTRIES = 1000


# Constant SQL keeps request data out of statement construction. Indirect tables
# (for example file_metadata and task_occurrences) are covered by ON DELETE CASCADE.
OWNER_COUNT_QUERIES = {
    "approvals": "SELECT COUNT(*) FROM approvals WHERE user_id=?",
    "audit": "SELECT COUNT(*) FROM audit WHERE user_id=?",
    "brief_outbox": "SELECT COUNT(*) FROM brief_outbox WHERE user_id=?",
    "brief_schedules": "SELECT COUNT(*) FROM brief_schedules WHERE user_id=?",
    "calendar_events": "SELECT COUNT(*) FROM calendar_events WHERE user_id=?",
    "conversation_preferences": "SELECT COUNT(*) FROM conversation_preferences WHERE user_id=?",
    "conversation_turns": "SELECT COUNT(*) FROM conversation_turns WHERE user_id=?",
    "files": "SELECT COUNT(*) FROM files WHERE user_id=?",
    "goal_history": "SELECT COUNT(*) FROM goal_history WHERE user_id=?",
    "goals": "SELECT COUNT(*) FROM goals WHERE user_id=?",
    "import_batches": "SELECT COUNT(*) FROM import_batches WHERE user_id=?",
    "long_task_history": "SELECT COUNT(*) FROM long_task_history WHERE user_id=?",
    "long_task_tools": "SELECT COUNT(*) FROM long_task_tools WHERE user_id=?",
    "long_tasks": "SELECT COUNT(*) FROM long_tasks WHERE user_id=?",
    "memories": "SELECT COUNT(*) FROM memories WHERE user_id=?",
    "memory_derivatives": "SELECT COUNT(*) FROM memory_derivatives WHERE user_id=?",
    "memory_history": "SELECT COUNT(*) FROM memory_history WHERE user_id=?",
    "memory_metadata": "SELECT COUNT(*) FROM memory_metadata WHERE user_id=?",
    "missed_promise_states": "SELECT COUNT(*) FROM missed_promise_states WHERE user_id=?",
    "notification_history": "SELECT COUNT(*) FROM notification_history WHERE user_id=?",
    "notification_preferences": "SELECT COUNT(*) FROM notification_preferences WHERE user_id=?",
    "notification_type_preferences": "SELECT COUNT(*) FROM notification_type_preferences WHERE user_id=?",
    "notifications": "SELECT COUNT(*) FROM notifications WHERE user_id=?",
    "person_aliases": "SELECT COUNT(*) FROM person_aliases WHERE user_id=?",
    "person_registry": "SELECT COUNT(*) FROM person_registry WHERE user_id=?",
    "personal_preferences": "SELECT COUNT(*) FROM personal_preferences WHERE user_id=?",
    "personalization_proposals": "SELECT COUNT(*) FROM personalization_proposals WHERE user_id=?",
    "personalization_correction_patterns": "SELECT COUNT(*) FROM personalization_correction_patterns WHERE user_id=?",
    "personal_promises": "SELECT COUNT(*) FROM personal_promises WHERE user_id=?",
    "sessions": "SELECT COUNT(*) FROM sessions WHERE user_id=?",
    "task_history": "SELECT COUNT(*) FROM task_history WHERE user_id=?",
    "task_metadata": "SELECT COUNT(*) FROM task_metadata WHERE user_id=?",
    "tasks": "SELECT COUNT(*) FROM tasks WHERE user_id=?",
}


class AccountError(ValueError):
    """A safe account-deletion validation error."""

    def __init__(self, message: str, code: str = "invalid_account"):
        super().__init__(message)
        self.code = code


def auth_rate_key(client_host: str | None, name: str) -> str:
    """Hash the attempt identity; never persist a password or raw username."""
    normalized = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    host = client_host or "unknown"
    return hashlib.sha256(f"{host}\0{normalized}".encode("utf-8")).hexdigest()


class SecurityMixin:
    """Store-backed, bounded authentication failure windows."""

    def auth_rate_retry_after(
        self, key_hash: str, now: float | None = None,
        *, limit: int = AUTH_RATE_LIMIT, window: int = AUTH_RATE_WINDOW_SECONDS,
    ) -> int | None:
        now = float(time.time() if now is None else now)
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM auth_rate_limits WHERE key_hash=?", (key_hash,)
            ).fetchone()
        if row is None or now - float(row["window_start"]) >= window:
            return None
        if int(row["failures"]) < limit:
            return None
        return max(1, math.ceil(window - (now - float(row["window_start"]))))

    def _prune_auth_rate_limits_locked(
        self, now: float, window: float, max_entries: int, protect_key: str | None = None
    ) -> int:
        """Remove expired windows and bound the local limiter table."""
        before = self.db.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0]
        self.db.execute(
            "DELETE FROM auth_rate_limits WHERE window_start<=?", (now - window,)
        )
        overflow = max(
            0,
            self.db.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0]
            - max_entries,
        )
        if overflow and protect_key is None:
            self.db.execute(
                """
                DELETE FROM auth_rate_limits WHERE key_hash IN (
                    SELECT key_hash FROM auth_rate_limits
                    ORDER BY updated_at ASC,key_hash ASC LIMIT ?
                )
                """,
                (overflow,),
            )
        elif overflow:
            self.db.execute(
                """
                DELETE FROM auth_rate_limits WHERE key_hash IN (
                    SELECT key_hash FROM auth_rate_limits WHERE key_hash!=?
                    ORDER BY updated_at ASC,key_hash ASC LIMIT ?
                )
                """,
                (protect_key, overflow),
            )
        after = self.db.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0]
        return before - after

    @staticmethod
    def _validate_auth_prune_values(window: float, max_entries: int) -> None:
        if isinstance(window, bool) or not isinstance(window, (int, float)) or not math.isfinite(float(window)) or window <= 0:
            raise ValueError("invalid authentication rate window")
        if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("invalid authentication rate entry bound")

    def prune_auth_rate_limits(
        self, now: float | None = None, *, window: float = AUTH_RATE_WINDOW_SECONDS,
        max_entries: int = MAX_AUTH_RATE_ENTRIES,
    ) -> int:
        """Prune expired/overflow rows and return the number removed."""
        self._validate_auth_prune_values(window, max_entries)
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            return self._prune_auth_rate_limits_locked(now, float(window), max_entries)

    def record_auth_failure(
        self, key_hash: str, now: float | None = None,
        *, limit: int = AUTH_RATE_LIMIT, window: int = AUTH_RATE_WINDOW_SECONDS,
        max_entries: int = MAX_AUTH_RATE_ENTRIES,
    ) -> int:
        now = float(time.time() if now is None else now)
        self._validate_auth_prune_values(window, max_entries)
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM auth_rate_limits WHERE key_hash=?", (key_hash,)
            ).fetchone()
            if row is None or now - float(row["window_start"]) >= window:
                window_start, failures = now, 0
            else:
                window_start, failures = float(row["window_start"]), int(row["failures"])
            failures = min(limit, failures + 1)
            self.db.execute(
                """
                INSERT INTO auth_rate_limits(key_hash,window_start,failures,updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(key_hash) DO UPDATE SET
                    window_start=excluded.window_start,failures=excluded.failures,
                    updated_at=excluded.updated_at
                """,
                (key_hash, window_start, failures, now),
            )
            self._prune_auth_rate_limits_locked(
                now, float(window), max_entries, protect_key=key_hash
            )
            return failures

    def reset_auth_rate_limit(self, key_hash: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM auth_rate_limits WHERE key_hash=?", (key_hash,))

    def _account_table_counts(self, user_id: str) -> dict[str, int]:
        """Count every table with an owner column, including additive batches."""
        counts: dict[str, int] = {}
        tables = self.db.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name
            """
        ).fetchall()
        for table in tables:
            name = table["name"]
            # Parameterized pragma_table_info avoids constructing an identifier.
            columns = {
                row["name"]
                for row in self.db.execute(
                    "SELECT name FROM pragma_table_info(?)", (name,)
                ).fetchall()
            }
            if "user_id" not in columns:
                continue
            query = OWNER_COUNT_QUERIES.get(name)
            if query is None:
                # A newly added owner column must be reviewed before deletion.
                raise AccountError(f"owner table is not registered: {name}", "incomplete_deletion")
            counts[name] = self.db.execute(query, (user_id,)).fetchone()[0]
        return counts

    def preview_account_deletion(self, user_id: str) -> dict[str, Any]:
        if self.user(user_id) is None:
            raise AccountError("account not found", "not_found")
        with self.lock:
            counts = self._account_table_counts(user_id)
        return {
            "tables": counts,
            "total_rows": sum(counts.values()),
            "confirmation_required": True,
            "external_action": False,
        }

    def delete_user(self, user_id: str, now: float | None = None, *, confirm: bool = False) -> dict[str, Any]:
        """Delete an account and verify that no owner-scoped rows remain."""
        if confirm is not True:
            raise AccountError("confirmed account deletion required", "confirmation_required")
        with self.lock, self.db:
            if self.user(user_id) is None:
                raise AccountError("account not found", "not_found")
            counts = self._account_table_counts(user_id)
            self.db.execute("DELETE FROM users WHERE id=?", (user_id,))
            remaining = self._account_table_counts(user_id)
            if any(remaining.values()) or self.db.execute("PRAGMA foreign_key_check").fetchall():
                raise AccountError("account deletion left derived rows", "incomplete_deletion")
            return {
                "deleted": True,
                "tables": counts,
                "total_rows": sum(counts.values()),
                "remaining_rows": sum(remaining.values()),
            }


__all__ = [
    "AUTH_RATE_LIMIT", "AUTH_RATE_WINDOW_SECONDS", "MAX_AUTH_RATE_ENTRIES", "AccountError",
    "SecurityMixin", "auth_rate_key",
]
