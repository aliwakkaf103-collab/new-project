"""Who is talking: the owner (Ali, TELEGRAM_ADMIN_USER_ID) keeps the owner framing; everyone else is a normal user
addressed by their own Telegram first name. Canned replies and prompts are written with "علي" in them; this is the one
place that rewrites them for other users, so no friend is ever called علي by mistake."""
import re
import sqlite3
import threading
from pathlib import Path

from app.migrate import migrate, sql_step

OWNER_NAME = "علي"
_AR = r"\u0621-\u064A"  # Arabic letters only (not the Arabic comma)
_TOKEN = re.compile(rf"(?<![\w{_AR}])علي(?![\w{_AR}])")
_BAD = re.compile(r"[^\w\s\-'.\u0600-\u06FF]", re.U)


def clean_name(raw: str | None) -> str | None:
    """Telegram first names are untrusted text that reaches prompts: keep letters/digits/space only, short."""
    if not raw:
        return None
    n = " ".join(_BAD.sub("", raw).split())[:24].strip()
    return n or None


class Profiles:
    def __init__(self, path: str | Path, owners):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "profiles", [(1, sql_step("""CREATE TABLE IF NOT EXISTS profiles(chat_id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE IF NOT EXISTS bot_names(chat_id INTEGER PRIMARY KEY, name TEXT);"""))])
        self.owners = owners  # live set (AllowList.admins)
        self._cache: dict[int, str | None] = {}

    def seen(self, chat_id: int, first_name: str | None) -> None:
        n = clean_name(first_name)
        if not n or self._cache.get(chat_id) == n:
            return
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO profiles VALUES(?,?)", (chat_id, n))
            self.db.commit()
        self._cache[chat_id] = n

    def is_owner(self, chat_id: int) -> bool:
        return chat_id in self.owners

    def name(self, chat_id: int) -> str | None:
        if chat_id not in self._cache:
            r = self.db.execute("SELECT name FROM profiles WHERE chat_id=?", (chat_id,)).fetchone()
            self._cache[chat_id] = r[0] if r else None
        return self._cache[chat_id]

    def who(self, chat_id: int) -> str:
        return OWNER_NAME if self.is_owner(chat_id) else (self.name(chat_id) or "صديقي")

    def localize(self, chat_id: int, text: str) -> str:
        """For canned replies and internal prompt text only, never for model output or user text."""
        if self.is_owner(chat_id):
            return text
        who = self.name(chat_id)
        text = re.sub(rf"\s*يا\s+علي(?![\w{_AR}])", f" يا {who}" if who else "", text)
        return _TOKEN.sub(who or "صديقي", text)

    def bot_name(self, chat_id: int) -> str | None:
        """The name this user gave the assistant (per user; None = default, unnamed)."""
        r = self.db.execute("SELECT name FROM bot_names WHERE chat_id=?", (chat_id,)).fetchone()
        return r[0] if r else None

    def set_bot_name(self, chat_id: int, raw: str | None) -> str | None:
        n = clean_name(raw)
        n = n[:20].strip() if n else None
        with self.lock:
            if n:
                self.db.execute("INSERT OR REPLACE INTO bot_names VALUES(?,?)", (chat_id, n))
            else:
                self.db.execute("DELETE FROM bot_names WHERE chat_id=?", (chat_id,))
            self.db.commit()
        return n
