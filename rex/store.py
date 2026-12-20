"""SQLite persistence for the isolated Rex V1 local prototype.

The store deliberately contains no provider credentials and no network clients.  An
optional storage key is held only in memory for SQLCipher/backup encryption.  All
queries are scoped by user id; session tokens are stored only as hashes.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import secrets
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Callable

from .audit_guard import validate_audit_payload
from .calendar import CalendarError, CalendarMixin
from .documents import (
    DEFAULT_FILE_RETENTION_SECONDS,
    MAX_FILE_RETENTION_SECONDS,
    MAX_RETAINED_EXTRACTED_CHARS,
)
from .importer import ImportMixin
from .missed_promises import (
    MAX_MISSED_PROMISE_STATES,
    MissedPromiseError,
    MissedPromiseMixin,
)
from .notifications import NotificationControlError, NotificationMixin
from .personalization import PersonalizationError, PersonalizationMixin
from .provenance import ProvenanceError, ProvenanceMixin
from .scheduling import (
    DEFAULT_TIMEZONE,
    RECURRENCE_KINDS,
    ScheduleError,
    get_zone,
    is_ambiguous_local,
    make_recurrence_anchor,
    next_occurrence,
    parse_recurrence_anchor,
    quiet_info,
)
from .secret_screen import screen_context, screen_text
from .security import SecurityMixin, normalize_account_name
from .storage_crypto import (
    StorageError,
    database_kind,
    decrypt_backup,
    encrypt_backup,
    open_sqlcipher,
    parse_storage_key,
)

SESSION_TTL = 8 * 60 * 60
MAX_SESSIONS_PER_USER = 5
APPROVAL_TTL = 15 * 60
MAX_REPEAT_MINUTES = 7 * 24 * 60
LONG_TASK_STATUSES = {"pending", "running", "paused", "interrupted", "completed", "cancelled"}
NOTIFICATION_STATUSES = {"unread", "snoozed", "digest", "read", "cancelled"}
GOAL_STATUSES = {"active", "completed", "archived"}
# Task-history actions a model-proposed undo may reverse. "created"
# is excluded (undoing it would delete the task) and so is
# "deleted" (restoring a deleted task is not a model proposal).
UNDOABLE_TASK_ACTIONS = {
    "updated", "rescheduled", "occurrence.completed",
    "occurrence.rescheduled", "occurrence.cancelled",
}
# Goal changes goal.undo may reverse: never "created" (undoing it
# would delete the goal), never "deleted" (no resurrection), and
# never "undone" itself (no redo through the undo path).
UNDOABLE_GOAL_ACTIONS = {"updated", "completed", "archived", "reopened"}
# Long-task changes longtask.undo may reverse: rename and status
# transitions only. Never "created" (undoing it would delete the
# task), never "deleted" (no resurrection), never step completion
# (an attached tool may have run; its effects cannot be un-run),
# never "interrupted" (system recovery) and never "undone" itself.
UNDOABLE_LONG_TASK_ACTIONS = {"renamed", "running", "paused", "cancelled"}
SNOOZE_OPTIONS = (5, 15, 30, 60)
MAX_FILES_PER_USER = 1000
MAX_USER_FILE_BYTES = 50 * 1024 * 1024
MAX_GOALS_PER_USER = 1000
MAX_TOOL_RESULT_BYTES = 100_000
MAX_CONVERSATION_TURNS = 100
MAX_CONVERSATION_HISTORY = 1000
CONVERSATION_TURN_TTL_DAYS = 30
CONVERSATION_TURN_TTL_SECONDS = CONVERSATION_TURN_TTL_DAYS * 24 * 60 * 60
MAX_BRIEF_OUTBOX = 200
# Every list section a backup must carry explicitly; a missing section
# refuses the whole restore instead of silently wiping that domain.
BACKUP_LIST_SECTIONS = (
    "memories", "memory_history", "memory_derivatives", "tasks", "task_history",
    "approvals", "long_tasks", "long_task_history", "notifications",
    "missed_promise_states", "files", "goals", "goal_history",
    "conversation_turns", "brief_outbox", "people", "personal_preferences",
    "personal_promises", "calendar_events", "notification_type_preferences",
    "personalization_proposals", "personalization_correction_patterns",
)
# Nullable single-object sections, also required to be present explicitly.
BACKUP_OBJECT_SECTIONS = (
    "notification_preferences", "conversation_preferences", "brief_schedule",
)
DEFAULT_BRIEF_INTERVAL = 1440


class StoreError(ValueError):
    """A domain error that can be shown without exposing internals."""


class NestedTransactionError(StoreError):
    pass


class ApprovalError(StoreError):
    def __init__(self, message: str, code: str = "invalid_approval"):
        super().__init__(message)
        self.code = code


class LongTaskError(StoreError):
    def __init__(self, message: str, code: str = "invalid_long_task"):
        super().__init__(message)
        self.code = code


class NotificationError(StoreError):
    def __init__(self, message: str, code: str = "invalid_notification"):
        super().__init__(message)
        self.code = code


class TaskError(StoreError):
    def __init__(self, message: str, code: str = "invalid_task"):
        super().__init__(message)
        self.code = code


class GoalError(StoreError):
    def __init__(self, message: str, code: str = "invalid_goal"):
        super().__init__(message)
        self.code = code


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def backup_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    """Per-section counts + SHA-256 over canonical JSON; no owner identity."""
    sections: dict[str, Any] = {}
    total = 0
    for name in BACKUP_LIST_SECTIONS:
        items = payload[name]
        sections[name] = {"count": len(items), "sha256": sha256(canonical_json(items))}
        total += len(items)
    for name in BACKUP_OBJECT_SECTIONS:
        value = payload[name]
        count = 0 if value is None else 1
        sections[name] = {"count": count, "sha256": sha256(canonical_json(value))}
        total += count
    body = {"sections": sections, "total_count": total}
    return {**body, "manifest_sha256": sha256(canonical_json(body))}


def verify_backup_manifest(data: dict[str, Any]) -> dict[str, Any]:
    """Fail closed before any mutation on a missing/tampered manifest."""
    manifest = data.get("manifest")
    if not isinstance(manifest, dict):
        # Legacy pre-manifest backup: fill newer sections, but a bare
        # {format,version} wipe and non-list sections still fail closed.
        if not any(name in data for name in BACKUP_LIST_SECTIONS):
            raise StoreError("backup manifest is required")
        for name in BACKUP_LIST_SECTIONS:
            data.setdefault(name, [])
            if not isinstance(data[name], list):
                raise StoreError("invalid backup sections")
        for name in BACKUP_OBJECT_SECTIONS:
            data.setdefault(name, None)
            if data[name] is not None and not isinstance(data[name], dict):
                raise StoreError("invalid backup sections")
        return {**backup_manifest(data), "legacy": True}
    expected_names = set(BACKUP_LIST_SECTIONS) | set(BACKUP_OBJECT_SECTIONS)
    if any(name not in data for name in expected_names):
        raise StoreError("backup section is missing")
    sections = manifest.get("sections")
    if not isinstance(sections, dict) or set(sections) != expected_names:
        raise StoreError("backup manifest sections mismatch")
    for name in BACKUP_LIST_SECTIONS:
        if not isinstance(data[name], list):
            raise StoreError("invalid backup sections")
    for name in BACKUP_OBJECT_SECTIONS:
        if data[name] is not None and not isinstance(data[name], dict):
            raise StoreError("invalid backup sections")
    recomputed = backup_manifest(data)
    if not hmac.compare_digest(
        str(manifest.get("manifest_sha256", "")), recomputed["manifest_sha256"]
    ) or sections != recomputed["sections"] or manifest.get("total_count") != recomputed["total_count"]:
        raise StoreError("backup manifest mismatch")
    return recomputed


def _password_record(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return f"{salt.hex()}${digest.hex()}"


_DUMMY_SALT = bytes.fromhex("7265782d64756d6d792d73616c742121")
_DUMMY_DIGEST = hashlib.pbkdf2_hmac(
    "sha256", b"rex-dummy-password", _DUMMY_SALT, 210_000
)


def _password_matches(password: str, record: str | None) -> bool:
    """One PBKDF2 on every path; unknown/malformed never authenticate."""
    try:
        salt_hex, expected_hex = (record or "").split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
        if len(salt) != 16 or len(expected) != 32:
            raise ValueError("malformed record")
    except (ValueError, TypeError):
        salt, expected, record = _DUMMY_SALT, _DUMMY_DIGEST, None
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return record is not None and hmac.compare_digest(actual, expected)


def _new_id() -> str:
    return secrets.token_urlsafe(12)


_UNSET = object()


def _as_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _file_as_dict(row: sqlite3.Row | None, now: float | None = None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    raw_overview = result.pop("overview_json", None)
    result.pop("retained_text_json", None)
    try:
        overview = json.loads(raw_overview) if raw_overview else {}
    except (TypeError, json.JSONDecodeError):
        overview = {}
    result["overview"] = overview if isinstance(overview, dict) else {}
    if "retain_extracted_text" in result:
        result["retain_extracted_text"] = bool(result["retain_extracted_text"])
    expired = bool(
        now is not None and result.get("retention_expires_at") is not None
        and float(result["retention_expires_at"]) <= now)
    if expired:  # pure read: filter expired retained text, mutate nothing
        result["retain_extracted_text"] = False
        result["retention_expires_at"] = None
    result["retained_text_available"] = bool(
        not expired and row.keys() and "retained_text_json" in row.keys()
        and row["retained_text_json"])
    return result


_TASK_SELECT = """
SELECT tasks.*,
    COALESCE(task_metadata.list_name,'personal') AS list_name,
    COALESCE(task_metadata.priority,0) AS priority,
    COALESCE(task_metadata.position,0) AS position,
    task_metadata.idempotency_key,
    task_metadata.completed_at,
    task_metadata.review_reason
