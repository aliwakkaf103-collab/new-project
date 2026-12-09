"""Quiet hours (default 23:00-07:00 Damascus, per user, on by default): the bot's own initiative (price alerts, daily brief,
feeds, expiry dates, mail alerts) is held overnight and delivered as ONE morning digest. Honest scope:
- Ali's own reminders always ring on time (he set them), and owner ops / health alerts are never held (they do not pass through here).
- A message that says عاجل / مهم / urgent goes through anyway.
- Replies to Ali's messages are not proactive, so they are never touched.
- Held items live in the same sqlite file as the other stores, so a restart does not lose them.
Commands: «وقت الهدوء» (status), «طفّي وقت الهدوء», «شغّل وقت الهدوء», «وقت الهدوء من 11 لـ 7»."""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.conversation import normalize_ar
from app.migrate import durable_connect, migrate, sql_step

log = logging.getLogger("quiet")
SOURCES = {"alerts": "تنبيهات", "brief": "الملخص والمتابعات", "expiry": "تواريخ الانتهاء"}
URGENT = re.compile(r"عاجل|مهم جدا|urgent", re.I)
MAX_HELD = 100
DEFAULT = (23, 7)

STATUS = re.compile(r"^(?:شو|ايش)?\s*(?:حالة|وضع)?\s*وقت\s*الهدوء\s*[؟?]*$")
OFF = re.compile(r"^(?:طفي|طفّي|وقف|الغي|ألغي|عطل|عطّل)\s*(?:ال)?وقت\s*الهدوء$")
ON = re.compile(r"^(?:شغل|شغّل|فعل|فعّل|رجع|رجّع)\s*(?:ال)?وقت\s*الهدوء$")
SET = re.compile(r"^وقت\s*الهدوء\s*من\s*(\d{1,2})(?::00)?\s*(?:ل|لـ|الى|إلى|حتى|لحد)\s*(\d{1,2})(?::00)?$")


def in_window(hour: int, start: int, end: int) -> bool:
    return start <= hour < end if start < end else (hour >= start or hour < end)


class QuietStore:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = durable_connect(path), threading.Lock()
        migrate(self.db, "quiet", [(1, sql_step("""CREATE TABLE IF NOT EXISTS quiet_prefs(chat_id INTEGER PRIMARY KEY, enabled INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE IF NOT EXISTS quiet_held(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, source TEXT, text TEXT, ts REAL);"""))])

    def prefs(self, chat_id: int) -> tuple[bool, int, int]:
        r = self.db.execute("SELECT enabled,start,end FROM quiet_prefs WHERE chat_id=?", (chat_id,)).fetchone()
        return (bool(r[0]), r[1], r[2]) if r else (True, *DEFAULT)

    def set(self, chat_id: int, enabled: bool, start: int, end: int) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO quiet_prefs VALUES(?,?,?,?)", (chat_id, int(enabled), start, end))
            self.db.commit()

    def hold(self, chat_id: int, source: str, text: str, now: float) -> None:
        with self.lock:
            self.db.execute("INSERT INTO quiet_held(chat_id,source,text,ts) VALUES(?,?,?,?)", (chat_id, source, text, now))
            self.db.execute("DELETE FROM quiet_held WHERE chat_id=? AND id NOT IN (SELECT id FROM quiet_held WHERE chat_id=? ORDER BY id DESC LIMIT ?)",
                            (chat_id, chat_id, MAX_HELD))
            self.db.commit()

    def held(self, chat_id: int) -> list[tuple[str, str]]:
        return self.db.execute("SELECT source,text FROM quiet_held WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall()

    def clear(self, chat_id: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM quiet_held WHERE chat_id=?", (chat_id,))
            self.db.commit()

    def chats_with_held(self) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT chat_id FROM quiet_held")]


def build_digest(rows: list[tuple[str, str]]) -> str:
    out = [f"صباح الخير. خلال وقت الهدوء حجزتلك {len(rows)} إشعار:"]
    for src, text in rows[:25]:
        out.append(f"• {SOURCES.get(src, src)}: {' '.join(text.split())[:200]}")
    if len(rows) > 25:
        out.append(f"... و{len(rows) - 25} غيرهم.")
    return "\n".join(out)


class QuietHours:
    def __init__(self, store: QuietStore, tz: str = "Asia/Damascus", clock=time.time):
        self.store, self.tz, self.clock = store, ZoneInfo(tz), clock

    def hour(self) -> int:
        return datetime.fromtimestamp(self.clock(), self.tz).hour

    def is_quiet(self, chat_id: int) -> bool:
        on, a, b = self.store.prefs(chat_id)
        return on and in_window(self.hour(), a, b)

    def gate(self, send, source: str):
        """Wrap a proactive loop's send. Only alerts/brief/expiry are held; anything else (reminders, health, ops) passes."""
        async def gated(chat_id: int, text: str):
            if source in SOURCES and self.is_quiet(chat_id) and not URGENT.search(text):
                self.store.hold(chat_id, source, text, self.clock())
                return False  # held: callers must not follow up (voice alerts)
            return await send(chat_id, text)
        return gated

    async def tick(self, send) -> int:
        n = 0
        for chat_id in self.store.chats_with_held():
            if self.is_quiet(chat_id):
                continue
            try:
                await send(chat_id, build_digest(self.store.held(chat_id)))
                self.store.clear(chat_id)  # cleared only after the digest went out; a failed send retries next tick
                n += 1
            except Exception as e:  # noqa: BLE001
                log.error("quiet digest send failed: %s", type(e).__name__)
        return n

    async def run_forever(self, send, interval: float = 60.0) -> None:
        while True:
            try:
                await self.tick(send)
            except Exception as e:  # noqa: BLE001
                log.error("quiet tick failed: %s", type(e).__name__)
            await asyncio.sleep(interval)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = normalize_ar(text.strip())
        if len(t) > 60 or "الهدوء" not in t:
            return None
        on, a, b = self.store.prefs(chat_id)
        if STATUS.match(t):
            if not on:
                return "وقت الهدوء مطفي. التنبيهات والملخصات بتوصلك بأي وقت. قلّي «شغّل وقت الهدوء» لو بدك ترجعه."
            held = len(self.store.held(chat_id))
            return (f"وقت الهدوء شغّال من {a}:00 لـ {b}:00 (توقيت دمشق). بحجز تنبيهاتي وملخصاتي بهالوقت وببعتها بملخص واحد الصبح"
                    f"{f'، وحاجز هلق {held}' if held else ''}. تذكيراتك اللي حاطتها بنفسك بتضل تدق بوقتها، وأي شي مكتوب فيه «عاجل» بيوصل.")
        if OFF.match(t):
            self.store.set(chat_id, False, a, b)
            return "طفّيت وقت الهدوء. التنبيهات بتوصلك بأي وقت."
        if ON.match(t):
            self.store.set(chat_id, True, a, b)
            return f"شغّلت وقت الهدوء من {a}:00 لـ {b}:00 (توقيت دمشق)."
        m = SET.match(t)
        if m:
            s, e = int(m.group(1)), int(m.group(2))
            if not (0 <= s <= 23 and 0 <= e <= 23) or s == e:
                return "الساعات لازم تكون من 0 لـ 23 ومختلفة، مثلا «وقت الهدوء من 23 لـ 7»."
            self.store.set(chat_id, True, s, e)
            return f"تمام، وقت الهدوء من {s}:00 لـ {e}:00 (توقيت دمشق)، وهو شغّال."
        return None
