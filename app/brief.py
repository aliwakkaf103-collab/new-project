"""Morning brief: real weather, prayer times, gold/dollar, unread mail summary, today's reminders, active alerts. On demand or daily at a set time.

Each section is isolated: if one source fails the brief still goes out with the others and says which one is missing.
Assembly is plain code, no extra model call beyond what the mail summary already uses.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from app.alerts import describe, parse_daily
from app.migrate import durable_connect, migrate, sql_step
from app.reminders import fmt_local

log = logging.getLogger("brief")
TZ = ZoneInfo("Asia/Damascus")
BRIEF_RE = re.compile(r"(ملخص|بريفينغ|brief)\s*(الصباح|صباحي|يومي|اليوم|كل\s*يوم|اليومي)", re.I)
SCHEDULE_RE = re.compile(r"(كل\s*يوم|يومي|صباحي|الصباح|الساعة|daily|every)", re.I)
ONDEMAND_RE = re.compile(r"(الساعة|كل\s*يوم|\bبكرا\b)", re.I)
CANCEL_RE = re.compile(r"(الغي|امسح|وقف|شيل|cancel).*(ملخص|بريفينغ|brief)", re.I)


class BriefStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = durable_connect(path)
        migrate(self.db, "brief", [(1, sql_step("CREATE TABLE IF NOT EXISTS brief(chat_id INTEGER PRIMARY KEY, hhmm TEXT, last_day TEXT DEFAULT '')"))])

    def set(self, chat_id: int, hhmm: str) -> None:
        self.db.execute("INSERT INTO brief(chat_id,hhmm,last_day) VALUES(?,?, '') ON CONFLICT(chat_id) DO UPDATE SET hhmm=?, last_day=''",
                        (chat_id, hhmm, hhmm))
        self.db.commit()

    def remove(self, chat_id: int) -> bool:
        c = self.db.execute("DELETE FROM brief WHERE chat_id=?", (chat_id,))
        self.db.commit()
        return c.rowcount > 0

    def all(self) -> list[tuple[int, str, str]]:
        return self.db.execute("SELECT chat_id,hhmm,last_day FROM brief").fetchall()

    def mark(self, chat_id: int, day: str) -> None:
        self.db.execute("UPDATE brief SET last_day=? WHERE chat_id=?", (day, chat_id))
        self.db.commit()


class Brief:
    def __init__(self, store: BriefStore, gold=None, mail=None, reminders_store=None, alert_store=None,
                 clock: Callable[[], float] = time.time, weather=None, prayer=None, calendar=None):
        self.store, self.gold, self.mail = store, gold, mail
        self.rstore, self.astore, self.clock = reminders_store, alert_store, clock
        self.weather, self.prayer = weather, prayer
        self.calendar = calendar

    async def build(self, chat_id: int) -> str:
        now = self.clock()
        stamp = datetime.fromtimestamp(now, TZ)
        parts = [f"☀️ ملخصك ({stamp.strftime('%Y-%m-%d %H:%M')} بتوقيت دمشق)"]
        missing = []

        async def section(title: str, fn):
            try:
                txt = await fn()
            except Exception as e:
                log.warning("brief section %s failed: %s", title, type(e).__name__)
                txt = None
            if txt:
                parts.append(f"\n{title}\n{txt}")
            else:
                missing.append(title)

        if self.calendar and self.calendar.store.get(chat_id, "calendar"):
            await section("مواعيد اليوم", lambda: self.calendar.events(chat_id, 0))  # linked users only; unlinked skip silently
        if self.weather:
            await section("الطقس", lambda: self.weather.answer("شو الطقس اليوم"))
        if self.prayer:
            await section("مواقيت الصلاة", lambda: self.prayer.answer("مواقيت الصلاة"))
        if self.gold:
            await section("الذهب والدولار", lambda: self.gold.try_handle(chat_id, "سعر الذهب"))
        if self.mail:
            await section("البريد", lambda: self.mail.try_handle(chat_id, "شو في ايميلات جديدة"))
        if self.rstore:
            async def rem():
                rows = [r for r in self.rstore.pending() if r[1] == chat_id and r[3] <= now + 86400]
                return "\n".join(f"- {fmt_local(r[3])}: {r[2]}" for r in rows) or "ما في تذكيرات خلال 24 ساعة."
            await section("التذكيرات (24 ساعة)", rem)
        if self.astore:
            async def alr():
                rows = self.astore.active(chat_id)
                return "\n".join(f"- {describe(r[2], r[3], r[4], r[5], r[6])}" for r in rows) or None
            await section("تنبيهات الأسعار الشغالة", alr)
        if missing:
            parts.append("\nما قدرت أجيب هلق: " + "، ".join(missing))
        return "\n".join(parts)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if CANCEL_RE.search(text):
            return "ألغيت الملخص اليومي." if self.store.remove(chat_id) else "ما في ملخص يومي شغال."
        if not BRIEF_RE.search(text):
            return None
        if SCHEDULE_RE.search(text) and ONDEMAND_RE.search(text):
            hhmm = parse_daily(text)
            hhmm = "08:00" if hhmm == "09:00" and not re.search(r"9|تسعة", text) else hhmm
            self.store.set(chat_id, hhmm)
            return f"تمام يا علي، رح ابعتلك ملخصك كل يوم الساعة {hhmm} بتوقيت دمشق. لإلغائه قلي «الغي الملخص»."
        return await self.build(chat_id)

    async def deliver_due(self, send: Callable[[int, str], Awaitable[None]]) -> int:
        stamp = datetime.fromtimestamp(self.clock(), TZ)
        day, hm, n = stamp.strftime("%Y-%m-%d"), stamp.strftime("%H:%M"), 0
        for chat_id, hhmm, last in self.store.all():
            if hm >= hhmm and last != day:
                try:
                    await send(chat_id, await self.build(chat_id))
                    self.store.mark(chat_id, day)
                    n += 1
                except Exception as e:
                    log.error("brief send failed: %s", type(e).__name__)
        return n

    async def run_forever(self, send, interval: float = 60.0) -> None:
        while True:
            try:
                await self.deliver_due(send)
            except Exception as e:
                log.error("brief loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
