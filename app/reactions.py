"""Telegram reactions on the bot's messages, per user (tree 14.1.4): recorded, never replied to.

A reaction is lightweight feedback («❤» on an answer landed, «👎» missed). We store the current emoji
set per (chat, message) so the project bot / operator can later answer "what did Ali react to badly";
the bot itself stays silent — reacting never triggers a reply."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from app.migrate import migrate, sql_step


class ReactionStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "reactions", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS reactions(chat_id INTEGER, message_id INTEGER, emojis TEXT, ts REAL,"
            " PRIMARY KEY(chat_id, message_id))"))])

    def set(self, chat_id: int, message_id: int, emojis: list[str]) -> None:
        with self.lock:
            if emojis:
                self.db.execute("INSERT OR REPLACE INTO reactions VALUES(?,?,?,?)",
                                (chat_id, message_id, json.dumps(emojis, ensure_ascii=False), time.time()))
            else:  # reaction removed entirely: the row goes too (current state only, no history)
                self.db.execute("DELETE FROM reactions WHERE chat_id=? AND message_id=?", (chat_id, message_id))
            self.db.commit()

    def summary(self, chat_id: int) -> dict[str, int]:
        rows = self.db.execute("SELECT emojis FROM reactions WHERE chat_id=?", (chat_id,)).fetchall()
        out: dict[str, int] = {}
        for (e,) in rows:
            for em in json.loads(e):
                out[em] = out.get(em, 0) + 1
        return out

    def drop_chat(self, chat_id: int) -> int:
        with self.lock:
            c = self.db.execute("DELETE FROM reactions WHERE chat_id=?", (chat_id,))
            self.db.commit()
            return c.rowcount
