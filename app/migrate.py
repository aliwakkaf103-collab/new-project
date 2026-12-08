"""Tiny schema-version runner for our SQLite stores (tree 1.2.2).

PRAGMA user_version tracks the applied steps; each step runs only when its version is newer. Steps must
be idempotent: existing deployments have user_version 0 with their tables already present, so a baseline
step is CREATE TABLE IF NOT EXISTS and a column step checks table_info first. Table and column names are
code constants here, never user input."""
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


def migrate(db: sqlite3.Connection, steps: list[Step]) -> int:
    """Apply pending steps in version order, marking user_version after each. Returns the final version."""
    have = db.execute("PRAGMA user_version").fetchone()[0]
    for version, run in sorted(steps, key=lambda s: s[0]):
        if version <= have:
            continue
        run(db)
        db.execute(f"PRAGMA user_version={int(version)}")
        have = version
    db.commit()
    return have
