"""Kill switch (external review 5:43, item 11): a runtime flag in app.db that stops the bot
answering anyone except the owner. Ali toggles it from the chat («أوقف البوت» / «شغّل البوت»);
it survives redeploys because it lives in the same SQLite file as the whitelist. The /admin API
stays up on purpose: it is how the owner inspects the bot during an incident."""
import re
import threading
import time
from pathlib import Path

from app.migrate import durable_connect, migrate, sql_step

KILL_ON = re.compile(r"^(?:[أاإ]?وقف|وقف)\s+البوت[.!؟?]*$")
KILL_OFF = re.compile(r"^(?:شغّ?ل|رجّ?ع)\s+البوت[.!؟?]*$")
MAINTENANCE_LINE = "البوت بصيانة هلق، جرّب بعد شوي."


class KillSwitch:
    def __init__(self, path: str | Path, clock=time.time, activity=None):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db, self._lock, self.clock = durable_connect(path), threading.Lock(), clock
        self._activity = activity
        migrate(self._db, "killswitch", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS flags(k TEXT PRIMARY KEY, v TEXT, ts REAL);"))])

    def enabled(self) -> bool:
        r = self._db.execute("SELECT v FROM flags WHERE k='killswitch'").fetchone()
        return bool(r and r[0] == "1")

    def set(self, on: bool) -> None:
        with self._lock:
            self._db.execute("INSERT INTO flags VALUES('killswitch',?,?) "
                             "ON CONFLICT(k) DO UPDATE SET v=excluded.v, ts=excluded.ts",
                             ("1" if on else "0", self.clock()))
            self._db.commit()
        if self._activity is not None:
            self._activity.record("killswitch", "توقف" if on else "رجع شغال")

    def changed_at(self) -> float | None:
        r = self._db.execute("SELECT ts FROM flags WHERE k='killswitch'").fetchone()
        return r[0] if r else None
