"""Quota control (external review 5:43, item 11): a daily per-chat turn budget so one chat
(mistake, loop or abuse) cannot burn the shared free-tier model keys. The counter lives in app.db
(per chat, per local day) and the owner is counted but never blocked. Over the limit the bot says
so plainly and stops answering until midnight; it never pretends the message was handled."""
import threading
import time
from pathlib import Path

from app.migrate import durable_connect, migrate, sql_step

USER_DAILY_LIMIT = 200  # turns per chat per local day; the owner is exempt


class Quota:
    def __init__(self, path: str | Path, clock=time.time, limit: int = USER_DAILY_LIMIT):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db, self._lock, self.clock, self.limit = durable_connect(path), threading.Lock(), clock, limit
        migrate(self._db, "quota", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS quotas(chat_id INTEGER, day TEXT, turns INTEGER DEFAULT 0, PRIMARY KEY(chat_id, day))"))])

    def _day(self) -> str:
        lt = time.localtime(self.clock())
        return f"{lt.tm_year:04d}-{lt.tm_mon:02d}-{lt.tm_mday:02d}"

    def hit(self, chat_id: int, exempt: bool = False) -> tuple[bool, int]:
        """Count one turn. Returns (allowed, turns_today). Exempt chats are counted but never blocked."""
        with self._lock:
            self._db.execute("INSERT INTO quotas(chat_id,day,turns) VALUES(?,?,1) "
                             "ON CONFLICT(chat_id,day) DO UPDATE SET turns=turns+1", (chat_id, self._day()))
            self._db.commit()
            n = self._db.execute("SELECT turns FROM quotas WHERE chat_id=? AND day=?",
                                 (chat_id, self._day())).fetchone()[0]
        return (exempt or n <= self.limit), n

    def today(self, chat_id: int) -> int:
        r = self._db.execute("SELECT turns FROM quotas WHERE chat_id=? AND day=?",
                             (chat_id, self._day())).fetchone()
        return r[0] if r else 0

    def over_line(self) -> str:
        return f"وصلت لحد الاستخدام اليومي ({self.limit} رسالة). العداد بينصفّر بكرا، وإذا في شي ضروري المالك بيقدر يسأل عنه."
