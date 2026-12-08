"""Manageable whitelist + conversation log (SQLite). Env ids only seed the list on first run; the stored list wins after.
The admin (Ali) is always allowed and can never be removed."""
import re
import sqlite3
import threading
import time
from pathlib import Path

from app.logging_setup import redact
from app.migrate import durable_connect, migrate, sql_step


def _connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    c = durable_connect(path)
    return c


class AllowList:
    def __init__(self, path: str | Path, seed: list[int], admins: list[int], activity=None):
        self._activity = activity
        self._db, self._lock = _connect(path), threading.Lock()
        migrate(self._db, "allowlist", [(1, sql_step("""CREATE TABLE IF NOT EXISTS allowed(user_id INTEGER PRIMARY KEY, added_ts REAL);
        CREATE TABLE IF NOT EXISTS allowed_meta(k TEXT PRIMARY KEY, v TEXT);"""))])
        self.admins = set(admins)
        with self._lock:
            if not self._db.execute("SELECT 1 FROM allowed_meta WHERE k='seeded'").fetchone():
                for i in seed:
                    self._db.execute("INSERT OR IGNORE INTO allowed VALUES(?,?)", (i, time.time()))
                self._db.execute("INSERT INTO allowed_meta VALUES('seeded','1')")
            self._db.commit()
        self.ids: set[int] = set()
        self._reload()

    def _reload(self) -> None:
        rows = {r[0] for r in self._db.execute("SELECT user_id FROM allowed")}
        self.ids.clear()  # same set object: live filters keep seeing updates without a redeploy
        self.ids.update(rows | self.admins)

    def is_admin(self, uid: int) -> bool:
        return uid in self.admins

    def add(self, uid: int) -> bool:
        with self._lock:
            new = uid not in self.ids
            self._db.execute("INSERT OR IGNORE INTO allowed VALUES(?,?)", (uid, time.time()))
            self._db.commit()
            self._reload()
            if new and self._activity is not None:
                self._activity.record("whitelist", f"ضمّان {uid}")
            return new

    def remove(self, uid: int) -> bool:
        if uid in self.admins:
            return False
        with self._lock:
            had = uid in self.ids
            self._db.execute("DELETE FROM allowed WHERE user_id=?", (uid,))
            self._db.commit()
            self._reload()
            if had and self._activity is not None:
                self._activity.record("whitelist", f"شيل {uid}")
            return had

    def list(self) -> list[int]:
        return sorted(self.ids)


_ADD = re.compile(r"^(?:ضيف|اضف|أضف|زيد)\s+(?:مستخدم\s+)?(\d{5,15})$")
_DEL = re.compile(r"^(?:شيل|احذف|امسح|ازل|أزل)\s+(?:مستخدم\s+)?(\d{5,15})$")
_LIST = re.compile(r"^(?:اعرض|عرض|شو|وري)\s*(?:لي|ني)?\s*(?:ال)?(?:قائمة|قايمة|المسموحين|المشتركين)(?:\s+المسموحين)?$")


class WhitelistSkill:
    """Chat commands to manage who may use the bot. Only the admin; anyone else gets a plain refusal."""

    def __init__(self, allow: AllowList, approvals=None):
        self.allow = allow
        self.approvals = approvals  # item 6: access-granting changes execute only from the inline button

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        m_add, m_del, m_list = _ADD.match(t), _DEL.match(t), _LIST.match(t)
        if not (m_add or m_del or m_list):
            return None
        if not self.allow.is_admin(chat_id):
            return "هالأمر للمالك بس يا غالي. بقدر ساعدك بغيره."
        if m_add:
            uid = int(m_add.group(1))
            if self.approvals is not None:
                return self.approvals.wrap(chat_id, "whitelist", f"add:{uid}",
                    f"طلب ضمّان {uid} للقائمة المسموحة — هاد بيخليه يستخدم البوت. أكّد من الزر تحت (بيبطل بعد ربع ساعة):")
            return f"تمام، ضفت {uid} للقائمة." if self.allow.add(uid) else f"{uid} موجود من قبل بالقائمة."
        if m_del:
            uid = int(m_del.group(1))
            if self.allow.is_admin(uid):
                return "هاد حساب المالك، ما بينشال من القائمة."
            if self.approvals is not None:
                return self.approvals.wrap(chat_id, "whitelist", f"del:{uid}",
                    f"طلب شيل {uid} من القائمة المسموحة. أكّد من الزر تحت (بيبطل بعد ربع ساعة):")
            return f"تمام، شلت {uid} من القائمة." if self.allow.remove(uid) else f"{uid} مو بالقائمة أصلا."
        ids = self.allow.list()
        return "المسموح لهم هلق:\n" + "\n".join(f"- {i}" + (" (المالك)" if self.allow.is_admin(i) else "") for i in ids)


class ConversationLog:
    """Persistent record of user messages and bot replies, for review. Text is passed through the secret redactor."""

    def __init__(self, path: str | Path, max_len: int = 4000):
        self._db, self._lock, self.max_len = _connect(path), threading.Lock(), max_len
        migrate(self._db, "convlog", [(1, sql_step("CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, chat_id INTEGER, user_text TEXT, bot_text TEXT)"))])

    def add(self, chat_id: int, user_text: str, bot_text: str) -> None:
        try:
            with self._lock:
                self._db.execute("INSERT INTO conversations(ts,chat_id,user_text,bot_text) VALUES(?,?,?,?)",
                                 (time.time(), chat_id, redact(user_text)[: self.max_len], redact(bot_text)[: self.max_len]))
                self._db.commit()
        except Exception:  # logging must never break a reply
            pass

    def restore(self, chat_id: int, user_text: str, bot_text: str, ts: float) -> None:
        """Insert a durable-copy row if the same (chat_id, ts, user_text) is not already present (post-redeploy sync)."""
        try:
            with self._lock:
                dupe = self._db.execute("SELECT 1 FROM conversations WHERE chat_id=? AND ts=? AND user_text=?", (chat_id, ts, user_text)).fetchone()
                if not dupe:
                    self._db.execute("INSERT INTO conversations(ts,chat_id,user_text,bot_text) VALUES(?,?,?,?)", (ts, chat_id, user_text, bot_text))
                    self._db.commit()
        except Exception:
            pass

    def drop_chat(self, chat_id: int) -> int:
        """Delete every conversation row for a chat (self-test cleanup, N10)."""
        try:
            with self._lock:
                cur = self._db.execute("DELETE FROM conversations WHERE chat_id=?", (chat_id,))
                self._db.commit()
                return cur.rowcount
        except Exception:
            return 0

    def count_since(self, ts: float) -> int:
        try:
            with self._lock:
                return self._db.execute("SELECT COUNT(*) FROM conversations WHERE ts>=?", (ts,)).fetchone()[0]
        except Exception:
            return 0

    def recent(self, limit: int = 50, chat_id: int | None = None, exclude_chat: int | None = None) -> list[dict]:
        q, args = "SELECT id,ts,chat_id,user_text,bot_text FROM conversations", []
        conds = []
        if chat_id is not None:
            conds.append("chat_id=?")
            args.append(chat_id)
        if exclude_chat is not None:
            conds.append("chat_id!=?")
            args.append(exclude_chat)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(limit, 200)))
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [{"id": r[0], "ts": r[1], "chat_id": r[2], "user": r[3], "bot": r[4]} for r in rows]
