"""Durable, synthetic-only Telegram consent simulation. Not a channel adapter.

An explicit local test harness supplies an existing directory and an injected
clock. Nothing imports this from the app, catalog, bot, or Telegram design
routes. These test grants can never enable delivery or stand in for real consent.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

SIMULATION_FILENAME = "telegram-consent-simulation.sqlite3"
SIMULATED_OWNERS = ("sim-owner-a", "sim-owner-b")
SIMULATED_CHATS = ("sim-chat-a", "sim-chat-b")
SIMULATED_PURPOSES = ("sim-reminder", "sim-daily-brief")
MAX_TTL_SECONDS = 30 * 86400
MAX_AUDIT_ROWS = 100
_MAX_CLOCK = 4_102_444_800  # 2100-01-01 UTC, safely within SQLite INTEGER range.
_APP_ID = 0x52455854  # Private SQLite application ID for this simulation only.
_EVENT_ID = re.compile(r"sim-event-[1-9][0-9]{0,11}")
_SIMULATION = {
    "mode": "durable_consent_simulation",
    "enabled": False,
    "network_enabled": False,
    "sending": False,
    "messages_sent": 0,
    "live": False,
}

_SCHEMA = (
    """CREATE TABLE simulated_consent (
        owner TEXT NOT NULL, chat TEXT NOT NULL, purpose TEXT NOT NULL,
        generation INTEGER NOT NULL CHECK (generation > 0),
        state TEXT NOT NULL CHECK (state IN ('granted','expired','revoked')),
        granted_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
        CHECK (expires_at > granted_at AND updated_at >= granted_at),
        PRIMARY KEY (owner, chat, purpose)
    )""",
    """CREATE TABLE simulated_consent_events (
        seq INTEGER PRIMARY KEY,
        owner TEXT NOT NULL, chat TEXT NOT NULL, purpose TEXT NOT NULL,
        generation INTEGER NOT NULL CHECK (generation > 0),
        transition TEXT NOT NULL CHECK (transition IN ('granted','expired','revoked')),
        effective_at INTEGER NOT NULL, observed_at INTEGER NOT NULL,
        CHECK (observed_at >= effective_at)
    )""",
    """CREATE INDEX simulated_consent_events_scope
       ON simulated_consent_events (owner, chat, purpose, seq)""",
    """CREATE TABLE simulated_receipts (
        owner TEXT NOT NULL, event_id TEXT NOT NULL,
        chat TEXT NOT NULL, purpose TEXT NOT NULL,
        operation TEXT NOT NULL CHECK (operation IN ('grant','revoke')),
        ttl_seconds INTEGER, PRIMARY KEY (owner, event_id)
    )""",
    "CREATE TABLE simulated_clock (singleton INTEGER PRIMARY KEY CHECK (singleton=1), last_seen INTEGER NOT NULL)",
    "INSERT INTO simulated_clock (singleton, last_seen) VALUES (1, 0)",
)


class ConsentSimulationError(ValueError):
    """Fixed failure codes only; never echo file paths or supplied values."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _scope(chat: str, purpose: str) -> tuple[str, str]:
    if (type(chat) is not str or chat not in SIMULATED_CHATS
            or type(purpose) is not str or purpose not in SIMULATED_PURPOSES):
        raise ConsentSimulationError("unknown_synthetic_scope")
    return chat, purpose


def _validate_event(event_id: str) -> None:
    if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
        raise ConsentSimulationError("invalid_synthetic_event_id")


@dataclass(frozen=True)
class SimulatedOwnerConsent:
    """Owner bound by the local harness, never chosen from request content."""

    _store: TelegramConsentSimulation
    _owner: str

    def grant(self, chat: str, purpose: str, *, ttl_seconds: int, event_id: str) -> dict[str, Any]:
        """Record a bounded synthetic grant; a repeat never extends an active grant."""
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise ConsentSimulationError("invalid_simulated_ttl")
        return self._store._change(self._owner, chat, purpose, "grant", event_id, ttl_seconds)

    def revoke(self, chat: str, purpose: str, *, event_id: str) -> dict[str, Any]:
        """Revoke only this exact owner, chat, and purpose. No wildcard operation."""
        return self._store._change(self._owner, chat, purpose, "revoke", event_id, None)

    def lookup(self, chat: str, purpose: str) -> dict[str, Any]:
        """Observe status and materialise elapsed expiry; changed is for grant/revoke."""
        return self._store._lookup(self._owner, chat, purpose)

    def audit(self, chat: str, purpose: str, *, limit: int = 25) -> dict[str, Any]:
        """Return this scope's newest events in chronological order, no global sequence IDs."""
        if type(limit) is not int or not 1 <= limit <= MAX_AUDIT_ROWS:
            raise ConsentSimulationError("invalid_audit_limit")
        return self._store._audit(self._owner, chat, purpose, limit)


