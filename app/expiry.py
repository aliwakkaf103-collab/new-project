"""Expiry tracking (tree 9.2): passport, residency, subscription, warranty, certificate...

Ali says it ("جوازي ينتهي 2027-03-01") or sends a photo/PDF with a caption mentioning expiry; the date is stored and
warnings go out at 30 days, 7 days and 1 day before, then on the day. Dates read from images are echoed back so a wrong
read is caught. Checked once a day at 09:00 Damascus time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.migrate import migrate, sql_step

log = logging.getLogger("expiry")
TZ = ZoneInfo("Asia/Damascus")
STAGES = (30, 7, 1, 0)
TRIGGER = re.compile(r"(ينتهي|تنتهي|انتهاء|انتهى|صلاحية|expires?|expiry)", re.I)
LIST_RE = re.compile(r"(شو|اعرض|عرض|وين|show|list).*(انتهاءات|الانتهاءات|تواريخ\s*الانتهاء|التواريخ|الوثائق|صلاحيات)", re.I)
DELETE_RE = re.compile(r"(امسح|احذف|شيل|الغي|delete)\s+(?:تتبع\s+|تاريخ\s+)?(?!كل)(.+)", re.I)
DOC_PROMPT = ("استخرج من هالوثيقة اسم الوثيقة وتاريخ انتهاء صلاحيتها. جاوب JSON فقط بهالشكل بدون أي نص تاني: "
              '{"label": "اسم قصير بالعربية", "date": "YYYY-MM-DD"} وإذا ما في تاريخ انتهاء واضح: {"label": "", "date": ""}')


class ParsedExpiry(BaseModel):
    is_expiry: bool = Field(description="true only if Ali tells an expiry/renewal date of something he owns")
    label: str = Field(default="", description="what expires, short, Arabic")
    date_iso: str = Field(default="", description="YYYY-MM-DD absolute date")


class ExpiryStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        migrate(self.db, "expiry", [(1, sql_step("""CREATE TABLE IF NOT EXISTS expiries(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER,
            label TEXT, due TEXT, warned TEXT DEFAULT '[]');
        CREATE TABLE IF NOT EXISTS expiry_meta(k TEXT PRIMARY KEY, v TEXT);"""))])

    def add(self, chat_id: int, label: str, due: str) -> int:
        self.db.execute("DELETE FROM expiries WHERE chat_id=? AND label=?", (chat_id, label))  # same item: replace date
        c = self.db.execute("INSERT INTO expiries(chat_id,label,due) VALUES(?,?,?)", (chat_id, label, due))
        self.db.commit()
        return int(c.lastrowid)

    def list(self, chat_id: int | None = None):
        q = "SELECT id,chat_id,label,due,warned FROM expiries"
        rows = self.db.execute(q + (" WHERE chat_id=?" if chat_id is not None else "") + " ORDER BY due",
                               (chat_id,) if chat_id is not None else ()).fetchall()
        return [(i, c, label, d, json.loads(w)) for i, c, label, d, w in rows]

    def mark_warned(self, eid: int, stage: int) -> None:
        w = json.loads(self.db.execute("SELECT warned FROM expiries WHERE id=?", (eid,)).fetchone()[0])
        self.db.execute("UPDATE expiries SET warned=? WHERE id=?", (json.dumps(sorted({*w, stage})), eid))
        self.db.commit()

    def delete_like(self, chat_id: int, text: str) -> list[str]:
        gone = [r[2] for r in self.list(chat_id) if text.strip() in r[2] or r[2] in text]
        for label in gone:
            self.db.execute("DELETE FROM expiries WHERE chat_id=? AND label=?", (chat_id, label))
        self.db.commit()
        return gone

    def last_day(self) -> str:
        r = self.db.execute("SELECT v FROM expiry_meta WHERE k='day'").fetchone()
        return r[0] if r else ""

    def set_day(self, d: str) -> None:
        self.db.execute("INSERT INTO expiry_meta VALUES('day',?) ON CONFLICT(k) DO UPDATE SET v=?", (d, d))
        self.db.commit()


def days_left(due: str, today: date) -> int:
    return (date.fromisoformat(due) - today).days


def stage_for(days: int, warned: list[int]) -> int | None:
    """Most urgent unsent stage that applies now (a missed earlier stage is not repeated)."""
    due = [st for st in STAGES if days <= st and st not in warned]
    return min(due) if due else None


def human(days: int) -> str:
    if days < 0:
        return f"انتهت من {-days} يوم"
    return {0: "تنتهي اليوم", 1: "تنتهي بكرا"}.get(days, f"باقي {days} يوم")


class Expiry:
    def __init__(self, store: ExpiryStore, router, native_fn=None, api_key: str = "", model: str = "gemini-3.5-flash",
                 clock: Callable[[], float] = time.time):
        self.store, self.router, self.clock = store, router, clock
        self.native_fn, self.api_key, self.model = native_fn, api_key, model

    def today(self) -> date:
        return datetime.fromtimestamp(self.clock(), TZ).date()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if LIST_RE.search(text):
            rows = self.store.list(chat_id)
            if not rows:
                return "ما سجلت أي تاريخ انتهاء لسا. قلي مثلا: «جوازي ينتهي 2027-03-01»."
            t = self.today()
            return "تواريخ الانتهاء:\n" + "\n".join(f"- {r[2]}: {r[3]} ({human(days_left(r[3], t))})" for r in rows)
        m = DELETE_RE.search(text)
        if m and re.search(r"(انتهاء|تتبع|تاريخ)", text):
            gone = self.store.delete_like(chat_id, m.group(2))
            return f"شلت: {'، '.join(gone)}." if gone else "ما لقيت هالشي بالتواريخ المسجلة."
        if not TRIGGER.search(text):
            return None
        try:
            p = await self.router.complete_structured(
                [{"role": "system", "content": f"اليوم {self.today().isoformat()}. استخرج وثيقة/اشتراك علي وتاريخ انتهائه "
                  "كتاريخ مطلق YYYY-MM-DD (حوّل 'بعد 3 شهور' و'آخر السنة' للتاريخ الفعلي). إذا مو تاريخ انتهاء لشي يملكه: is_expiry=false."},
                 {"role": "user", "content": text}], ParsedExpiry, kind="fast")
            if not p.is_expiry or not p.label:
                return None
            date.fromisoformat(p.date_iso)
        except Exception as e:
            log.warning("expiry parse failed: %s", type(e).__name__)
            return None
        return self._save(chat_id, p.label, p.date_iso)

    def _save(self, chat_id: int, label: str, due: str) -> str:
        n = days_left(due, self.today())
        self.store.add(chat_id, label, due)
        if n < 0:
            return f"سجلت {label} بتاريخ {due}، بس هالتاريخ فات من {-n} يوم. إذا غلط قلي التاريخ الصح."
        return (f"تمام يا علي، سجلت {label}: تنتهي {due} ({human(n)}). بنبهك قبل شهر وقبل أسبوع وقبل يوم.")

    def wants_document(self, caption: str | None) -> bool:
        return bool(caption and TRIGGER.search(caption) and re.search(r"(سجّ?ل|تتبع|حط|خزّ?ن|track|save)", caption, re.I))

    async def from_document(self, chat_id: int, data: bytes, mime: str) -> str:
        """9.2.3: read the expiry date from a photo/PDF, store it, and echo it back so a misread is caught."""
        if not self.native_fn:
            return "قراءة التواريخ من الصور لسا ما اشتغلت."
        try:
            raw = await self.native_fn(data, mime, DOC_PROMPT, self.api_key, self.model)
            j = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
            label, due = (j.get("label") or "").strip(), (j.get("date") or "").strip()
            date.fromisoformat(due)
        except Exception as e:
            log.warning("doc expiry failed: %s", type(e).__name__)
            return "ما قدرت أطلّع تاريخ انتهاء واضح من الملف. قلي التاريخ بالكلام وبسجله."
        if not label:
            label = "وثيقة"
        return self._save(chat_id, label, due) + "\nقرأته من الملف، تأكد إنه صح."

    async def check_once(self, send: Callable[[int, str], Awaitable[None]], force: bool = False) -> int:
        now = datetime.fromtimestamp(self.clock(), TZ)
        today = now.date()
        if not force and (now.strftime("%H:%M") < "09:00" or self.store.last_day() == today.isoformat()):
            return 0
        n, ok = 0, True
        for eid, chat_id, label, due, warned in self.store.list():
            d = days_left(due, today)
            st = stage_for(d, warned)
            if st is None:
                continue
            try:
                await send(chat_id, f"📅 {label}: {human(d)} ({due}).")
                for s in STAGES:  # sending the urgent stage also retires the larger ones
                    if s >= st:
                        self.store.mark_warned(eid, s)
                n += 1
            except Exception as e:
                ok = False
                log.error("expiry send failed: %s", type(e).__name__)
        if ok:
            self.store.set_day(today.isoformat())
        return n

    async def run_forever(self, send, interval: float = 600.0) -> None:
        while True:
            try:
                await self.check_once(send)
            except Exception as e:
                log.error("expiry loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
