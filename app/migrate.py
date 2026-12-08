"""Tiny schema-version runner for our SQLite stores (tree 1.2.2).

Each store has its own step sequence, but several stores can share ONE database file (data/app.db), so
the applied version is tracked per store key in a bookkeeping table, never in PRAGMA user_version
(file-global: one store's version would suppress another store's steps). Each step runs only when its
version is newer than the stored one. Steps must be idempotent: existing deployments have no recorded
version with their tables already present, so a baseline step is CREATE TABLE IF NOT EXISTS and a
column step checks table_info first. Table and column names are code constants here, never user input."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable

Step = tuple[int, Callable[[sqlite3.Connection], None]]


def sql_step(sql: str) -> Callable[[sqlite3.Connection], None]:
    def run(db: sqlite3.Connection) -> None:
        db.executescript(sql)
    return run


def add_column_step(table: str, column_ddl: str) -> Callable[[sqlite3.Connection], None]:
    """ALTER TABLE ADD COLUMN only when the column is missing (safe on already-migrated databases)."""
    name = column_ddl.split()[0]

    def run(db: sqlite3.Connection) -> None:
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if name not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column_ddl}")
    return run


def durable_connect(path) -> "sqlite3.Connection":
    """Item 7 (durability): WAL + NORMAL sync + 5s busy timeout on every store connection.
    Many stores share app.db from separate connections: without WAL one writer blocks every reader,
    and without busy_timeout a brief overlap raised 'database is locked' (crash loops on restart)."""
    import sqlite3 as _s
    from pathlib import Path as _P
    if str(path) != ":memory:":
        _P(str(path)).parent.mkdir(parents=True, exist_ok=True)
    c = _s.connect(str(path), check_same_thread=False)
    if str(path) != ":memory:":
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=5000")
    return c


def migrate(db: sqlite3.Connection, store: str, steps: list[Step]) -> int:
    """Apply pending steps for one store in version order. Returns the store's final version."""
    db.execute("CREATE TABLE IF NOT EXISTS _schema_migrations(store TEXT PRIMARY KEY, version INTEGER)")
    row = db.execute("SELECT version FROM _schema_migrations WHERE store=?", (store,)).fetchone()
    have = row[0] if row else 0
    for version, run in sorted(steps, key=lambda s: s[0]):
        if version <= have:
            continue
        run(db)
        db.execute("INSERT INTO _schema_migrations(store,version) VALUES(?,?) "
                   "ON CONFLICT(store) DO UPDATE SET version=excluded.version", (store, version))
        have = version
    db.commit()
    return have