class TelegramConsentSimulation:
    """Standalone SQLite store for two known synthetic owner and chat fixtures.

    The dedicated file is opened only by an explicit local test entry point.
    No regular Rex database is migrated or reused. The simulation is disabled
    for all channel effects even when an individual simulated grant is current.
    """

    def __init__(self, directory: Path, *, clock: Callable[[], int]) -> None:
        try:
            folder = Path(directory)
            path = folder / SIMULATION_FILENAME
            if not folder.is_dir() or path.is_symlink() or (path.exists() and not path.is_file()):
                raise ConsentSimulationError("invalid_simulation_directory")
            self._db = sqlite3.connect(path, isolation_level=None, timeout=5, check_same_thread=False)
        except (OSError, sqlite3.Error, TypeError):
            raise ConsentSimulationError("simulation_storage_unavailable") from None
        self._db.row_factory = sqlite3.Row
        self._clock = clock
        self._lock = RLock()
        self._closed = False
        try:
            with self._transaction():
                file_id = self._db.execute("PRAGMA application_id").fetchone()[0]
                version = self._db.execute("PRAGMA user_version").fetchone()[0]
                if (file_id, version) != (_APP_ID, 1):
                    any_object = self._db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                    if file_id or version or any_object:
                        raise ConsentSimulationError("not_a_simulation_database")
                    for statement in _SCHEMA:
                        self._db.execute(statement)
                    self._db.execute(f"PRAGMA application_id = {_APP_ID}")
                    self._db.execute("PRAGMA user_version = 1")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> TelegramConsentSimulation:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._db.close()
                self._closed = True

    def owner(self, owner: str) -> SimulatedOwnerConsent:
        if type(owner) is not str or owner not in SIMULATED_OWNERS:
            raise ConsentSimulationError("unknown_synthetic_owner")
        return SimulatedOwnerConsent(self, owner)

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        with self._lock:
            if self._closed:
                raise ConsentSimulationError("simulation_store_closed")
            try:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    yield
                    self._db.commit()
                except BaseException:
                    self._db.rollback()
                    raise
            except sqlite3.Error:
                raise ConsentSimulationError("simulation_storage_unavailable") from None

    def _now(self) -> int:
        try:
            now = self._clock()
        except Exception:
            raise ConsentSimulationError("invalid_simulation_clock") from None
        if type(now) is not int or not 1 <= now <= _MAX_CLOCK - MAX_TTL_SECONDS:
            raise ConsentSimulationError("invalid_simulation_clock")
        last = self._db.execute("SELECT last_seen FROM simulated_clock WHERE singleton = 1").fetchone()[0]
        if now < last:
            raise ConsentSimulationError("simulation_clock_regressed")
        if now > last:
            self._db.execute("UPDATE simulated_clock SET last_seen=? WHERE singleton=1", (now,))
        return now

    @staticmethod
    def _key(owner: str, chat: str, purpose: str) -> tuple[str, str, str]:
        if type(owner) is not str or owner not in SIMULATED_OWNERS:
            raise ConsentSimulationError("unknown_synthetic_owner")
        return owner, *_scope(chat, purpose)

    def _row(self, key: tuple[str, str, str]) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT * FROM simulated_consent WHERE owner=? AND chat=? AND purpose=?", key,
        ).fetchone()

    def _record(self, key: tuple[str, str, str], generation: int, state: str, at: int, now: int) -> None:
        self._db.execute(
            "INSERT INTO simulated_consent_events (owner,chat,purpose,generation,transition,effective_at,observed_at) "
            "VALUES (?,?,?,?,?,?,?)", (*key, generation, state, at, now),
        )

    def _current(self, key: tuple[str, str, str], now: int) -> sqlite3.Row | None:
        row = self._row(key)
        if row is not None and row["state"] == "granted" and now >= row["expires_at"]:
            self._set_state(key, row, "expired", at=row["expires_at"], now=now)
            return self._row(key)
        return row

    def _set_state(self, key: tuple[str, str, str], row: sqlite3.Row, state: str, *, at: int, now: int) -> None:
        self._db.execute(
            "UPDATE simulated_consent SET state=?, updated_at=? WHERE owner=? AND chat=? AND purpose=?",
            (state, at, *key),
        )
        self._record(key, row["generation"], state, at, now)

    @staticmethod
    def _view(
        key: tuple[str, str, str], row: sqlite3.Row | None, *, changed: bool = False, replayed: bool = False,
    ) -> dict[str, Any]:
        return {
            **_SIMULATION, "owner": key[0], "chat": key[1], "purpose": key[2],
            "state": row["state"] if row is not None else "missing",
            "generation": row["generation"] if row is not None else None,
            "granted_at": row["granted_at"] if row is not None else None,
            "expires_at": row["expires_at"] if row is not None else None,
            "updated_at": row["updated_at"] if row is not None else None,
            "changed": changed, "replayed": replayed,
        }

    def _lookup(self, owner: str, chat: str, purpose: str) -> dict[str, Any]:
        key = self._key(owner, chat, purpose)
        with self._transaction():
            return self._view(key, self._current(key, self._now()))

    def _change(
        self, owner: str, chat: str, purpose: str, operation: str, event_id: str, ttl: int | None,
    ) -> dict[str, Any]:
        key = self._key(owner, chat, purpose)
        _validate_event(event_id)
        if operation not in ("grant", "revoke") or (operation == "grant") != (ttl is not None):
            raise ConsentSimulationError("invalid_simulated_operation")
        with self._transaction():
            previous = self._db.execute(
                "SELECT chat,purpose,operation,ttl_seconds FROM simulated_receipts WHERE owner=? AND event_id=?",
                (owner, event_id),
            ).fetchone()
            if previous is not None and tuple(previous) != (chat, purpose, operation, ttl):
                raise ConsentSimulationError("synthetic_event_conflict")
            now = self._now()
            current = self._current(key, now)
            if previous is not None:
                # Show the current decision, never a stale granted response from the original event.
                return self._view(key, current, replayed=True)
            changed = False
            if operation == "grant" and (current is None or current["state"] != "granted"):
                generation = 1 if current is None else current["generation"] + 1
                assert ttl is not None  # Public grant validates this before entering the store.
                self._db.execute(
                    "INSERT INTO simulated_consent VALUES (?,?,?,?,'granted',?,?,?) "
                    "ON CONFLICT(owner,chat,purpose) DO UPDATE SET generation=excluded.generation, "
                    "state=excluded.state, granted_at=excluded.granted_at, "
                    "expires_at=excluded.expires_at, updated_at=excluded.updated_at",
                    (*key, generation, now, now + ttl, now),
                )
                self._record(key, generation, "granted", now, now)
                changed = True
            elif operation == "revoke" and current is not None and current["state"] == "granted":
                self._set_state(key, current, "revoked", at=now, now=now)
                changed = True
            # Record no-op receipts too, so their replay cannot affect a newer grant.
            self._db.execute(
                "INSERT INTO simulated_receipts VALUES (?,?,?,?,?,?)",
                (owner, event_id, chat, purpose, operation, ttl),
            )
            return self._view(key, self._row(key), changed=changed)

    def _audit(self, owner: str, chat: str, purpose: str, limit: int) -> dict[str, Any]:
        key = self._key(owner, chat, purpose)
        with self._transaction():
            self._current(key, self._now())  # Observe expiry even if no status lookup happened.
            rows = self._db.execute(
                "SELECT generation,transition,effective_at,observed_at FROM simulated_consent_events "
                "WHERE owner=? AND chat=? AND purpose=? ORDER BY seq DESC LIMIT ?",
                (*key, limit + 1),
            ).fetchall()
            return {
                **_SIMULATION, "owner": owner, "chat": chat, "purpose": purpose,
                "items": [dict(row) for row in reversed(rows[:limit])],
                "truncated": len(rows) > limit,
            }
