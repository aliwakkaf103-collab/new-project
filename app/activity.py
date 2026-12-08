"""Activity log + «شو عملت اليوم» (external review 5:43, item 11): the owner can ask the bot what it
did today and get an honest count of replies plus the administrative actions it took (kill switch,
whitelist changes, approval decisions). The log lives in app.db so it survives redeploys; entries are
kind + short detail, never message text, and pass through the secret redactor."""
import re
import threading
import time
from pathlib import Path

from app.logging_setup import redact
from app.migrate import durable_connect, migrate, sql_step

_ASK = re.compile(r"^(?:شو\s+(?:عملت|سويت)|ماذا\s+فعلت)\s+(?:اليوم|هليوم)[؟?]*$")


class ActivityLog:
    def __init__(self, path: str | Path, clock=time.time):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db, self._lock, self.clock = durable_connect(path), threading.Lock(), clock
        migrate(self._db, "activity", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, detail TEXT)"))])

    def record(self, kind: str, detail: str = "") -> None:
        try:
            with self._lock:
                self._db.execute("INSERT INTO activity(ts,kind,detail) VALUES(?,?,?)",
                                 (self.clock(), kind, redact(detail)[:200]))
                self._db.commit()
        except Exception:  # logging must never break the action it records
            pass

    def since(self, ts: float) -> list[tuple[float, str, str]]:
        return self._db.execute("SELECT ts,kind,detail FROM activity WHERE ts>=? ORDER BY ts", (ts,)).fetchall()

    @staticmethod
    def day_start(now: float | None = None) -> float:
        lt = time.localtime(now if now is not None else time.time())
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


_KIND_LABEL = {
    "killswitch": "مفتاح الإيقاف",
    "whitelist": "القائمة المسموحة",
    "approval": "موافقات الأزرار",
}


class ActivitySkill:
    """Owner-only «شو عملت اليوم»: reply count from the conversation log + grouped admin actions."""

    def __init__(self, activity: ActivityLog, convlog, is_owner):
        self.activity, self.convlog, self.is_owner = activity, convlog, is_owner

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not _ASK.match(text.strip()):
            return None
        if not self.is_owner(chat_id):
            return "هالسؤال للمالك بس. بقدر ساعدك بغيره."
        start = ActivityLog.day_start()
        msgs = self.convlog.count_since(start) if hasattr(self.convlog, "count_since") else 0
        rows = self.activity.since(start)
        lines = [f"من بداية اليوم جاوبت على {msgs} رسالة."]
        if not rows:
            lines.append("ولا إجراء إداري (لا مفتاح إيقاف، لا تغيير بالقائمة، لا موافقات).")
            return "\n".join(lines)
        groups: dict[str, list[str]] = {}
        for _ts, kind, detail in rows:
            groups.setdefault(kind, []).append(detail)
        for kind, details in groups.items():
            label = _KIND_LABEL.get(kind, kind)
            lines.append(f"{label} ({len(details)}): " + "، ".join(d for d in details if d) or f"{label}: {len(details)}")
        return "\n".join(lines)
