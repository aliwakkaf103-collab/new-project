"""Reminders: Instructor parses the Arabic/English request, SQLite stores it, a loop delivers it."""
from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

log = logging.getLogger("reminders")
TZ = ZoneInfo("Asia/Damascus")

TRIGGER = re.compile(r"(ذكّ?رني|ذكرني|فكّ?رني|نبّ?هني|نبهني|remind\s+me|wake\s+me)", re.I)


class ParsedReminder(BaseModel):
    is_reminder: bool = Field(description="true only if the user asks to be reminded of something at a time")
    task: str = Field(default="", description="what to remind, in the user's language, short")
    due_iso: str = Field(default="", description="local datetime ISO 8601 with offset, e.g. 2026-12-08T09:00:00+03:00")


def parse_prompt(now: datetime) -> str:
    return (f"الوقت الحالي بدمشق: {now.strftime('%Y-%m-%dT%H:%M:%S%z')} ({now.strftime('%A')}). "
            "استخرج التذكير من رسالة علي. حوّل الأوقات النسبية (بكرا، بعد ساعة، الجمعة) إلى وقت مطلق بتوقيت دمشق "
            "(+03:00). إذا ما في وقت واضح خلّي is_reminder=false.")


class ReminderStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS reminders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, task TEXT, due REAL, sent INTEGER DEFAULT 0)""")
        self.db.commit()

    def add(self, chat_id: int, task: str, due_ts: float) -> int:
        cur = self.db.execute("INSERT INTO reminders(chat_id,task,due) VALUES(?,?,?)", (chat_id, task, due_ts))
        self.db.commit()
        return int(cur.lastrowid)

    def due(self, now_ts: float) -> list[tuple[int, int, str]]:
        return self.db.execute("SELECT id,chat_id,task FROM reminders WHERE sent=0 AND due<=? ORDER BY due",
                               (now_ts,)).fetchall()

    def mark_sent(self, rid: int) -> None:
        self.db.execute("UPDATE reminders SET sent=1 WHERE id=?", (rid,))
        self.db.commit()

    def pending(self) -> list[tuple]:
        return self.db.execute("SELECT id,chat_id,task,due FROM reminders WHERE sent=0 ORDER BY due").fetchall()


def fmt_local(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M")


class Reminders:
    def __init__(self, store: ReminderStore, router, clock: Callable[[], float] = time.time):
        self.store, self.router, self.clock = store, router, clock

    def looks_like_reminder(self, text: str) -> bool:
        return bool(TRIGGER.search(text))

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        """Returns the confirmation text if this message was a reminder, else None."""
        if not self.looks_like_reminder(text):
            return None
        now = datetime.fromtimestamp(self.clock(), TZ)
        try:
            p = await self.router.complete_structured(
                [{"role": "system", "content": parse_prompt(now)}, {"role": "user", "content": text}],
                ParsedReminder, kind="fast")
            if not p.is_reminder or not p.due_iso:
                return None
            due = datetime.fromisoformat(p.due_iso)
            if due.tzinfo is None:
                due = due.replace(tzinfo=TZ)
        except Exception as e:  # parse failure falls back to normal chat
            log.warning("reminder parse failed: %s", type(e).__name__)
            return None
        if due.timestamp() <= self.clock():
            return "هالوقت فات يا علي، قلي وقت جديد وبحطه فورا."
        self.store.add(chat_id, p.task or text, due.timestamp())
        return f"تمام يا علي، رح ذكّرك: {p.task} ({fmt_local(due.timestamp())} بتوقيت دمشق)."

    async def deliver_due(self, send: Callable[[int, str], Awaitable[None]]) -> int:
        n = 0
        for rid, chat_id, task in self.store.due(self.clock()):
            try:
                await send(chat_id, f"⏰ تذكير: {task}")
                self.store.mark_sent(rid)
                n += 1
            except Exception as e:  # stays unsent, retried next tick
                log.error("reminder %s send failed: %s", rid, type(e).__name__)
        return n

    async def run_forever(self, send, interval: float = 15.0) -> None:
        while True:
            await self.deliver_due(send)
            await asyncio.sleep(interval)
