"""Webhook edge guards (external review item 3): update_id dedup.

Telegram retries a webhook until it gets a 200; without dedup a retry (or a crash between processing
and responding) runs the handler twice - a reminder saved twice, a reply sent twice. Seen ids live in
SQLite (not memory: a restart must not open the window again) and are pruned after 48h.
Fail-open choice: never blocks an update on a DB error, the bot answering twice beats not answering."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from app.migrate import migrate, sql_step

TTL = 48 * 3600


class UpdateGuard:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "updates_seen", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS updates_seen(bot TEXT, update_id INTEGER, ts REAL, PRIMARY KEY(bot, update_id))"))])

    def is_dup(self, bot: str, update_id: int) -> bool:
        """True when this (bot, update_id) was already seen; records it otherwise."""
        try:
            with self.lock:
                self.db.execute("DELETE FROM updates_seen WHERE ts<?", (time.time() - TTL,))  # prune first: expired ids are reusable
                c = self.db.execute("INSERT OR IGNORE INTO updates_seen VALUES(?,?,?)", (bot, update_id, time.time()))
                self.db.commit()
                return c.rowcount == 0
        except Exception:
            return False