FROM tasks
LEFT JOIN task_metadata ON task_metadata.task_id=tasks.id
"""


def _split_sql(script: str) -> list[str]:
    out, buf = [], ""
    for line in script.splitlines(True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)
    return out


class Store(
    ProvenanceMixin, ImportMixin, SecurityMixin, CalendarMixin, NotificationMixin,
    PersonalizationMixin, MissedPromiseMixin,
):
    """A small, thread-safe store for the local V1-A journeys.

    A single connection is guarded by an reentrant lock.  File-backed databases use
    WAL and a busy timeout; ``:memory:`` is supported for isolated unit tests.
    """

    def __init__(
        self, path: str | Path = ":memory:", *, storage_key: str | bytes | None = None
    ):
        self.path = str(path)
        try:
            self.storage_key = parse_storage_key(storage_key)
            kind = database_kind(self.path)
        except (StorageError, OSError) as exc:
            raise StoreError(str(exc)) from exc
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        if self.storage_key is not None and kind == "plaintext":
            raise StoreError(
                "plaintext database requires offline migration; run "
                "python -m rex.storage_crypto with REX_STORAGE_KEY while Rex is stopped"
            )
        if self.storage_key is None and kind == "encrypted":
            raise StoreError("database is encrypted; REX_STORAGE_KEY is required")
        try:
            if self.storage_key is not None:
                self.db = open_sqlcipher(self.path, self.storage_key)
            else:
                self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
                self.db.row_factory = sqlite3.Row
        except StorageError as exc:
            raise StoreError(str(exc)) from exc
        self.storage_encrypted = self.storage_key is not None
        self.lock = threading.RLock()
        self._tx_depth = 0
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA busy_timeout=5000")
            if self.path != ":memory:":
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA synchronous=NORMAL")
            self._migrate()
        except StoreError:
            with suppress(Exception):
                self.db.close()
            raise
        except Exception:
            with suppress(Exception):
                self.db.close()
            raise StoreError("unable to initialize SQLite database") from None

    @contextmanager
    def _tx(self, manage: bool = True):
        if manage and (self._tx_depth > 0 or self.db.in_transaction):
            raise NestedTransactionError("nested managed transaction")
        if not manage:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        self._tx_depth += 1
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()
        finally:
            self._tx_depth -= 1

    def _migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 8:
            raise StoreError("unsupported database version")
        with self.lock, self._tx():
            fork = self.db.execute(
                "SELECT COUNT(*) FROM (SELECT 1 FROM audit GROUP BY user_id,prev_hash HAVING COUNT(*)>1)"
            ).fetchone()[0] if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit'"
            ).fetchone() else 0
            if fork:
                raise StoreError(f"audit chain fork detected: {fork} duplicate links")
            for _stmt in _split_sql(
                """
                CREATE TABLE IF NOT EXISTS users(
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_privacy_prefs(
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    opt_in INTEGER NOT NULL DEFAULT 0,
                    disclosure_version INTEGER NOT NULL DEFAULT 0,
                    sensitive_mode TEXT NOT NULL DEFAULT 'block',
                    allow_fallback_resend INTEGER NOT NULL DEFAULT 1,
                    opted_at REAL
                );
                CREATE TABLE IF NOT EXISTS provider_cooldown(
                    provider TEXT PRIMARY KEY,
                    until_epoch REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    csrf TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
                CREATE TABLE IF NOT EXISTS memories(
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    memory_key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    source TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(user_id, memory_key)
                );
                CREATE TABLE IF NOT EXISTS memory_metadata(
                    user_id TEXT NOT NULL,
                    memory_key TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'fact',
                    person TEXT,
                    source_turn TEXT,
                    origin TEXT NOT NULL DEFAULT 'stated',
                    consent INTEGER NOT NULL DEFAULT 1,
                    confirmed_at REAL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    review_reason TEXT,
                    PRIMARY KEY(user_id,memory_key),
                    FOREIGN KEY(user_id,memory_key) REFERENCES memories(user_id,memory_key) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS memory_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    memory_key TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_snapshot TEXT,
                    after_snapshot TEXT,
                    created_at REAL NOT NULL,
                    undone_at REAL
                );
                CREATE INDEX IF NOT EXISTS memory_history_key
                    ON memory_history(user_id,memory_key,id);
                CREATE TABLE IF NOT EXISTS memory_derivatives(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    memory_key TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    reference_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(user_id,memory_key,kind,reference_id)
                );
                CREATE INDEX IF NOT EXISTS memory_derivatives_key
                    ON memory_derivatives(user_id,memory_key,status);
                CREATE TABLE IF NOT EXISTS tasks(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    repeat_minutes INTEGER NOT NULL DEFAULT 0,
                    recurrence TEXT NOT NULL DEFAULT 'interval',
                    timezone TEXT NOT NULL DEFAULT 'Asia/Damascus',
                    recurrence_anchor TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_fired_at REAL
                );
                CREATE INDEX IF NOT EXISTS tasks_user_due ON tasks(user_id, status, due_at);
                CREATE TABLE IF NOT EXISTS goals(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    target_at REAL,
                    status TEXT NOT NULL DEFAULT 'active',
                    progress INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL
                );
                CREATE INDEX IF NOT EXISTS goals_user ON goals(user_id, status, updated_at);
                CREATE TABLE IF NOT EXISTS goal_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    goal_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_snapshot TEXT,
                    after_snapshot TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS goal_history_goal
                    ON goal_history(user_id, goal_id, id);
                CREATE TABLE IF NOT EXISTS approvals(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    used_at REAL,
                    preview_json TEXT,
                    dedupe_key TEXT
                );
                CREATE INDEX IF NOT EXISTS approvals_user ON approvals(user_id);
                CREATE TABLE IF NOT EXISTS audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    event TEXT NOT NULL,
                    data TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    hash TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_user ON audit(user_id, id);
                CREATE UNIQUE INDEX IF NOT EXISTS audit_chain_unique ON audit(user_id, prev_hash);
                CREATE TABLE IF NOT EXISTS files(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    mime TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS files_user ON files(user_id);
                CREATE TABLE IF NOT EXISTS file_metadata(
                    file_id TEXT PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
                    format TEXT NOT NULL DEFAULT 'text',
                    content_encoding TEXT NOT NULL DEFAULT 'utf8',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT,
                    safety_status TEXT NOT NULL DEFAULT 'safe',
                    overview_json TEXT NOT NULL DEFAULT '{}',
                    retain_extracted_text INTEGER NOT NULL DEFAULT 0,
                    retention_expires_at REAL,
                    retained_text_json TEXT
                );
                CREATE TABLE IF NOT EXISTS long_tasks(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    steps TEXT NOT NULL,
                    current_step INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    completed_at REAL
                );
                CREATE INDEX IF NOT EXISTS long_tasks_user ON long_tasks(user_id, status);
                CREATE TABLE IF NOT EXISTS long_task_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    long_task_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_snapshot TEXT,
                    after_snapshot TEXT,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS long_task_history_task
                    ON long_task_history(user_id, long_task_id, id);
                CREATE TABLE IF NOT EXISTS long_task_effects(
                    task_id TEXT NOT NULL REFERENCES long_tasks(id) ON DELETE CASCADE,
                    step_index INTEGER NOT NULL,
                    effect_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY(task_id, step_index)
                );
                CREATE TABLE IF NOT EXISTS long_task_tools(
                    task_id TEXT NOT NULL REFERENCES long_tasks(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    step_index INTEGER NOT NULL,
                    tool TEXT NOT NULL,
                    arguments TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(task_id, step_index)
                );
                CREATE INDEX IF NOT EXISTS long_task_tools_user
                    ON long_task_tools(user_id, task_id, step_index);
                CREATE TABLE IF NOT EXISTS notifications(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    task_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    original_due_at REAL NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    read_at REAL,
                    snoozed_until REAL,
                    UNIQUE(user_id, occurrence_key)
                );
                CREATE INDEX IF NOT EXISTS notifications_user_due
                    ON notifications(user_id, status, due_at);
                CREATE TABLE IF NOT EXISTS notification_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    notification_id TEXT NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    action TEXT NOT NULL,
                    original_due_at REAL NOT NULL,
                    due_at REAL NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS notification_history_user
                    ON notification_history(user_id, notification_id, id);
                CREATE TABLE IF NOT EXISTS notification_preferences(
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    timezone TEXT NOT NULL,
                    quiet_enabled INTEGER NOT NULL DEFAULT 0,
                    quiet_start INTEGER,
                    quiet_end INTEGER,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notification_type_preferences(
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    channel TEXT NOT NULL DEFAULT 'in_app',
                    channel_consent INTEGER NOT NULL DEFAULT 1,
                    digest_after_minutes INTEGER NOT NULL DEFAULT 0,
                    frequency_cap INTEGER NOT NULL DEFAULT 0,
                    window_minutes INTEGER NOT NULL DEFAULT 60,
                    updated_at REAL,
                    PRIMARY KEY(user_id,kind)
                );
                CREATE TABLE IF NOT EXISTS conversation_preferences(
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    max_turns INTEGER NOT NULL DEFAULT 20,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversation_turns(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    context_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS conversation_turns_user
                    ON conversation_turns(user_id, id);
                CREATE TABLE IF NOT EXISTS brief_schedules(
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    interval_minutes INTEGER NOT NULL DEFAULT 1440,
                    next_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS brief_outbox(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    claimed_at REAL,
                    UNIQUE(user_id, due_at)
                );
                CREATE INDEX IF NOT EXISTS brief_outbox_user
                    ON brief_outbox(user_id, status, due_at);
                CREATE TABLE IF NOT EXISTS task_metadata(
                    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    list_name TEXT NOT NULL DEFAULT 'personal',
                    priority INTEGER NOT NULL DEFAULT 0,
                    position INTEGER NOT NULL DEFAULT 0,
                    idempotency_key TEXT,
                    completed_at REAL,
                    review_reason TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS task_metadata_idempotency
                    ON task_metadata(user_id, idempotency_key);
                CREATE INDEX IF NOT EXISTS task_metadata_list
                    ON task_metadata(user_id, list_name, position);
                CREATE TABLE IF NOT EXISTS task_occurrences(
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    occurrence_key TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    completed_at REAL,
                    PRIMARY KEY(task_id, occurrence_key)
                );
                CREATE INDEX IF NOT EXISTS task_occurrences_due
                    ON task_occurrences(task_id, status, due_at);
                CREATE INDEX IF NOT EXISTS task_occurrences_occurrence
                    ON task_occurrences(occurrence_key);
                CREATE TABLE IF NOT EXISTS task_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    task_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_snapshot TEXT,
                    after_snapshot TEXT,
                    created_at REAL NOT NULL,
                    undone_at REAL
                );
                CREATE INDEX IF NOT EXISTS task_history_task
                    ON task_history(user_id, task_id, id);
                CREATE TABLE IF NOT EXISTS person_registry(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(user_id,name_key)
                );
                CREATE INDEX IF NOT EXISTS person_registry_user
                    ON person_registry(user_id,name_key);
                CREATE TABLE IF NOT EXISTS person_aliases(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    person_id TEXT NOT NULL REFERENCES person_registry(id) ON DELETE CASCADE,
                    alias TEXT NOT NULL,
                    alias_key TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    UNIQUE(user_id,alias_key)
                );
                CREATE INDEX IF NOT EXISTS person_aliases_person
                    ON person_aliases(user_id,person_id,alias_key);
                CREATE TABLE IF NOT EXISTS personal_preferences(
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    consent INTEGER NOT NULL DEFAULT 0,
                    confirmed_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(user_id,category,key)
                );
                CREATE INDEX IF NOT EXISTS personal_preferences_user
                    ON personal_preferences(user_id,category);
                CREATE TABLE IF NOT EXISTS personalization_proposals(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    before_value TEXT,
                    before_consent INTEGER,
                    before_confirmed_at REAL,
                    before_exists INTEGER NOT NULL DEFAULT 0,
                    after_value TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'proposed',
                    consent INTEGER NOT NULL DEFAULT 0,
                    confirmed_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    applied_at REAL,
                    rolled_back_at REAL
                );
                CREATE INDEX IF NOT EXISTS personalization_proposals_user
                    ON personalization_proposals(user_id,status,created_at);
                CREATE TABLE IF NOT EXISTS personalization_correction_patterns(
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    correction_count INTEGER NOT NULL DEFAULT 0,
                    last_value TEXT NOT NULL,
                    proposal_id TEXT REFERENCES personalization_proposals(id) ON DELETE SET NULL,
                    first_corrected_at REAL NOT NULL,
                    last_corrected_at REAL NOT NULL,
                    PRIMARY KEY(user_id,category,key,last_value)
                );
                CREATE INDEX IF NOT EXISTS personalization_correction_patterns_user
                    ON personalization_correction_patterns(user_id,last_corrected_at);
                CREATE TABLE IF NOT EXISTS personal_promises(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    consent INTEGER NOT NULL DEFAULT 0,
                    confirmed_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL
                );
                CREATE INDEX IF NOT EXISTS personal_promises_user
                    ON personal_promises(user_id,category,status);
                CREATE TABLE IF NOT EXISTS import_batches(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    preview_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    applied_at REAL,
                    status TEXT NOT NULL DEFAULT 'preview'
                );
                CREATE INDEX IF NOT EXISTS import_batches_user
                    ON import_batches(user_id,status,created_at);
                CREATE TABLE IF NOT EXISTS calendar_events(
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    start_at REAL NOT NULL,
                    end_at REAL NOT NULL,
                    timezone TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'confirmed',
                    buffer_before_minutes INTEGER NOT NULL DEFAULT 0,
                    buffer_after_minutes INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS calendar_events_user_time
                    ON calendar_events(user_id,status,start_at,end_at);
                CREATE TABLE IF NOT EXISTS auth_rate_limits(
                    key_hash TEXT PRIMARY KEY,
                    window_start REAL NOT NULL,
                    failures INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS auth_rate_limits_updated
                    ON auth_rate_limits(updated_at,key_hash);
                CREATE INDEX IF NOT EXISTS auth_rate_limits_window
                    ON auth_rate_limits(window_start);
                CREATE TABLE IF NOT EXISTS missed_promise_states(
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    task_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL,
                    due_at REAL,
                    acknowledged_at REAL,
                    snoozed_until REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(user_id,occurrence_key),
                    FOREIGN KEY(task_id,occurrence_key)
                        REFERENCES task_occurrences(task_id,occurrence_key) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS missed_promise_states_user
                    ON missed_promise_states(user_id,occurrence_key);
                """
            ):
                self.db.execute(_stmt)
            if self.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise StoreError("database integrity check failed")
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS audit_chain_unique ON audit(user_id,prev_hash)")
            missed_promise_columns = {
                row["name"]
                for row in self.db.execute("PRAGMA table_info(missed_promise_states)").fetchall()
            }
            if "due_at" not in missed_promise_columns:
                self.db.execute("ALTER TABLE missed_promise_states ADD COLUMN due_at REAL")
            file_metadata_columns = {
                row["name"] for row in self.db.execute("PRAGMA table_info(file_metadata)").fetchall()
            }
            if "overview_json" not in file_metadata_columns:
                self.db.execute(
                    "ALTER TABLE file_metadata ADD COLUMN overview_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "retain_extracted_text" not in file_metadata_columns:
                self.db.execute(
                    "ALTER TABLE file_metadata ADD COLUMN retain_extracted_text INTEGER NOT NULL DEFAULT 0"
                )
            if "retention_expires_at" not in file_metadata_columns:
                self.db.execute("ALTER TABLE file_metadata ADD COLUMN retention_expires_at REAL")
            if "retained_text_json" not in file_metadata_columns:
                self.db.execute("ALTER TABLE file_metadata ADD COLUMN retained_text_json TEXT")
            task_columns = {
                row["name"] for row in self.db.execute("PRAGMA table_info(tasks)").fetchall()
            }
            added_recurrence = False
            if "recurrence" not in task_columns:
                self.db.execute(
                    "ALTER TABLE tasks ADD COLUMN recurrence TEXT NOT NULL DEFAULT 'interval'"
                )
                added_recurrence = True
            if "timezone" not in task_columns:
                self.db.execute(
                    "ALTER TABLE tasks ADD COLUMN timezone TEXT NOT NULL DEFAULT 'Asia/Damascus'"
                )
            if "recurrence_anchor" not in task_columns:
                self.db.execute("ALTER TABLE tasks ADD COLUMN recurrence_anchor TEXT")
            if added_recurrence:
                self.db.execute("UPDATE tasks SET recurrence='none' WHERE repeat_minutes=0")
            positions: dict[str, int] = {}
            for row in self.db.execute(
                """
                SELECT tasks.id,tasks.user_id FROM tasks
                JOIN users ON users.id=tasks.user_id
                ORDER BY tasks.created_at,tasks.id
                """
            ).fetchall():
                position = positions.get(row["user_id"], 0)
                positions[row["user_id"]] = position + 1
                self.db.execute(
                    """
                    INSERT OR IGNORE INTO task_metadata(
                        task_id,user_id,list_name,priority,position,idempotency_key
                    ) VALUES(?,?, 'personal',0,?,NULL)
                    """,
                    (row["id"], row["user_id"], position),
                )
            for row in self.db.execute(
                "SELECT id,due_at,status,created_at FROM tasks"
            ).fetchall():
                occurrence_status = {
                    "pending": "pending",
                    "fired": "fired",
                    "done": "completed",
                    "cancelled": "cancelled",
                }.get(row["status"], "pending")
                self.db.execute(
                    """
                    INSERT OR IGNORE INTO task_occurrences(
                        task_id,occurrence_key,due_at,status,created_at,completed_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (
                        row["id"],
                        f"{row['id']}:{float(row['due_at']):.6f}",
                        row["due_at"],
                        occurrence_status,
                        row["created_at"],
                        row["created_at"] if occurrence_status != "pending" else None,
                    ),
                )
            # Bind any pre-due-binding prompt rows to their existing occurrence.
            # Rows whose occurrence disappeared remain NULL and are ignored or
            # pruned by the tracking layer rather than becoming active state.
            self.db.execute(
                """
                UPDATE missed_promise_states
                SET due_at=(
                    SELECT o.due_at FROM task_occurrences o
                    WHERE o.task_id=missed_promise_states.task_id
                      AND o.occurrence_key=missed_promise_states.occurrence_key
                )
                WHERE due_at IS NULL
                """
            )
            for row in self.db.execute(
                "SELECT user_id,memory_key,created_at FROM memories"
            ).fetchall():
                self.db.execute(
                    """
                    INSERT OR IGNORE INTO memory_metadata(
                        user_id,memory_key,category,person,source_turn,origin,consent,
                        confirmed_at,revision,review_reason
                    ) VALUES(?,?,'fact',NULL,NULL,'stated',1,?,1,NULL)
                    """,
                    (row["user_id"], row["memory_key"], row["created_at"]),
                )
            # Files predate the document batch.  Backfill metadata without
            # rewriting content; the v7 additive schema also includes prompt state.
            for row in self.db.execute("SELECT id,name,mime,content FROM files").fetchall():
                try:
                    from .documents import document_format

                    format_name = document_format(row["name"], row["mime"])
                except Exception:
                    format_name = "text"
                encoded = row["content"].encode("utf-8")
                self.db.execute(
                    """
                    INSERT OR IGNORE INTO file_metadata(
                        file_id,format,content_encoding,size_bytes,sha256,safety_status
                    ) VALUES(?,?,?,?,?,'safe')
                    """,
                    (
                        row["id"], format_name, "utf8", len(encoded),
                        hashlib.sha256(encoded).hexdigest(),
                    ),
                )
            approval_columns = {
                row["name"]
                for row in self.db.execute("PRAGMA table_info(approvals)").fetchall()
            }
            if "preview_json" not in approval_columns:
                self.db.execute("ALTER TABLE approvals ADD COLUMN preview_json TEXT")
            if "dedupe_key" not in approval_columns:
                self.db.execute("ALTER TABLE approvals ADD COLUMN dedupe_key TEXT")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS approvals_live_dedupe "
                "ON approvals(user_id,dedupe_key) "
                "WHERE dedupe_key IS NOT NULL AND status IN ('pending','approved')"
            )
            self.db.execute("PRAGMA user_version=8")

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # ---- users and sessions -------------------------------------------------
    def create_user(self, name: str, password: str, now: float | None = None) -> dict[str, str]:
        now = time.time() if now is None else now
        user_id = _new_id()
        record = _password_record(password)
        normalized = normalize_account_name(name)
        with self.lock, self.db:
            clash = any(
                normalize_account_name(row["name"]) == normalized
                for row in self.db.execute("SELECT name FROM users").fetchall()
            )
            if clash:
                raise sqlite3.IntegrityError("duplicate account")
            self.db.execute(
                "INSERT INTO users(id,name,password,created_at) VALUES(?,?,?,?)",
                (user_id, name, record, now),
            )
            self._audit_locked(user_id, "user.created", {}, now)
        session = self.new_session(user_id, now)
        assert session is not None  # no expected record: cannot be stale
        token, csrf, _ = session
        return {"id": user_id, "name": name, "token": token, "csrf": csrf}

    def login(self, name: str, password: str, now: float | None = None) -> dict[str, str] | None:
        now = time.time() if now is None else now
        normalized = normalize_account_name(name)
        with self.lock:
            row = next(
                (r for r in self.db.execute("SELECT * FROM users").fetchall()
                 if normalize_account_name(r["name"]) == normalized),
                None,
            )
        if not _password_matches(password, row["password"] if row else None):
            return None
        # F1: session issuance re-checks the verified record inside the
        # session transaction, so a password change that revoked all
        # sessions during PBKDF2 cannot be undone by this login.
        session = self.new_session(
            row["id"], now, expected_password_record=row["password"]
        )
        if session is None:
            return None
        token, csrf, _ = session
        return {"id": row["id"], "name": row["name"], "token": token, "csrf": csrf}

    def user(self, user_id: str) -> dict[str, str] | None:
        with self.lock:
            row = self.db.execute("SELECT id,name FROM users WHERE id=?", (user_id,)).fetchone()
        return _as_dict(row)

    def new_session(
        self, user_id: str, now: float | None = None,
        *, expected_password_record: str | None = None,
    ) -> tuple[str, str, float] | None:
        now = time.time() if now is None else now
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        expires = now + SESSION_TTL
        with self.lock, self.db:
            if expected_password_record is not None:
                current = self.db.execute(
                    "SELECT password FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if current is None or not hmac.compare_digest(
                    current["password"], expected_password_record
                ):
                    return None
            self.db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            self.db.execute(
                "INSERT INTO sessions(token_hash,user_id,csrf,expires_at,created_at) VALUES(?,?,?,?,?)",
                (sha256(token), user_id, csrf, expires, now),
            )
            self.db.execute(
                """
                DELETE FROM sessions WHERE user_id=? AND token_hash NOT IN (
                    SELECT token_hash FROM sessions WHERE user_id=?
                    ORDER BY created_at DESC,token_hash DESC LIMIT ?
                )
                """,
                (user_id, user_id, MAX_SESSIONS_PER_USER),
            )
        return token, csrf, expires

    def revoke_other_sessions(self, user_id: str, current_token: str | None) -> int:
        with self.lock, self.db:
            cur = self.db.execute(
                "DELETE FROM sessions WHERE user_id=? AND token_hash!=?",
                (user_id, sha256(current_token or "")),
            )
            return cur.rowcount

    def change_password(
        self, user_id: str, current: str, new: str,
        current_token: str | None, now: float | None = None,
    ) -> dict[str, str] | None:
        now = time.time() if now is None else now
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM users WHERE id=?", (user_id,)
            ).fetchone()
        if row is None or not _password_matches(current, row["password"]):
            return None
        record = _password_record(new)
        with self.lock, self.db:
            # F1: only the caller whose verified record is still current
            # may rotate it; a concurrent change wins and this one fails.
            updated = self.db.execute(
                "UPDATE users SET password=? WHERE id=? AND password=?",
                (record, user_id, row["password"]),
            )
            if updated.rowcount != 1:
                return None
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self._audit_locked(user_id, "user.password_changed", {}, now)
        session = self.new_session(
            user_id, now, expected_password_record=record
        )
        if session is None:
            return None
        token, csrf, _ = session
        return {"id": user_id, "name": row["name"], "token": token, "csrf": csrf}

    def session(self, token: str | None, now: float | None = None) -> dict[str, Any] | None:
        if not token:
            return None
        now = time.time() if now is None else now
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT user_id,csrf,expires_at FROM sessions WHERE token_hash=?", (sha256(token),)
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] <= now:
                self.db.execute("DELETE FROM sessions WHERE token_hash=?", (sha256(token),))
                return None
            return dict(row)

    def drop_session(self, token: str | None) -> None:
        if not token:
            return
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (sha256(token),))

    # ---- opt-in conversation context ---------------------------------------
    @staticmethod
    def _conversation_turn_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        try:
            context = json.loads(result.pop("context_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            context = {}
        result["context"] = context if isinstance(context, dict) else {}
        return result

    def get_conversation_preferences(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM conversation_preferences WHERE user_id=?", (user_id,)
            ).fetchone()
        if row is None:
            return {"enabled": False, "max_turns": 20, "updated_at": None}
        return {
            "enabled": bool(row["enabled"]), "max_turns": row["max_turns"],
            "updated_at": row["updated_at"],
        }

    def count_conversation_turns(self, user_id: str, now: float | None = None) -> int:
        now = time.time() if now is None else now
        with self.lock:
            row = self.db.execute(
                "SELECT COUNT(*) AS n FROM conversation_turns WHERE user_id=? AND created_at>?",
                (user_id, now - CONVERSATION_TURN_TTL_SECONDS),
            ).fetchone()
        return int(row["n"])

    def set_conversation_preferences(
        self, user_id: str, enabled: bool, max_turns: int = 20,
        now: float | None = None, *, clear: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor change the
        # preferences (and optionally clear stored turns) inside the
        # approval-consumption transaction, so the card and the change
        # commit or roll back together.
        now = time.time() if now is None else now
        if not isinstance(enabled, bool) or isinstance(max_turns, bool) or not isinstance(max_turns, int) or not 1 <= max_turns <= MAX_CONVERSATION_TURNS:
            raise StoreError("invalid conversation preferences")
        if not isinstance(clear, bool):
            raise StoreError("invalid conversation preferences")
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            cleared = 0
            if clear:
                cleared = self.db.execute(
                    "DELETE FROM conversation_turns WHERE user_id=?", (user_id,)
                ).rowcount
            self.db.execute(
                """
                INSERT INTO conversation_preferences(user_id,enabled,max_turns,updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,
                    max_turns=excluded.max_turns,updated_at=excluded.updated_at
                """,
                (user_id, int(enabled), max_turns, now),
            )
            self._audit_locked(
                user_id, "conversation.preferences",
                {"enabled": enabled, "max_turns": max_turns, "cleared": cleared}, now,
            )
            row = self.db.execute(
                "SELECT * FROM conversation_preferences WHERE user_id=?", (user_id,)
            ).fetchone()
        return {"enabled": bool(row["enabled"]), "max_turns": row["max_turns"], "updated_at": row["updated_at"]}

    def append_conversation_turn(
        self, user_id: str, role: str, content: str, now: float | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Append a turn only while the user has explicitly enabled local history."""
        now = time.time() if now is None else now
        if role not in {"user", "assistant"} or not isinstance(content, str):
            raise StoreError("invalid conversation turn")
        maximum = 4000 if role == "user" else 10000
        if not content.strip() or len(content) > maximum:
            raise StoreError("invalid conversation content")
        context = context or {}
        if not isinstance(context, dict) or len(canonical_json(context)) > 10000:
            raise StoreError("invalid conversation context")
        content, redacted = screen_text(content)
        context, context_redacted = screen_context(context)
        redacted += context_redacted
        with self.lock, self.db:
            preferences = self.db.execute(
                "SELECT enabled,max_turns FROM conversation_preferences WHERE user_id=?", (user_id,)
            ).fetchone()
            if preferences is None or not preferences["enabled"]:
                return None
            max_turns = int(preferences["max_turns"])
            expired = self.db.execute(
                "DELETE FROM conversation_turns WHERE user_id=? AND created_at<=?",
                (user_id, now - CONVERSATION_TURN_TTL_SECONDS),
            ).rowcount
            if expired:
                self._audit_locked(user_id, "conversation.turns_expired", {"expired_count": expired}, now)
            self.db.execute(
                """
                DELETE FROM conversation_turns WHERE user_id=? AND id NOT IN (
                    SELECT id FROM conversation_turns WHERE user_id=? ORDER BY id DESC LIMIT ?
                )
                """,
                (user_id, user_id, max(0, max_turns - 1)),
            )
            cursor = self.db.execute(
                """
                INSERT INTO conversation_turns(user_id,role,content,context_json,created_at)
                VALUES(?,?,?,?,?)
                """,
                (user_id, role, content, canonical_json(context), now),
            )
            row = self.db.execute(
                "SELECT * FROM conversation_turns WHERE id=? AND user_id=?",
                (cursor.lastrowid, user_id),
            ).fetchone()
            self._audit_locked(
                user_id, "conversation.turn_saved",
                {"turn_id": cursor.lastrowid, "role": role, "redacted": bool(redacted), "redacted_count": redacted}, now,
            )
        result = self._conversation_turn_dict(row)
        result["secret_redacted"] = bool(redacted)
        result["redacted_count"] = redacted
        return result

    def append_conversation_pair(
        self, user_id: str, user_text: str, assistant_text: str,
        now: float | None = None, context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically append a user/assistant pair; neither lands on failure."""
        now = time.time() if now is None else now
        # Validate both before any insert (screening included).
        for role, content, maximum in (("user", user_text, 4000), ("assistant", assistant_text, 10000)):
            if not isinstance(content, str) or not content.strip() or len(content) > maximum:
                raise StoreError("invalid conversation content")
        context = context or {}
        if not isinstance(context, dict) or len(canonical_json(context)) > 10000:
            raise StoreError("invalid conversation context")
        user_text, r1 = screen_text(user_text)
        assistant_text, r2 = screen_text(assistant_text)
        context, r3 = screen_context(context)
        redacted = r1 + r2 + r3
        with self.lock, self.db:
            preferences = self.db.execute(
                "SELECT enabled,max_turns FROM conversation_preferences WHERE user_id=?", (user_id,)
            ).fetchone()
            if preferences is None or not preferences["enabled"]:
                return {"history_saved": False, "secret_redacted": bool(redacted), "redacted_count": redacted}
            max_turns = int(preferences["max_turns"])
            expired = self.db.execute(
                "DELETE FROM conversation_turns WHERE user_id=? AND created_at<=?",
                (user_id, now - CONVERSATION_TURN_TTL_SECONDS),
            ).rowcount
            if expired:
                self._audit_locked(user_id, "conversation.turns_expired", {"expired_count": expired}, now)
            self.db.execute(
                """
                DELETE FROM conversation_turns WHERE user_id=? AND id NOT IN (
                    SELECT id FROM conversation_turns WHERE user_id=? ORDER BY id DESC LIMIT ?
                )
                """,
                (user_id, user_id, max(0, max_turns - 2)),
            )
            for role, content, ctx in (("user", user_text, {}), ("assistant", assistant_text, context)):
                cursor = self.db.execute(
                    "INSERT INTO conversation_turns(user_id,role,content,context_json,created_at) VALUES(?,?,?,?,?)",
                    (user_id, role, content, canonical_json(ctx), now),
                )
                self._audit_locked(
                    user_id, "conversation.turn_saved",
                    {"turn_id": cursor.lastrowid, "role": role, "redacted": bool(redacted), "redacted_count": redacted}, now,
                )
        return {"history_saved": True, "secret_redacted": bool(redacted), "redacted_count": redacted}

    def list_conversation(self, user_id: str, limit: int = 50, now: float | None = None) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_CONVERSATION_HISTORY:
            raise StoreError("invalid conversation limit")
        now = time.time() if now is None else now
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM conversation_turns WHERE user_id=? AND created_at>?
                ORDER BY id DESC LIMIT ?
                """,
                (user_id, now - CONVERSATION_TURN_TTL_SECONDS, limit),
            ).fetchall()
        return [self._conversation_turn_dict(row) for row in reversed(rows)]

    def clear_conversation(
        self, user_id: str, now: float | None = None, *,
        expected_count: int | None = None,
        _manage_transaction: bool = True,
    ) -> int:
        # Owner-scoped stored-turn clear. When expected_count is
        # pinned by local review, a history that changed since the
        # approval card (a turn was saved or already cleared) fails
        # closed instead of wiping turns the user never saw counted.
        # Preferences (enabled/max_turns) are untouched.
        # _manage_transaction=False lets an approval executor clear
        # inside the approval transaction so both commit/roll back.
        if expected_count is not None and (
                isinstance(expected_count, bool)
                or not isinstance(expected_count, int)
                or expected_count < 1):
            raise StoreError("invalid conversation expected count")
        now = time.time() if now is None else now
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            if expected_count is not None:
                current = int(self.db.execute(
                    "SELECT COUNT(*) FROM conversation_turns "
                    "WHERE user_id=?",
                    (user_id,),
                ).fetchone()[0])
                if current != expected_count:
                    raise StoreError(
                        "conversation history changed since approval")
            count = self.db.execute(
                "DELETE FROM conversation_turns WHERE user_id=?", (user_id,)
            ).rowcount
            self._audit_locked(user_id, "conversation.cleared", {"cleared": count}, now)
            return count

    # ---- memories -----------------------------------------------------------
    @staticmethod
    def _memory_filter(value: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())

    def _memory_row_locked(self, user_id: str, key: str) -> sqlite3.Row | None:
        return self.db.execute(
            """
            SELECT memories.*,memory_metadata.category,memory_metadata.person,
                memory_metadata.source_turn,memory_metadata.origin,memory_metadata.consent,
                memory_metadata.confirmed_at,memory_metadata.revision,memory_metadata.review_reason
            FROM memories JOIN memory_metadata
                ON memory_metadata.user_id=memories.user_id
                AND memory_metadata.memory_key=memories.memory_key
            WHERE memories.user_id=? AND memories.memory_key=?
            """,
            (user_id, key),
        ).fetchone()

    @staticmethod
    def _memory_snapshot(row: sqlite3.Row) -> dict[str, Any]:
        keys = (
            "memory_key", "value", "source", "confidence", "created_at", "updated_at",
            "category", "person", "source_turn", "origin", "consent", "confirmed_at",
            "revision", "review_reason",
        )
        item = {key: row[key] for key in keys}
        item["consent"] = bool(item["consent"])
        return item

    @staticmethod
    def _decode_memory_history(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["before_snapshot"] = json.loads(item["before_snapshot"]) if item["before_snapshot"] else None
        item["after_snapshot"] = json.loads(item["after_snapshot"]) if item["after_snapshot"] else None
        return item

    def _write_memory_history_locked(
        self, user_id: str, key: str, action: str, before: dict[str, Any] | None,
        after: dict[str, Any] | None, now: float,
    ) -> int:
        cur = self.db.execute(
            """
            INSERT INTO memory_history(
                user_id,memory_key,action,before_snapshot,after_snapshot,created_at
            ) VALUES(?,?,?,?,?,?)
            """,
            (
                user_id, key, action,
                canonical_json(before) if before is not None else None,
                canonical_json(after) if after is not None else None,
                now,
            ),
        )
        return int(cur.lastrowid)

    def _memory_event_locked(
        self, user_id: str, key: str, action: str, before: sqlite3.Row | None,
        after: sqlite3.Row | None, now: float, audit_event: str,
    ) -> int:
        history_id = self._write_memory_history_locked(
            user_id, key, action,
            self._memory_snapshot(before) if before is not None else None,
            self._memory_snapshot(after) if after is not None else None,
            now,
        )
        self._audit_locked(
            user_id, audit_event,
            {"history_id": history_id,
             "revision": int(after["revision"]) if after is not None else int(before["revision"])},
            now,
        )
        return history_id

    def _memory_version_locked(self, user_id, key):
        row=self._memory_row_locked(user_id,key)
        if row is None:
            return None
        snap=self._memory_snapshot(row)
        derivs=self.db.execute("SELECT kind,reference_id,status FROM memory_derivatives WHERE user_id=? AND memory_key=? AND status IN ('active','needs_review') ORDER BY kind,reference_id",(user_id,key)).fetchall()
        history=self.db.execute("SELECT COUNT(*) c FROM memory_history WHERE user_id=? AND memory_key=?",(user_id,key)).fetchone()["c"]
        payload={"owner":user_id,"key":key,"value_hash":hashlib.sha256(snap["value"].encode()).hexdigest(),"person":snap.get("person"),"revision":int(snap["revision"]),"derivatives":[dict(d) for d in derivs],"history_count":int(history)}
        return {"expected_version":"mfv1:"+hashlib.sha256(canonical_json(payload).encode()).hexdigest(),"derivative_count":len(derivs),"history_count":int(history)}
    def _flag_derivatives_locked(self,user_id,key,now):
        cur=self.db.execute("UPDATE memory_derivatives SET status='needs_review',updated_at=? WHERE user_id=? AND memory_key=? AND status='active'",(now,user_id,key))
        if cur.rowcount:
            self._audit_locked(user_id,"memory.derivatives.needs_review",{"derivative_count":cur.rowcount},now)
        return cur.rowcount
    def save_memory(
        self, user_id: str, key: str, value: str, source: str = "user",
        confidence: float = 1.0, now: float | None = None, *,
        category: Any = _UNSET, person: Any = _UNSET, source_turn: Any = _UNSET,
        origin: Any = _UNSET, consent: Any = _UNSET, confirmed_at: Any = _UNSET,
        reason: Any = _UNSET, _audit_event: str = "memory.saved",
        _manage_transaction: bool = True, _expected_version: str | None = None,
    ) -> dict[str, Any]:
        """Save a value and retain an immutable snapshot of every prior state."""
        now = float(time.time() if now is None else now)
        if not all(isinstance(item, str) for item in (key, value, source)):
            raise StoreError("invalid memory fields")
        key, value, source = key.strip(), value.strip(), source.strip()
        if not key or not value or not source or len(key) > 120 or len(value) > 10_000 or len(source) > 200:
            raise StoreError("invalid memory fields")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            raise StoreError("invalid memory confidence")
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            before = self._memory_row_locked(user_id, key)
            if _expected_version is not None:
                current = self._memory_version_locked(user_id, key)
                if current is None or current["expected_version"] != _expected_version:
                    raise StoreError("memory_changed_since_card")
            prior = self._memory_snapshot(before) if before is not None else None
            category = (prior["category"] if prior else "fact") if category is _UNSET else category
            person = prior["person"] if prior and person is _UNSET else (None if person is _UNSET else person)
            source_turn = prior["source_turn"] if prior and source_turn is _UNSET else (None if source_turn is _UNSET else source_turn)
            origin = (prior["origin"] if prior else "stated") if origin is _UNSET else origin
            consent = True if consent is _UNSET and prior is None else (
                prior["consent"] if consent is _UNSET else consent
            )
            confirmed_at = (now if consent else None) if confirmed_at is _UNSET and prior is None else (
                prior["confirmed_at"] if confirmed_at is _UNSET else confirmed_at
            )
            reason = prior["review_reason"] if prior and reason is _UNSET else (None if reason is _UNSET else reason)
            if not isinstance(category, str) or not category.strip() or len(category.strip()) > 80:
                raise StoreError("invalid memory category")
            if person is not None and (not isinstance(person, str) or len(person.strip()) > 120):
                raise StoreError("invalid memory person")
            if source_turn is not None and (not isinstance(source_turn, str) or len(source_turn.strip()) > 200):
                raise StoreError("invalid memory source turn")
            if not isinstance(origin, str) or origin not in {"stated", "inferred", "imported"}:
                raise StoreError("invalid memory origin")
            if not isinstance(consent, bool):
                raise StoreError("invalid memory consent")
            if confirmed_at is not None and (
                isinstance(confirmed_at, bool) or not isinstance(confirmed_at, (int, float))
                or not math.isfinite(float(confirmed_at))
            ):
                raise StoreError("invalid memory confirmation time")
            if reason is not None and (not isinstance(reason, str) or len(reason.strip()) > 500):
                raise StoreError("invalid memory review reason")
            category, person = category.strip(), person.strip() if person else None
            source_turn = source_turn.strip() if source_turn else None
            reason = reason.strip() if reason else None
            revision = 1 if prior is None else int(prior["revision"]) + 1
            created = prior["created_at"] if prior else now
            self.db.execute(
                """
                INSERT INTO memories(user_id,memory_key,value,source,confidence,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(user_id,memory_key) DO UPDATE SET
                    value=excluded.value,source=excluded.source,
                    confidence=excluded.confidence,updated_at=excluded.updated_at
                """,
                (user_id, key, value, source, confidence, created, now),
            )
            self.db.execute(
                """
                INSERT INTO memory_metadata(
                    user_id,memory_key,category,person,source_turn,origin,consent,
                    confirmed_at,revision,review_reason
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id,memory_key) DO UPDATE SET
                    category=excluded.category,person=excluded.person,
                    source_turn=excluded.source_turn,origin=excluded.origin,
                    consent=excluded.consent,confirmed_at=excluded.confirmed_at,
                    revision=excluded.revision,review_reason=excluded.review_reason
                """,
                (
                    user_id, key, category, person, source_turn, origin, int(consent),
                    confirmed_at, revision, reason,
                ),
            )
            after = self._memory_row_locked(user_id, key)
            if prior is not None:
                self._flag_derivatives_locked(user_id, key, now)
            history_id = self._memory_event_locked(
                user_id, key, "created" if prior is None else "corrected", before, after, now,
                _audit_event,
            )
            result = dict(after)
            result["history_id"] = history_id
            return result

    def update_memory(
        self, user_id: str, key: str, value: str, source: str, confidence: float,
        now: float | None = None, **metadata: Any,
    ) -> dict[str, Any] | None:
        with self.lock:
            if self._memory_row_locked(user_id, key) is None:
                return None
        metadata.pop("_audit_event", None)
        return self.save_memory(
            user_id, key, value, source, confidence, now,
            _audit_event="memory.corrected", **metadata,
        )

    def patch_memory(
        self, user_id: str, key: str, changes: dict[str, Any], now: float | None = None,
        _manage_transaction: bool = True, _expected_version: str | None = None,
    ) -> dict[str, Any]:
        allowed = {
            "value", "source", "confidence", "category", "person", "source_turn",
            "origin", "consent", "confirmed_at", "reason",
        }
        if not isinstance(changes, dict) or not changes or any(field not in allowed for field in changes):
            raise StoreError("no valid memory changes")
        with self.lock:
            row = self._memory_row_locked(user_id, key)
            if row is None:
                raise StoreError("memory not found")
            current = self._memory_snapshot(row)
        return self.save_memory(
            user_id, key, changes.get("value", current["value"]),
            changes.get("source", current["source"]), changes.get("confidence", current["confidence"]),
            now, category=changes.get("category", _UNSET), person=changes.get("person", _UNSET),
            source_turn=changes.get("source_turn", _UNSET), origin=changes.get("origin", _UNSET),
            consent=changes.get("consent", _UNSET), confirmed_at=changes.get("confirmed_at", _UNSET),
            reason=changes.get("reason", _UNSET), _audit_event="memory.corrected",
            _manage_transaction=_manage_transaction, _expected_version=_expected_version,
        )

    def list_memories(
        self, user_id: str, *, query: str | None = None, category: str | None = None,
        person: str | None = None, include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        with self.lock:
            if include_superseded:
                rows = self.db.execute(
                    """
                    SELECT * FROM memory_history WHERE user_id=? ORDER BY id DESC
                    """,
                    (user_id,),
                ).fetchall()
                return [self._decode_memory_history(row) for row in rows]
            rows = self.db.execute(
                """
                SELECT memories.*,memory_metadata.category,memory_metadata.person,
                    memory_metadata.source_turn,memory_metadata.origin,memory_metadata.consent,
                    memory_metadata.confirmed_at,memory_metadata.revision,memory_metadata.review_reason
                FROM memories JOIN memory_metadata
                    ON memory_metadata.user_id=memories.user_id
                    AND memory_metadata.memory_key=memories.memory_key
                WHERE memories.user_id=? ORDER BY memories.updated_at DESC,memories.memory_key
                """,
                (user_id,),
            ).fetchall()
        result = []
        needle = self._memory_filter(query or "")
        for row in rows:
            item = dict(row)
            item["consent"] = bool(item["consent"])
            if category and item["category"] != category:
                continue
            if person and self._memory_filter(item["person"] or "") != self._memory_filter(person):
                continue
            if needle and needle not in self._memory_filter(
                f"{item['memory_key']} {item['value']} {item['person'] or ''}"
            ):
                continue
            result.append(item)
        return result

    def list_memory_history(self, user_id: str, key: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memory_history WHERE user_id=? AND memory_key=? ORDER BY id",
                (user_id, key),
            ).fetchall()
        if not rows:
            raise StoreError("memory history not found")
        return [self._decode_memory_history(row) for row in rows]

    def list_task_history(self, user_id: str, task_id: str) -> list[dict[str, Any]]:
        """Owner-scoped task provenance rows, chronological.

        Fails closed when the task has no history for this user, so a
        foreign or invented task id can never read another owner's
        history. Snapshots are decoded dicts or None.
        """
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM task_history WHERE user_id=? AND task_id=? ORDER BY id",
                (user_id, task_id),
            ).fetchall()
        if not rows:
            raise StoreError("task history not found")
        result = []
        for row in rows:
            item = dict(row)
            for field in ("before_snapshot", "after_snapshot"):
                raw = item.get(field)
                if isinstance(raw, str):
                    try:
                        item[field] = json.loads(raw)
                    except (ValueError, TypeError):
                        item[field] = None
            result.append(item)
        return result

    def list_goal_history(self, user_id: str, goal_id: str) -> list[dict[str, Any]]:
        """Owner-scoped goal provenance rows, chronological.

        Fails closed when the goal has no history for this user, so a
        foreign or invented goal id can never read another owner's
        history. Snapshots are decoded dicts or None.
        """
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM goal_history WHERE user_id=? AND goal_id=? ORDER BY id",
                (user_id, goal_id),
            ).fetchall()
        if not rows:
            raise StoreError("goal history not found")
        result = []
        for row in rows:
            item = dict(row)
            for field in ("before_snapshot", "after_snapshot"):
                raw = item.get(field)
                if isinstance(raw, str):
                    try:
                        item[field] = json.loads(raw)
                    except (ValueError, TypeError):
                        item[field] = None
            result.append(item)
        return result

    _GOAL_SNAPSHOT_FIELDS = (
        "title", "description", "target_at", "status", "progress",
        "completed_at",
    )

    def _goal_undo_candidate(self, user_id: str, goal_id: str):
        """(history_row, before, after) for the latest goal change.

        Fail-closed shared gate for peek/undo: only the latest row,
        only an undoable action, both snapshots present and valid,
        the goal still exists for this user, its current fields still
        equal the after snapshot, and the change was not a no-op.
        Returns None when any condition fails. Caller holds the lock.
        """
        row = self.db.execute(
            """
            SELECT * FROM goal_history
            WHERE user_id=? AND goal_id=? ORDER BY id DESC LIMIT 1
            """,
            (user_id, goal_id),
        ).fetchone()
        if row is None or row["action"] not in UNDOABLE_GOAL_ACTIONS:
            return None
        try:
            before = json.loads(row["before_snapshot"]) \
                if row["before_snapshot"] else None
            after = json.loads(row["after_snapshot"]) \
                if row["after_snapshot"] else None
        except (ValueError, TypeError):
            return None
        if not isinstance(before, dict) or not isinstance(after, dict):
            return None
        current = self.get_goal(user_id, goal_id)
        if current is None:
            return None
        fields = self._GOAL_SNAPSHOT_FIELDS
        if any(current.get(f) != after.get(f) for f in fields):
            return None
        if all(before.get(f) == after.get(f) for f in fields):
            return None
        try:
            self._goal_values(
                before.get("title"), before.get("description", ""),
                before.get("target_at"), before.get("status"),
                before.get("progress"), before.get("completed_at"),
            )
        except GoalError:
            return None
        return row, before, after

    def peek_goal_undo(
        self, user_id: str, goal_id: str
    ) -> dict[str, Any] | None:
        """The undoable goal change, or None (fail closed).

        Same conditions ``undo_goal`` enforces, checked early so
        local review never makes a dead or destructive card.
        Metadata only: no snapshots leave the store.
        """
        with self.lock:
            candidate = self._goal_undo_candidate(user_id, goal_id)
            if candidate is None:
                return None
            row = candidate[0]
            return {"history_id": int(row["id"]), "action": row["action"],
                    "created_at": row["created_at"]}

    def undo_goal(
        self, user_id: str, goal_id: str, now: float | None = None,
        *, expected_history_id: int | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Undo only the latest goal change, pinned by history id.

        A newer change after the approval card, a creation/deletion/
        undo as the latest row, or a goal whose current fields no
        longer match the recorded after snapshot all fail closed.
        The reversal itself is recorded as an "undone" history row.
        """
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor undo
        # inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            candidate = self._goal_undo_candidate(user_id, goal_id)
            if candidate is None:
                raise GoalError("no undo is available", "no_undo")
            row, before, _after = candidate
            if expected_history_id is not None \
                    and int(row["id"]) != expected_history_id:
                raise GoalError("goal changed; undo is unavailable",
                                "conflict")
            current = self.get_goal(user_id, goal_id)
            values = self._goal_values(
                before.get("title"), before.get("description", ""),
                before.get("target_at"), before.get("status"),
                before.get("progress"), before.get("completed_at"),
            )
            self.db.execute(
                """
                UPDATE goals SET title=?,description=?,target_at=?,
                    status=?,progress=?,updated_at=?,completed_at=?
                WHERE id=? AND user_id=?
                """,
                (
                    values["title"], values["description"],
                    values["target_at"], values["status"],
                    values["progress"], now, values["completed_at"],
                    goal_id, user_id,
                ),
            )
            restored = self.get_goal(user_id, goal_id)
            self._record_goal_history(
                user_id, goal_id, "undone", current, restored, now
            )
            self._audit_locked(
                user_id, "goal.undone",
                {"goal_id": goal_id, "history_id": int(row["id"])}, now,
            )
            return {"item": restored, "undone": True,
                    "action": row["action"]}

    def peek_memory_undo(
        self, user_id: str, key: str
    ) -> dict[str, Any] | None:
        """The undoable correction for ``key``, or None (fail closed).

        Only the latest history row can be undone, only when it is a
        not-yet-undone correction whose after-revision is still the
        current revision -- the same conditions ``undo_memory``
        enforces, checked early so review never makes a dead card.
        Returns metadata only, never memory values.
        """
        with self.lock:
            row = self.db.execute(
                """
                SELECT * FROM memory_history
                WHERE user_id=? AND memory_key=? ORDER BY id DESC LIMIT 1
                """,
                (user_id, key),
            ).fetchone()
            if row is None or row["action"] != "corrected" \
                    or row["undone_at"] is not None:
                return None
            current = self._memory_row_locked(user_id, key)
            after = json.loads(row["after_snapshot"]) \
                if row["after_snapshot"] else None
            before = json.loads(row["before_snapshot"]) \
                if row["before_snapshot"] else None
            if current is None or after is None or before is None \
                    or int(after["revision"]) != int(current["revision"]):
                return None
            return {"history_id": int(row["id"]), "action": row["action"],
                    "created_at": row["created_at"]}

    def undo_memory(
        self, user_id: str, history_id: int, now: float | None = None,
        *, expected_key: str | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Undo only a correction when no later correction has superseded it."""
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor undo
        # inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM memory_history WHERE id=? AND user_id=?", (history_id, user_id)
            ).fetchone()
            if row is None:
                raise StoreError("memory history not found")
            if expected_key is not None and row["memory_key"] != expected_key:
                raise StoreError("memory history does not match key")
            if row["action"] != "corrected":
                raise StoreError("only correction history can be undone")
            if row["undone_at"] is not None:
                raise StoreError("memory history already undone")
            current = self._memory_row_locked(user_id, row["memory_key"])
            after = json.loads(row["after_snapshot"]) if row["after_snapshot"] else None
            before = json.loads(row["before_snapshot"]) if row["before_snapshot"] else None
            if current is None or after is None or before is None or int(after["revision"]) != int(current["revision"]):
                raise StoreError("memory changed; undo is unavailable")
            self.db.execute(
                """
                UPDATE memories SET value=?,source=?,confidence=?,updated_at=?
                WHERE user_id=? AND memory_key=?
                """,
                (before["value"], before["source"], before["confidence"], now, user_id, row["memory_key"]),
            )
            revision = int(current["revision"]) + 1
            self.db.execute(
                """
                UPDATE memory_metadata SET category=?,person=?,source_turn=?,origin=?,consent=?,
                    confirmed_at=?,revision=?,review_reason=? WHERE user_id=? AND memory_key=?
                """,
                (
                    before["category"], before["person"], before["source_turn"], before["origin"],
                    int(before["consent"]), before["confirmed_at"], revision,
                    before["review_reason"], user_id, row["memory_key"],
                ),
            )
            self.db.execute(
                "UPDATE memory_history SET undone_at=? WHERE id=? AND user_id=?",
                (now, history_id, user_id),
            )
            restored = self._memory_row_locked(user_id, row["memory_key"])
            self._write_memory_history_locked(
                user_id, row["memory_key"], "undone", self._memory_snapshot(current),
                self._memory_snapshot(restored), now,
            )
            flagged=self._flag_derivatives_locked(user_id,row["memory_key"],now)
            self._audit_locked(
                user_id, "memory.undone",
                {"history_id": history_id, "revision": revision}, now,
            )
            return {"undone": True, "memory": dict(restored), "derivatives_flagged": flagged}

    def link_memory_derivative(
        self, user_id: str, key: str, kind: str, reference_id: str, title: str,
        now: float | None = None,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        if (
            not isinstance(kind, str) or kind not in {"task", "notification", "brief"}
            or not isinstance(reference_id, str) or not reference_id.strip()
            or not isinstance(title, str) or not title.strip()
        ):
            raise StoreError("invalid memory derivative")
        with self.lock, self.db:
            if self._memory_row_locked(user_id, key) is None:
                raise StoreError("memory not found")
            reference_id = reference_id.strip()
            if kind == "task" and self.get_task(user_id, reference_id) is None:
                raise StoreError("derivative task not found")
            if kind == "notification" and self.get_notification(user_id, reference_id) is None:
                raise StoreError("derivative notification not found")
            derivative_id = _new_id()
            self.db.execute(
                """
                INSERT INTO memory_derivatives(
                    id,user_id,memory_key,kind,reference_id,title,status,created_at,updated_at
                ) VALUES(?,?,?,?,?,?, 'active',?,?)
                ON CONFLICT(user_id,memory_key,kind,reference_id) DO UPDATE SET
                    title=excluded.title,status='active',updated_at=excluded.updated_at
                """,
                (derivative_id, user_id, key, kind, reference_id, title.strip(), now, now),
            )
            row = self.db.execute(
                """
                SELECT * FROM memory_derivatives
                WHERE user_id=? AND memory_key=? AND kind=? AND reference_id=?
                """,
                (user_id, key, kind, reference_id.strip()),
            ).fetchone()
            self._audit_locked(
                user_id, "memory.derivative.linked",
                {"derivative_id": derivative_id, "kind": kind}, now,
            )
            return dict(row)

    def memory_derivatives(self, user_id: str, key: str, include_inactive: bool = False) -> list[dict[str, Any]]:
        with self.lock:
            if include_inactive:
                rows = self.db.execute(
                    """
                    SELECT * FROM memory_derivatives WHERE user_id=? AND memory_key=?
                    ORDER BY created_at,id
                    """,
                    (user_id, key),
                ).fetchall()
            else:
                rows = self.db.execute(
                    """
                    SELECT * FROM memory_derivatives
                    WHERE user_id=? AND memory_key=? AND status IN ('active','needs_review')
                    ORDER BY created_at,id
                    """,
                    (user_id, key),
                ).fetchall()
        return [dict(row) for row in rows]

    def memory_review_queue(
        self, user_id: str, limit: int = 20,
    ) -> dict[str, Any]:
        # Owner-scoped needs_review derivatives across all memories,
        # oldest first so the longest-waiting review surfaces first.
        # Bounded in SQL: a count plus at most `limit` rows, never an
        # unbounded scan into memory. Read-only; resolving a review
        # is the separate approval-gated resolve_memory_review.
        if isinstance(limit, bool) or not isinstance(limit, int) \
                or not 1 <= limit <= 50:
            raise StoreError("invalid memory review limit")
        with self.lock:
            total = self.db.execute(
                """SELECT COUNT(*) AS n FROM memory_derivatives
                   WHERE user_id=? AND status='needs_review'""",
                (user_id,),
            ).fetchone()["n"]
            rows = self.db.execute(
                """SELECT memory_key,kind,title,status,created_at,updated_at
                   FROM memory_derivatives
                   WHERE user_id=? AND status='needs_review'
                   ORDER BY updated_at,id LIMIT ?""",
                (user_id, limit),
            ).fetchall()
        return {"total": int(total), "items": [dict(r) for r in rows]}

    def resolve_memory_review(
        self, user_id: str, derivative_id: str, decision: str,
        now: float | None = None, *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # Resolve exactly one owner-scoped needs_review link: "keep"
        # returns it to active; "invalidate" marks it invalidated and
        # cancels the linked task/notification exactly like memory
        # deletion does. Anything else (missing, foreign, already
        # resolved) fails closed; the memory itself is never touched.
        if decision not in {"keep", "invalidate"}:
            raise StoreError("invalid memory review decision")
        now = float(time.time() if now is None else now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                """SELECT * FROM memory_derivatives
                   WHERE id=? AND user_id=? AND status='needs_review'""",
                (derivative_id, user_id),
            ).fetchone()
            if row is None:
                raise StoreError("memory review item not found")
            status = "active" if decision == "keep" else "invalidated"
            self.db.execute(
                """UPDATE memory_derivatives SET status=?,updated_at=?
                   WHERE id=? AND user_id=? AND status='needs_review'""",
                (status, now, derivative_id, user_id),
            )
            if decision == "invalidate":
                if row["kind"] == "task":
                    self._cancel_memory_task_locked(
                        user_id, row["reference_id"], now)
                elif row["kind"] == "notification":
                    notification = self.db.execute(
                        "SELECT * FROM notifications WHERE id=? AND user_id=?",
                        (row["reference_id"], user_id),
                    ).fetchone()
                    if notification is not None:
                        self._set_occurrence_notification_state(
                            user_id, notification["task_id"],
                            notification["occurrence_key"], "cancelled", now)
            self._audit_locked(
                user_id, "memory.review.resolved",
                {"derivative_id": derivative_id, "kind": row["kind"],
                 "decision": decision}, now)
            return {"memory_key": row["memory_key"], "kind": row["kind"],
                    "title": row["title"], "status": status,
                    "decision": decision}

    def preview_memory_deletion(self, user_id: str, key: str) -> dict[str, Any]:
        with self.lock:
            version=self._memory_version_locked(user_id,key)
            if version is None:
                raise StoreError("memory not found")
        derivatives = self.memory_derivatives(user_id, key)
        return {"memory_key":key,"derivative_count":len(derivatives),
          "derivatives":derivatives,**version,"erasure":False,
          "disclosure":f"النسيان يزيل الذاكرة الحية ومشتقاتها النشطة ({len(derivatives)})، لكن سجل التاريخ ({version['history_count']} نسخة) يبقى محفوظاً محلياً ويظهر في النسخة الاحتياطية، ولا يُمحى بهذا الإجراء.",
          "purge":"Preview only: no external service is contacted or changed."}

    def _cancel_memory_task_locked(self, user_id: str, task_id: str, now: float) -> None:
        task = self.get_task(user_id, task_id)
        if task is None or task["status"] not in {"pending", "fired"}:
            return
        before = self._task_snapshot(user_id, task_id)
        occurrences = self.db.execute(
            """
            SELECT * FROM task_occurrences
            WHERE task_id=? AND status IN ('pending','fired')
            """,
            (task_id,),
        ).fetchall()
        for occurrence in occurrences:
            self._set_occurrence_notification_state(
                user_id, task_id, occurrence["occurrence_key"], "cancelled", now
            )
        self.db.execute(
            "UPDATE tasks SET status='cancelled',updated_at=? WHERE id=? AND user_id=?",
            (now, task_id, user_id),
        )
        self.db.execute(
            "UPDATE task_metadata SET completed_at=? WHERE task_id=? AND user_id=?",
            (now, task_id, user_id),
        )
        self.db.execute(
            """
            UPDATE task_occurrences SET status='cancelled',completed_at=?
            WHERE task_id=? AND status IN ('pending','fired')
            """,
            (now, task_id),
        )
        after = self._task_snapshot(user_id, task_id)
        self._record_task_history(
            user_id, task_id, "memory.invalidated", before, after, now
        )
        self._audit_locked(
            user_id, "task.updated",
            {
                "task_id": task_id, "before_status": task["status"],
                "after_status": "cancelled", "reason": "memory_derivative_invalidated",
            },
            now,
        )

    def delete_memory(
        self, user_id: str, key: str, now: float | None = None, *,
        confirm: bool = False, _manage_transaction: bool = True, _expected_version: str | None = None,
    ) -> bool:
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor delete
        # inside its outer transaction, so a later failure rolls the
        # deletion back instead of this method committing early.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self._memory_row_locked(user_id, key)
            if row is None:
                return False
            if _expected_version is not None and self._memory_version_locked(user_id,key)["expected_version"] != _expected_version:
                raise StoreError("memory_changed_since_card")
            derivatives = self.db.execute(
                """
                SELECT * FROM memory_derivatives
                WHERE user_id=? AND memory_key=? AND status IN ('active','needs_review')
                """,
                (user_id, key),
            ).fetchall()
            if derivatives and not confirm:
                raise StoreError("linked derivatives require deletion confirmation")
            before = self._memory_snapshot(row)
            for derivative in derivatives:
                self.db.execute(
                    """
                    UPDATE memory_derivatives SET status='invalidated',updated_at=?
                    WHERE id=? AND user_id=?
                    """,
                    (now, derivative["id"], user_id),
                )
                if derivative["kind"] == "task":
                    self._cancel_memory_task_locked(user_id, derivative["reference_id"], now)
                elif derivative["kind"] == "notification":
                    notification = self.db.execute(
                        "SELECT * FROM notifications WHERE id=? AND user_id=?",
                        (derivative["reference_id"], user_id),
                    ).fetchone()
                    if notification is not None:
                        self._set_occurrence_notification_state(
                            user_id, notification["task_id"], notification["occurrence_key"],
                            "cancelled", now,
                        )
            self.db.execute("DELETE FROM memories WHERE user_id=? AND memory_key=?", (user_id, key))
            history_id = self._write_memory_history_locked(user_id, key, "deleted", before, None, now)
            self._audit_locked(
                user_id, "memory.deleted",
                {
                    "history_id": history_id, "derivative_count": len(derivatives),
                    "derivative_ids": [item["id"] for item in derivatives],
                },
                now,
            )
            return True

    # ---- tasks and local reminders -----------------------------------------
    def _task_snapshot(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        task = self.get_task(user_id, task_id)
        if task is None:
            return None
        with self.lock:
            occurrences = self.db.execute(
                "SELECT * FROM task_occurrences WHERE task_id=? ORDER BY due_at,occurrence_key",
                (task_id,),
            ).fetchall()
            notifications = self.db.execute(
                "SELECT * FROM notifications WHERE task_id=? AND user_id=? ORDER BY created_at,id",
                (task_id, user_id),
            ).fetchall()
        return {
            "task": task,
            "occurrences": [dict(row) for row in occurrences],
            "notifications": [
                self._notification_dict(row, include_history=True) for row in notifications
            ],
        }

    def _record_task_history(
        self,
        user_id: str,
        task_id: str,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        now: float,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO task_history(
                user_id,task_id,action,before_snapshot,after_snapshot,created_at,undone_at
            ) VALUES(?,?,?,?,?,?,NULL)
            """,
            (
                user_id,
                task_id,
                action,
                canonical_json(before) if before is not None else None,
                canonical_json(after) if after is not None else None,
                now,
            ),
        )

    def _record_goal_history(
        self,
        user_id: str,
        goal_id: str,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        now: float,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO goal_history(
                user_id,goal_id,action,before_snapshot,after_snapshot,created_at
            ) VALUES(?,?,?,?,?,?)
            """,
            (
                user_id,
                goal_id,
                action,
                canonical_json(before) if before is not None else None,
                canonical_json(after) if after is not None else None,
                now,
            ),
        )

    @staticmethod
    def _validated_repeat(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_REPEAT_MINUTES:
            raise StoreError("invalid recurrence interval")
        return value

    @classmethod
    def _recurrence_values(
        cls,
        due_at: float,
        repeat_minutes: int,
        recurrence: str | None,
        timezone_name: str,
    ) -> tuple[int, str, str, str | None]:
        repeat = cls._validated_repeat(repeat_minutes)
        if recurrence is None:
            recurrence = "none" if repeat == 0 else "interval"
        if not isinstance(recurrence, str) or recurrence not in RECURRENCE_KINDS:
            raise StoreError("invalid recurrence kind")
        try:
            get_zone(timezone_name)
        except ScheduleError as exc:
            raise StoreError(str(exc)) from exc
        timezone_name = timezone_name.strip()
        anchor: str | None = None
        if recurrence == "none":
            if repeat != 0:
                raise StoreError("a one-time task cannot have a recurrence interval")
        elif recurrence == "interval":
            if repeat <= 0:
                raise StoreError("interval recurrence needs a positive minute count")
        else:
            expected = 1440 if recurrence == "daily" else 10_080
            if repeat == 0:
                repeat = expected
            if repeat != expected:
                raise StoreError("daily/weekly recurrence has an invalid minute count")
            try:
                anchor = make_recurrence_anchor(due_at, timezone_name)
            except ScheduleError as exc:
                raise StoreError(str(exc)) from exc
        return repeat, recurrence, timezone_name, anchor

    def create_task(
        self,
        user_id: str,
        title: str,
        due_at: float,
        repeat_minutes: int = 0,
        now: float | None = None,
        recurrence: str | None = None,
        timezone_name: str = DEFAULT_TIMEZONE,
        list_name: str = "personal",
        priority: int = 0,
        position: int | None = None,
        idempotency_key: str | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        title = title.strip()
        list_name = list_name.strip()
        if not title or len(title) > 500:
            raise StoreError("invalid task title")
        if not list_name or len(list_name) > 80:
            raise StoreError("invalid task list")
        if isinstance(priority, bool) or not isinstance(priority, int) or not -100 <= priority <= 100:
            raise StoreError("invalid task priority")
        if position is not None and (
            isinstance(position, bool) or not isinstance(position, int) or position < 0
        ):
            raise StoreError("invalid task position")
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
                raise StoreError("invalid idempotency key")
            idempotency_key = idempotency_key.strip()
        repeat, recurrence, timezone_name, anchor = self._recurrence_values(
            due_at, repeat_minutes, recurrence, timezone_name
        )
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            if idempotency_key:
                existing_meta = self.db.execute(
                    """
                    SELECT task_id FROM task_metadata
                    WHERE user_id=? AND idempotency_key=?
                    """,
                    (user_id, idempotency_key),
                ).fetchone()
                if existing_meta:
                    existing = self.get_task(user_id, existing_meta["task_id"])
                    same_payload = (
                        existing["title"] == title
                        and float(existing["due_at"]) == float(due_at)
                        and int(existing["repeat_minutes"]) == repeat
                        and existing["recurrence"] == recurrence
                        and existing["timezone"] == timezone_name
                        and existing["list_name"] == list_name
                        and int(existing["priority"]) == priority
                        and (position is None or int(existing["position"]) == position)
                    )
                    if not same_payload:
                        raise StoreError("idempotency key reused with a different task")
                    existing["idempotent_replay"] = True
                    return existing
            if position is None:
                position = self.db.execute(
                    """
                    SELECT COALESCE(MAX(position)+1,0) AS next_position
                    FROM task_metadata WHERE user_id=? AND list_name=?
                    """,
                    (user_id, list_name),
                ).fetchone()["next_position"]
            task_id = _new_id()
            self.db.execute(
                """
                INSERT INTO tasks(
                    id,user_id,title,due_at,status,repeat_minutes,recurrence,timezone,
                    recurrence_anchor,created_at,updated_at
                ) VALUES(?,?,?,?,'pending',?,?,?,?,?,?)
                """,
                (
                    task_id,
                    user_id,
                    title,
                    due_at,
                    repeat,
                    recurrence,
                    timezone_name,
                    anchor,
                    now,
                    now,
                ),
            )
            self.db.execute(
                """
                INSERT INTO task_metadata(
                    task_id,user_id,list_name,priority,position,idempotency_key,
                    completed_at,review_reason
                ) VALUES(?,?,?,?,?,?,NULL,NULL)
                """,
                (task_id, user_id, list_name, priority, position, idempotency_key),
            )
            self.db.execute(
                """
                INSERT INTO task_occurrences(
                    task_id,occurrence_key,due_at,status,created_at,completed_at
                ) VALUES(?,?,?,'pending',?,NULL)
                """,
                (task_id, self._occurrence_key(task_id, due_at), due_at, now),
            )
            after = self._task_snapshot(user_id, task_id)
            self._record_task_history(user_id, task_id, "created", None, after, now)
            self._audit_locked(
                user_id,
                "task.created",
                {
                    "task_id": task_id,
                    "recurrence": recurrence,
                    "timezone": timezone_name,
                    "list_name": list_name,
                    "priority": priority,
                },
                now,
            )
            row = self.get_task(user_id, task_id)
            row["idempotent_replay"] = False
            return row

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(
                _TASK_SELECT + " WHERE tasks.id=? AND tasks.user_id=?",
                (task_id, user_id),
            ).fetchone()
        return _as_dict(row)

    def list_tasks(
        self,
        user_id: str,
        *,
        list_name: str | None = None,
        sort: str = "due",
        overdue: bool = False,
        include_cancelled: bool = True,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        if sort not in {"due", "priority", "manual"}:
            raise StoreError("invalid task sort")
        now = time.time() if now is None else float(now)
        clauses = ["tasks.user_id=?"]
        values: list[Any] = [user_id]
        if list_name is not None:
            clauses.append("task_metadata.list_name=?")
            values.append(list_name)
        if not include_cancelled:
            clauses.append("tasks.status!='cancelled'")
        if overdue:
            clauses.append("tasks.status IN ('pending','fired') AND tasks.due_at<?")
            values.append(now)
        order = "tasks.due_at,tasks.created_at" if sort == "due" else "tasks.created_at,tasks.id"
        with self.lock:
            rows = self.db.execute(
                _TASK_SELECT + " WHERE " + " AND ".join(clauses) + " ORDER BY " + order,
                values,
            ).fetchall()
        items = [dict(row) for row in rows]
        if sort == "manual":
            items.sort(key=lambda row: (row["position"], row["created_at"], row["id"]))
        elif sort == "priority":
            for row in items:
                is_overdue = row["status"] in {"pending", "fired"} and row["due_at"] < now
                reasons = []
                if is_overdue:
                    reasons.append("overdue_first")
                if row["priority"]:
                    reasons.append(f"priority_{row['priority']}")
                if not reasons:
                    reasons.append("due_time")
                row["rank_reason"] = "+".join(reasons)
            items.sort(
                key=lambda row: (
                    not (row["status"] in {"pending", "fired"} and row["due_at"] < now),
                    -row["priority"],
                    row["due_at"],
                    row["position"],
                    row["created_at"],
                )
            )
        return items

    def update_task(
        self,
        user_id: str,
        task_id: str,
        *,
        title: str | None = None,
        due_at: float | None = None,
        status: str | None = None,
        repeat_minutes: int | None = None,
        recurrence: str | None = None,
        timezone_name: str | None = None,
        list_name: str | None = None,
        priority: int | None = None,
        position: int | None = None,
        now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any] | None:
        now = float(time.time() if now is None else now)
        if status is not None and status not in {"pending", "done", "cancelled"}:
            raise StoreError("invalid task status")
        if title is not None and (not title.strip() or len(title.strip()) > 500):
            raise StoreError("invalid task title")
        if title is not None:
            title = title.strip()
        # _manage_transaction=False lets an approval-gated tool executor
        # keep approval consumption and the task change atomic.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            current = self.db.execute(
                _TASK_SELECT + " WHERE tasks.id=? AND tasks.user_id=?",
                (task_id, user_id),
            ).fetchone()
            if current is None:
                return None
            before = self._task_snapshot(user_id, task_id)
            task_requested = any(value is not None for value in (title, due_at, status))
            scheduling_requested = any(
                value is not None
                for value in (due_at, repeat_minutes, recurrence, timezone_name)
            )
            new_due = due_at if due_at is not None else current["due_at"]
            new_repeat = current["repeat_minutes"] if repeat_minutes is None else repeat_minutes
            new_recurrence = current["recurrence"] if recurrence is None else recurrence
            new_timezone = current["timezone"] if timezone_name is None else timezone_name
            new_anchor = current["recurrence_anchor"]
            if scheduling_requested:
                if recurrence is None and repeat_minutes is not None:
                    new_recurrence = "none" if new_repeat == 0 else "interval"
                new_repeat, new_recurrence, new_timezone, new_anchor = self._recurrence_values(
                    new_due, new_repeat, new_recurrence, new_timezone
                )

            metadata_requested = any(
                value is not None for value in (list_name, priority, position, status)
            )
            if list_name is not None:
                list_name = list_name.strip()
                if not list_name or len(list_name) > 80:
                    raise StoreError("invalid task list")
                self.db.execute(
                    "UPDATE task_metadata SET list_name=? WHERE task_id=? AND user_id=?",
                    (list_name, task_id, user_id),
                )
            if priority is not None:
                if isinstance(priority, bool) or not isinstance(priority, int) or not -100 <= priority <= 100:
                    raise StoreError("invalid task priority")
                self.db.execute(
                    "UPDATE task_metadata SET priority=? WHERE task_id=? AND user_id=?",
                    (priority, task_id, user_id),
                )
            if position is not None:
                if isinstance(position, bool) or not isinstance(position, int) or position < 0:
                    raise StoreError("invalid task position")
                self.db.execute(
                    "UPDATE task_metadata SET position=? WHERE task_id=? AND user_id=?",
                    (position, task_id, user_id),
                )
            if status is not None:
                self.db.execute(
                    "UPDATE task_metadata SET completed_at=? WHERE task_id=? AND user_id=?",
                    (now if status in {"done", "cancelled"} else None, task_id, user_id),
                )
            if due_at is not None:
                self.db.execute(
                    """
                    UPDATE task_occurrences SET due_at=?
                    WHERE task_id=? AND due_at=? AND status='pending'
                    """,
                    (due_at, task_id, current["due_at"]),
                )
                self._ensure_occurrence(task_id, due_at, now)
            if status is not None:
                target_due = due_at if due_at is not None else current["due_at"]
                occurrence = self.db.execute(
                    """
                    SELECT * FROM task_occurrences
                    WHERE task_id=? AND due_at=? ORDER BY created_at,occurrence_key LIMIT 1
                    """,
                    (task_id, target_due),
                ).fetchone()
                occurrence_status = {
                    "pending": "pending", "done": "completed", "cancelled": "cancelled"
                }[status]
                if occurrence is None:
                    occurrence = self._ensure_occurrence(
                        task_id, target_due, now, occurrence_status
                    )
                else:
                    self.db.execute(
                        """
                        UPDATE task_occurrences SET status=?,completed_at=?
                        WHERE task_id=? AND occurrence_key=?
                        """,
                        (
                            occurrence_status,
                            now if occurrence_status != "pending" else None,
                            task_id,
                            occurrence["occurrence_key"],
                        ),
                    )
                if occurrence_status in {"completed", "cancelled"}:
                    self._set_occurrence_notification_state(
                        user_id,
                        task_id,
                        occurrence["occurrence_key"],
                        "read" if occurrence_status == "completed" else "cancelled",
                        now,
                    )
            if not task_requested and not scheduling_requested and not metadata_requested:
                return dict(current)
            self.db.execute(
                """
                UPDATE tasks SET title=?,due_at=?,status=?,repeat_minutes=?,recurrence=?,
                    timezone=?,recurrence_anchor=?,updated_at=?
                WHERE id=? AND user_id=?
                """,
                (
                    title if title is not None else current["title"],
                    new_due,
                    status if status is not None else current["status"],
                    new_repeat,
                    new_recurrence,
                    new_timezone,
                    new_anchor,
                    now,
                    task_id,
                    user_id,
                ),
            )
            after = self._task_snapshot(user_id, task_id)
            action = "rescheduled" if due_at is not None else "updated"
            self._record_task_history(user_id, task_id, action, before, after, now)
            self._audit_locked(
                user_id,
                "task.updated",
                {
                    "task_id": task_id,
                    "recurrence": new_recurrence,
                    "before_due_at": current["due_at"],
                    "after_due_at": due_at if due_at is not None else current["due_at"],
                    "before_status": current["status"],
                    "after_status": status if status is not None else current["status"],
                    "list_name": list_name if list_name is not None else current["list_name"],
                    "priority": priority if priority is not None else current["priority"],
                },
                now,
            )
            return self.get_task(user_id, task_id)

    def _task_delete_summary_locked(self, user_id: str,
                                    task_id: str) -> dict[str, Any] | None:
        if self.get_task(user_id, task_id) is None:
            return None
        hist = self.db.execute(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id),0) AS latest "
            "FROM task_history WHERE user_id=? AND task_id=?",
            (user_id, task_id)).fetchone()
        counts = {s: 0 for s in ("completed", "cancelled", "fired", "pending", "other")}
        for row in self.db.execute(
                "SELECT o.status AS status, COUNT(*) AS n "
                "FROM task_occurrences o JOIN tasks t ON t.id=o.task_id "
                "WHERE t.user_id=? AND o.task_id=? GROUP BY o.status",
                (user_id, task_id)):
            # Legacy/corrupt rows can carry a nonstandard status. Bucket
            # them as "other" so the approval payload stays bounded and
            # never echoes arbitrary stored strings, while their exact
            # count is still pinned and shown before deletion.
            key = row["status"] if row["status"] in counts else "other"
            counts[key] += int(row["n"])
        return {"history_count": int(hist["n"]),
                "history_latest_id": int(hist["latest"]),
                "occurrence_counts": counts}

    def task_delete_summary(self, user_id: str,
                            task_id: str) -> dict[str, Any] | None:
        """Owner-scoped history/occurrence footprint of one task."""
        with self.lock:
            return self._task_delete_summary_locked(user_id, task_id)

    def delete_task(self, user_id: str, task_id: str, now: float | None = None,
                    _manage_transaction: bool = True,
                    expected_summary: dict[str, Any] | None = None) -> bool:
        # _manage_transaction=False lets an approval executor delete
        # inside the approval transaction so both commit/roll back.
        now = float(time.time() if now is None else now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            if self.get_task(user_id, task_id) is None:
                return False
            if expected_summary is not None and \
                    self._task_delete_summary_locked(user_id, task_id) \
                    != expected_summary:
                raise StoreError(
                    "task history changed since approval")
            before = self._task_snapshot(user_id, task_id)
            self.db.execute(
                "DELETE FROM notifications WHERE task_id=? AND user_id=?", (task_id, user_id)
            )
            cur = self.db.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (task_id, user_id))
            if not cur.rowcount:
                return False
            self._record_task_history(user_id, task_id, "deleted", before, None, now)
            self._audit_locked(user_id, "task.deleted", {"task_id": task_id}, now)
            return True

    @staticmethod
    def _occurrence_key(task_id: str, due_at: float) -> str:
        """Stable identity for one occurrence, independent of later snoozes."""
        return f"{task_id}:{float(due_at):.6f}"

    @staticmethod
    def _remap_occurrence_key(key: str, task_id_map: dict[str, str]) -> str:
        prefix, separator, suffix = key.partition(":")
        if not separator:
            return key
        return f"{task_id_map.get(prefix, prefix)}:{suffix}"

    @classmethod
    def _remap_file_tool_value(cls, value: Any, file_id_map: dict[str, str]) -> Any:
        """Remap file references embedded in read-only tool arguments/results."""
        if isinstance(value, list):
            return [cls._remap_file_tool_value(item, file_id_map) for item in value]
        if not isinstance(value, dict):
            return value
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key == "file_id" and isinstance(item, str):
                item = file_id_map.get(item, item)
            elif key == "id" and value.get("source") == "file" and isinstance(item, str):
                item = file_id_map.get(item, item)
            else:
                item = cls._remap_file_tool_value(item, file_id_map)
            result[key] = item
        return result

    @classmethod
    def _remap_snapshot(
        cls,
        value: Any,
        task_id_map: dict[str, str],
        notification_id_map: dict[str, str],
        user_id: str | None = None,
    ) -> Any:
        if isinstance(value, list):
            return [
                cls._remap_snapshot(item, task_id_map, notification_id_map, user_id)
                for item in value
            ]
        if not isinstance(value, dict):
            return value
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key == "user_id" and user_id is not None:
                item = user_id
            elif key == "task_id" and isinstance(item, str):
                item = task_id_map.get(item, item)
            elif key == "id" and isinstance(item, str):
                item = task_id_map.get(item, notification_id_map.get(item, item))
            elif key == "occurrence_key" and isinstance(item, str):
                item = cls._remap_occurrence_key(item, task_id_map)
            else:
                item = cls._remap_snapshot(item, task_id_map, notification_id_map, user_id)
            result[key] = item
        return result

    def _ensure_occurrence(
        self,
        task_id: str,
        due_at: float,
        now: float,
        status: str = "pending",
        occurrence_key: str | None = None,
    ) -> dict[str, Any]:
        if occurrence_key is not None:
            existing = self.db.execute(
                "SELECT * FROM task_occurrences WHERE task_id=? AND occurrence_key=?",
                (task_id, occurrence_key),
            ).fetchone()
        else:
            existing = self.db.execute(
                """
                SELECT * FROM task_occurrences WHERE task_id=? AND due_at=?
                ORDER BY created_at,occurrence_key LIMIT 1
                """,
                (task_id, due_at),
            ).fetchone()
        if existing is not None:
            return dict(existing)
        base_key = occurrence_key or self._occurrence_key(task_id, due_at)
        key = base_key
        suffix = 2
        while self.db.execute(
            "SELECT 1 FROM task_occurrences WHERE task_id=? AND occurrence_key=?",
            (task_id, key),
        ).fetchone():
            key = f"{base_key}:{suffix}"
            suffix += 1
        self.db.execute(
            """
            INSERT INTO task_occurrences(
                task_id,occurrence_key,due_at,status,created_at,completed_at
            ) VALUES(?,?,?,?,?,?)
            """,
            (
                task_id,
                key,
                due_at,
                status,
                now,
                now if status != "pending" else None,
            ),
        )
        return self.db.execute(
            "SELECT * FROM task_occurrences WHERE task_id=? AND occurrence_key=?",
            (task_id, key),
        ).fetchone()

    def _notification_dict(
        self, row: sqlite3.Row, *, include_history: bool = False
    ) -> dict[str, Any]:
        result = dict(row)
        if include_history:
            history = self.db.execute(
                """
                SELECT action,original_due_at,due_at,created_at
                FROM notification_history WHERE notification_id=? ORDER BY id
                """,
                (row["id"],),
            ).fetchall()
            result["history"] = [dict(item) for item in history]
        return result

    def get_notification_preferences(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM notification_preferences WHERE user_id=?", (user_id,)
            ).fetchone()
        if row is None:
            return {
                "user_id": user_id,
                "timezone": DEFAULT_TIMEZONE,
                "quiet_enabled": False,
                "quiet_start": None,
                "quiet_end": None,
                "updated_at": None,
            }
        result = dict(row)
        result["quiet_enabled"] = bool(result["quiet_enabled"])
        return result

    @staticmethod
    def _preference_minute(value: Any, field: str) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1439:
            raise StoreError(f"invalid {field}")
        return value

    def update_notification_preferences(
        self,
        user_id: str,
        timezone_name: str,
        quiet_enabled: bool | int,
        quiet_start: int | None,
        quiet_end: int | None,
        now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor update the
        # preferences inside the approval-consumption transaction, so
        # the card and the change commit or roll back together.
        now = time.time() if now is None else float(now)
        try:
            get_zone(timezone_name)
        except ScheduleError as exc:
            raise StoreError(str(exc)) from exc
        if isinstance(quiet_enabled, bool):
            enabled = quiet_enabled
        elif quiet_enabled in (0, 1):
            enabled = bool(quiet_enabled)
        else:
            raise StoreError("invalid quiet-enabled preference")
        start = self._preference_minute(quiet_start, "quiet_start")
        end = self._preference_minute(quiet_end, "quiet_end")
        if (start is None) != (end is None):
            raise StoreError("quiet start and end must be provided together")
        if enabled and (start is None or end is None or start == end):
            raise StoreError("enabled quiet hours need two different times")
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            self.db.execute(
                """
                INSERT INTO notification_preferences(
                    user_id,timezone,quiet_enabled,quiet_start,quiet_end,updated_at
                ) VALUES(?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    timezone=excluded.timezone,
                    quiet_enabled=excluded.quiet_enabled,
                    quiet_start=excluded.quiet_start,
                    quiet_end=excluded.quiet_end,
                    updated_at=excluded.updated_at
                """,
                (user_id, timezone_name.strip(), int(enabled), start, end, now),
            )
            self._audit_locked(
                user_id,
                "notification_preferences.updated",
                {
                    "timezone": timezone_name.strip(),
                    "quiet_enabled": enabled,
                    "quiet_start": start,
                    "quiet_end": end,
                },
                now,
            )
        return self.get_notification_preferences(user_id)

    def notification_quiet_status(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else float(now)
        preferences = self.get_notification_preferences(user_id)
        if not preferences["quiet_enabled"]:
            return {"quiet": False, "deliver_at": None}
        try:
            return quiet_info(
                now,
                preferences["timezone"],
                preferences["quiet_start"],
                preferences["quiet_end"],
            )
        except ScheduleError as exc:
            raise StoreError(str(exc)) from exc

    def deliver_due(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        """Persist due in-app reminders exactly once per task occurrence.

        Task state changes and notification inserts share one SQLite transaction.
        Snoozed notifications are delivered independently of their original task,
        while ``original_due_at`` remains available for history and auditing.
        No external message is sent.
        """
        now = time.time() if now is None else float(now)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                claimed: list[dict[str, Any]] = []
                delivered: list[dict[str, Any]] = []
                deferred: list[dict[str, Any]] = []
                quiet = self.notification_quiet_status(user_id, now)
                if quiet["quiet"]:
                    deferred_snoozed = self.db.execute(
                        """
                        SELECT * FROM notifications
                        WHERE user_id=? AND status IN ('snoozed','digest') AND due_at<=?
                        ORDER BY due_at,created_at
                        """,
                        (user_id, now),
                    ).fetchall()
                    deferred_tasks = self.db.execute(
                        """
                        SELECT * FROM tasks
                        WHERE user_id=? AND status='pending' AND due_at<=?
                        ORDER BY due_at,created_at
                        """,
                        (user_id, now),
                    ).fetchall()
                    deferred = [
                        {
                            "kind": "notification",
                            "id": row["id"],
                            "task_id": row["task_id"],
                            "title": row["title"],
                            "due_at": row["due_at"],
                            "deliver_at": quiet["deliver_at"],
                            "reason": "quiet_hours",
                        }
                        for row in deferred_snoozed
                    ] + [
                        {
                            "kind": "task",
                            "id": row["id"],
                            "task_id": row["id"],
                            "title": row["title"],
                            "due_at": row["due_at"],
                            "deliver_at": quiet["deliver_at"],
                            "reason": "quiet_hours",
                        }
                        for row in deferred_tasks
                    ]
                    self.db.commit()
                    return {
                        "claimed": [],
                        "notifications": [],
                        "deferred": deferred,
                        "quiet_hours": True,
                        "remaining_due": len(deferred_tasks),
                    }

                if not self.notification_type_enabled(user_id, "task"):
                    deferred_snoozed = self.db.execute(
                        """
                        SELECT * FROM notifications
                        WHERE user_id=? AND status IN ('snoozed','digest') AND due_at<=?
                        ORDER BY due_at,created_at
                        """,
                        (user_id, now),
                    ).fetchall()
                    deferred_tasks = self.db.execute(
                        """
                        SELECT * FROM tasks
                        WHERE user_id=? AND status='pending' AND due_at<=?
                        ORDER BY due_at,created_at
                        """,
                        (user_id, now),
                    ).fetchall()
                    deferred = [
                        {
                            "kind": "notification", "id": row["id"], "task_id": row["task_id"],
                            "title": row["title"], "due_at": row["due_at"],
                            "deliver_at": None, "reason": "type_disabled",
                        }
                        for row in deferred_snoozed
                    ] + [
                        {
                            "kind": "task", "id": row["id"], "task_id": row["id"],
                            "title": row["title"], "due_at": row["due_at"],
                            "deliver_at": None, "reason": "type_disabled",
                        }
                        for row in deferred_tasks
                    ]
                    self.db.commit()
                    return {
                        "claimed": [], "notifications": [], "deferred": deferred,
                        "quiet_hours": False, "remaining_due": len(deferred_tasks),
                    }

                digest_rows = self.db.execute(
                    """
                    SELECT * FROM notifications
                    WHERE user_id=? AND status='digest' AND due_at<=?
                    ORDER BY due_at,created_at
                    """,
                    (user_id, now),
                ).fetchall()
                for row in digest_rows:
                    cursor = self.db.execute(
                        """
                        UPDATE notifications
                        SET status='unread',read_at=NULL,snoozed_until=NULL
                        WHERE id=? AND user_id=? AND status='digest'
                        """,
                        (row["id"], user_id),
                    )
                    if cursor.rowcount != 1:
                        continue
                    self.db.execute(
                        """
                        INSERT INTO notification_history(
                            notification_id,user_id,action,original_due_at,due_at,created_at
                        ) VALUES(?,?,?,?,?,?)
                        """,
                        (
                            row["id"], user_id, "digest_delivered",
                            row["original_due_at"], row["due_at"], now,
                        ),
                    )
                    self._audit_locked(
                        user_id, "reminder.digest_delivered",
                        {"notification_id": row["id"], "task_id": row["task_id"]}, now,
                    )
                    updated = self.db.execute(
                        "SELECT * FROM notifications WHERE id=? AND user_id=?",
                        (row["id"], user_id),
                    ).fetchone()
                    delivered.append(self._notification_dict(updated))

                snoozed = self.db.execute(
                    """
                    SELECT * FROM notifications
                    WHERE user_id=? AND status='snoozed' AND due_at<=?
                    ORDER BY due_at,created_at
                    """,
                    (user_id, now),
                ).fetchall()
                for row in snoozed:
                    cursor = self.db.execute(
                        """
                        UPDATE notifications
                        SET status='unread',read_at=NULL,snoozed_until=NULL
                        WHERE id=? AND user_id=? AND status='snoozed'
                        """,
                        (row["id"], user_id),
                    )
                    if cursor.rowcount != 1:
                        continue
                    # A rescheduled occurrence detached from the
                    # series pointer is delivered through this
                    # snoozed notification (the task row already
                    # points at the next series slot), so delivering
                    # it also fires that occurrence exactly once.
                    # Ordinary snoozes already fired their occurrence,
                    # making this a no-op for them.
                    self.db.execute(
                        """
                        UPDATE task_occurrences
                        SET status='fired',completed_at=?
                        WHERE task_id=? AND occurrence_key=?
                          AND status='pending'
                        """,
                        (now, row["task_id"], row["occurrence_key"]),
                    )
                    self.db.execute(
                        """
                        INSERT INTO notification_history(
                            notification_id,user_id,action,original_due_at,due_at,created_at
                        ) VALUES(?,?,?,?,?,?)
                        """,
                        (
                            row["id"],
                            user_id,
                            "snooze_delivered",
                            row["original_due_at"],
                            row["due_at"],
                            now,
                        ),
                    )
                    self._audit_locked(
                        user_id,
                        "reminder.snooze_delivered",
                        {"notification_id": row["id"], "task_id": row["task_id"]},
                        now,
                    )
                    updated = self.db.execute(
                        "SELECT * FROM notifications WHERE id=? AND user_id=?",
                        (row["id"], user_id),
                    ).fetchone()
                    delivered.append(self._notification_dict(updated))

                notification_control = self.get_notification_type_preference(user_id, "task")
                digest_after = int(notification_control["digest_after_minutes"])
                frequency_cap = int(notification_control["frequency_cap"])
                window_minutes = int(notification_control["window_minutes"])
                rows = self.db.execute(
                    """
                    SELECT * FROM tasks
                    WHERE user_id=? AND status='pending' AND due_at<=?
                    ORDER BY due_at,created_at
                    """,
                    (user_id, now),
                ).fetchall()
                for row in rows:
                    occurrence = self._ensure_occurrence(row["id"], row["due_at"], now)
                    occurrence_key = occurrence["occurrence_key"]
                    existing = self.db.execute(
                        """
                        SELECT id FROM notifications
                        WHERE user_id=? AND occurrence_key=?
                        """,
                        (user_id, occurrence_key),
                    ).fetchone()
                    if existing is None and frequency_cap > 0:
                        recent = self.db.execute(
                            """
                            SELECT COUNT(*) AS count FROM notifications
                            WHERE user_id=? AND status!='cancelled' AND created_at>=?
                            """,
                            (user_id, now - window_minutes * 60),
                        ).fetchone()["count"]
                        if int(recent) >= frequency_cap:
                            deferred.append({
                                "kind": "task", "id": row["id"], "task_id": row["id"],
                                "title": row["title"], "due_at": row["due_at"],
                                "deliver_at": now + window_minutes * 60,
                                "reason": "frequency_cap",
                            })
                            continue
                    notification_id = existing["id"] if existing else _new_id()
                    notification_status = (
                        "digest" if existing is None and digest_after > 0 else "unread"
                    )
                    notification_due = (
                        now + digest_after * 60 if notification_status == "digest" else row["due_at"]
                    )
                    if existing is None:
                        self.db.execute(
                            """
                            INSERT INTO notifications(
                                id,user_id,task_id,occurrence_key,title,original_due_at,
                                due_at,status,created_at,read_at,snoozed_until
                            ) VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL)
                            """,
                            (
                                notification_id,
                                user_id,
                                row["id"],
                                occurrence_key,
                                row["title"],
                                row["due_at"],
                                notification_due,
                                notification_status,
                                now,
                            ),
                        )
                        self._audit_locked(
                            user_id,
                            "reminder.notification_created",
                            {
                                "task_id": row["id"],
                                "notification_id": notification_id,
                                "occurrence_key": occurrence_key,
                            },
                            now,
                        )
                        notification = self.db.execute(
                            "SELECT * FROM notifications WHERE id=? AND user_id=?",
                            (notification_id, user_id),
                        ).fetchone()
                        if notification_status == "digest":
                            deferred.append({
                                "kind": "notification", "id": notification_id,
                                "task_id": row["id"], "title": row["title"],
                                "due_at": row["due_at"], "deliver_at": notification_due,
                                "reason": "digest",
                            })
                        else:
                            delivered.append(self._notification_dict(notification))

                    if occurrence["status"] == "pending":
                        self.db.execute(
                            """
                            UPDATE task_occurrences SET status='fired',completed_at=?
                            WHERE task_id=? AND occurrence_key=? AND status='pending'
                            """,
                            (now, row["id"], occurrence_key),
                        )
                    repeat = int(row["repeat_minutes"])
                    recurrence = row["recurrence"]
                    next_due: float | None = None
                    if recurrence == "none" or repeat == 0:
                        self.db.execute(
                            """
                            UPDATE tasks SET status='fired',last_fired_at=?,updated_at=?
                            WHERE id=? AND user_id=?
                            """,
                            (now, now, row["id"], user_id),
                        )
                    else:
                        try:
                            next_due, next_anchor = next_occurrence(
                                row["due_at"],
                                recurrence,
                                row["timezone"],
                                row["recurrence_anchor"],
                                repeat,
                            )
                        except ScheduleError as exc:
                            raise StoreError(str(exc)) from exc
                        self._ensure_occurrence(row["id"], next_due, now)
                        self.db.execute(
                            """
                            UPDATE tasks
                            SET due_at=?,recurrence_anchor=?,last_fired_at=?,updated_at=?
                            WHERE id=? AND user_id=?
                            """,
                            (next_due, next_anchor, now, now, row["id"], user_id),
                        )
                    claimed_row = dict(row)
                    claimed_row["notification_id"] = notification_id
                    claimed_row["occurrence_key"] = occurrence_key
                    claimed_row["next_due_at"] = next_due
                    claimed.append(claimed_row)
                    if existing is None:
                        self._audit_locked(
                            user_id,
                            "reminder.claimed",
                            {"task_id": row["id"], "notification_id": notification_id},
                            now,
                        )
                remaining_due = self.db.execute(
                    """
                    SELECT count(*) AS count FROM tasks
                    WHERE user_id=? AND status='pending' AND due_at<=?
                    """,
                    (user_id, now),
                ).fetchone()["count"]
                self.db.commit()
                return {
                    "claimed": claimed,
                    "notifications": delivered,
                    "deferred": deferred,
                    "quiet_hours": False,
                    "remaining_due": remaining_due,
                }
            except Exception:
                self.db.rollback()
                raise

    def claim_due(self, user_id: str, now: float | None = None) -> list[dict[str, Any]]:
        """Compatibility wrapper returning claimed task rows only."""
        return self.deliver_due(user_id, now)["claimed"]

    def _task_occurrence(
        self, user_id: str, task_id: str, occurrence_key: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        task = self.get_task(user_id, task_id)
        if task is None:
            raise TaskError("task not found", "not_found")
        row = self.db.execute(
            "SELECT * FROM task_occurrences WHERE task_id=? AND occurrence_key=?",
            (task_id, occurrence_key),
        ).fetchone()
        if row is None:
            raise TaskError("occurrence not found", "not_found")
        return task, dict(row)

    def _set_occurrence_notification_state(
        self, user_id: str, task_id: str, occurrence_key: str, state: str, now: float
    ) -> None:
        rows = self.db.execute(
            """
            SELECT * FROM notifications
            WHERE user_id=? AND task_id=? AND occurrence_key=?
            """,
            (user_id, task_id, occurrence_key),
        ).fetchall()
        for row in rows:
            if state == "read" and row["status"] in {"unread", "snoozed"}:
                self.db.execute(
                    """
                    UPDATE notifications SET status='read',read_at=?,snoozed_until=NULL
                    WHERE id=? AND user_id=?
                    """,
                    (now, row["id"], user_id),
                )
                action = "read"
            elif state == "cancelled" and row["status"] in {"unread", "snoozed"}:
                self.db.execute(
                    """
                    UPDATE notifications SET status='cancelled',read_at=NULL,snoozed_until=NULL
                    WHERE id=? AND user_id=?
                    """,
                    (row["id"], user_id),
                )
                action = "cancelled"
            else:
                continue
            self.db.execute(
                """
                INSERT INTO notification_history(
                    notification_id,user_id,action,original_due_at,due_at,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (row["id"], user_id, action, row["original_due_at"], row["due_at"], now),
            )

    def _advance_after_occurrence(
        self, task: dict[str, Any], occurrence: dict[str, Any], now: float, *, completed: bool
    ) -> None:
        task_id = task["id"]
        repeat = int(task["repeat_minutes"])
        if task["recurrence"] == "none" or repeat == 0:
            status = "done" if completed else "cancelled"
            self.db.execute(
                "UPDATE tasks SET status=?,updated_at=? WHERE id=?",
                (status, now, task_id),
            )
            self.db.execute(
                "UPDATE task_metadata SET completed_at=? WHERE task_id=?",
                (now, task_id),
            )
            return
        if float(occurrence["due_at"]) != float(task["due_at"]):
            return
        next_due, next_anchor = next_occurrence(
            task["due_at"],
            task["recurrence"],
            task["timezone"],
            task["recurrence_anchor"],
            repeat,
        )
        for _ in range(10_000):
            next_occurrence_row = self._ensure_occurrence(task_id, next_due, now)
            if next_occurrence_row["status"] not in {"fired", "completed", "cancelled"}:
                break
            next_due, next_anchor = next_occurrence(
                next_due, task["recurrence"], task["timezone"], next_anchor, repeat
            )
        else:
            raise TaskError("cannot advance recurrence", "invalid_state")
        self.db.execute(
            """
            UPDATE tasks SET due_at=?,recurrence_anchor=?,status='pending',updated_at=?
            WHERE id=?
            """,
            (next_due, next_anchor, now, task_id),
        )
        self.db.execute(
            """
            UPDATE task_metadata SET completed_at=NULL,review_reason=NULL WHERE task_id=?
            """,
            (task_id,),
        )

    def list_task_occurrences(self, user_id: str, task_id: str) -> list[dict[str, Any]]:
        if self.get_task(user_id, task_id) is None:
            raise TaskError("task not found", "not_found")
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM task_occurrences WHERE task_id=?
                ORDER BY due_at,occurrence_key
                """,
                (task_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def complete_occurrence(
        self, user_id: str, task_id: str, occurrence_key: str,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor complete
        # one occurrence inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            task, occurrence = self._task_occurrence(user_id, task_id, occurrence_key)
            if occurrence["status"] in {"completed", "cancelled"}:
                raise TaskError("occurrence is already resolved", "invalid_state")
            before = self._task_snapshot(user_id, task_id)
            self.db.execute(
                """
                UPDATE task_occurrences SET status='completed',completed_at=?
                WHERE task_id=? AND occurrence_key=?
                """,
                (now, task_id, occurrence_key),
            )
            self._set_occurrence_notification_state(
                user_id, task_id, occurrence_key, "read", now
            )
            self._advance_after_occurrence(task, occurrence, now, completed=True)
            after = self._task_snapshot(user_id, task_id)
            self._record_task_history(
                user_id, task_id, "occurrence.completed", before, after, now
            )
            self._audit_locked(
                user_id,
                "task.occurrence_completed",
                {
                    "task_id": task_id,
                    "occurrence_key": occurrence_key,
                    "series_preserved": task["recurrence"] != "none",
                },
                now,
            )
            return {
                "task": after["task"],
                "occurrence": next(
                    row for row in after["occurrences"] if row["occurrence_key"] == occurrence_key
                ),
                "series_preserved": task["recurrence"] != "none",
            }

    def _validate_occurrence_reschedule(
        self, task: dict[str, Any], occurrence: dict[str, Any], due_at: float
    ) -> None:
        """Reject moves the single-pointer series model cannot preserve.

        Moving the current occurrence of a recurring series is only
        series-preserving while the new time stays before the next
        series slot: at or past that slot the intervening occurrence
        would silently be dropped when the series advances, so the
        move is rejected clearly instead of reporting a preserved
        series.  Interval phase anchors are naive local times, so an
        anchor inside a fall-back fold is ambiguous (it would restore
        to the first fold and shift the phase); those moves are
        rejected until an unambiguous anchor exists.  Detached or
        one-time occurrences do not move the series pointer.
        """
        if task["recurrence"] not in {"daily", "weekly", "interval"}:
            return
        if float(occurrence["due_at"]) != float(task["due_at"]):
            return
        anchor = task["recurrence_anchor"] or make_recurrence_anchor(
            float(occurrence["due_at"]), task["timezone"]
        )
        if task["recurrence"] == "interval" and is_ambiguous_local(
            parse_recurrence_anchor(anchor), get_zone(task["timezone"])
        ):
            raise TaskError(
                "rescheduling an interval occurrence anchored in an "
                "ambiguous local time is not supported yet",
                "invalid_state",
            )
        try:
            next_slot, _ = next_occurrence(
                float(occurrence["due_at"]),
                task["recurrence"],
                task["timezone"],
                anchor,
                int(task["repeat_minutes"]),
            )
        except ScheduleError as exc:
            raise TaskError(str(exc), "invalid_state") from exc
        if float(due_at) >= float(next_slot):
            raise TaskError(
                "moving one occurrence to or past the next series "
                "occurrence is not supported yet; choose a time "
                "before the next occurrence",
                "invalid_state",
            )

    def _check_occurrence_slot_free(
        self, task_id: str, occurrence_key: str, due_at: float
    ) -> None:
        """Reject a target time another occurrence already occupies.

        Shared by pre-approval review and save so both apply the
        exact same occupied-slot check: choosing the already
        existing next recurrence time is rejected at review instead
        of producing an approval card that fails at save.
        """
        conflict = self.db.execute(
            """
            SELECT occurrence_key FROM task_occurrences
            WHERE task_id=? AND due_at=? AND occurrence_key<>? LIMIT 1
            """,
            (task_id, float(due_at), occurrence_key),
        ).fetchone()
        if conflict is not None:
            raise TaskError("another occurrence already uses this date", "invalid_state")

    def check_occurrence_reschedule(
        self, user_id: str, task_id: str, occurrence_key: str, due_at: float
    ) -> bool:
        """Pre-approval check mirroring save-time reschedule validation."""
        if isinstance(due_at, bool) or not isinstance(due_at, (int, float)) \
                or not math.isfinite(due_at):
            raise TaskError("invalid occurrence date", "invalid_occurrence")
        with self.lock:
            task, occurrence = self._task_occurrence(user_id, task_id, occurrence_key)
            if occurrence["status"] not in {"pending", "fired"}:
                raise TaskError(
                    "only a pending or fired occurrence can be rescheduled",
                    "invalid_state",
                )
            self._check_occurrence_slot_free(task_id, occurrence_key, float(due_at))
            self._validate_occurrence_reschedule(task, occurrence, float(due_at))
        return True

    def reschedule_occurrence(
        self,
        user_id: str,
        task_id: str,
        occurrence_key: str,
        due_at: float,
        now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        if isinstance(due_at, bool) or not isinstance(due_at, (int, float)) or not math.isfinite(due_at):
            raise TaskError("invalid occurrence date", "invalid_occurrence")
        due_at = float(due_at)
        # _manage_transaction=False lets an approval executor move one
        # occurrence inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            task, occurrence = self._task_occurrence(user_id, task_id, occurrence_key)
            if occurrence["status"] not in {"pending", "fired"}:
                raise TaskError("only a pending or fired occurrence can be rescheduled", "invalid_state")
            self._check_occurrence_slot_free(task_id, occurrence_key, due_at)
            # Re-validate at save: unsupported recurring moves fail
            # closed here even if a stale approval card reaches us.
            self._validate_occurrence_reschedule(task, occurrence, due_at)
            before = self._task_snapshot(user_id, task_id)
            old_due = occurrence["due_at"]
            self.db.execute(
                """
                UPDATE task_occurrences SET due_at=?,status='pending',completed_at=NULL
                WHERE task_id=? AND occurrence_key=?
                """,
                (due_at, task_id, occurrence_key),
            )
            if float(old_due) == float(task["due_at"]):
                # Moving one occurrence must not move the series: keep
                # the original recurrence anchor so the next occurrence
                # is still generated from the series schedule (a daily
                # 09:00 occurrence moved to 11:00 leaves tomorrow at
                # 09:00).  For interval rules the anchor records the
                # series phase; a legacy row without one anchors at
                # the occurrence's original due time.
                if task["recurrence"] in {"daily", "weekly", "interval"}:
                    anchor = task["recurrence_anchor"] or make_recurrence_anchor(
                        float(old_due), task["timezone"]
                    )
                else:
                    anchor = None
                self.db.execute(
                    """
                    UPDATE tasks SET due_at=?,recurrence_anchor=?,status='pending',updated_at=?
                    WHERE id=?
                    """,
                    (due_at, anchor, now, task_id),
                )
                self.db.execute(
                    "UPDATE task_metadata SET completed_at=NULL WHERE task_id=?", (task_id,)
                )
            # An occurrence detached from the series pointer (it
            # already fired and the task row advanced to the next
            # series slot) is invisible to the task-driven scheduler,
            # so its notification carries the delivery instead: it
            # stays snoozed until the chosen time rather than turning
            # unread immediately with a future due time, and
            # deliver_due fires the occurrence when it delivers that
            # notification.  The same deferral applies to an
            # already-fired one-time occurrence: its notification
            # already exists, so leaving it unread would show it
            # early and suppress delivery at the new time (the
            # scheduler only delivers a notification it creates).
            # A not-yet-fired current-pointer occurrence keeps the
            # existing behaviour because the task row itself moves
            # and the scheduler claims it at the new time.  An
            # existing notification row for this occurrence means it
            # already fired (or a previous reschedule deferred its
            # delivery and that time passed without the scheduler
            # running, leaving the occurrence pending again): the
            # deferral must survive a further reschedule instead of
            # turning unread early and suppressing final delivery.
            detached = float(old_due) != float(task["due_at"])
            notes = self.db.execute(
                """
                SELECT * FROM notifications
                WHERE user_id=? AND task_id=? AND occurrence_key=?
                """,
                (user_id, task_id, occurrence_key),
            ).fetchall()
            defer = (
                detached
                or occurrence["status"] == "fired"
                or any(note["status"] != "cancelled" for note in notes)
            )
            # Deferred delivery reuses any existing notification row
            # (the table is unique per occurrence); only a missing
            # row is created.
            live_notes = list(notes) if defer else [
                note for note in notes if note["status"] != "cancelled"
            ]
            if defer and not live_notes:
                notification_id = _new_id()
                self.db.execute(
                    """
                    INSERT INTO notifications(
                        id,user_id,task_id,occurrence_key,title,original_due_at,
                        due_at,status,created_at,read_at,snoozed_until
                    ) VALUES(?,?,?,?,?,?,?,'snoozed',?,NULL,?)
                    """,
                    (
                        notification_id,
                        user_id,
                        task_id,
                        occurrence_key,
                        task["title"],
                        float(old_due),
                        due_at,
                        now,
                        due_at,
                    ),
                )
                live_notes = self.db.execute(
                    "SELECT * FROM notifications WHERE id=?", (notification_id,)
                ).fetchall()
            for note in live_notes:
                if defer:
                    self.db.execute(
                        """
                        UPDATE notifications
                        SET due_at=?,status='snoozed',read_at=NULL,snoozed_until=?
                        WHERE id=? AND user_id=?
                        """,
                        (due_at, due_at, note["id"], user_id),
                    )
                else:
                    self.db.execute(
                        """
                        UPDATE notifications
                        SET due_at=?,status='unread',read_at=NULL,snoozed_until=NULL
                        WHERE id=? AND user_id=?
                        """,
                        (due_at, note["id"], user_id),
                    )
                self.db.execute(
                    """
                    INSERT INTO notification_history(
                        notification_id,user_id,action,original_due_at,due_at,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (
                        note["id"],
                        user_id,
                        "rescheduled",
                        note["original_due_at"],
                        due_at,
                        now,
                    ),
                )
            after = self._task_snapshot(user_id, task_id)
            self._record_task_history(
                user_id, task_id, "occurrence.rescheduled", before, after, now
            )
            self._audit_locked(
                user_id,
                "task.occurrence_rescheduled",
                {
                    "task_id": task_id,
                    "occurrence_key": occurrence_key,
                    "before_due_at": old_due,
                    "after_due_at": due_at,
                },
                now,
            )
            return {
                "task": after["task"],
                "occurrence": next(
                    row for row in after["occurrences"] if row["occurrence_key"] == occurrence_key
                ),
                "series_preserved": task["recurrence"] != "none",
            }

    def cancel_occurrence(
        self, user_id: str, task_id: str, occurrence_key: str,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor cancel
        # one occurrence inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            task, occurrence = self._task_occurrence(user_id, task_id, occurrence_key)
            if occurrence["status"] in {"completed", "cancelled"}:
                raise TaskError("occurrence is already resolved", "invalid_state")
            before = self._task_snapshot(user_id, task_id)
            self.db.execute(
                """
                UPDATE task_occurrences SET status='cancelled',completed_at=?
                WHERE task_id=? AND occurrence_key=?
                """,
                (now, task_id, occurrence_key),
            )
            self._set_occurrence_notification_state(
                user_id, task_id, occurrence_key, "cancelled", now
            )
            self._advance_after_occurrence(task, occurrence, now, completed=False)
            after = self._task_snapshot(user_id, task_id)
            self._record_task_history(
                user_id, task_id, "occurrence.cancelled", before, after, now
            )
            self._audit_locked(
                user_id,
                "task.occurrence_cancelled",
                {
                    "task_id": task_id,
                    "occurrence_key": occurrence_key,
                    "series_preserved": task["recurrence"] != "none",
                },
                now,
            )
            return {
                "task": after["task"],
                "occurrence": next(
                    row for row in after["occurrences"] if row["occurrence_key"] == occurrence_key
                ),
                "series_preserved": task["recurrence"] != "none",
            }

    def _restore_task_snapshot(
        self, user_id: str, task_id: str, snapshot: dict[str, Any] | None
    ) -> None:
        self.db.execute(
            "DELETE FROM notifications WHERE task_id=? AND user_id=?", (task_id, user_id)
        )
        self.db.execute("DELETE FROM task_occurrences WHERE task_id=?", (task_id,))
        if snapshot is None:
            self.db.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (task_id, user_id))
            return
        task = snapshot["task"]
        current = self.get_task(user_id, task_id)
        task_values = (
            task["title"],
            task["due_at"],
            task["status"],
            task["repeat_minutes"],
            task["recurrence"],
            task["timezone"],
            task["recurrence_anchor"],
            task["created_at"],
            task["updated_at"],
            task["last_fired_at"],
        )
        if current is None:
            self.db.execute(
                """
                INSERT INTO tasks(
                    id,user_id,title,due_at,status,repeat_minutes,recurrence,timezone,
                    recurrence_anchor,created_at,updated_at,last_fired_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (task_id, user_id, *task_values),
            )
        else:
            self.db.execute(
                """
                UPDATE tasks SET title=?,due_at=?,status=?,repeat_minutes=?,recurrence=?,
                    timezone=?,recurrence_anchor=?,created_at=?,updated_at=?,last_fired_at=?
                WHERE id=? AND user_id=?
                """,
                (*task_values, task_id, user_id),
            )
        self.db.execute(
            """
            INSERT INTO task_metadata(
                task_id,user_id,list_name,priority,position,idempotency_key,
                completed_at,review_reason
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(task_id) DO UPDATE SET
                list_name=excluded.list_name,priority=excluded.priority,
                position=excluded.position,idempotency_key=excluded.idempotency_key,
                completed_at=excluded.completed_at,review_reason=excluded.review_reason
            """,
            (
                task_id,
                user_id,
                task["list_name"],
                task["priority"],
                task["position"],
                task["idempotency_key"],
                task["completed_at"],
                task["review_reason"],
            ),
        )
        for occurrence in snapshot["occurrences"]:
            self.db.execute(
                """
                INSERT INTO task_occurrences(
                    task_id,occurrence_key,due_at,status,created_at,completed_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    task_id,
                    occurrence["occurrence_key"],
                    occurrence["due_at"],
                    occurrence["status"],
                    occurrence["created_at"],
                    occurrence["completed_at"],
                ),
            )
        for notification in snapshot["notifications"]:
            self.db.execute(
                """
                INSERT INTO notifications(
                    id,user_id,task_id,occurrence_key,title,original_due_at,due_at,
                    status,created_at,read_at,snoozed_until
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    notification["id"],
                    user_id,
                    task_id,
                    notification["occurrence_key"],
                    notification["title"],
                    notification["original_due_at"],
                    notification["due_at"],
                    notification["status"],
                    notification["created_at"],
                    notification["read_at"],
                    notification["snoozed_until"],
                ),
            )
            for event in notification.get("history", []):
                self.db.execute(
                    """
                    INSERT INTO notification_history(
                        notification_id,user_id,action,original_due_at,due_at,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (
                        notification["id"],
                        user_id,
                        event["action"],
                        event["original_due_at"],
                        event["due_at"],
                        event["created_at"],
                    ),
                )

    def peek_task_undo(
        self, user_id: str, task_id: str
    ) -> dict[str, Any] | None:
        """The undoable change for a task, or None (fail closed).

        Mirrors ``undo_task`` history selection (latest not-undone,
        ignoring memory invalidations), then refuses actions outside
        UNDOABLE_TASK_ACTIONS -- undoing "created" would delete the
        task -- and refuses when the task has changed since, so local
        review never creates a dead or destructive approval card.
        Metadata only: no snapshots leave the store.
        """
        with self.lock:
            history = self.db.execute(
                """
                SELECT * FROM task_history
                WHERE user_id=? AND task_id=? AND undone_at IS NULL
                    AND action!='memory.invalidated'
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, task_id),
            ).fetchone()
            if history is None \
                    or history["action"] not in UNDOABLE_TASK_ACTIONS:
                return None
            before = json.loads(history["before_snapshot"]) \
                if history["before_snapshot"] else None
            after = json.loads(history["after_snapshot"]) \
                if history["after_snapshot"] else None
            if before is None or after is None:
                return None
            current = self._task_snapshot(user_id, task_id)
            if canonical_json(current) != canonical_json(after):
                return None
            return {"history_id": int(history["id"]),
                    "action": history["action"],
                    "created_at": history["created_at"]}

    def undo_task(
        self, user_id: str, task_id: str, now: float | None = None,
        *, expected_history_id: int | None = None,
        allowed_actions: set[str] | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor undo
        # inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            history = self.db.execute(
                """
                SELECT * FROM task_history
                WHERE user_id=? AND task_id=? AND undone_at IS NULL
                    AND action!='memory.invalidated'
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, task_id),
            ).fetchone()
            if history is None:
                raise TaskError("no undo is available", "no_undo")
            if expected_history_id is not None \
                    and int(history["id"]) != expected_history_id:
                # The card pinned one change; a newer change since the
                # card must fail closed, never be undone instead.
                raise TaskError("task changed; undo is unavailable", "conflict")
            if allowed_actions is not None \
                    and history["action"] not in allowed_actions:
                raise TaskError("no undo is available", "no_undo")
            before = json.loads(history["before_snapshot"]) if history["before_snapshot"] else None
            after = json.loads(history["after_snapshot"]) if history["after_snapshot"] else None
            current = self._task_snapshot(user_id, task_id)
            if canonical_json(current) != canonical_json(after):
                raise TaskError("task changed; undo is unavailable", "conflict")
            self._restore_task_snapshot(user_id, task_id, before)
            self.db.execute(
                "UPDATE task_history SET undone_at=? WHERE id=?", (now, history["id"])
            )
            self._audit_locked(
                user_id, "task.undone", {"task_id": task_id, "history_id": history["id"]}, now
            )
            return {"item": self.get_task(user_id, task_id),
                    "undone": True, "action": history["action"]}

    def follow_up(self, user_id: str, days: int = 7, now: float | None = None) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise StoreError("invalid follow-up window")
        start = now - days * 86_400
        with self.lock:
            task_rows = self.db.execute(
                _TASK_SELECT
                + """
                WHERE tasks.user_id=? AND tasks.status IN ('pending','fired')
                    AND tasks.due_at>=? AND tasks.due_at<?
                ORDER BY tasks.due_at,tasks.created_at
                """,
                (user_id, start, now),
            ).fetchall()
            reminder_rows = self.db.execute(
                """
                SELECT * FROM notifications
                WHERE user_id=? AND status='unread' AND due_at>=? AND due_at<?
                ORDER BY due_at,created_at
                """,
                (user_id, start, now),
            ).fetchall()
        tasks = [dict(row) for row in task_rows]
        reminders = [dict(row) for row in reminder_rows]
        promises = self.list_missed_promises(
            user_id, now, days=days, visible_only=True
        )
        return {
            "window": {"start": start, "end": now, "days": days},
            "tasks": tasks,
            "reminders": reminders,
            "promises": promises,
            "counts": {
                "tasks": len(tasks), "reminders": len(reminders), "promises": len(promises)
            },
            "live": False,
        }

    def upcoming(self, user_id: str, days: int = 7, now: float | None = None) -> dict[str, Any]:
        # Forward mirror of follow_up: open tasks, pending reminders
        # (unread/snoozed), and active goals whose target lands in
        # [now, now+days). Owner-scoped; read-only, sends nothing.
        now = float(time.time() if now is None else now)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise StoreError("invalid upcoming window")
        end = now + days * 86_400
        with self.lock:
            task_rows = self.db.execute(
                _TASK_SELECT
                + """
                WHERE tasks.user_id=? AND tasks.status IN ('pending','fired')
                    AND tasks.due_at>=? AND tasks.due_at<?
                ORDER BY tasks.due_at,tasks.created_at
                """,
                (user_id, now, end),
            ).fetchall()
            reminder_rows = self.db.execute(
                """
                SELECT * FROM notifications
                WHERE user_id=? AND status IN ('unread','snoozed')
                    AND due_at>=? AND due_at<?
                ORDER BY due_at,created_at
                """,
                (user_id, now, end),
            ).fetchall()
            goal_rows = self.db.execute(
                """
                SELECT * FROM goals
                WHERE user_id=? AND status='active'
                    AND target_at IS NOT NULL AND target_at>=? AND target_at<?
                ORDER BY target_at,created_at
                """,
                (user_id, now, end),
            ).fetchall()
        tasks = [dict(row) for row in task_rows]
        reminders = [dict(row) for row in reminder_rows]
        goals = [dict(row) for row in goal_rows]
        return {
            "window": {"start": now, "end": end, "days": days},
            "tasks": tasks,
            "reminders": reminders,
            "goals": goals,
            "counts": {"tasks": len(tasks), "reminders": len(reminders),
                       "goals": len(goals)},
            "live": False,
        }

    def list_notifications(self, user_id: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM notifications WHERE user_id=?
                ORDER BY created_at DESC,id
                """,
                (user_id,),
            ).fetchall()
            return [self._notification_dict(row, include_history=True) for row in rows]

    def get_notification(self, user_id: str, notification_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
            return self._notification_dict(row, include_history=True) if row else None

    def snooze_notification(
        self, user_id: str, notification_id: str, minutes: int,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor snooze
        # inside the approval-consumption transaction, so the card and
        # the change commit or roll back together.
        now = time.time() if now is None else float(now)
        if isinstance(minutes, bool) or minutes not in SNOOZE_OPTIONS:
            raise NotificationError("choose a bounded snooze option", "invalid_snooze")
        new_due = now + minutes * 60
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
            if row is None:
                raise NotificationError("notification not found", "not_found")
            if row["status"] not in {"unread", "snoozed"}:
                raise NotificationError("notification cannot be snoozed", "invalid_state")
            self.db.execute(
                """
                UPDATE notifications
                SET status='snoozed',due_at=?,snoozed_until=?,read_at=NULL
                WHERE id=? AND user_id=?
                """,
                (new_due, new_due, notification_id, user_id),
            )
            self.db.execute(
                """
                INSERT INTO notification_history(
                    notification_id,user_id,action,original_due_at,due_at,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    notification_id,
                    user_id,
                    "snoozed",
                    row["original_due_at"],
                    new_due,
                    now,
                ),
            )
            self._audit_locked(
                user_id,
                "reminder.snoozed",
                {"notification_id": notification_id, "minutes": minutes},
                now,
            )
            updated = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
        return self._notification_dict(updated, include_history=True)

    def unsnooze_notification(
        self, user_id: str, notification_id: str,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # Inverse of snooze_notification: a snoozed reminder returns
        # to unread immediately, due back at its original time, so
        # the user can act on it now instead of waiting out the
        # snooze. Only 'snoozed' rows transition; unread/read rows
        # fail closed. _manage_transaction=False keeps an approval
        # executor atomic with the approval consumption.
        now = time.time() if now is None else float(now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
            if row is None:
                raise NotificationError("notification not found", "not_found")
            if row["status"] != "snoozed":
                raise NotificationError(
                    "notification is not snoozed", "invalid_state")
            self.db.execute(
                """
                UPDATE notifications
                SET status='unread',due_at=?,snoozed_until=NULL,
                    read_at=NULL
                WHERE id=? AND user_id=? AND status='snoozed'
                """,
                (row["original_due_at"], notification_id, user_id),
            )
            self.db.execute(
                """
                INSERT INTO notification_history(
                    notification_id,user_id,action,original_due_at,due_at,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    notification_id,
                    user_id,
                    "unsnoozed",
                    row["original_due_at"],
                    row["original_due_at"],
                    now,
                ),
            )
            self._audit_locked(
                user_id,
                "reminder.unsnoozed",
                {"notification_id": notification_id,
                 "task_id": row["task_id"]},
                now,
            )
            updated = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
        return self._notification_dict(updated, include_history=True)

    def mark_notification_read(
        self, user_id: str, notification_id: str, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # Same approval-atomicity discipline as snooze_notification.
        now = time.time() if now is None else float(now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
            if row is None:
                raise NotificationError("notification not found", "not_found")
            if row["status"] != "unread":
                raise NotificationError("notification is not unread", "invalid_state")
            self.db.execute(
                """
                UPDATE notifications SET status='read',read_at=?
                WHERE id=? AND user_id=?
                """,
                (now, notification_id, user_id),
            )
            self.db.execute(
                """
                INSERT INTO notification_history(
                    notification_id,user_id,action,original_due_at,due_at,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    notification_id,
                    user_id,
                    "read",
                    row["original_due_at"],
                    row["due_at"],
                    now,
                ),
            )
            self._audit_locked(
                user_id,
                "reminder.read",
                {"notification_id": notification_id, "task_id": row["task_id"]},
                now,
            )
            updated = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
        return self._notification_dict(updated, include_history=True)

    def mark_notification_unread(
        self, user_id: str, notification_id: str,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # Inverse of mark_notification_read: a read reminder returns
        # to unread (read_at cleared, due time unchanged) so the user
        # can revisit it. Only 'read' rows transition; unread/snoozed
        # rows fail closed. _manage_transaction=False keeps an
        # approval executor atomic with the approval consumption.
        now = time.time() if now is None else float(now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
            if row is None:
                raise NotificationError("notification not found", "not_found")
            if row["status"] != "read":
                raise NotificationError(
                    "notification is not read", "invalid_state")
            self.db.execute(
                """
                UPDATE notifications SET status='unread',read_at=NULL
                WHERE id=? AND user_id=? AND status='read'
                """,
                (notification_id, user_id),
            )
            self.db.execute(
                """
                INSERT INTO notification_history(
                    notification_id,user_id,action,original_due_at,due_at,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    notification_id,
                    user_id,
                    "unread",
                    row["original_due_at"],
                    row["due_at"],
                    now,
                ),
            )
            self._audit_locked(
                user_id,
                "reminder.unread",
                {"notification_id": notification_id,
                 "task_id": row["task_id"]},
                now,
            )
            updated = self.db.execute(
                "SELECT * FROM notifications WHERE id=? AND user_id=?",
                (notification_id, user_id),
            ).fetchone()
        return self._notification_dict(updated, include_history=True)

    def count_unread_notifications(self, user_id: str) -> int:
        with self.lock:
            return int(self.db.execute(
                "SELECT COUNT(*) FROM notifications "
                "WHERE user_id=? AND status='unread'",
                (user_id,),
            ).fetchone()[0])

    def mark_all_notifications_read(
        self, user_id: str, now: float | None = None, *,
        expected_count: int | None = None,
        _manage_transaction: bool = True,
    ) -> int:
        # Owner-scoped bulk read: only 'unread' rows change; snoozed
        # reminders keep their snooze and read rows stay read. When
        # expected_count is pinned by local review, an inbox that
        # changed since the approval card (a notification arrived or
        # was already read) fails closed instead of marking rows the
        # user never saw counted. _manage_transaction=False lets an
        # approval executor run inside the approval transaction.
        if expected_count is not None and (
                isinstance(expected_count, bool)
                or not isinstance(expected_count, int)
                or expected_count < 1):
            raise NotificationError(
                "invalid notification expected count", "invalid_count")
        now = time.time() if now is None else float(now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            rows = self.db.execute(
                "SELECT id,original_due_at,due_at FROM notifications "
                "WHERE user_id=? AND status='unread' ORDER BY id",
                (user_id,),
            ).fetchall()
            if expected_count is not None and len(rows) != expected_count:
                raise NotificationError(
                    "notifications changed since approval", "stale_count")
            for row in rows:
                self.db.execute(
                    "UPDATE notifications SET status='read',read_at=? "
                    "WHERE id=? AND user_id=? AND status='unread'",
                    (now, row["id"], user_id),
                )
                self.db.execute(
                    """
                    INSERT INTO notification_history(
                        notification_id,user_id,action,original_due_at,
                        due_at,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (row["id"], user_id, "read",
                     row["original_due_at"], row["due_at"], now),
                )
            self._audit_locked(
                user_id, "reminder.read_all",
                {"marked_read": len(rows)}, now)
            return len(rows)

    # ---- persistent long tasks and idempotent local steps -------------------
    @staticmethod
    def _long_task_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["steps"] = json.loads(result["steps"])
        result["total_steps"] = len(result["steps"])
        result["progress"] = (
            result["current_step"] / result["total_steps"] if result["total_steps"] else 1.0
        )
        return result

    def create_long_task(
        self, user_id: str, title: str, steps: list[str],
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = time.time() if now is None else now
        if not title or len(title) > 200:
            raise StoreError("invalid long-task title")
        if (
            not isinstance(steps, list)
            or not 1 <= len(steps) <= 20
            or any(not isinstance(step, str) or not step.strip() or len(step) > 200 for step in steps)
        ):
            raise StoreError("long tasks need 1 to 20 non-empty text steps")
        task_id = _new_id()
        # _manage_transaction=False lets an approval executor create
        # the long task inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            self.db.execute(
                """
                INSERT INTO long_tasks(
                    id,user_id,title,steps,current_step,status,created_at,updated_at
                ) VALUES(?,?,?, ?,0,'pending',?,?)
                """,
                (task_id, user_id, title, canonical_json(steps), now, now),
            )
            self._audit_locked(user_id, "long_task.created", {"long_task_id": task_id}, now)
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, "created", None,
                self._long_task_snapshot(row), now,
            )
        return self._long_task_dict(row)

    def get_long_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
            ).fetchone()
        return self._long_task_dict(row) if row else None

    def list_long_tasks(self, user_id: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM long_tasks WHERE user_id=? ORDER BY created_at DESC", (user_id,)
            ).fetchall()
        return [self._long_task_dict(row) for row in rows]

    @staticmethod
    def _long_task_snapshot(row: Any) -> dict[str, Any]:
        """Bounded provenance snapshot: no step texts, no user id."""
        steps = row["steps"]
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except (ValueError, TypeError):
                steps = []
        return {
            "title": row["title"],
            "status": row["status"],
            "current_step": row["current_step"],
            "total_steps": len(steps) if isinstance(steps, list) else 0,
        }

    def _record_long_task_history(
        self,
        user_id: str,
        long_task_id: str,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        now: float,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO long_task_history(
                user_id,long_task_id,action,before_snapshot,after_snapshot,created_at
            ) VALUES(?,?,?,?,?,?)
            """,
            (
                user_id,
                long_task_id,
                action,
                canonical_json(before) if before is not None else None,
                canonical_json(after) if after is not None else None,
                now,
            ),
        )

    def list_long_task_history(
        self, user_id: str, long_task_id: str
    ) -> list[dict[str, Any]]:
        """Owner-scoped long-task provenance rows, chronological.

        Fails closed when the long task is not this user's, so a
        foreign or invented id can never read another owner's
        history. A task created before history tracking honestly
        returns an empty list. Snapshots are decoded dicts or None.
        """
        with self.lock:
            owned = self.db.execute(
                "SELECT 1 FROM long_tasks WHERE id=? AND user_id=?",
                (long_task_id, user_id),
            ).fetchone()
            if owned is None:
                raise StoreError("long task history not found")
            rows = self.db.execute(
                """
                SELECT * FROM long_task_history
                WHERE user_id=? AND long_task_id=? ORDER BY id
                """,
                (user_id, long_task_id),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for field in ("before_snapshot", "after_snapshot"):
                raw = item.get(field)
                if isinstance(raw, str):
                    try:
                        item[field] = json.loads(raw)
                    except (ValueError, TypeError):
                        item[field] = None
            result.append(item)
        return result

    def _change_long_task_status(
        self, user_id: str, task_id: str, target: str, now: float,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor change the
        # status inside the approval-consumption transaction, so the
        # card and the change commit or roll back together.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
            ).fetchone()
            if row is None:
                raise LongTaskError("long task not found", "not_found")
            status = row["status"]
            allowed = (
                (target == "running" and status in {"pending", "paused", "interrupted"})
                or (target == "paused" and status == "running")
                or (target == "cancelled" and status not in {"completed", "cancelled"})
            )
            if not allowed:
                raise LongTaskError(f"cannot change {status} to {target}", "invalid_state")
            started_at = row["started_at"]
            if target == "running" and started_at is None:
                started_at = now
            completed_at = now if target == "cancelled" else row["completed_at"]
            self.db.execute(
                """
                UPDATE long_tasks SET status=?,updated_at=?,started_at=?,completed_at=?
                WHERE id=? AND user_id=?
                """,
                (target, now, started_at, completed_at, task_id, user_id),
            )
            self._audit_locked(
                user_id, f"long_task.{target}", {"long_task_id": task_id}, now
            )
            updated = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, target,
                self._long_task_snapshot(row),
                self._long_task_snapshot(updated), now,
            )
        return self._long_task_dict(updated)

    def remove_long_task_step(
        self, user_id: str, task_id: str, step_index: int, step: str,
        now: float | None = None, *, expected_total_steps: int | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Remove one not-yet-run step from a long task.

        _manage_transaction=False lets an approval executor remove
        inside the approval-consumption transaction. The pinned
        index, exact step text and expected total are re-checked
        under the lock, so any plan change after the card fails
        closed. Completed steps (index < current_step), the last
        remaining step, and a step carrying an attached tool are
        refused; attached tools on later steps shift down one index
        with their steps. Status and current_step stay untouched.
        """
        now = time.time() if now is None else now
        if isinstance(step_index, bool) or not isinstance(step_index, int) \
                or not isinstance(step, str) or not step.strip() \
                or len(step.strip()) > 200:
            raise LongTaskError("invalid long-task step")
        text = step.strip()
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            if row is None:
                raise LongTaskError("long task not found", "not_found")
            if row["status"] in {"completed", "cancelled"}:
                raise LongTaskError(
                    "cannot remove a step from a completed or "
                    "cancelled long task", "invalid_state")
            try:
                steps = json.loads(row["steps"])
            except (ValueError, TypeError):
                steps = None
            if not isinstance(steps, list) or not all(
                    isinstance(s, str) for s in steps):
                raise LongTaskError(
                    "long task steps are unreadable", "invalid_state")
            if expected_total_steps is not None \
                    and len(steps) != expected_total_steps:
                raise LongTaskError(
                    "long task changed; step count differs", "conflict")
            if len(steps) <= 1:
                raise LongTaskError(
                    "a long task keeps at least one step",
                    "invalid_state")
            if not int(row["current_step"]) <= step_index < len(steps) \
                    or steps[step_index] != text:
                raise LongTaskError(
                    "long-task step changed after approval",
                    "invalid_state")
            attached = self.db.execute(
                "SELECT 1 FROM long_task_tools "
                "WHERE task_id=? AND step_index=?",
                (task_id, step_index),
            ).fetchone()
            if attached is not None:
                raise LongTaskError(
                    "step carries an attached tool", "invalid_state")
            # Shift later attached tools down with their steps; the
            # descending order avoids primary-key collisions.
            later = self.db.execute(
                "SELECT step_index FROM long_task_tools "
                "WHERE task_id=? AND step_index>? ORDER BY step_index DESC",
                (task_id, step_index),
            ).fetchall()
            for tool_row in later:
                self.db.execute(
                    "UPDATE long_task_tools SET step_index=step_index-1 "
                    "WHERE task_id=? AND step_index=?",
                    (task_id, tool_row["step_index"]),
                )
            self.db.execute(
                "UPDATE long_tasks SET steps=?,updated_at=? "
                "WHERE id=? AND user_id=?",
                (canonical_json(
                    steps[:step_index] + steps[step_index + 1:]),
                 now, task_id, user_id),
            )
            self._audit_locked(
                user_id, "long_task.step_removed",
                {"long_task_id": task_id, "step_index": step_index}, now)
            updated = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, "step_removed",
                self._long_task_snapshot(row),
                self._long_task_snapshot(updated), now,
            )
        return self._long_task_dict(updated)

    def start_long_task(
        self, user_id: str, task_id: str, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        return self._change_long_task_status(
            user_id, task_id, "running", time.time() if now is None else now,
            _manage_transaction=_manage_transaction,
        )

    def pause_long_task(
        self, user_id: str, task_id: str, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        return self._change_long_task_status(
            user_id, task_id, "paused", time.time() if now is None else now,
            _manage_transaction=_manage_transaction,
        )

    def cancel_long_task(
        self, user_id: str, task_id: str, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        return self._change_long_task_status(
            user_id, task_id, "cancelled", time.time() if now is None else now,
            _manage_transaction=_manage_transaction,
        )

    def rename_long_task(
        self, user_id: str, task_id: str, new_title: str,
        now: float | None = None, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor rename
        # inside the approval-consumption transaction, so the card
        # and the rename commit or roll back together. Only a
        # not-completed/cancelled task can be renamed; steps, status
        # and progress stay untouched.
        now = time.time() if now is None else now
        if not isinstance(new_title, str) or not new_title.strip() \
                or len(new_title.strip()) > 200:
            raise LongTaskError("invalid long-task title")
        title = new_title.strip()
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            if row is None:
                raise LongTaskError("long task not found", "not_found")
            if row["status"] in {"completed", "cancelled"}:
                raise LongTaskError(
                    "cannot rename a completed or cancelled long task",
                    "invalid_state")
            if row["title"] == title:
                raise LongTaskError(
                    "long task title is unchanged", "no_change")
            self.db.execute(
                "UPDATE long_tasks SET title=?,updated_at=? "
                "WHERE id=? AND user_id=?",
                (title, now, task_id, user_id),
            )
            self._audit_locked(
                user_id, "long_task.renamed",
                {"long_task_id": task_id}, now)
            updated = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, "renamed",
                self._long_task_snapshot(row),
                self._long_task_snapshot(updated), now,
            )
        return self._long_task_dict(updated)

    def add_long_task_step(
        self, user_id: str, task_id: str, step: str,
        now: float | None = None, *, expected_total_steps: int | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Append one step to a not-completed/cancelled long task.

        _manage_transaction=False lets an approval executor append
        inside the approval-consumption transaction. The 20-step cap
        mirrors creation; expected_total_steps pins the count local
        review saw, so a step added after the card fails closed
        instead of silently appending to a changed plan. Status,
        current_step and attached tools stay untouched; appending
        never starts or runs the new step.
        """
        now = time.time() if now is None else now
        if not isinstance(step, str) or not step.strip() \
                or len(step.strip()) > 200:
            raise LongTaskError("invalid long-task step")
        text = step.strip()
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            if row is None:
                raise LongTaskError("long task not found", "not_found")
            if row["status"] in {"completed", "cancelled"}:
                raise LongTaskError(
                    "cannot add a step to a completed or cancelled "
                    "long task", "invalid_state")
            try:
                steps = json.loads(row["steps"])
            except (ValueError, TypeError):
                steps = None
            if not isinstance(steps, list) or not all(
                    isinstance(s, str) for s in steps):
                raise LongTaskError(
                    "long task steps are unreadable", "invalid_state")
            if expected_total_steps is not None \
                    and len(steps) != expected_total_steps:
                raise LongTaskError(
                    "long task changed; step count differs", "conflict")
            if len(steps) >= 20:
                raise LongTaskError(
                    "long tasks hold at most 20 steps", "invalid_state")
            self.db.execute(
                "UPDATE long_tasks SET steps=?,updated_at=? "
                "WHERE id=? AND user_id=?",
                (canonical_json([*steps, text]), now, task_id, user_id),
            )
            self._audit_locked(
                user_id, "long_task.step_added",
                {"long_task_id": task_id}, now)
            updated = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, "step_added",
                self._long_task_snapshot(row),
                self._long_task_snapshot(updated), now,
            )
        return self._long_task_dict(updated)

    def _long_task_undo_candidate(self, user_id: str, task_id: str):
        """(history_row, before, after) for the latest long-task change.

        Fail-closed shared gate for peek/undo: only the latest row,
        only an undoable action, both snapshots present and valid,
        the task still exists for this user, its current snapshot
        still equals the after snapshot, and the change was not a
        no-op. Returns None when any condition fails. Caller holds
        the lock.
        """
        row = self.db.execute(
            """
            SELECT * FROM long_task_history
            WHERE user_id=? AND long_task_id=? ORDER BY id DESC LIMIT 1
            """,
            (user_id, task_id),
        ).fetchone()
        if row is None or row["action"] not in UNDOABLE_LONG_TASK_ACTIONS:
            return None
        try:
            before = json.loads(row["before_snapshot"]) \
                if row["before_snapshot"] else None
            after = json.loads(row["after_snapshot"]) \
                if row["after_snapshot"] else None
        except (ValueError, TypeError):
            return None
        if not isinstance(before, dict) or not isinstance(after, dict):
            return None
        current_row = self.db.execute(
            "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
            (task_id, user_id),
        ).fetchone()
        if current_row is None:
            return None
        current = self._long_task_snapshot(current_row)
        fields = ("title", "status", "current_step", "total_steps")
        if any(current.get(f) != after.get(f) for f in fields):
            return None
        if all(before.get(f) == after.get(f) for f in fields):
            return None
        title = before.get("title")
        step = before.get("current_step")
        if (
            not isinstance(title, str) or not title.strip()
            or len(title) > 200
            or before.get("status") not in LONG_TASK_STATUSES
            or before.get("status") == "completed"
            or isinstance(step, bool) or not isinstance(step, int)
            or not 0 <= step <= current["total_steps"]
            or before.get("total_steps") != current["total_steps"]
        ):
            return None
        return row, before, after

    def peek_long_task_undo(
        self, user_id: str, task_id: str
    ) -> dict[str, Any] | None:
        """The undoable long-task change, or None (fail closed).

        Same conditions ``undo_long_task`` enforces, checked early
        so local review never makes a dead or destructive card.
        Metadata only: no snapshots leave the store.
        """
        with self.lock:
            candidate = self._long_task_undo_candidate(user_id, task_id)
            if candidate is None:
                return None
            row = candidate[0]
            return {"history_id": int(row["id"]), "action": row["action"],
                    "created_at": row["created_at"]}

    def undo_long_task(
        self, user_id: str, task_id: str, now: float | None = None,
        *, expected_history_id: int | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Undo only the latest rename/status change, pinned by id.

        A newer change after the approval card, a creation,
        deletion, step completion or undo as the latest row, or a
        task whose current snapshot no longer matches the recorded
        after snapshot all fail closed. Steps and attached tools
        are untouched; the reversal is recorded as an "undone"
        history row.
        """
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor undo
        # inside the approval-consumption transaction.
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            candidate = self._long_task_undo_candidate(user_id, task_id)
            if candidate is None:
                raise LongTaskError("no undo is available", "no_undo")
            row, before, _after = candidate
            if expected_history_id is not None \
                    and int(row["id"]) != expected_history_id:
                raise LongTaskError(
                    "long task changed; undo is unavailable", "conflict")
            current_row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            # Before-status is never completed (see candidate gate),
            # so completed_at always clears; started_at is kept as
            # honest provenance that the task did run.
            self.db.execute(
                """
                UPDATE long_tasks SET title=?,status=?,current_step=?,
                    updated_at=?,completed_at=NULL
                WHERE id=? AND user_id=?
                """,
                (
                    before["title"], before["status"],
                    before["current_step"], now, task_id, user_id,
                ),
            )
            restored_row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id),
            ).fetchone()
            self._record_long_task_history(
                user_id, task_id, "undone",
                self._long_task_snapshot(current_row),
                self._long_task_snapshot(restored_row), now,
            )
            self._audit_locked(
                user_id, "long_task.undone",
                {"long_task_id": task_id, "history_id": int(row["id"])},
                now,
            )
            return {"item": self._long_task_dict(restored_row),
                    "undone": True, "action": row["action"]}

    def delete_long_task(self, user_id: str, task_id: str,
                         now: float | None = None,
                         _manage_transaction: bool = True) -> bool:
        # _manage_transaction=False lets an approval executor delete
        # inside the approval transaction so both commit/roll back.
        # Attached tools/effects cascade via foreign keys; the history
        # row (no FK to long_tasks) is kept as the deletion record,
        # mirroring delete_task/delete_goal. Not undoable.
        now = float(time.time() if now is None else now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            before = self.get_long_task(user_id, task_id)
            if before is None:
                return False
            cur = self.db.execute(
                "DELETE FROM long_tasks WHERE id=? AND user_id=?",
                (task_id, user_id))
            if not cur.rowcount:
                return False
            self._record_long_task_history(
                user_id, task_id, "deleted",
                self._long_task_snapshot(before), None, now)
            self._audit_locked(
                user_id, "long_task.deleted", {"task_id": task_id}, now)
            return True

    def recover_interrupted(self, now: float | None = None) -> int:
        """Mark work left running by a previous process as interrupted."""
        now = time.time() if now is None else now
        with self.lock, self.db:
            rows = self.db.execute(
                "SELECT * FROM long_tasks WHERE status='running'"
            ).fetchall()
            for row in rows:
                self.db.execute(
                    "UPDATE long_tasks SET status='interrupted',updated_at=? WHERE id=?",
                    (now, row["id"]),
                )
                self._audit_locked(
                    row["user_id"],
                    "long_task.interrupted",
                    {"long_task_id": row["id"]},
                    now,
                )
                updated = self.db.execute(
                    "SELECT * FROM long_tasks WHERE id=?", (row["id"],)
                ).fetchone()
                self._record_long_task_history(
                    row["user_id"], row["id"], "interrupted",
                    self._long_task_snapshot(row),
                    self._long_task_snapshot(updated), now,
                )
            return len(rows)

    @staticmethod
    def _long_task_tool_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["arguments"] = json.loads(result["arguments"])
        result["result"] = json.loads(result["result"]) if result["result"] else None
        return result

    def list_long_task_tools(self, user_id: str, task_id: str) -> list[dict[str, Any]]:
        with self.lock:
            if self.get_long_task(user_id, task_id) is None:
                raise LongTaskError("long task not found", "not_found")
            rows = self.db.execute(
                "SELECT * FROM long_task_tools WHERE user_id=? AND task_id=? ORDER BY step_index",
                (user_id, task_id),
            ).fetchall()
        return [self._long_task_tool_dict(row) for row in rows]

    def attach_long_task_tool(
        self, user_id: str, task_id: str, step_index: int, tool: str,
        arguments: dict[str, Any], now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Attach a read-only tool to one not-yet-run long-task step.

        ``_manage_transaction=False`` lets an approval executor attach
        inside the approval-consumption transaction, so the card and
        the attachment commit or roll back together; the caller then
        owns commit/rollback and this method never issues either.
        """
        from .tools import LONG_TASK_ATTACH_TOOLS, normalize_tool_call

        now = time.time() if now is None else now
        if isinstance(step_index, bool) or not isinstance(step_index, int):
            raise LongTaskError("invalid long-task step")
        if tool not in LONG_TASK_ATTACH_TOOLS:
            raise LongTaskError("attach_not_allowed", "attach_not_allowed")
        tool, arguments = normalize_tool_call(tool, arguments, now)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
            ).fetchone()
            if row is None:
                raise LongTaskError("long task not found", "not_found")
            steps = json.loads(row["steps"])
            if not 0 <= step_index < len(steps) or row["status"] in {"completed", "cancelled"}:
                raise LongTaskError("invalid long-task step", "invalid_state")
            if step_index < int(row["current_step"]):
                raise LongTaskError("step already ran", "invalid_state")
            if step_index >= int(row["current_step"]):
                effect = self.db.execute(
                    "SELECT 1 FROM long_task_effects WHERE task_id=? AND step_index=?",
                    (task_id, step_index),
                ).fetchone()
                if effect is not None:
                    raise LongTaskError("step already has an effect", "invalid_state")
            existing = self.db.execute(
                "SELECT 1 FROM long_task_tools WHERE task_id=? AND step_index=?",
                (task_id, step_index),
            ).fetchone()
            if existing is not None:
                raise LongTaskError("step already has a tool", "invalid_state")
            self.db.execute(
                """
                INSERT INTO long_task_tools(
                    task_id,user_id,step_index,tool,arguments,status,result,created_at,updated_at
                ) VALUES(?,?,?,?,?,'pending',NULL,?,?)
                """,
                (task_id, user_id, step_index, tool, canonical_json(arguments), now, now),
            )
            self._audit_locked(
                user_id, "long_task.tool_attached",
                {"long_task_id": task_id, "step_index": step_index, "tool": tool}, now,
            )
            attached = self.db.execute(
                "SELECT * FROM long_task_tools WHERE task_id=? AND step_index=?",
                (task_id, step_index),
            ).fetchone()
        return self._long_task_tool_dict(attached)

    def advance_long_task(
        self, user_id: str, task_id: str, now: float | None = None,
        expected_step_index: int | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Claim one local step at most once, even across retries or restarts.

        ``expected_step_index`` pins the exact step an approval card
        approved: if the task already advanced past it, this fails
        closed instead of completing a different step.
        ``_manage_transaction=False`` lets an approval executor advance
        inside the approval-consumption transaction, so the card and
        the step commit or roll back together; the caller then owns
        commit/rollback and this method never issues either.
        """
        now = time.time() if now is None else now
        if expected_step_index is not None and (
                isinstance(expected_step_index, bool)
                or not isinstance(expected_step_index, int)
                or not 0 <= expected_step_index <= 20):
            raise LongTaskError("invalid long-task step")
        with self.lock:
            if _manage_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute(
                    "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
                ).fetchone()
                if row is None:
                    raise LongTaskError("long task not found", "not_found")
                if row["status"] != "running":
                    raise LongTaskError("long task is not running", "invalid_state")
                steps = json.loads(row["steps"])
                index = int(row["current_step"])
                if (expected_step_index is not None
                        and index != expected_step_index):
                    raise LongTaskError(
                        "long-task step changed after approval",
                        "invalid_state")
                if index < 0:
                    raise LongTaskError("invalid long-task progress", "invalid_state")
                if index >= len(steps):
                    self.db.execute(
                        """
                        UPDATE long_tasks SET status='completed',completed_at=?,updated_at=?
                        WHERE id=? AND user_id=?
                        """,
                        (now, now, task_id, user_id),
                    )
                    self._audit_locked(
                        user_id, "long_task.completed", {"long_task_id": task_id}, now
                    )
                    self._record_long_task_history(
                        user_id, task_id, "completed",
                        self._long_task_snapshot(row),
                        self._long_task_snapshot(
                            self.db.execute(
                                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                                (task_id, user_id),
                            ).fetchone()
                        ),
                        now,
                    )
                    if _manage_transaction:
                        self.db.commit()
                    return {
                        "task": self._long_task_dict(
                            self.db.execute(
                                "SELECT * FROM long_tasks WHERE id=? AND user_id=?",
                                (task_id, user_id),
                            ).fetchone()
                        ),
                        "applied": False,
                        "simulation": True,
                        "live": False,
                        "executed": False,
                    }
                tool_row = self.db.execute(
                    "SELECT * FROM long_task_tools WHERE task_id=? AND step_index=?",
                    (task_id, index),
                ).fetchone()
                tool_result: dict[str, Any] | None = None
                if tool_row is not None:
                    from .tools import LONG_TASK_ATTACH_TOOLS, execute_local_tool

                    if tool_row["tool"] not in LONG_TASK_ATTACH_TOOLS:
                        raise LongTaskError("attach_not_allowed", "attach_not_allowed")
                    tool_result = execute_local_tool(
                        self, user_id, tool_row["tool"], json.loads(tool_row["arguments"]), now
                    )
                    encoded = canonical_json(tool_result).encode("utf-8")
                    if len(encoded) > 4000:  # retained-result cap
                        tool_result = {"tool": tool_row["tool"], "truncated": True,
                                       "original_bytes": len(encoded),
                                       "result": None}
                    self.db.execute(
                        """
                        UPDATE long_task_tools SET status='completed',result=?,updated_at=?
                        WHERE task_id=? AND step_index=? AND user_id=?
                        """,
                        (
                            canonical_json(tool_result), now, task_id, index, user_id,
                        ),
                    )
                effect_id = f"{task_id}:{index}"
                cursor = self.db.execute(
                    """
                    INSERT OR IGNORE INTO long_task_effects(task_id,step_index,effect_id,created_at)
                    VALUES(?,?,?,?)
                    """,
                    (task_id, index, effect_id, now),
                )
                applied = cursor.rowcount == 1
                next_index = index + 1
                status = "completed" if next_index >= len(steps) else "running"
                self.db.execute(
                    """
                    UPDATE long_tasks SET current_step=?,status=?,updated_at=?,started_at=?,completed_at=?
                    WHERE id=? AND user_id=?
                    """,
                    (
                        next_index,
                        status,
                        now,
                        row["started_at"] or now,
                        now if status == "completed" else row["completed_at"],
                        task_id,
                        user_id,
                    ),
                )
                self._audit_locked(
                    user_id,
                    "long_task.step_completed" if applied else "long_task.step_recovered",
                    {"long_task_id": task_id, "step_index": index, "effect_id": effect_id},
                    now,
                )
                updated = self.db.execute(
                    "SELECT * FROM long_tasks WHERE id=? AND user_id=?", (task_id, user_id)
                ).fetchone()
                self._record_long_task_history(
                    user_id, task_id,
                    "completed" if status == "completed" else "step_completed",
                    self._long_task_snapshot(row),
                    self._long_task_snapshot(updated), now,
                )
                if _manage_transaction:
                    self.db.commit()
                return {
                    "task": self._long_task_dict(updated),
                    "applied": applied,
                    "step_index": index,
                    "step_title": steps[index],
                    "tool": tool_row["tool"] if tool_row is not None else None,
                    "tool_result": tool_result,
                    "simulation": tool_row is None,
                    "live": False,
                    "external_action": False,
                    "executed": tool_row is not None,
                }
            except Exception:
                if _manage_transaction:
                    self.db.rollback()
                raise

    # ---- approvals and tamper-evident audit --------------------------------
    @staticmethod
    def _approval_fingerprint(user_id, action, expires_at, payload):
        return "v2:" + sha256(canonical_json({
            "v": 2, "user_id": user_id, "action": action,
            "expires_at": float(expires_at), "payload": payload}))

    @staticmethod
    def build_approval_preview(action, payload, review=None):
        tool = payload.get("tool") if isinstance(payload, dict) else None
        arguments = payload.get("arguments") if isinstance(payload, dict) else None
        if not isinstance(arguments, dict):
            arguments = payload if isinstance(payload, dict) else {}
        label = next((str(arguments[k]) for k in
                      ("title", "name", "key", "memory_key", "id", "task_id", "goal_id")
                      if arguments.get(k) not in (None, "")), str(tool or action))
        return {
            "title": str(tool or action), "tool": tool, "action": action,
            "target": {"kind": str(tool or action), "label": label[:200]},
            "arguments": [{"key": str(k), "label": str(k),
                           "value": v if isinstance(v, (str, int, float, bool)) or v is None
                           else canonical_json(v)} for k, v in arguments.items()],
            "review_outcome": review or {"decision": "needs_approval", "findings": [], "veto": False},
            "effect": "لن يُنفذ أي تغيير قبل موافقتك الصريحة على هذه البطاقة.",
        }

    def create_approval(
        self, user_id: str, action: str, payload: dict[str, Any],
        now: float | None = None, preview: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time() if now is None else now
        expires_at = now + APPROVAL_TTL
        payload_text = canonical_json(payload)
        payload_hash = self._approval_fingerprint(user_id, action, expires_at, payload)
        dedupe_key = sha256(canonical_json(
            {"user_id": user_id, "action": action, "payload": payload}))
        preview_text = canonical_json(preview or self.build_approval_preview(action, payload))
        with self.lock:
            own_txn = not self.db.in_transaction
            if own_txn:
                self.db.execute("BEGIN IMMEDIATE")
            try:
                existing = self.db.execute(
                    "SELECT * FROM approvals WHERE user_id=? AND dedupe_key=? "
                    "AND status IN ('pending','approved') AND expires_at>?",
                    (user_id, dedupe_key, now)).fetchone()
                if existing is not None:
                    self._audit_locked(user_id, "approval.deduped",
                                       {"approval_id": existing["id"]}, now)
                    if own_txn:
                        self.db.commit()
                    result = self._approval_dict(existing, now)
                    result.update({"created": False, "deduped": True})
                    return result
                approval_id = _new_id()
                self.db.execute(
                    "INSERT INTO approvals(id,user_id,action,payload,payload_hash,"
                    "expires_at,status,created_at,preview_json,dedupe_key) "
                    "VALUES(?,?,?,?,?,?, 'pending',?,?,?)",
                    (approval_id, user_id, action, payload_text, payload_hash,
                     expires_at, now, preview_text, dedupe_key))
                self._audit_locked(user_id, "approval.created",
                                   {"approval_id": approval_id}, now)
                row = self.db.execute(
                    "SELECT * FROM approvals WHERE id=? AND user_id=?",
                    (approval_id, user_id)).fetchone()
                if own_txn:
                    self.db.commit()
            except sqlite3.IntegrityError:
                if own_txn:
                    self.db.rollback()
                row = self.db.execute(
                    "SELECT * FROM approvals WHERE user_id=? AND dedupe_key=? "
                    "AND status IN ('pending','approved') AND expires_at>?",
                    (user_id, dedupe_key, now)).fetchone()
                if row is None:
                    raise
                result = self._approval_dict(row, now)
                result.update({"created": False, "deduped": True})
                return result
            except Exception:
                if own_txn and self.db.in_transaction:
                    self.db.rollback()
                raise
        result = self._approval_dict(row, now)
        result.update({"created": True, "deduped": False})
        return result

    @staticmethod
    def _approval_dict(row: sqlite3.Row, now: float | None = None) -> dict[str, Any]:
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        preview_json = result.pop("preview_json", None)
        result.pop("dedupe_key", None)
        try:
            result["preview"] = json.loads(preview_json) if preview_json else None
        except (TypeError, ValueError):
            result["preview"] = None
        now = time.time() if now is None else now
        result["effective_status"] = (
            "expired" if result["status"] in {"pending", "approved"}
            and result["expires_at"] <= now else result["status"])
        result["expires_in_seconds"] = max(0, int(result["expires_at"] - now))
        return result

    def get_approval(self, user_id: str, approval_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
            ).fetchone()
        return self._approval_dict(row) if row else None

    def list_approvals(self, user_id: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM approvals WHERE user_id=? ORDER BY created_at DESC", (user_id,)
            ).fetchall()
        return [self._approval_dict(row) for row in rows]

    def approve(self, user_id: str, approval_id: str, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
            ).fetchone()
            if row is None:
                raise ApprovalError("approval not found", "not_found")
            if row["status"] != "pending":
                raise ApprovalError("approval is not pending", "invalid_state")
            if row["expires_at"] <= now:
                raise ApprovalError("approval expired", "expired")
            updated_cur = self.db.execute(
                "UPDATE approvals SET status='approved' WHERE id=? AND user_id=? "
                "AND status='pending' AND expires_at>?", (approval_id, user_id, now))
            if updated_cur.rowcount != 1:
                raise ApprovalError("approval changed; refresh and retry", "invalid_state")
            self._audit_locked(user_id, "approval.approved", {"approval_id": approval_id}, now)
            updated = self.db.execute(
                "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
            ).fetchone()
        return self._approval_dict(updated)

    def reject_approval(
        self, user_id: str, approval_id: str, now: float | None = None,
        *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Reject one owned pending/approved approval; it never executes.

        The owner declining a card is a first-class outcome, not just
        expiry: status becomes 'rejected', an audit event records it,
        and approve/execute afterwards fail closed on the status. An
        approved-but-not-yet-executed card is rejectable too, so an
        approval given by mistake (or left live by a failed execution,
        which rolls back to 'approved') can still be cancelled before
        anyone executes it.
        _manage_transaction=False lets an approval executor reject a
        different card inside its own approval transaction.
        """
        now = time.time() if now is None else now
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
            ).fetchone()
            if row is None:
                raise ApprovalError("approval not found", "not_found")
            if row["status"] not in {"pending", "approved"}:
                raise ApprovalError(
                    "approval is not pending or approved", "invalid_state")
            rejected_cur = self.db.execute(
                "UPDATE approvals SET status='rejected' WHERE id=? AND user_id=? "
                "AND status IN ('pending','approved')",
                (approval_id, user_id),
            )
            if rejected_cur.rowcount != 1:
                raise ApprovalError("approval changed; refresh and retry", "invalid_state")
            self._audit_locked(user_id, "approval.rejected", {"approval_id": approval_id}, now)
            updated = self.db.execute(
                "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
            ).fetchone()
        return self._approval_dict(updated)

    def execute_approval(
        self, user_id: str, approval_id: str, payload: dict[str, Any], now: float | None = None,
        executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Consume an exact approval, optionally running an allowlisted local executor.

        Existing non-tool cards remain explicit simulations. Tool cards require the
        caller to supply the local tool runner; an optional simulation callback may
        produce synthetic data for non-tool cards. Callbacks execute inside this
        transaction so a failed write does not consume the approval.
        """
        now = time.time() if now is None else now
        payload_hash = sha256(canonical_json(payload))
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute(
                    "SELECT * FROM approvals WHERE id=? AND user_id=?", (approval_id, user_id)
                ).fetchone()
                if row is None:
                    self.db.rollback()
                    raise ApprovalError("approval not found", "not_found")
                if row["status"] != "approved":
                    self.db.rollback()
                    raise ApprovalError("approval is not approved", "invalid_state")
                if row["expires_at"] <= now:
                    self.db.execute(
                        "UPDATE approvals SET status='expired' WHERE id=? AND user_id=?",
                        (approval_id, user_id),
                    )
                    self._audit_locked(
                        user_id, "approval.blocked", {"approval_id": approval_id, "reason": "expired"}, now
                    )
                    self.db.commit()
                    raise ApprovalError("approval expired", "expired")
                expected_hash = (
                    self._approval_fingerprint(user_id, row["action"], row["expires_at"], payload)
                    if str(row["payload_hash"]).startswith("v2:") else payload_hash)
                if not hmac.compare_digest(row["payload_hash"], expected_hash):
                    self.db.execute(
                        "UPDATE approvals SET status='invalidated' WHERE id=? AND user_id=?",
                        (approval_id, user_id),
                    )
                    self._audit_locked(
                        user_id,
                        "approval.blocked",
                        {"approval_id": approval_id, "reason": "payload_changed"},
                        now,
                    )
                    self.db.commit()
                    raise ApprovalError("payload changed; request a fresh approval", "payload_changed")

                is_tool = row["action"].startswith("local_tool:")
                result: dict[str, Any] | None = None
                if is_tool and executor is None:
                    # F2: wrong endpoint (generic execute) refuses cleanly;
                    # the approved tool card is not invalidated/burned.
                    self.db.rollback()
                    raise ApprovalError(
                        "tool approval requires the tool execute route",
                        "invalid_state",
                    )
                if is_tool:
                    tool = row["action"][len("local_tool:"):]
                    if (
                        executor is None
                        or not isinstance(payload, dict)
                        or set(payload) != {"tool", "arguments"}
                        or payload.get("tool") != tool
                    ):
                        self.db.execute(
                            "UPDATE approvals SET status='invalidated' WHERE id=? AND user_id=?",
                            (approval_id, user_id),
                        )
                        self._audit_locked(
                            user_id, "approval.blocked",
                            {"approval_id": approval_id, "reason": "invalid_tool_payload"}, now,
                        )
                        self.db.commit()
                        raise ApprovalError(
                            "tool approval requires the exact local tool payload", "invalid_tool_payload"
                        )
                    # The executor uses _manage_transaction=False for local writes.
                    # Any exception rolls back both the mutation and approval use.
                    result = executor(row["action"], payload)
                elif executor is not None and row["action"].startswith("integration_factory:"):
                    # Only the factory's synthetic fixture callback is eligible
                    # for non-tool cards. Ordinary simulation cards remain inert.
                    result = executor(row["action"], payload)
                consumed = self.db.execute(
                    "UPDATE approvals SET status='used',used_at=? "
                    "WHERE id=? AND user_id=? AND status='approved'",
                    (now, approval_id, user_id),
                )
                if consumed.rowcount != 1:
                    raise ApprovalError(
                        "approval changed during execution", "invalid_state")
                self._audit_locked(
                    user_id,
                    "approval.executed_local" if is_tool else "approval.executed_simulation",
                    {
                        "approval_id": approval_id, "payload_hash": payload_hash,
                        **({"tool": row["action"][len("local_tool:"):]} if is_tool else {}),
                    },
                    now,
                )
                self.db.commit()
                return {
                    "id": approval_id,
                    "action": row["action"],
                    "status": "used",
                    "simulation": not is_tool,
                    "executed": is_tool,
                    "external_action": False,
                    "result": result,
                }
            except ApprovalError:
                if self.db.in_transaction:
                    self.db.rollback()
                raise
            except Exception:
                self.db.rollback()
                raise

    def _audit_locked(self, user_id: str, event: str, data: dict[str, Any], now: float) -> None:
        if not self.db.in_transaction:
            raise StoreError("audit append outside transaction")
        validate_audit_payload(event, data)
        # SQLite REAL returns floats; normalize before hashing so verification is
        # stable across save/reload and across integer-valued test clocks.
        now = float(now)
        previous = self.db.execute(
            "SELECT hash FROM audit WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,)
        ).fetchone()
        prev_hash = previous["hash"] if previous else "0" * 64
        data_text = canonical_json(data)
        material = canonical_json(
            {
                "user_id": user_id,
                "event": event,
                "data": data,
                "prev_hash": prev_hash,
                "created_at": now,
            }
        )
        event_hash = sha256(material)
        self.db.execute(
            """
            INSERT INTO audit(user_id,event,data,prev_hash,hash,created_at)
            VALUES(?,?,?,?,?,?)
            """,
            (user_id, event, data_text, prev_hash, event_hash, now),
        )

    def get_model_privacy_prefs(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT opt_in,disclosure_version,sensitive_mode,"
                "allow_fallback_resend,opted_at FROM model_privacy_prefs "
                "WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            return {"opt_in": False, "disclosure_version": 0,
                    "sensitive_mode": "block", "allow_fallback_resend": True,
                    "opted_at": None}
        return {"opt_in": bool(row[0]), "disclosure_version": int(row[1]),
                "sensitive_mode": str(row[2]),
                "allow_fallback_resend": bool(row[3]), "opted_at": row[4]}

    def set_model_privacy_prefs(self, user_id: str, *, opt_in: bool,
                                disclosure_version: int, sensitive_mode: str,
                                allow_fallback_resend: bool,
                                now: float) -> None:
        if sensitive_mode not in ("block", "redact", "ask"):
            raise StoreError("invalid sensitive_mode")
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO model_privacy_prefs(user_id,opt_in,"
                "disclosure_version,sensitive_mode,allow_fallback_resend,"
                "opted_at) VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO "
                "UPDATE SET opt_in=excluded.opt_in,"
                "disclosure_version=excluded.disclosure_version,"
                "sensitive_mode=excluded.sensitive_mode,"
                "allow_fallback_resend=excluded.allow_fallback_resend,"
                "opted_at=excluded.opted_at",
                (user_id, int(opt_in), int(disclosure_version), sensitive_mode,
                 int(allow_fallback_resend), now if opt_in else None))

    def get_provider_cooldown(self, provider: str) -> float:
        with self.lock:
            row = self.db.execute(
                "SELECT until_epoch FROM provider_cooldown WHERE provider=?",
                (provider,)).fetchone()
        return float(row[0]) if row else 0.0

    def set_provider_cooldown(self, provider: str, until_epoch: float,
                              now: float) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO provider_cooldown(provider,until_epoch,updated_at) "
                "VALUES(?,?,?) ON CONFLICT(provider) DO UPDATE SET "
                "until_epoch=MAX(until_epoch,excluded.until_epoch),"
                "updated_at=excluded.updated_at",
                (provider, float(until_epoch), float(now)))

    def record_event(self, user_id: str, event: str, data: dict[str, Any], now: float | None = None) -> None:
        """Append metadata-only audit evidence without exposing user content."""
        now = time.time() if now is None else now
        with self.lock, self._tx():
            self._audit_locked(user_id, event, data, now)

    def list_audit(self, user_id: str, cursor: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM audit WHERE user_id=? AND id>? ORDER BY id LIMIT ?",
                (user_id, int(cursor), limit),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                parsed = json.loads(item["data"])
            except (TypeError, ValueError):
                parsed = None
            # F4: malformed/tampered rows surface as a marker, never 500
            # and never the raw cell contents.
            item["data"] = parsed if isinstance(parsed, dict) else {"malformed": True}
            result.append(item)
        return result

    def verify_audit_status(self, user_id: str) -> str:
        """empty|unanchored|broken_link|broken_hash; never call empty verified.

        Tail truncation/rewrite need the external HMAC anchor (separate
        decision); without it a sound chain is honestly ``unanchored``.
        """
        previous = "0" * 64
        seen = False
        with self.lock:
            cur = self.db.execute(
                "SELECT * FROM audit WHERE user_id=? ORDER BY id", (user_id,)
            )
            while True:
                rows = cur.fetchmany(500)
                if not rows:
                    break
                for row in rows:
                    seen = True
                    if row["prev_hash"] != previous:
                        return "broken_link"
                    try:
                        data = json.loads(row["data"])
                    except (TypeError, ValueError):
                        return "broken_hash"
                    if not isinstance(data, dict):
                        return "broken_hash"
                    material = canonical_json({
                        "user_id": row["user_id"], "event": row["event"],
                        "data": data,
                        "prev_hash": row["prev_hash"],
                        "created_at": row["created_at"],
                    })
                    if not hmac.compare_digest(row["hash"], sha256(material)):
                        return "broken_hash"
                    previous = row["hash"]
        return "unanchored" if seen else "empty"

    def verify_audit(self, user_id: str) -> bool:
        return self.verify_audit_status(user_id) == "unanchored"

    # ---- personal goals -----------------------------------------------------
    @staticmethod
    def _goal_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "description": row["description"],
            "target_at": row["target_at"],
            "status": row["status"],
            "progress": row["progress"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    @classmethod
    def _goal_values(
        cls, title: Any, description: Any, target_at: Any, status: Any,
        progress: Any, completed_at: Any,
    ) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 500:
            raise GoalError("invalid goal title")
        if not isinstance(description, str) or len(description) > 5000:
            raise GoalError("invalid goal description")
        if target_at is not None and (
            isinstance(target_at, bool) or not isinstance(target_at, (int, float))
            or not math.isfinite(target_at)
        ):
            raise GoalError("invalid goal target")
        if status not in GOAL_STATUSES:
            raise GoalError("invalid goal status")
        if isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 100:
            raise GoalError("invalid goal progress")
        if completed_at is not None and (
            isinstance(completed_at, bool) or not isinstance(completed_at, (int, float))
            or not math.isfinite(completed_at)
        ):
            raise GoalError("invalid goal completion time")
        if status == "completed" and (progress != 100 or completed_at is None):
            raise GoalError("completed goals need 100 percent and a completion time")
        if status == "active" and completed_at is not None:
            raise GoalError("active goals cannot have a completion time")
        return {
            "title": title.strip(), "description": description,
            "target_at": float(target_at) if target_at is not None else None,
            "status": status, "progress": progress,
            "completed_at": float(completed_at) if completed_at is not None else None,
        }

    def create_goal(
        self, user_id: str, title: str, description: str = "",
        target_at: float | None = None, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = time.time() if now is None else now
        values = self._goal_values(title, description, target_at, "active", 0, None)
        goal_id = _new_id()
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            goal_count = self.db.execute(
                "SELECT COUNT(*) FROM goals WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if goal_count >= MAX_GOALS_PER_USER:
                raise GoalError("goal storage limit reached", "storage_limit")
            self.db.execute(
                """
                INSERT INTO goals(
                    id,user_id,title,description,target_at,status,progress,created_at,updated_at,completed_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    goal_id, user_id, values["title"], values["description"], values["target_at"],
                    values["status"], values["progress"], now, now, None,
                ),
            )
            self._audit_locked(user_id, "goal.created", {"goal_id": goal_id}, now)
            row = self.db.execute(
                "SELECT * FROM goals WHERE id=? AND user_id=?", (goal_id, user_id)
            ).fetchone()
            self._record_goal_history(
                user_id, goal_id, "created", None, self._goal_dict(row), now
            )
        return self._goal_dict(row) or {}

    def get_goal(self, user_id: str, goal_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM goals WHERE id=? AND user_id=?", (goal_id, user_id)
            ).fetchone()
        return self._goal_dict(row)

    def list_goals(self, user_id: str, status: str | None = None) -> list[dict[str, Any]]:
        if status is not None and status not in GOAL_STATUSES:
            raise GoalError("invalid goal status")
        with self.lock:
            if status is None:
                rows = self.db.execute(
                    "SELECT * FROM goals WHERE user_id=? ORDER BY updated_at DESC,created_at",
                    (user_id,),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM goals WHERE user_id=? AND status=? ORDER BY updated_at DESC,created_at",
                    (user_id, status),
                ).fetchall()
        return [self._goal_dict(row) or {} for row in rows]

    def update_goal(
        self, user_id: str, goal_id: str, changes: dict[str, Any], now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = time.time() if now is None else now
        current = self.get_goal(user_id, goal_id)
        if current is None:
            raise GoalError("goal not found", "not_found")
        allowed = {"title", "description", "target_at", "status", "progress"}
        if not isinstance(changes, dict) or not changes or any(key not in allowed for key in changes):
            raise GoalError("no valid goal changes")
        if "progress" in changes and (
            isinstance(changes["progress"], bool)
            or not isinstance(changes["progress"], int)
            or not 0 <= changes["progress"] <= 100
        ):
            raise GoalError("invalid goal progress")
        title = changes.get("title", current["title"])
        description = changes.get("description", current["description"])
        target_at = changes.get("target_at", current["target_at"])
        status = changes.get("status", current["status"])
        progress = changes.get("progress", current["progress"])
        completed_at = current["completed_at"]
        if status == "completed":
            if current["status"] != "completed" or completed_at is None:
                completed_at = now
            progress = 100
        elif status == "active":
            completed_at = None
        values = self._goal_values(title, description, target_at, status, progress, completed_at)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            self.db.execute(
                """
                UPDATE goals SET title=?,description=?,target_at=?,status=?,progress=?,
                    updated_at=?,completed_at=? WHERE id=? AND user_id=?
                """,
                (
                    values["title"], values["description"], values["target_at"], values["status"],
                    values["progress"], now, values["completed_at"], goal_id, user_id,
                ),
            )
            event = "goal.completed" if status == "completed" and current["status"] != "completed" else "goal.updated"
            self._audit_locked(user_id, event, {"goal_id": goal_id, "status": status}, now)
            row = self.db.execute(
                "SELECT * FROM goals WHERE id=? AND user_id=?", (goal_id, user_id)
            ).fetchone()
            if status == "completed" and current["status"] != "completed":
                action = "completed"
            elif status == "archived" and current["status"] != "archived":
                action = "archived"
            elif status == "active" and current["status"] != "active":
                action = "reopened"
            else:
                action = "updated"
            self._record_goal_history(
                user_id, goal_id, action, current, self._goal_dict(row), now
            )
        return self._goal_dict(row) or {}

    def complete_goal(
        self, user_id: str, goal_id: str, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        return self.update_goal(
            user_id, goal_id, {"status": "completed"}, now, _manage_transaction
        )

    def delete_goal(self, user_id: str, goal_id: str, now: float | None = None,
                    _manage_transaction: bool = True) -> bool:
        # _manage_transaction=False lets an approval executor delete
        # inside the approval transaction so both commit/roll back.
        now = time.time() if now is None else now
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            before = self.get_goal(user_id, goal_id)
            cur = self.db.execute("DELETE FROM goals WHERE id=? AND user_id=?", (goal_id, user_id))
            if cur.rowcount:
                self._audit_locked(user_id, "goal.deleted", {"goal_id": goal_id}, now)
                self._record_goal_history(
                    user_id, goal_id, "deleted", before, None, now
                )
            return bool(cur.rowcount)

    # ---- scheduled local personal briefs -----------------------------------
    @staticmethod
    def _brief_schedule_dict(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {
                "enabled": False, "interval_minutes": DEFAULT_BRIEF_INTERVAL,
                "next_at": None, "updated_at": None,
            }
        return {
            "enabled": bool(row["enabled"]), "interval_minutes": row["interval_minutes"],
            "next_at": row["next_at"], "updated_at": row["updated_at"],
        }

    def get_brief_schedule(self, user_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM brief_schedules WHERE user_id=?", (user_id,)
            ).fetchone()
        return self._brief_schedule_dict(row)

    def set_brief_schedule(
        self, user_id: str, enabled: bool, interval_minutes: int = DEFAULT_BRIEF_INTERVAL,
        next_at: float | None = None, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor change the
        # schedule inside the approval-consumption transaction, so the
        # card and the change commit or roll back together.
        now = float(time.time() if now is None else now)
        if not isinstance(enabled, bool) or isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int) or not 1 <= interval_minutes <= MAX_REPEAT_MINUTES:
            raise StoreError("invalid brief schedule")
        with self.lock:
            existing = self.db.execute(
                "SELECT * FROM brief_schedules WHERE user_id=?", (user_id,)
            ).fetchone()
        if next_at is None:
            next_at = existing["next_at"] if existing is not None else now
        if isinstance(next_at, bool) or not isinstance(next_at, (int, float)) or not math.isfinite(next_at):
            raise StoreError("invalid brief schedule time")
        next_at = float(next_at)
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            self.db.execute(
                """
                INSERT INTO brief_schedules(user_id,enabled,interval_minutes,next_at,updated_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,
                    interval_minutes=excluded.interval_minutes,next_at=excluded.next_at,
                    updated_at=excluded.updated_at
                """,
                (user_id, int(enabled), interval_minutes, next_at, now),
            )
            self._audit_locked(
                user_id, "brief.schedule_updated",
                {"enabled": enabled, "interval_minutes": interval_minutes}, now,
            )
            row = self.db.execute(
                "SELECT * FROM brief_schedules WHERE user_id=?", (user_id,)
            ).fetchone()
        return self._brief_schedule_dict(row)

    @staticmethod
    def _brief_outbox_dict(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    def list_brief_outbox(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise StoreError("invalid brief outbox limit")
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM brief_outbox WHERE user_id=?
                ORDER BY due_at DESC,created_at DESC LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [self._brief_outbox_dict(row) for row in rows]

    def count_brief_outbox(self, user_id: str) -> int:
        with self.lock:
            return int(self.db.execute(
                "SELECT COUNT(*) FROM brief_outbox WHERE user_id=?",
                (user_id,),
            ).fetchone()[0])

    def clear_brief_outbox(
        self, user_id: str, now: float | None = None, *,
        expected_count: int | None = None,
        _manage_transaction: bool = True,
    ) -> int:
        # Owner-scoped ledger clear. When expected_count is pinned by
        # local review, a ledger that changed since the approval card
        # (a brief arrived or was already cleared) fails closed
        # instead of deleting rows the user never saw counted.
        # _manage_transaction=False lets an approval executor clear
        # inside the approval transaction so both commit/roll back.
        if expected_count is not None and (
                isinstance(expected_count, bool)
                or not isinstance(expected_count, int)
                or expected_count < 1):
            raise StoreError("invalid brief outbox expected count")
        now = time.time() if now is None else now
        transaction = self._tx(_manage_transaction)
        with self.lock, transaction:
            if expected_count is not None:
                current = int(self.db.execute(
                    "SELECT COUNT(*) FROM brief_outbox WHERE user_id=?",
                    (user_id,),
                ).fetchone()[0])
                if current != expected_count:
                    raise StoreError(
                        "brief outbox changed since approval")
            count = self.db.execute(
                "DELETE FROM brief_outbox WHERE user_id=?", (user_id,)
            ).rowcount
            self._audit_locked(user_id, "brief.outbox_cleared", {"cleared": count}, now)
            return count

    def claim_due_briefs(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        """Claim due local briefs once and return fresh read-only snapshots.

        The outbox is a delivery ledger, not a content archive. Missed schedule
        intervals coalesce into one current brief; quiet hours defer the slot.
        The brief type controls also apply here, mirroring task reminders: a
        digest delay holds a due slot in the outbox until ``due_at`` plus the
        delay, and a frequency cap holds further slots until the oldest claim
        inside the window ages out. Deferred slots stay pending, never drop.

        Ready pending work is drained before any new slot is allocated, so a
        full ledger can never block claims that are already deliverable. While
        a pending slot is deferred, later due slots coalesce into the earliest
        pending row instead of allocating a row per interval: the brief is a
        fresh snapshot at claim time, so no content is lost, the digest clock
        stays anchored at the first slot (no starvation under a long delay),
        and the ledger stays bounded. Only when no pending row remains and the
        ledger is full is the oldest claimed row pruned, and never one still
        inside the frequency window; if every claimed row is inside the
        window the due slot is retained in the schedule itself and reported
        deferred until the oldest claim ages out.
        """
        from .personal import build_local_brief

        now = float(time.time() if now is None else now)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                schedule = self.db.execute(
                    "SELECT * FROM brief_schedules WHERE user_id=?", (user_id,)
                ).fetchone()
                if schedule is None or not schedule["enabled"]:
                    self.db.commit()
                    return {
                        "items": [], "deferred": [], "next_at": None,
                        "quiet_hours": False, "delivery": "local_outbox",
                        "external_delivery": False, "live": False,
                    }
                pending = self.db.execute(
                    """
                    SELECT * FROM brief_outbox WHERE user_id=? AND status='pending'
                    ORDER BY due_at,created_at LIMIT 20
                    """,
                    (user_id,),
                ).fetchall()
                if not self.notification_type_enabled(user_id, "brief"):
                    self.db.commit()
                    return {
                        "items": [],
                        "deferred": [{
                            "kind": "brief", "deliver_at": None, "reason": "type_disabled",
                        }],
                        "next_at": schedule["next_at"], "quiet_hours": False,
                        "delivery": "local_outbox", "external_delivery": False, "live": False,
                    }
                quiet = self.notification_quiet_status(user_id, now)
                if quiet["quiet"] and (schedule["next_at"] <= now or pending):
                    deferred_at = float(quiet["deliver_at"])
                    if schedule["next_at"] <= now:
                        self.db.execute(
                            "UPDATE brief_schedules SET next_at=?,updated_at=? WHERE user_id=?",
                            (deferred_at, now, user_id),
                        )
                        self._audit_locked(
                            user_id, "brief.deferred",
                            {"reason": "quiet_hours", "deliver_at": deferred_at}, now,
                        )
                    self.db.commit()
                    return {
                        "items": [], "deferred": [{
                            "kind": "brief", "deliver_at": deferred_at,
                            "reason": "quiet_hours",
                        }],
                        "next_at": deferred_at if schedule["next_at"] <= now else schedule["next_at"],
                        "quiet_hours": True, "delivery": "local_outbox",
                        "external_delivery": False, "live": False,
                    }

                control = self.get_notification_type_preference(user_id, "brief")
                digest_after = int(control["digest_after_minutes"])
                frequency_cap = int(control["frequency_cap"])
                window_minutes = int(control["window_minutes"])
                claimed_times: list[float] = []
                if frequency_cap > 0:
                    claimed_times = [
                        float(entry["claimed_at"])
                        for entry in self.db.execute(
                            """
                            SELECT claimed_at FROM brief_outbox
                            WHERE user_id=? AND status='claimed' AND claimed_at>?
                            ORDER BY claimed_at
                            """,
                            (user_id, now - window_minutes * 60),
                        ).fetchall()
                    ]
                items: list[dict[str, Any]] = []
                deferred: list[dict[str, Any]] = []

                def cap_deliver_at() -> float:
                    # claimed_times is ascending. When the cap was lowered
                    # below the in-window count, delivery is allowed only
                    # once enough claims age out for the count to fall
                    # below the cap: that is the expiry of the claim at
                    # index len-cap, not the oldest claim. With fewer
                    # claims than the cap (retained-slot allocation), the
                    # oldest expiry governs.
                    if frequency_cap > 0 and len(claimed_times) >= frequency_cap:
                        pivot = claimed_times[len(claimed_times) - frequency_cap]
                    else:
                        pivot = min(claimed_times)
                    return pivot + window_minutes * 60

                def drain(rows: list[Any]) -> None:
                    for row in rows:
                        digest_at = float(row["due_at"]) + digest_after * 60
                        if digest_after > 0 and now < digest_at:
                            deferred.append({
                                "kind": "brief", "id": row["id"], "due_at": row["due_at"],
                                "deliver_at": digest_at, "reason": "digest",
                            })
                            continue
                        if frequency_cap > 0 and len(claimed_times) >= frequency_cap:
                            deferred.append({
                                "kind": "brief", "id": row["id"], "due_at": row["due_at"],
                                "deliver_at": cap_deliver_at(),
                                "reason": "frequency_cap",
                            })
                            continue
                        brief = build_local_brief(self, user_id, now)
                        if len(canonical_json(brief).encode("utf-8")) > MAX_TOOL_RESULT_BYTES:
                            raise StoreError("local brief exceeds the safety bound")
                        claimed = self.db.execute(
                            """
                            UPDATE brief_outbox SET status='claimed',claimed_at=?
                            WHERE id=? AND user_id=? AND status='pending'
                            """,
                            (now, row["id"], user_id),
                        )
                        if claimed.rowcount != 1:
                            continue
                        self._audit_locked(
                            user_id, "brief.claimed",
                            {"outbox_id": row["id"], "due_at": row["due_at"]}, now,
                        )
                        claimed_times.append(now)
                        items.append({
                            "id": row["id"], "due_at": row["due_at"],
                            "claimed_at": now, "brief": brief,
                        })

                # Drain ready pending work before allocating a new slot, so a
                # full ledger never leaves deliverable briefs stuck behind an
                # allocation failure.
                drain(pending)

                if schedule["next_at"] <= now:
                    due_at = float(schedule["next_at"])
                    existing = self.db.execute(
                        "SELECT id FROM brief_outbox WHERE user_id=? AND due_at=?",
                        (user_id, due_at),
                    ).fetchone()
                    retained = False
                    if existing is None:
                        earliest_pending = self.db.execute(
                            """
                            SELECT * FROM brief_outbox
                            WHERE user_id=? AND status='pending'
                            ORDER BY due_at,created_at LIMIT 1
                            """,
                            (user_id,),
                        ).fetchone()
                        if earliest_pending is not None:
                            # A deferred slot already represents this brief;
                            # coalesce into it rather than filling the ledger
                            # with one row per interval during a long delay.
                            self._audit_locked(
                                user_id, "brief.coalesced",
                                {
                                    "outbox_id": earliest_pending["id"],
                                    "due_at": due_at,
                                },
                                now,
                            )
                            if all(
                                entry.get("id") != earliest_pending["id"]
                                for entry in deferred
                            ):
                                digest_at = (
                                    float(earliest_pending["due_at"])
                                    + digest_after * 60
                                )
                                if digest_after > 0 and now < digest_at:
                                    deferred.append({
                                        "kind": "brief",
                                        "id": earliest_pending["id"],
                                        "due_at": earliest_pending["due_at"],
                                        "deliver_at": digest_at,
                                        "reason": "digest",
                                    })
                                elif (
                                    frequency_cap > 0
                                    and len(claimed_times) >= frequency_cap
                                ):
                                    deferred.append({
                                        "kind": "brief",
                                        "id": earliest_pending["id"],
                                        "due_at": earliest_pending["due_at"],
                                        "deliver_at": cap_deliver_at(),
                                        "reason": "frequency_cap",
                                    })
                        else:
                            count = self.db.execute(
                                "SELECT count(*) AS count FROM brief_outbox WHERE user_id=?",
                                (user_id,),
                            ).fetchone()["count"]
                            if count >= MAX_BRIEF_OUTBOX:
                                # Retention: prune only the oldest claimed
                                # row, and never one still inside the
                                # frequency window, so the cap stays honest.
                                prunable = self.db.execute(
                                    """
                                    SELECT id FROM brief_outbox
                                    WHERE user_id=? AND status='claimed'
                                        AND (?=0 OR claimed_at<=?)
                                    ORDER BY claimed_at,created_at LIMIT 1
                                    """,
                                    (
                                        user_id, frequency_cap,
                                        now - window_minutes * 60,
                                    ),
                                ).fetchone()
                                if prunable is None:
                                    # Every ledger row is a claim inside the
                                    # window. Retain the due slot in the
                                    # schedule (do not advance it) and report
                                    # it deferred; nothing is dropped.
                                    retained = True
                                    deferred.append({
                                        "kind": "brief", "due_at": due_at,
                                        "deliver_at": cap_deliver_at(),
                                        "reason": "frequency_cap",
                                    })
                                else:
                                    self.db.execute(
                                        "DELETE FROM brief_outbox WHERE id=? AND user_id=?",
                                        (prunable["id"], user_id),
                                    )
                                    self._audit_locked(
                                        user_id, "brief.outbox_pruned",
                                        {"pruned": 1}, now,
                                    )
                            if not retained:
                                outbox_id = _new_id()
                                self.db.execute(
                                    """
                                    INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
                                    VALUES(?,? ,?,'pending',?,NULL)
                                    """,
                                    (outbox_id, user_id, due_at, now),
                                )
                                self._audit_locked(
                                    user_id, "brief.scheduled",
                                    {"outbox_id": outbox_id, "due_at": due_at}, now,
                                )
                                drain(self.db.execute(
                                    "SELECT * FROM brief_outbox WHERE id=? AND user_id=?",
                                    (outbox_id, user_id),
                                ).fetchall())
                    if not retained:
                        interval = int(schedule["interval_minutes"]) * 60
                        # Coalesce missed intervals rather than creating a
                        # burst of briefs. Compute the next slot directly:
                        # after a long idle gap a bounded catch-up loop
                        # would fail and roll back claims already drained.
                        missed = int((now - due_at) // interval)
                        next_due = due_at + (missed + 1) * interval
                        self.db.execute(
                            "UPDATE brief_schedules SET next_at=?,updated_at=? WHERE user_id=?",
                            (next_due, now, user_id),
                        )
                next_at = self.db.execute(
                    "SELECT next_at FROM brief_schedules WHERE user_id=?", (user_id,)
                ).fetchone()["next_at"]
                wake = [
                    float(entry["deliver_at"]) for entry in deferred
                    if entry.get("deliver_at") is not None
                ]
                if next_at is not None and float(next_at) > now:
                    wake.append(float(next_at))
                self.db.commit()
                return {
                    "items": items, "deferred": deferred,
                    "next_at": min(wake) if wake else next_at,
                    "quiet_hours": False, "delivery": "local_outbox",
                    "external_delivery": False, "live": False,
                }
            except Exception:
                self.db.rollback()
                raise

    # ---- user-owned inert files --------------------------------------------
    @staticmethod
    def _file_retention_seconds(value: Any) -> int:
        if value is None:
            return DEFAULT_FILE_RETENTION_SECONDS
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_FILE_RETENTION_SECONDS:
            raise StoreError("invalid file retention window")
        return value

    @staticmethod
    def _retained_text_json(value: Any) -> str:
        if not isinstance(value, dict) or not isinstance(value.get("segments"), list):
            raise StoreError("invalid retained document text")
        text_characters = sum(
            len(segment.get("text", ""))
            for segment in value["segments"]
            if isinstance(segment, dict) and isinstance(segment.get("text", ""), str)
        )
        if text_characters > MAX_RETAINED_EXTRACTED_CHARS:
            raise StoreError("retained document text exceeds the retention limit")
        encoded = canonical_json(value)
        if len(encoded) > MAX_RETAINED_EXTRACTED_CHARS * 4:
            raise StoreError("retained document metadata exceeds the retention limit")
        return encoded

    def purge_expired_retention(self, user_id: str, now: float | None = None) -> int:
        """Clear expired derived text while preserving the inert source file."""
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            cursor = self.db.execute(
                """
                UPDATE file_metadata
                SET retain_extracted_text=0,retention_expires_at=NULL,retained_text_json=NULL
                WHERE retain_extracted_text=1 AND retention_expires_at<=?
                    AND file_id IN (SELECT id FROM files WHERE user_id=?)
                """,
                (now, user_id),
            )
            if cursor.rowcount:
                self._audit_locked(
                    user_id, "file.retention_expired", {"cleared": cursor.rowcount}, now
                )
            return cursor.rowcount

    def get_retained_file_text(
        self, user_id: str, file_id: str, now: float | None = None
    ) -> dict[str, Any] | None:
        now = float(time.time() if now is None else now)
        with self.lock:
            row = self.db.execute(
                """
                SELECT file_metadata.retained_text_json,file_metadata.retention_expires_at
                FROM file_metadata JOIN files ON files.id=file_metadata.file_id
                WHERE files.user_id=? AND files.id=? AND file_metadata.retain_extracted_text=1
                    AND (file_metadata.retention_expires_at IS NULL OR file_metadata.retention_expires_at>?)
                """,
                (user_id, file_id, now),
            ).fetchone()
        if row is None or not row["retained_text_json"]:
            return None
        try:
            value = json.loads(row["retained_text_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise StoreError("invalid retained document text") from exc
        self._retained_text_json(value)
        return {"segments": value["segments"], "retention_expires_at": row["retention_expires_at"]}

    def set_file_retention(
        self, user_id: str, file_id: str, retain_extracted_text: bool,
        retention_seconds: int | None = DEFAULT_FILE_RETENTION_SECONDS,
        now: float | None = None, *, confirm: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any] | None:
        # ``_manage_transaction=False`` lets an approval executor
        # change retention inside the approval-consumption
        # transaction, so the card and the change commit or roll
        # back together; the caller then owns commit/rollback."""
        if confirm is not True:
            raise StoreError("confirmed file retention change required")
        if not isinstance(retain_extracted_text, bool):
            raise StoreError("invalid file retention choice")
        now = float(time.time() if now is None else now)
        if _manage_transaction:  # explicit write path purges expired text
            self.purge_expired_retention(user_id, now)
        row = self.get_file(user_id, file_id, now=now)
        if row is None:
            return None
        if retain_extracted_text:
            ttl = self._file_retention_seconds(retention_seconds)
            from .documents import extract_document

            extracted = extract_document(
                file_id, row["name"], row["mime"], row["content"],
                content_encoding=row.get("content_encoding") or "utf8",
            )
            retained_json = self._retained_text_json({"segments": extracted["segments"]})
            expires_at = now + ttl
        else:
            retained_json = None
            expires_at = None
        def _write() -> None:
            self.db.execute(
                """
                UPDATE file_metadata
                SET retain_extracted_text=?,retention_expires_at=?,retained_text_json=?
                WHERE file_id=? AND file_id IN (SELECT id FROM files WHERE user_id=?)
                """,
                (int(retain_extracted_text), expires_at, retained_json, file_id, user_id),
            )
            self._audit_locked(
                user_id, "file.retention_updated",
                {"file_id": file_id, "retain_extracted_text": retain_extracted_text,
                 "retention_expires_at": expires_at}, now,
            )

        if _manage_transaction:
            with self.lock, self.db:
                _write()
        else:
            with self.lock:
                _write()
        return self.get_file(user_id, file_id, now=now)

    def add_file(
        self, user_id: str, name: str, mime: str, content: str, now: float | None = None,
        *, content_encoding: str = "utf8", format_name: str = "text",
        size_bytes: int | None = None, sha256: str | None = None,
        safety_status: str = "safe", overview: dict[str, Any] | None = None,
        retention: dict[str, Any] | None = None, confirm_retention: bool = False,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        if retention is None:
            retention = {}
        if not isinstance(retention, dict) or set(retention) - {
            "retain_extracted_text", "retention_seconds", "retained_text", "retention_expires_at"
        }:
            raise StoreError("invalid file retention")
        retain_extracted = retention.get("retain_extracted_text", False)
        if not isinstance(retain_extracted, bool):
            raise StoreError("invalid file retention choice")
        if retain_extracted and confirm_retention is not True:
            raise StoreError("confirmed file retention required")
        retained_text = retention.get("retained_text")
        retention_expires_at = retention.get("retention_expires_at")
        retention_seconds = retention.get("retention_seconds")
        if not retain_extracted and (retained_text is not None or retention_expires_at is not None):
            raise StoreError("retention metadata requires retained text")
        if not isinstance(content, str) or content_encoding not in {"utf8", "base64"}:
            raise StoreError("invalid file content")
        if format_name not in {"text", "markdown", "csv", "json", "pdf", "docx", "xlsx"}:
            raise StoreError("invalid file format")
        if safety_status not in {"safe", "quarantined"}:
            raise StoreError("invalid file safety status")
        if overview is None:
            overview = {}
        if not isinstance(overview, dict):
            raise StoreError("invalid file overview")
        try:
            overview_text = canonical_json(overview)
        except (TypeError, ValueError) as exc:
            raise StoreError("invalid file overview") from exc
        if len(overview_text) > 100_000:
            raise StoreError("file overview exceeds the metadata limit")
        try:
            raw = content.encode("utf-8") if content_encoding == "utf8" else base64.b64decode(
                content, validate=True
            )
        except (binascii.Error, ValueError) as exc:
            raise StoreError("invalid base64 file content") from exc
        if len(raw) > 5 * 1024 * 1024:
            raise StoreError("file exceeds the raw upload limit")
        actual_size = len(raw) if size_bytes is None else size_bytes
        if isinstance(actual_size, bool) or not isinstance(actual_size, int) or actual_size != len(raw):
            raise StoreError("file size does not match content")
        actual_hash = hashlib.sha256(raw).hexdigest() if sha256 is None else sha256
        if not isinstance(actual_hash, str) or len(actual_hash) != 64 or actual_hash.lower() != actual_hash:
            raise StoreError("invalid file hash")
        if actual_hash != hashlib.sha256(raw).hexdigest():
            raise StoreError("file hash does not match content")
        file_id = _new_id()
        retained_json = None
        if retain_extracted:
            if retained_text is None:
                if retention_expires_at is not None:
                    raise StoreError("retention expiry is managed by the retention window")
                ttl = self._file_retention_seconds(retention_seconds)
                from .documents import extract_document

                extracted = extract_document(
                    file_id, name, mime, content, content_encoding=content_encoding
                )
                retained_text = {"segments": extracted["segments"]}
                retention_expires_at = now + ttl
            if (
                isinstance(retention_expires_at, bool)
                or not isinstance(retention_expires_at, (int, float))
                or not math.isfinite(retention_expires_at)
                or retention_expires_at <= now
            ):
                raise StoreError("file retention expiry must be in the future")
            retained_json = self._retained_text_json(retained_text)
        with self.lock, self.db:
            usage = self.db.execute(
                """
                SELECT COUNT(*),COALESCE(SUM(file_metadata.size_bytes),0)
                FROM files LEFT JOIN file_metadata ON file_metadata.file_id=files.id
                WHERE files.user_id=?
                """,
                (user_id,),
            ).fetchone()
            if usage[0] >= MAX_FILES_PER_USER or usage[1] + actual_size > MAX_USER_FILE_BYTES:
                raise StoreError("user file storage limit reached")
            self.db.execute(
                "INSERT INTO files(id,user_id,name,mime,content,created_at) VALUES(?,?,?,?,?,?)",
                (file_id, user_id, name, mime, content, now),
            )
            self.db.execute(
                """
                INSERT INTO file_metadata(
                    file_id,format,content_encoding,size_bytes,sha256,safety_status,overview_json,
                    retain_extracted_text,retention_expires_at,retained_text_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    file_id, format_name, content_encoding, actual_size, actual_hash,
                    safety_status, overview_text, int(retain_extracted),
                    retention_expires_at if retain_extracted else None, retained_json,
                ),
            )
            self._audit_locked(
                user_id,
                "file.added",
                {"file_id": file_id, "format": format_name, "sha256": actual_hash,
                 "retain_extracted_text": retain_extracted,
                 "retention_expires_at": retention_expires_at if retain_extracted else None},
                now,
            )
            row = self.get_file(user_id, file_id)
        return dict(row) if row else {}

    def list_files(self, user_id: str, now: float | None = None) -> list[dict[str, Any]]:
        now = float(time.time() if now is None else now)
        with self.lock:
            rows = self.db.execute(
                """
                SELECT files.id,files.user_id,files.name,files.mime,files.created_at,
                    file_metadata.format,file_metadata.content_encoding,
                    file_metadata.size_bytes,file_metadata.size_bytes AS size,
                    file_metadata.sha256,file_metadata.safety_status,
                    file_metadata.overview_json,file_metadata.retain_extracted_text,
                    file_metadata.retention_expires_at,file_metadata.retained_text_json
                FROM files
                LEFT JOIN file_metadata ON file_metadata.file_id=files.id
                WHERE files.user_id=? ORDER BY files.created_at DESC
                """,
                (user_id,),
            ).fetchall()
        return [_file_as_dict(row, now) or {} for row in rows]

    def get_file(
        self, user_id: str, file_id: str, now: float | None = None
    ) -> dict[str, Any] | None:
        now = float(time.time() if now is None else now)
        with self.lock:
            row = self.db.execute(
                """
                SELECT files.*,file_metadata.format,file_metadata.content_encoding,
                    file_metadata.size_bytes,file_metadata.size_bytes AS size,
                    file_metadata.sha256,file_metadata.safety_status,
                    file_metadata.overview_json,file_metadata.retain_extracted_text,
                    file_metadata.retention_expires_at,file_metadata.retained_text_json
                FROM files
                LEFT JOIN file_metadata ON file_metadata.file_id=files.id
                WHERE files.id=? AND files.user_id=?
                """,
                (file_id, user_id),
            ).fetchone()
        return _file_as_dict(row, now)

    def delete_file(self, user_id: str, file_id: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self.lock, self.db:
            cur = self.db.execute("DELETE FROM files WHERE id=? AND user_id=?", (file_id, user_id))
            if cur.rowcount:
                self._audit_locked(user_id, "file.deleted", {"file_id": file_id}, now)
            return bool(cur.rowcount)

    def data_summary(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        """Owner-scoped counts only -- never content, ids, or an export.

        Lets chat answer "what do you hold for me / how much" and gives
        an honest pre-backup picture without widening into export_data.
        Unknown statuses are reported under "other" rather than dropped,
        so totals always reconcile with the per-status counts.
        """
        now = time.time() if now is None else float(now)
        if self.user(user_id) is None:
            raise StoreError("user not found")

        def grouped(table: str, known: tuple[str, ...]) -> dict[str, int]:
            rows = self.db.execute(
                f"SELECT status,COUNT(*) AS n FROM {table} "
                "WHERE user_id=? GROUP BY status",
                (user_id,),
            ).fetchall()
            counts = {status: 0 for status in known}
            other = 0
            for row in rows:
                if row["status"] in counts:
                    counts[row["status"]] = int(row["n"])
                else:
                    other += int(row["n"])
            counts["other"] = other
            counts["total"] = sum(counts.values())
            return counts

        def scalar(sql: str, params: tuple = (user_id,)) -> int:
            return int(self.db.execute(sql, params).fetchone()[0] or 0)

        with self.lock:
            summary = {
                "memories": scalar(
                    "SELECT COUNT(*) FROM memories WHERE user_id=?"),
                "tasks": grouped(
                    "tasks", ("pending", "fired", "done", "cancelled")),
                "goals": grouped(
                    "goals", ("active", "completed", "archived")),
                "files": {
                    "total": scalar(
                        "SELECT COUNT(*) FROM files WHERE user_id=?"),
                    "bytes": scalar(
                        "SELECT COALESCE(SUM(m.size_bytes),0) FROM files f "
                        "LEFT JOIN file_metadata m ON m.file_id=f.id "
                        "WHERE f.user_id=?"),
                },
                "notifications": grouped(
                    "notifications", ("unread", "snoozed", "read")),
                "long_tasks": grouped(
                    "long_tasks",
                    ("pending", "running", "paused", "interrupted",
                     "completed", "cancelled")),
                "approvals": {
                    # Actionable only: a past-expiry pending row is not
                    # presented as still awaiting a decision.
                    "pending": scalar(
                        "SELECT COUNT(*) FROM approvals WHERE user_id=? "
                        "AND status='pending' AND expires_at>?",
                        (user_id, now)),
                    "total": scalar(
                        "SELECT COUNT(*) FROM approvals WHERE user_id=?"),
                },
                "conversation_turns": scalar(
                    "SELECT COUNT(*) FROM conversation_turns WHERE user_id=?"),
                "brief_outbox_pending": scalar(
                    "SELECT COUNT(*) FROM brief_outbox WHERE user_id=? "
                    "AND status='pending'"),
                "audit_events": scalar(
                    "SELECT COUNT(*) FROM audit WHERE user_id=?"),
            }
        summary["storage_encrypted"] = bool(self.storage_encrypted)
        summary["audit_chain_ok"] = bool(self.verify_audit(user_id))
        return summary

    # ---- encrypted backup envelopes ---------------------------------------
    def export_encrypted_data(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        if self.storage_key is None:
            raise StoreError("storage key is not configured")
        try:
            return encrypt_backup(self.export_data(user_id, now), self.storage_key)
        except StorageError as exc:
            raise StoreError(str(exc)) from exc

    def restore_encrypted_data(
        self, user_id: str, data: dict[str, Any], now: float | None = None
    ) -> dict[str, int]:
        if self.storage_key is None:
            raise StoreError("storage key is not configured")
        try:
            plaintext = decrypt_backup(data, self.storage_key)
        except StorageError as exc:
            raise StoreError(str(exc)) from exc
        return self.restore_data(user_id, plaintext, now)

    def preview_restore_encrypted_data(
        self, user_id: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        if self.storage_key is None:
            raise StoreError("storage key is not configured")
        try:
            plaintext = decrypt_backup(data, self.storage_key)
        except StorageError as exc:
            raise StoreError(str(exc)) from exc
        return self.preview_restore_data(user_id, plaintext)

    # ---- open-format backup and restore ------------------------------------
    def export_data(self, user_id: str, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        if self.user(user_id) is None:
            raise StoreError("user not found")
        memories = [
            {
                "key": row["memory_key"],
                "value": row["value"],
                "source": row["source"],
                "confidence": row["confidence"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "category": row["category"],
                "person": row["person"],
                "source_turn": row["source_turn"],
                "origin": row["origin"],
                "consent": row["consent"],
                "confirmed_at": row["confirmed_at"],
                "revision": row["revision"],
                "review_reason": row["review_reason"],
            }
            for row in self.list_memories(user_id)
        ]
        with self.lock:
            memory_history_rows = self.db.execute(
                """
                SELECT memory_key,action,before_snapshot,after_snapshot,created_at,undone_at
                FROM memory_history WHERE user_id=? ORDER BY id
                """,
                (user_id,),
            ).fetchall()
            memory_derivative_rows = self.db.execute(
                """
                SELECT memory_key,kind,reference_id,title,status,created_at,updated_at
                FROM memory_derivatives WHERE user_id=? ORDER BY created_at,id
                """,
                (user_id,),
            ).fetchall()
        memory_history = [
            {
                "memory_key": row["memory_key"],
                "action": row["action"],
                "before_snapshot": json.loads(row["before_snapshot"]) if row["before_snapshot"] else None,
                "after_snapshot": json.loads(row["after_snapshot"]) if row["after_snapshot"] else None,
                "created_at": row["created_at"],
                "undone_at": row["undone_at"],
            }
            for row in memory_history_rows
        ]
        memory_derivatives = [dict(row) for row in memory_derivative_rows]
        tasks = []
        task_history = []
        with self.lock:
            task_rows = self.db.execute(
                _TASK_SELECT + " WHERE tasks.user_id=? ORDER BY tasks.created_at,tasks.id",
                (user_id,),
            ).fetchall()
            for row in task_rows:
                occurrence_rows = self.db.execute(
                    """
                    SELECT occurrence_key,due_at,status,created_at,completed_at
                    FROM task_occurrences WHERE task_id=? ORDER BY due_at,occurrence_key
                    """,
                    (row["id"],),
                ).fetchall()
                tasks.append(
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "due_at": row["due_at"],
                        "status": row["status"],
                        "repeat_minutes": row["repeat_minutes"],
                        "recurrence": row["recurrence"],
                        "timezone": row["timezone"],
                        "recurrence_anchor": row["recurrence_anchor"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "last_fired_at": row["last_fired_at"],
                        "list_name": row["list_name"],
                        "priority": row["priority"],
                        "position": row["position"],
                        "idempotency_key": row["idempotency_key"],
                        "completed_at": row["completed_at"],
                        "review_reason": row["review_reason"],
                        "occurrences": [dict(item) for item in occurrence_rows],
                    }
                )
            history_rows = self.db.execute(
                """
                SELECT task_id,action,before_snapshot,after_snapshot,created_at,undone_at
                FROM task_history WHERE user_id=? ORDER BY id
                """,
                (user_id,),
            ).fetchall()
            task_history = [
                {
                    "task_id": row["task_id"],
                    "action": row["action"],
                    "before_snapshot": json.loads(row["before_snapshot"])
                    if row["before_snapshot"] else None,
                    "after_snapshot": json.loads(row["after_snapshot"])
                    if row["after_snapshot"] else None,
                    "created_at": row["created_at"],
                    "undone_at": row["undone_at"],
                }
                for row in history_rows
            ]
        approvals = [
            {
                "action": row["action"],
                "payload": row["payload"],
                "payload_hash": row["payload_hash"],
                "expires_at": row["expires_at"],
                "status": row["status"],
                "created_at": row["created_at"],
                "used_at": row["used_at"],
            }
            for row in self.list_approvals(user_id)
        ]
        long_tasks = []
        with self.lock:
            task_rows = self.db.execute(
                "SELECT * FROM long_tasks WHERE user_id=? ORDER BY created_at", (user_id,)
            ).fetchall()
            for row in task_rows:
                effects = self.db.execute(
                    "SELECT step_index FROM long_task_effects WHERE task_id=? ORDER BY step_index",
                    (row["id"],),
                ).fetchall()
                tool_rows = self.db.execute(
                    """
                    SELECT step_index,tool,arguments,status,result,created_at,updated_at
                    FROM long_task_tools WHERE task_id=? ORDER BY step_index
                    """,
                    (row["id"],),
                ).fetchall()
                long_tasks.append(
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "steps": json.loads(row["steps"]),
                        "current_step": row["current_step"],
                        "status": row["status"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "started_at": row["started_at"],
                        "completed_at": row["completed_at"],
                        "effects": [effect["step_index"] for effect in effects],
                        "tools": [
                            {
                                "step_index": tool["step_index"], "tool": tool["tool"],
                                "arguments": json.loads(tool["arguments"]),
                                "status": tool["status"],
                                "result": json.loads(tool["result"]) if tool["result"] else None,
                                "created_at": tool["created_at"], "updated_at": tool["updated_at"],
                            }
                            for tool in tool_rows
                        ],
                    }
                )
        notification_fields = (
            "id",
            "task_id",
            "occurrence_key",
            "title",
            "original_due_at",
            "due_at",
            "status",
            "created_at",
            "read_at",
            "snoozed_until",
            "history",
        )
        notifications = [
            {key: row[key] for key in notification_fields}
            for row in self.list_notifications(user_id)
        ]
        with self.lock:
            goal_history_rows = self.db.execute(
                """
                SELECT goal_id,action,before_snapshot,after_snapshot,created_at
                FROM goal_history WHERE user_id=? ORDER BY id
                """,
                (user_id,),
            ).fetchall()
        goal_history = [
            {
                "goal_id": row["goal_id"],
                "action": row["action"],
                "before_snapshot": json.loads(row["before_snapshot"])
                if row["before_snapshot"] else None,
                "after_snapshot": json.loads(row["after_snapshot"])
                if row["after_snapshot"] else None,
                "created_at": row["created_at"],
            }
            for row in goal_history_rows
        ]
        with self.lock:
            long_task_history_rows = self.db.execute(
                """
                SELECT long_task_id,action,before_snapshot,after_snapshot,created_at
                FROM long_task_history WHERE user_id=? ORDER BY id
                """,
                (user_id,),
            ).fetchall()
        long_task_history = [
            {
                "long_task_id": row["long_task_id"],
                "action": row["action"],
                "before_snapshot": json.loads(row["before_snapshot"])
                if row["before_snapshot"] else None,
                "after_snapshot": json.loads(row["after_snapshot"])
                if row["after_snapshot"] else None,
                "created_at": row["created_at"],
            }
            for row in long_task_history_rows
        ]
        goals = [
            {
                "id": row["id"],
                "title": row["title"],
                "description": row["description"],
                "target_at": row["target_at"],
                "status": row["status"],
                "progress": row["progress"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "completed_at": row["completed_at"],
            }
            for row in self.list_goals(user_id)
        ]
        files = []
        for metadata in self.list_files(user_id, now=now):
            row = self.get_file(user_id, metadata["id"], now=now)
            if row is None:
                continue
            files.append({
                "id": row["id"],
                "name": row["name"],
                "mime": row["mime"],
                "content": row["content"],
                "content_encoding": row["content_encoding"] or "utf8",
                "format": row["format"] or "text",
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
                "safety_status": row["safety_status"] or "safe",
                "overview": row.get("overview") or {},
                "created_at": row["created_at"],
                "retain_extracted_text": bool(row.get("retain_extracted_text", False)),
                "retention_expires_at": row.get("retention_expires_at"),
            })
        preferences = self.get_notification_preferences(user_id)
        conversation_preferences = self.get_conversation_preferences(user_id)
        conversation_turns = self.list_conversation(user_id, MAX_CONVERSATION_HISTORY)
        with self.lock:
            brief_schedule_row = self.db.execute(
                "SELECT * FROM brief_schedules WHERE user_id=?", (user_id,)
            ).fetchone()
        brief_schedule = self._brief_schedule_dict(brief_schedule_row) if brief_schedule_row else None
        brief_outbox = self.list_brief_outbox(user_id, MAX_BRIEF_OUTBOX)
        provenance = self.export_provenance(user_id)
        calendar = self.export_calendar(user_id)
        notification_controls = self.export_notification_controls(user_id)
        try:
            missed_promise_states = self.export_missed_promise_states(user_id)
        except MissedPromiseError as exc:
            raise StoreError(str(exc)) from exc
        payload = {
            "format": "rex-v1-backup",
            "version": 1,
            "exported_at": now,
            "memories": memories,
            "memory_history": memory_history,
            "memory_derivatives": memory_derivatives,
            "tasks": tasks,
            "task_history": task_history,
            "approvals": approvals,
            "long_tasks": long_tasks,
            "long_task_history": long_task_history,
            "notifications": notifications,
            "missed_promise_states": missed_promise_states,
            "files": files,
            "goals": goals,
            "goal_history": goal_history,
            "notification_preferences": {
                key: preferences[key]
                for key in (
                    "timezone",
                    "quiet_enabled",
                    "quiet_start",
                    "quiet_end",
                    "updated_at",
                )
            },
            "conversation_preferences": conversation_preferences,
            "personalization_proposals": self.export_personalization_proposals(user_id),
            "personalization_correction_patterns": self.export_personalization_correction_patterns(user_id),
            "conversation_turns": [
                {
                    "role": row["role"], "content": row["content"],
                    "context": row["context"], "created_at": row["created_at"],
                }
                for row in conversation_turns
            ],
            "brief_schedule": brief_schedule,
            "brief_outbox": [
                {
                    "id": row["id"], "due_at": row["due_at"], "status": row["status"],
                    "created_at": row["created_at"], "claimed_at": row["claimed_at"],
                }
                for row in brief_outbox
            ],
            **provenance,
            **calendar,
            **notification_controls,
        }
        payload["manifest"] = backup_manifest(payload)
        return payload

    def preview_restore_data(
        self, user_id: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Counts-only loss preview; verifies the manifest, mutates nothing."""
        if self.user(user_id) is None:
            raise StoreError("user not found")
        if not isinstance(data, dict) or data.get("format") != "rex-v1-backup" or data.get("version") != 1:
            raise StoreError("invalid backup format")
        manifest = verify_backup_manifest(data)
        current = self.export_data(user_id)
        return {
            "manifest_verified": True,
            "sections": {
                name: {
                    "current": current["manifest"]["sections"][name]["count"],
                    "backup": entry["count"],
                }
                for name, entry in manifest["sections"].items()
            },
            "approvals_to_invalidate": sum(
                1 for item in data["approvals"]
                if isinstance(item, dict) and item.get("status") in {"pending", "approved"}
            ),
        }

    def restore_data(self, user_id: str, data: dict[str, Any], now: float | None = None) -> dict[str, int]:
        """Replace only the current user's domain rows from a validated export."""
        now = time.time() if now is None else now
        if self.user(user_id) is None:
            raise StoreError("user not found")
        if not isinstance(data, dict) or data.get("format") != "rex-v1-backup" or data.get("version") != 1:
            raise StoreError("invalid backup format")
        verify_backup_manifest(data)
        sections = {name: data[name] for name in BACKUP_LIST_SECTIONS}
        if any(not isinstance(items, list) for items in sections.values()):
            raise StoreError("invalid backup sections")
        if (
            any(
                len(items) > 1000
                for name, items in sections.items() if name != "missed_promise_states"
            )
            or len(sections["missed_promise_states"]) > MAX_MISSED_PROMISE_STATES
        ):
            raise StoreError("invalid backup sections")
        memories = [self._validate_backup_memory(item) for item in sections["memories"]]
        memory_histories = [
            self._validate_backup_memory_history(item) for item in sections["memory_history"]
        ]
        memory_derivatives = [
            self._validate_backup_memory_derivative(item)
            for item in sections["memory_derivatives"]
        ]
        tasks = [self._validate_backup_task(item) for item in sections["tasks"]]
        task_histories = [
            self._validate_backup_task_history(item) for item in sections["task_history"]
        ]
        approvals = [self._validate_backup_approval(item) for item in sections["approvals"]]
        long_tasks = [self._validate_backup_long_task(item) for item in sections["long_tasks"]]
        long_task_histories = [
            self._validate_backup_long_task_history(item)
            for item in sections["long_task_history"]
        ]
        notifications = [
            self._validate_backup_notification(item) for item in sections["notifications"]
        ]
        try:
            missed_promise_states = self.validate_missed_promise_states_backup(
                sections["missed_promise_states"]
            )
        except MissedPromiseError as exc:
            raise StoreError(str(exc)) from exc
        files = [self._validate_backup_file(item) for item in sections["files"]]
        goals = [self._validate_backup_goal(item) for item in sections["goals"]]
        goal_histories = [
            self._validate_backup_goal_history(item) for item in sections["goal_history"]
        ]
        conversation_turns = [
            self._validate_backup_conversation_turn(item) for item in sections["conversation_turns"]
        ]
        restore_now = time.time() if now is None else now
        conversation_turns = [
            {**item, "created_at": min(item["created_at"], restore_now),
             "content": screen_text(item["content"])[0],
             "context": screen_context(item["context"])[0]}
            for item in conversation_turns
            if item["created_at"] > restore_now - CONVERSATION_TURN_TTL_SECONDS
        ]
        conversation_preferences = (
            self._validate_backup_conversation_preferences(data["conversation_preferences"])
            if data.get("conversation_preferences") is not None else None
        )
        if conversation_preferences is not None and len(conversation_turns) > conversation_preferences["max_turns"]:
            raise StoreError("conversation backup exceeds its retention bound")
        brief_outbox = [self._validate_backup_brief_outbox(item) for item in sections["brief_outbox"]]
        brief_schedule = (
            self._validate_backup_brief_schedule(data["brief_schedule"])
            if data.get("brief_schedule") is not None else None
        )
        if len(brief_outbox) > MAX_BRIEF_OUTBOX:
            raise StoreError("brief outbox backup exceeds its storage bound")
        brief_due_times = [item["due_at"] for item in brief_outbox]
        if len(brief_due_times) != len(set(brief_due_times)):
            raise StoreError("duplicate brief due time in backup")
        try:
            provenance = self.validate_provenance_backup(
                sections["people"], sections["personal_preferences"], sections["personal_promises"]
            )
        except ProvenanceError as exc:
            raise StoreError(str(exc)) from exc
        try:
            calendar_events = self.validate_calendar_backup(sections["calendar_events"])
        except CalendarError as exc:
            raise StoreError(str(exc)) from exc
        try:
            notification_controls = self.validate_notification_controls_backup(
                sections["notification_type_preferences"]
            )
        except NotificationControlError as exc:
            raise StoreError(str(exc)) from exc
        if sum(item["size_bytes"] for item in files) > MAX_USER_FILE_BYTES:
            raise StoreError("backup file content exceeds the restore limit")
        try:
            personalization_proposals = self.validate_personalization_proposals_backup(
                sections["personalization_proposals"]
            )
            personalization_correction_patterns = (
                self.validate_personalization_correction_patterns_backup(
                    sections["personalization_correction_patterns"], personalization_proposals
                )
            )
        except PersonalizationError as exc:
            raise StoreError(str(exc)) from exc
        preferences = (
            self._validate_backup_preferences(data["notification_preferences"])
            if data.get("notification_preferences") is not None
            else None
        )
        exported_task_ids = [item["id"] for item in tasks if item["id"]]
        if len(exported_task_ids) != len(set(exported_task_ids)):
            raise StoreError("duplicate task id in backup")
        # Fail closed on references the backup itself cannot resolve: a raw
        # foreign ID must never reach an occurrence/history insert.
        # Notifications only: they drive an occurrence insert, so a foreign
        # task_id there is a cross-owner write. History rows for deleted
        # tasks/goals/long tasks legitimately outlive their parent row in
        # an honest export, so refusing those would break own backups.
        task_ids = set(exported_task_ids)
        unresolved = sum(
            1 for item in notifications if item["task_id"] not in task_ids
        )
        if unresolved:
            raise StoreError(f"unresolved backup reference: {unresolved}")
        with self.lock, self.db:
            self.db.execute("DELETE FROM notification_type_preferences WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM calendar_events WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM person_aliases WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM person_registry WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM personal_preferences WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM personalization_correction_patterns WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM personalization_proposals WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM personal_promises WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM missed_promise_states WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM notifications WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM task_history WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM memory_history WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM memory_derivatives WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM memories WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM tasks WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM approvals WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM long_task_history WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM long_tasks WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM files WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM goal_history WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM goals WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM conversation_turns WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM conversation_preferences WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM brief_outbox WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM brief_schedules WHERE user_id=?", (user_id,))
            for item in memories:
                self.db.execute(
                    """
                    INSERT INTO memories(user_id,memory_key,value,source,confidence,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?)
                    """,
                    (
                        user_id,
                        item["key"],
                        item["value"],
                        item["source"],
                        item["confidence"],
                        item["created_at"],
                        item["updated_at"],
                    ),
                )
                self.db.execute(
                    """
                    INSERT INTO memory_metadata(
                        user_id,memory_key,category,person,source_turn,origin,consent,
                        confirmed_at,revision,review_reason
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        user_id, item["key"], item["category"], item["person"],
                        item["source_turn"], item["origin"], int(item["consent"]),
                        item["confirmed_at"], item["revision"], item["review_reason"],
                    ),
                )
            for item in memory_histories:
                self.db.execute(
                    """
                    INSERT INTO memory_history(
                        user_id,memory_key,action,before_snapshot,after_snapshot,created_at,undone_at
                    ) VALUES(?,?,?,?,?,?,?)
                    """,
                    (
                        user_id, item["memory_key"], item["action"],
                        canonical_json(item["before_snapshot"]) if item["before_snapshot"] is not None else None,
                        canonical_json(item["after_snapshot"]) if item["after_snapshot"] is not None else None,
                        item["created_at"], item["undone_at"],
                    ),
                )
            task_id_map: dict[str, str] = {}
            notification_id_map: dict[str, str] = {}
            occurrence_key_map: dict[tuple[str, str], str] = {}
            imported_idempotency_keys: set[str] = set()
            for item in tasks:
                old_id = item.get("id")
                old_task_id = old_id or _new_id()
                task_id = _new_id()
                if old_id and not self.db.execute(
                    "SELECT 1 FROM tasks WHERE id=?", (old_id,)
                ).fetchone():
                    task_id = old_id
                if old_id:
                    task_id_map[old_id] = task_id
                else:
                    task_id_map[old_task_id] = task_id
                self.db.execute(
                    """
                    INSERT INTO tasks(
                        id,user_id,title,due_at,status,repeat_minutes,recurrence,timezone,
                        recurrence_anchor,created_at,updated_at,last_fired_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        task_id,
                        user_id,
                        item["title"],
                        item["due_at"],
                        item["status"],
                        item["repeat_minutes"],
                        item["recurrence"],
                        item["timezone"],
                        item["recurrence_anchor"],
                        item["created_at"],
                        item["updated_at"],
                        item["last_fired_at"],
                    ),
                )
                idempotency_key = item["idempotency_key"]
                if idempotency_key:
                    if idempotency_key in imported_idempotency_keys:
                        raise StoreError("duplicate idempotency key in backup")
                    imported_idempotency_keys.add(idempotency_key)
                self.db.execute(
                    """
                    INSERT INTO task_metadata(
                        task_id,user_id,list_name,priority,position,idempotency_key,
                        completed_at,review_reason
                    ) VALUES(?,?,?,?,?,?,?,?)
                    """,
                    (
                        task_id, user_id, item["list_name"], item["priority"],
                        item["position"], idempotency_key, item["completed_at"],
                        item["review_reason"],
                    ),
                )
                occurrences = item["occurrences"]
                if not occurrences:
                    default_status = {
                        "pending": "pending", "fired": "fired",
                        "done": "completed", "cancelled": "cancelled",
                    }[item["status"]]
                    occurrences = [{
                        "occurrence_key": self._occurrence_key(old_task_id, item["due_at"]),
                        "due_at": item["due_at"], "status": default_status,
                        "created_at": item["created_at"],
                        "completed_at": item["updated_at"] if default_status != "pending" else None,
                    }]
                for occurrence in occurrences:
                    old_key = occurrence["occurrence_key"]
                    desired_key = self._remap_occurrence_key(old_key, task_id_map)
                    if not old_id or not old_key.startswith(f"{old_id}:"):
                        desired_key = self._occurrence_key(task_id, occurrence["due_at"])
                    restored = self._ensure_occurrence(
                        task_id,
                        occurrence["due_at"],
                        occurrence["created_at"],
                        occurrence["status"],
                        desired_key,
                    )
                    occurrence_key_map[(old_task_id, old_key)] = restored["occurrence_key"]
            for item in approvals:
                payload_text = canonical_json(item["payload"])
                self.db.execute(
                    """
                    INSERT INTO approvals(
                        id,user_id,action,payload,payload_hash,expires_at,status,created_at,used_at
                    ) VALUES(?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        _new_id(),
                        user_id,
                        item["action"],
                        payload_text,
                        sha256(payload_text),
                        min(item["expires_at"], now),
                        "invalidated"
                        if item["status"] in {"pending", "approved"}
                        else item["status"],
                        item["created_at"],
                        item["used_at"],
                    ),
                )
            restored_file_ids = [_new_id() for _ in files]
            file_id_map = {
                item["id"]: restored_file_ids[index]
                for index, item in enumerate(files) if item.get("id")
            }
            if len(file_id_map) != sum(1 for item in files if item.get("id")):
                raise StoreError("duplicate file id in backup")
            long_task_id_map: dict[str, str] = {}
            for item in long_tasks:
                task_id = _new_id()
                if item.get("id"):
                    long_task_id_map[item["id"]] = task_id
                self.db.execute(
                    """
                    INSERT INTO long_tasks(
                        id,user_id,title,steps,current_step,status,created_at,updated_at,started_at,completed_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        task_id,
                        user_id,
                        item["title"],
                        canonical_json(item["steps"]),
                        item["current_step"],
                        item["status"],
                        item["created_at"],
                        item["updated_at"],
                        item["started_at"],
                        item["completed_at"],
                    ),
                )
                for step_index in item["effects"]:
                    self.db.execute(
                        """
                        INSERT INTO long_task_effects(task_id,step_index,effect_id,created_at)
                        VALUES(?,?,?,?)
                        """,
                        (task_id, step_index, f"{task_id}:{step_index}", now),
                    )
                for tool in item["tools"]:
                    self.db.execute(
                        """
                        INSERT INTO long_task_tools(
                            task_id,user_id,step_index,tool,arguments,status,result,created_at,updated_at
                        ) VALUES(?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            task_id, user_id, tool["step_index"], tool["tool"],
                            canonical_json(self._remap_file_tool_value(tool["arguments"], file_id_map)),
                            tool["status"],
                            canonical_json(
                                self._remap_file_tool_value(tool["result"], file_id_map)
                            ) if tool["result"] is not None else None,
                            tool["created_at"], tool["updated_at"],
                        ),
                    )
            for item in long_task_histories:
                self.db.execute(
                    """
                    INSERT INTO long_task_history(
                        user_id,long_task_id,action,before_snapshot,after_snapshot,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (
                        user_id,
                        long_task_id_map.get(item["long_task_id"], item["long_task_id"]),
                        item["action"],
                        canonical_json(item["before_snapshot"])
                        if item["before_snapshot"] is not None else None,
                        canonical_json(item["after_snapshot"])
                        if item["after_snapshot"] is not None else None,
                        item["created_at"],
                    ),
                )
            for item in notifications:
                old_notification_id = item.get("id")
                notification_id = _new_id()
                if old_notification_id and not self.db.execute(
                    "SELECT 1 FROM notifications WHERE id=?", (old_notification_id,)
                ).fetchone():
                    notification_id = old_notification_id
                if old_notification_id:
                    notification_id_map[old_notification_id] = notification_id
                old_task_id = item["task_id"]
                task_id = task_id_map.get(old_task_id, old_task_id)
                old_occurrence_key = item.get("occurrence_key") or self._occurrence_key(
                    old_task_id, item["original_due_at"]
                )
                occurrence_key = occurrence_key_map.get((old_task_id, old_occurrence_key))
                if occurrence_key is None:
                    desired_key = self._remap_occurrence_key(old_occurrence_key, task_id_map)
                    restored_occurrence = self._ensure_occurrence(
                        task_id,
                        item["original_due_at"],
                        item["created_at"],
                        "fired",
                        desired_key,
                    )
                    occurrence_key = restored_occurrence["occurrence_key"]
                occurrence_key_map[(old_task_id, old_occurrence_key)] = occurrence_key
                self.db.execute(
                    """
                    INSERT INTO notifications(
                        id,user_id,task_id,occurrence_key,title,original_due_at,due_at,
                        status,created_at,read_at,snoozed_until
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        notification_id,
                        user_id,
                        task_id,
                        occurrence_key,
                        item["title"],
                        item["original_due_at"],
                        item["due_at"],
                        item["status"],
                        item["created_at"],
                        item["read_at"],
                        item["snoozed_until"],
                    ),
                )
                for event in item["history"]:
                    self.db.execute(
                        """
                        INSERT INTO notification_history(
                            notification_id,user_id,action,original_due_at,due_at,created_at
                        ) VALUES(?,?,?,?,?,?)
                        """,
                        (
                            notification_id,
                            user_id,
                            event["action"],
                            event["original_due_at"],
                            event["due_at"],
                            event["created_at"],
                        ),
                    )
            try:
                restored_missed_promises = self.restore_missed_promise_states_locked(
                    user_id, missed_promise_states, task_id_map, occurrence_key_map
                )
            except MissedPromiseError as exc:
                raise StoreError(str(exc)) from exc
            for item in task_histories:
                task_id = task_id_map.get(item["task_id"], item["task_id"])
                before = self._remap_snapshot(
                    item["before_snapshot"], task_id_map, notification_id_map, user_id
                )
                after = self._remap_snapshot(
                    item["after_snapshot"], task_id_map, notification_id_map, user_id
                )
                self.db.execute(
                    """
                    INSERT INTO task_history(
                        user_id,task_id,action,before_snapshot,after_snapshot,created_at,undone_at
                    ) VALUES(?,?,?,?,?,?,?)
                    """,
                    (
                        user_id, task_id, item["action"],
                        canonical_json(before) if before is not None else None,
                        canonical_json(after) if after is not None else None,
                        item["created_at"], item["undone_at"],
                    ),
                )
            active_memory_keys = {item["key"] for item in memories}
            for item in memory_derivatives:
                if item["status"] != "invalidated" and item["memory_key"] not in active_memory_keys:
                    continue
                reference_id = item["reference_id"]
                if item["kind"] == "task":
                    if reference_id not in task_id_map:
                        continue
                    reference_id = task_id_map[reference_id]
                elif item["kind"] == "notification":
                    if reference_id not in notification_id_map:
                        continue
                    reference_id = notification_id_map[reference_id]
                self.db.execute(
                    """
                    INSERT INTO memory_derivatives(
                        id,user_id,memory_key,kind,reference_id,title,status,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        _new_id(), user_id, item["memory_key"], item["kind"], reference_id,
                        item["title"], item["status"], item["created_at"], item["updated_at"],
                    ),
                )
            if preferences is not None:
                self.db.execute(
                    """
                    INSERT INTO notification_preferences(
                        user_id,timezone,quiet_enabled,quiet_start,quiet_end,updated_at
                    ) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        timezone=excluded.timezone,
                        quiet_enabled=excluded.quiet_enabled,
                        quiet_start=excluded.quiet_start,
                        quiet_end=excluded.quiet_end,
                        updated_at=excluded.updated_at
                    """,
                    (
                        user_id,
                        preferences["timezone"],
                        int(preferences["quiet_enabled"]),
                        preferences["quiet_start"],
                        preferences["quiet_end"],
                        preferences["updated_at"] if preferences["updated_at"] is not None else now,
                    ),
                )
            if conversation_preferences is not None:
                self.db.execute(
                    """
                    INSERT INTO conversation_preferences(user_id,enabled,max_turns,updated_at)
                    VALUES(?,?,?,?)
                    """,
                    (
                        user_id, int(conversation_preferences["enabled"]),
                        conversation_preferences["max_turns"],
                        conversation_preferences["updated_at"] if conversation_preferences["updated_at"] is not None else now,
                    ),
                )
            for item in conversation_turns:
                self.db.execute(
                    """
                    INSERT INTO conversation_turns(user_id,role,content,context_json,created_at)
                    VALUES(?,?,?,?,?)
                    """,
                    (
                        user_id, item["role"], item["content"], canonical_json(item["context"]),
                        item["created_at"],
                    ),
                )
            if brief_schedule is not None:
                self.db.execute(
                    """
                    INSERT INTO brief_schedules(user_id,enabled,interval_minutes,next_at,updated_at)
                    VALUES(?,?,?,?,?)
                    """,
                    (
                        user_id, int(brief_schedule["enabled"]), brief_schedule["interval_minutes"],
                        brief_schedule["next_at"], brief_schedule["updated_at"],
                    ),
                )
            for item in brief_outbox:
                self.db.execute(
                    """
                    INSERT INTO brief_outbox(id,user_id,due_at,status,created_at,claimed_at)
                    VALUES(?,?,?,?,?,?)
                    """,
                    (
                        _new_id(), user_id, item["due_at"], item["status"],
                        item["created_at"], item["claimed_at"],
                    ),
                )
            for file_index, item in enumerate(files):
                file_id = restored_file_ids[file_index]
                retain_extracted = bool(
                    item["retain_extracted_text"]
                    and item["retention_expires_at"] is not None
                    and item["retention_expires_at"] > now
                )
                retained_json = None
                if retain_extracted:
                    from .documents import extract_document

                    try:
                        extracted = extract_document(
                            file_id, item["name"], item["mime"], item["content"],
                            content_encoding=item["content_encoding"],
                        )
                        retained_json = self._retained_text_json({"segments": extracted["segments"]})
                    except Exception as exc:
                        raise StoreError("could not restore retained document text") from exc
                self.db.execute(
                    "INSERT INTO files(id,user_id,name,mime,content,created_at) VALUES(?,?,?,?,?,?)",
                    (file_id, user_id, item["name"], item["mime"], item["content"], item["created_at"]),
                )
                self.db.execute(
                    """
                    INSERT INTO file_metadata(
                        file_id,format,content_encoding,size_bytes,sha256,safety_status,overview_json,
                        retain_extracted_text,retention_expires_at,retained_text_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        file_id, item["format"], item["content_encoding"],
                        item["size_bytes"], item["sha256"], "safe", canonical_json(item["overview"]),
                        int(retain_extracted), item["retention_expires_at"] if retain_extracted else None,
                        retained_json,
                    ),
                )
            goal_id_map: dict[str, str] = {}
            for item in goals:
                new_goal_id = _new_id()
                if item.get("id"):
                    goal_id_map[item["id"]] = new_goal_id
                self.db.execute(
                    """
                    INSERT INTO goals(
                        id,user_id,title,description,target_at,status,progress,
                        created_at,updated_at,completed_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        new_goal_id, user_id, item["title"], item["description"], item["target_at"],
                        item["status"], item["progress"], item["created_at"], item["updated_at"],
                        item["completed_at"],
                    ),
                )
            for item in goal_histories:
                mapped_goal_id = goal_id_map.get(item["goal_id"], item["goal_id"])

                def _remap_goal_snapshot(snapshot):
                    if not isinstance(snapshot, dict):
                        return snapshot
                    remapped = dict(snapshot)
                    if remapped.get("id") in goal_id_map:
                        remapped["id"] = goal_id_map[remapped["id"]]
                    remapped["user_id"] = user_id
                    return remapped

                before = _remap_goal_snapshot(item["before_snapshot"])
                after = _remap_goal_snapshot(item["after_snapshot"])
                self.db.execute(
                    """
                    INSERT INTO goal_history(
                        user_id,goal_id,action,before_snapshot,after_snapshot,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (
                        user_id, mapped_goal_id, item["action"],
                        canonical_json(before) if before is not None else None,
                        canonical_json(after) if after is not None else None,
                        item["created_at"],
                    ),
                )
            self.restore_provenance_locked(user_id, provenance)
            proposal_ids = self.restore_personalization_proposals_locked(
                user_id, personalization_proposals
            )
            self.restore_personalization_correction_patterns_locked(
                user_id, personalization_correction_patterns, proposal_ids
            )
            self.restore_calendar_locked(user_id, calendar_events)
            self.restore_notification_controls_locked(user_id, notification_controls)
            counts = {
                "memories": len(memories),
                "tasks": len(tasks),
                "approvals": len(approvals),
                "long_tasks": len(long_tasks),
                "notifications": len(notifications),
                "files": len(files),
                "goals": len(goals),
                "conversation_turns": len(conversation_turns),
                "brief_outbox": len(brief_outbox),
            }
            # Keep the established counts shape for older/empty backups.
            for name in ("people", "personal_preferences", "personal_promises"):
                if provenance[name]:
                    counts[name] = len(provenance[name])
            if calendar_events:
                counts["calendar_events"] = len(calendar_events)
            if notification_controls:
                counts["notification_type_preferences"] = len(notification_controls)
            if restored_missed_promises:
                counts["missed_promise_states"] = restored_missed_promises
            if personalization_proposals:
                counts["personalization_proposals"] = len(personalization_proposals)
            if personalization_correction_patterns:
                counts["personalization_correction_patterns"] = len(
                    personalization_correction_patterns
                )
            self._audit_locked(user_id, "backup.restored", counts, now)
        return counts

    @staticmethod
    def _text(item: dict[str, Any], key: str, maximum: int) -> str:
        value = item.get(key)
        if not isinstance(value, str) or not value or len(value) > maximum:
            raise StoreError(f"invalid backup field: {key}")
        return value

    @staticmethod
    def _number(item: dict[str, Any], key: str, *, optional: bool = False) -> float | None:
        value = item.get(key)
        if value is None and optional:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise StoreError(f"invalid backup number: {key}")
        if not math.isfinite(value):
            raise StoreError(f"invalid backup number: {key}")
        return float(value)

    @classmethod
    def _validate_backup_memory(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid memory backup")
        confidence = cls._number(item, "confidence")
        if confidence is None or not 0 <= confidence <= 1:
            raise StoreError("invalid memory confidence")
        category = item.get("category", "fact")
        origin = item.get("origin", "stated")
        if not isinstance(category, str) or not category or len(category) > 80:
            raise StoreError("invalid memory category backup")
        if not isinstance(origin, str) or origin not in {"stated", "inferred", "imported"}:
            raise StoreError("invalid memory origin backup")
        person = item.get("person")
        source_turn = item.get("source_turn")
        review_reason = item.get("review_reason")
        for value, maximum, label in (
            (person, 120, "person"), (source_turn, 200, "source turn"),
            (review_reason, 500, "review reason"),
        ):
            if value is not None and (not isinstance(value, str) or len(value) > maximum):
                raise StoreError(f"invalid memory {label} backup")
        consent = item.get("consent", True)
        if not isinstance(consent, bool):
            raise StoreError("invalid memory consent backup")
        revision = item.get("revision", 1)
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise StoreError("invalid memory revision backup")
        created_at = cls._number(item, "created_at")
        return {
            "key": cls._text(item, "key", 120),
            "value": cls._text(item, "value", 10_000),
            "source": cls._text(item, "source", 200),
            "confidence": confidence,
            "created_at": created_at,
            "updated_at": cls._number(item, "updated_at"),
            "category": category,
            "person": person,
            "source_turn": source_turn,
            "origin": origin,
            "consent": consent,
            "confirmed_at": cls._number(item, "confirmed_at", optional=True)
            if "confirmed_at" in item else (created_at if consent else None),
            "revision": revision,
            "review_reason": review_reason,
        }

    @classmethod
    def _validate_backup_memory_snapshot(cls, item: Any) -> dict[str, Any] | None:
        if item is None:
            return None
        if not isinstance(item, dict):
            raise StoreError("invalid memory snapshot backup")
        normalized = cls._validate_backup_memory(
            {
                "key": item.get("memory_key"),
                "value": item.get("value"),
                "source": item.get("source"),
                "confidence": item.get("confidence"),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "category": item.get("category", "fact"),
                "person": item.get("person"),
                "source_turn": item.get("source_turn"),
                "origin": item.get("origin", "stated"),
                "consent": item.get("consent", True),
                "confirmed_at": item.get("confirmed_at"),
                "revision": item.get("revision", 1),
                "review_reason": item.get("review_reason"),
            }
        )
        return {
            "memory_key": normalized["key"],
            "value": normalized["value"],
            "source": normalized["source"],
            "confidence": normalized["confidence"],
            "created_at": normalized["created_at"],
            "updated_at": normalized["updated_at"],
            "category": normalized["category"],
            "person": normalized["person"],
            "source_turn": normalized["source_turn"],
            "origin": normalized["origin"],
            "consent": normalized["consent"],
            "confirmed_at": normalized["confirmed_at"],
            "revision": normalized["revision"],
            "review_reason": normalized["review_reason"],
        }

    @classmethod
    def _validate_backup_memory_history(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid memory history backup")
        action = item.get("action")
        if not isinstance(action, str) or action not in {"created", "corrected", "undone", "deleted"}:
            raise StoreError("invalid memory history action")
        return {
            "memory_key": cls._text(item, "memory_key", 120),
            "action": action,
            "before_snapshot": cls._validate_backup_memory_snapshot(item.get("before_snapshot")),
            "after_snapshot": cls._validate_backup_memory_snapshot(item.get("after_snapshot")),
            "created_at": cls._number(item, "created_at"),
            "undone_at": cls._number(item, "undone_at", optional=True),
        }

    @classmethod
    def _validate_backup_memory_derivative(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid memory derivative backup")
        kind = item.get("kind")
        status = item.get("status")
        if (
            not isinstance(kind, str) or not isinstance(status, str)
            or kind not in {"task", "notification", "brief"}
            or status not in {"active", "needs_review", "invalidated"}
        ):
            raise StoreError("invalid memory derivative backup")
        return {
            "memory_key": cls._text(item, "memory_key", 120),
            "kind": kind,
            "reference_id": cls._text(item, "reference_id", 180),
            "title": cls._text(item, "title", 500),
            "status": status,
            "created_at": cls._number(item, "created_at"),
            "updated_at": cls._number(item, "updated_at"),
        }

    @classmethod
    def _validate_backup_task(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid task backup")
        status = item.get("status")
        if status not in {"pending", "fired", "done", "cancelled"}:
            raise StoreError("invalid task status")
        task_id = item.get("id")
        if task_id is not None and (
            not isinstance(task_id, str) or not task_id or len(task_id) > 180
        ):
            raise StoreError("invalid task id")
        repeat = cls._validated_repeat(item.get("repeat_minutes", 0))
        due_at = cls._number(item, "due_at")
        recurrence = item.get("recurrence")
        timezone_name = item.get("timezone", DEFAULT_TIMEZONE)
        repeat, recurrence, timezone_name, generated_anchor = cls._recurrence_values(
            due_at, repeat, recurrence, timezone_name
        )
        anchor = item.get("recurrence_anchor")
        if recurrence in {"daily", "weekly"}:
            if anchor is None:
                anchor = generated_anchor
            else:
                try:
                    parse_recurrence_anchor(anchor)
                except ScheduleError as exc:
                    raise StoreError(str(exc)) from exc
        elif recurrence == "interval" and anchor is not None:
            # An interval anchor records the series phase left by a
            # single-occurrence move; keep it so restore does not
            # silently shift the series to the moved occurrence.
            try:
                parse_recurrence_anchor(anchor)
            except ScheduleError as exc:
                raise StoreError(str(exc)) from exc
        else:
            anchor = None
        list_name = cls._text(item, "list_name", 80) if item.get("list_name") is not None else "personal"
        priority = item.get("priority", 0)
        if isinstance(priority, bool) or not isinstance(priority, int) or not -100 <= priority <= 100:
            raise StoreError("invalid task priority backup")
        position = item.get("position", 0)
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            raise StoreError("invalid task position backup")
        idempotency_key = item.get("idempotency_key")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 200
        ):
            raise StoreError("invalid task idempotency key backup")
        completed_at = cls._number(item, "completed_at", optional=True)
        review_reason = item.get("review_reason")
        if review_reason is not None and (
            not isinstance(review_reason, str) or len(review_reason) > 500
        ):
            raise StoreError("invalid task review reason backup")
        raw_occurrences = item.get("occurrences", [])
        if not isinstance(raw_occurrences, list) or len(raw_occurrences) > 1000:
            raise StoreError("invalid task occurrences backup")
        occurrences = []
        for occurrence in raw_occurrences:
            if not isinstance(occurrence, dict):
                raise StoreError("invalid task occurrence backup")
            occurrence_status = occurrence.get("status")
            if occurrence_status not in {"pending", "fired", "completed", "cancelled"}:
                raise StoreError("invalid task occurrence status")
            occurrences.append(
                {
                    "occurrence_key": cls._text(occurrence, "occurrence_key", 300),
                    "due_at": cls._number(occurrence, "due_at"),
                    "status": occurrence_status,
                    "created_at": cls._number(occurrence, "created_at"),
                    "completed_at": cls._number(occurrence, "completed_at", optional=True),
                }
            )
        return {
            "id": task_id,
            "title": cls._text(item, "title", 500),
            "due_at": due_at,
            "status": status,
            "repeat_minutes": repeat,
            "recurrence": recurrence,
            "timezone": timezone_name,
            "recurrence_anchor": anchor,
            "created_at": cls._number(item, "created_at"),
            "updated_at": cls._number(item, "updated_at"),
            "last_fired_at": cls._number(item, "last_fired_at", optional=True),
            "list_name": list_name,
            "priority": priority,
            "position": position,
            "idempotency_key": idempotency_key.strip() if idempotency_key else None,
            "completed_at": completed_at,
            "review_reason": review_reason,
            "occurrences": occurrences,
        }

    @classmethod
    def _validate_backup_task_history(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid task history backup")
        action = item.get("action")
        if action not in {
            "created", "updated", "rescheduled", "deleted",
            "occurrence.completed", "occurrence.rescheduled", "occurrence.cancelled",
            "memory.invalidated",
        }:
            raise StoreError("invalid task history action")
        return {
            "task_id": cls._text(item, "task_id", 180),
            "action": action,
            "before_snapshot": cls._validate_backup_snapshot(item.get("before_snapshot")),
            "after_snapshot": cls._validate_backup_snapshot(item.get("after_snapshot")),
            "created_at": cls._number(item, "created_at"),
            "undone_at": cls._number(item, "undone_at", optional=True),
        }

    @classmethod
    def _validate_backup_snapshot(cls, item: Any) -> dict[str, Any] | None:
        if item is None:
            return None
        if not isinstance(item, dict) or not isinstance(item.get("task"), dict):
            raise StoreError("invalid task snapshot")
        # Validate without normalizing away fields used by exact undo comparisons.
        # A restored snapshot must remain structurally identical to a live snapshot.
        cls._validate_backup_task(item["task"])
        raw_occurrences = item.get("occurrences", [])
        raw_notifications = item.get("notifications", [])
        if not isinstance(raw_occurrences, list) or not isinstance(raw_notifications, list):
            raise StoreError("invalid task snapshot rows")
        if len(raw_occurrences) > 1000 or len(raw_notifications) > 1000:
            raise StoreError("invalid task snapshot size")
        for occurrence in raw_occurrences:
            if not isinstance(occurrence, dict):
                raise StoreError("invalid task snapshot occurrence")
            cls._text(occurrence, "occurrence_key", 300)
            cls._number(occurrence, "due_at")
            cls._number(occurrence, "created_at")
            cls._number(occurrence, "completed_at", optional=True)
            if occurrence.get("status") not in {"pending", "fired", "completed", "cancelled"}:
                raise StoreError("invalid task snapshot occurrence status")
        for notification in raw_notifications:
            cls._validate_backup_notification(notification)
        return {
            "task": item["task"],
            "occurrences": raw_occurrences,
            "notifications": raw_notifications,
        }

    @classmethod
    def _validate_backup_preferences(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid notification preferences backup")
        timezone_name = item.get("timezone", DEFAULT_TIMEZONE)
        try:
            get_zone(timezone_name)
        except ScheduleError as exc:
            raise StoreError(str(exc)) from exc
        enabled = item.get("quiet_enabled", False)
        if isinstance(enabled, bool):
            enabled = enabled
        elif enabled in (0, 1):
            enabled = bool(enabled)
        else:
            raise StoreError("invalid quiet-enabled preference")
        start = cls._preference_minute(item.get("quiet_start"), "quiet_start")
        end = cls._preference_minute(item.get("quiet_end"), "quiet_end")
        if (start is None) != (end is None):
            raise StoreError("quiet start and end must be provided together")
        if enabled and (start is None or end is None or start == end):
            raise StoreError("enabled quiet hours need two different times")
        return {
            "timezone": timezone_name.strip(),
            "quiet_enabled": enabled,
            "quiet_start": start,
            "quiet_end": end,
            "updated_at": cls._number(item, "updated_at", optional=True),
        }

    @classmethod
    def _validate_backup_goal(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid goal backup")
        title = cls._text(item, "title", 500)
        description = item.get("description", "")
        if not isinstance(description, str) or len(description) > 5000:
            raise StoreError("invalid goal description backup")
        status = item.get("status", "active")
        if not isinstance(status, str) or status not in GOAL_STATUSES:
            raise StoreError("invalid goal status backup")
        progress = item.get("progress", 0)
        if isinstance(progress, bool) or not isinstance(progress, int):
            raise StoreError("invalid goal progress backup")
        target_at = cls._number(item, "target_at", optional=True)
        completed_at = cls._number(item, "completed_at", optional=True)
        values = cls._goal_values(title, description, target_at, status, progress, completed_at)
        goal_id = item.get("id")
        if goal_id is not None and (
            not isinstance(goal_id, str) or not goal_id or len(goal_id) > 180
        ):
            raise StoreError("invalid goal id backup")
        return {
            "id": goal_id,
            **values,
            "created_at": cls._number(item, "created_at"),
            "updated_at": cls._number(item, "updated_at"),
        }

    @classmethod
    def _validate_backup_goal_history(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid goal history backup")
        action = item.get("action")
        if action not in {"created", "updated", "completed", "archived", "reopened", "deleted", "undone"}:
            raise StoreError("invalid goal history action")
        return {
            "goal_id": cls._text(item, "goal_id", 180),
            "action": action,
            "before_snapshot": cls._validate_backup_goal_snapshot(item.get("before_snapshot")),
            "after_snapshot": cls._validate_backup_goal_snapshot(item.get("after_snapshot")),
            "created_at": cls._number(item, "created_at"),
        }

    @classmethod
    def _validate_backup_goal_snapshot(cls, item: Any) -> dict[str, Any] | None:
        if item is None:
            return None
        if not isinstance(item, dict):
            raise StoreError("invalid goal snapshot")
        # Validate the goal fields without normalizing the snapshot away.
        cls._goal_values(
            item.get("title"), item.get("description", ""), item.get("target_at"),
            item.get("status"), item.get("progress"), item.get("completed_at"),
        )
        goal_id = item.get("id")
        if goal_id is not None and (
            not isinstance(goal_id, str) or not goal_id or len(goal_id) > 180
        ):
            raise StoreError("invalid goal snapshot id")
        return item

    @classmethod
    def _validate_backup_long_task_history(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid long-task history backup")
        action = item.get("action")
        if action not in {
            "created", "running", "paused", "cancelled",
            "interrupted", "step_completed", "completed",
            "renamed", "deleted", "undone", "step_added", "step_removed",
        }:
            raise StoreError("invalid long-task history action")
        return {
            "long_task_id": cls._text(item, "long_task_id", 180),
            "action": action,
            "before_snapshot": cls._validate_backup_long_task_snapshot(
                item.get("before_snapshot")),
            "after_snapshot": cls._validate_backup_long_task_snapshot(
                item.get("after_snapshot")),
            "created_at": cls._number(item, "created_at"),
        }

    @classmethod
    def _validate_backup_long_task_snapshot(
        cls, item: Any
    ) -> dict[str, Any] | None:
        if item is None:
            return None
        if not isinstance(item, dict):
            raise StoreError("invalid long-task snapshot")
        if item.get("status") not in LONG_TASK_STATUSES:
            raise StoreError("invalid long-task snapshot status")
        current_step = item.get("current_step")
        total_steps = item.get("total_steps")
        if (
            isinstance(current_step, bool)
            or not isinstance(current_step, int)
            or isinstance(total_steps, bool)
            or not isinstance(total_steps, int)
            or not 0 <= current_step <= total_steps <= 20
        ):
            raise StoreError("invalid long-task snapshot progress")
        return {
            "title": cls._text(item, "title", 200),
            "status": item["status"],
            "current_step": current_step,
            "total_steps": total_steps,
        }

    @classmethod
    def _validate_backup_brief_schedule(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid brief schedule backup")
        enabled = item.get("enabled")
        interval = item.get("interval_minutes")
        if not isinstance(enabled, bool) or isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= MAX_REPEAT_MINUTES:
            raise StoreError("invalid brief schedule backup")
        return {
            "enabled": enabled,
            "interval_minutes": interval,
            "next_at": cls._number(item, "next_at"),
            "updated_at": cls._number(item, "updated_at"),
        }

    @classmethod
    def _validate_backup_brief_outbox(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid brief outbox backup")
        status = item.get("status")
        if status not in {"pending", "claimed"}:
            raise StoreError("invalid brief outbox status")
        claimed_at = cls._number(item, "claimed_at", optional=True)
        if status == "claimed" and claimed_at is None:
            raise StoreError("claimed brief backup needs a claim time")
        if status == "pending" and claimed_at is not None:
            raise StoreError("pending brief backup cannot have a claim time")
        item_id = item.get("id")
        if item_id is not None and (
            not isinstance(item_id, str) or not item_id or len(item_id) > 180
        ):
            raise StoreError("invalid brief outbox id")
        return {
            "due_at": cls._number(item, "due_at"),
            "status": status,
            "created_at": cls._number(item, "created_at"),
            "claimed_at": claimed_at,
        }

    @classmethod
    def _validate_backup_conversation_preferences(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid conversation preferences backup")
        enabled = item.get("enabled", False)
        max_turns = item.get("max_turns", 20)
        if not isinstance(enabled, bool) or isinstance(max_turns, bool) or not isinstance(max_turns, int) or not 1 <= max_turns <= MAX_CONVERSATION_TURNS:
            raise StoreError("invalid conversation preferences backup")
        return {
            "enabled": enabled,
            "max_turns": max_turns,
            "updated_at": cls._number(item, "updated_at", optional=True),
        }

    @classmethod
    def _validate_backup_conversation_turn(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid conversation turn backup")
        role = item.get("role")
        if role not in {"user", "assistant"}:
            raise StoreError("invalid conversation role backup")
        content = item.get("content")
        maximum = 4000 if role == "user" else 10000
        if not isinstance(content, str) or not content.strip() or len(content) > maximum:
            raise StoreError("invalid conversation content backup")
        context = item.get("context", {})
        if not isinstance(context, dict) or len(canonical_json(context)) > 10000:
            raise StoreError("invalid conversation context backup")
        return {
            "role": role, "content": content, "context": context,
            "created_at": cls._number(item, "created_at"),
        }

    @classmethod
    def _validate_backup_file(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid file backup")
        name = cls._text(item, "name", 180)
        if (
            name != name.strip()
            or name.replace("\\", "/").split("/")[-1] != name
            or any(ord(character) < 32 for character in name)
        ):
            raise StoreError("invalid file name backup")
        mime = cls._text(item, "mime", 100)
        content = item.get("content")
        if not isinstance(content, str):
            raise StoreError("invalid file content backup")
        encoding = item.get("content_encoding", "utf8")
        if encoding not in {"utf8", "base64"}:
            raise StoreError("invalid file encoding backup")
        try:
            from .documents import prepare_document, structural_overview

            prepared = prepare_document(name, mime, content, content_encoding=encoding)
        except Exception as exc:
            raise StoreError("unsafe or invalid file in backup") from exc
        declared_format = item.get("format", prepared["format"])
        if declared_format != prepared["format"]:
            raise StoreError("file format does not match backup content")
        size = item.get("size_bytes", prepared["size_bytes"])
        if isinstance(size, bool) or not isinstance(size, int) or size != prepared["size_bytes"]:
            raise StoreError("file size does not match backup content")
        digest = item.get("sha256", prepared["sha256"])
        if digest != prepared["sha256"]:
            raise StoreError("file hash does not match backup content")
        overview = structural_overview(prepared)
        if "overview" in item and item["overview"] != overview:
            raise StoreError("file overview does not match backup content")
        if item.get("safety_status", "safe") != "safe":
            raise StoreError("quarantined files cannot be restored")
        retain_extracted = item.get("retain_extracted_text", False)
        if not isinstance(retain_extracted, bool):
            raise StoreError("invalid file retention backup")
        retention_expires_at = (
            cls._number(item, "retention_expires_at", optional=True)
            if "retention_expires_at" in item else None
        )
        created_at = cls._number(item, "created_at")
        if retain_extracted:
            if retention_expires_at is None or retention_expires_at <= created_at:
                raise StoreError("retained file backup needs a valid future expiry")
        elif retention_expires_at is not None:
            raise StoreError("disabled file retention cannot have an expiry")
        file_id = item.get("id")
        if file_id is not None and (
            not isinstance(file_id, str) or not file_id or len(file_id) > 180
        ):
            raise StoreError("invalid file id backup")
        return {
            "id": file_id,
            "name": name,
            "mime": mime,
            "content": prepared["content"],
            "content_encoding": prepared["content_encoding"],
            "format": prepared["format"],
            "size_bytes": prepared["size_bytes"],
            "sha256": prepared["sha256"],
            "overview": overview,
            "created_at": created_at,
            "retain_extracted_text": retain_extracted,
            "retention_expires_at": retention_expires_at,
        }

    @classmethod
    def _validate_backup_notification(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid notification backup")
        status = item.get("status")
        if status not in NOTIFICATION_STATUSES:
            raise StoreError("invalid notification status")
        history = item.get("history", [])
        if not isinstance(history, list) or len(history) > 1000:
            raise StoreError("invalid notification history")
        validated_history = []
        for event in history:
            if not isinstance(event, dict):
                raise StoreError("invalid notification history event")
            action = event.get("action")
            if action not in {"snoozed", "snooze_delivered", "read", "cancelled", "rescheduled"}:
                raise StoreError("invalid notification history action")
            validated_history.append(
                {
                    "action": action,
                    "original_due_at": cls._number(event, "original_due_at"),
                    "due_at": cls._number(event, "due_at"),
                    "created_at": cls._number(event, "created_at"),
                }
            )
        notification_id = item.get("id")
        if notification_id is not None and (
            not isinstance(notification_id, str) or not notification_id or len(notification_id) > 180
        ):
            raise StoreError("invalid notification id backup")
        return {
            "id": notification_id,
            "task_id": cls._text(item, "task_id", 180),
            "occurrence_key": cls._text(item, "occurrence_key", 300),
            "title": cls._text(item, "title", 500),
            "original_due_at": cls._number(item, "original_due_at"),
            "due_at": cls._number(item, "due_at"),
            "status": status,
            "created_at": cls._number(item, "created_at"),
            "read_at": cls._number(item, "read_at", optional=True),
            "snoozed_until": cls._number(item, "snoozed_until", optional=True),
            "history": validated_history,
        }

    @classmethod
    def _validate_backup_long_task(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise StoreError("invalid long-task backup")
        steps = item.get("steps")
        if (
            not isinstance(steps, list)
            or not 1 <= len(steps) <= 20
            or any(not isinstance(step, str) or not step.strip() or len(step) > 200 for step in steps)
        ):
            raise StoreError("invalid long-task steps")
        current_step = item.get("current_step")
        if (
            isinstance(current_step, bool)
            or not isinstance(current_step, int)
            or not 0 <= current_step <= len(steps)
        ):
            raise StoreError("invalid long-task progress")
        status = item.get("status")
        if status not in LONG_TASK_STATUSES:
            raise StoreError("invalid long-task status")
        effects = item.get("effects", [])
        if (
            not isinstance(effects, list)
            or any(isinstance(index, bool) or not isinstance(index, int) for index in effects)
            or len(set(effects)) != len(effects)
            or set(effects) != set(range(current_step))
        ):
            raise StoreError("invalid long-task effect ledger")
        created_at = cls._number(item, "created_at")
        updated_at = cls._number(item, "updated_at")
        tools = item.get("tools", [])
        if not isinstance(tools, list) or len(tools) > len(steps):
            raise StoreError("invalid long-task tool backup")
        from .tools import LONG_TASK_ATTACH_TOOLS, normalize_tool_call

        validated_tools = []
        seen_steps: set[int] = set()
        for tool in tools:
            if not isinstance(tool, dict):
                raise StoreError("invalid long-task tool backup")
            step_index = tool.get("step_index")
            if (
                isinstance(step_index, bool) or not isinstance(step_index, int)
                or not 0 <= step_index < len(steps) or step_index in seen_steps
            ):
                raise StoreError("invalid long-task tool step")
            seen_steps.add(step_index)
            tool_name = tool.get("tool")
            if tool_name not in LONG_TASK_ATTACH_TOOLS:
                raise StoreError("long-task backup contains a non-allowlisted tool")
            tool_name, arguments = normalize_tool_call(
                tool_name, tool.get("arguments"), created_at
            )
            tool_status = tool.get("status")
            if tool_status not in {"pending", "completed"}:
                raise StoreError("invalid long-task tool status")
            result = tool.get("result")
            if tool_status == "completed" and not isinstance(result, dict):
                raise StoreError("completed tool backup needs a result")
            if tool_status == "pending" and result is not None:
                raise StoreError("pending tool backup cannot contain a result")
            if tool_status == "completed" and step_index not in effects:
                raise StoreError("completed tool backup is missing its effect")
            if result is not None and len(canonical_json(result).encode("utf-8")) > 4000:
                raise StoreError("tool result exceeds the backup safety bound")
            validated_tools.append({
                "step_index": step_index,
                "tool": tool_name,
                "arguments": arguments,
                "status": tool_status,
                "result": result,
                "created_at": cls._number(tool, "created_at"),
                "updated_at": cls._number(tool, "updated_at"),
            })
        item_id = item.get("id")
        if item_id is not None and (
            not isinstance(item_id, str) or not item_id or len(item_id) > 180
        ):
            raise StoreError("invalid long-task backup id")
        return {
            "id": item_id,
            "title": cls._text(item, "title", 200),
            "steps": steps,
            "current_step": current_step,
            "status": status,
            "created_at": created_at,
            "updated_at": updated_at,
            "started_at": cls._number(item, "started_at", optional=True),
            "completed_at": cls._number(item, "completed_at", optional=True),
            "effects": effects,
            "tools": validated_tools,
        }

    @classmethod
    def _validate_backup_approval(cls, item: Any) -> dict[str, Any]:
        if not isinstance(item, dict) or not isinstance(item.get("payload"), dict):
            raise StoreError("invalid approval backup")
        status = item.get("status")
        if status not in {"pending", "approved", "used", "expired", "invalidated", "rejected"}:
            raise StoreError("invalid approval status")
        payload_hash = sha256(canonical_json(item["payload"]))
        given = item.get("payload_hash")
        if given not in (None, payload_hash) and not (
            isinstance(given, str) and given.startswith("v2:")
        ):
            raise StoreError("approval payload hash mismatch")
        if isinstance(given, str) and given.startswith("v2:"):
            payload_hash = given
        return {
            "action": cls._text(item, "action", 120),
            "payload": item["payload"],
            "payload_hash": payload_hash,
            "expires_at": cls._number(item, "expires_at"),
            "status": status,
            "created_at": cls._number(item, "created_at"),
            "used_at": cls._number(item, "used_at", optional=True),
        }
