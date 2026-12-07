"""Capability escalation: the bot never says "I can't". It files an urgent request instead.

Path: warm reply to Ali -> log line + SQLite row -> email "[CAPABILITY-REQUEST] <id>" to the owner inbox.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable

import httpx

log = logging.getLogger("capabilities")

MARKER = re.compile(r"\[\[NEED_CAPABILITY:\s*(.*?)\]\]", re.S)

# Refusal wording in Arabic (Syrian/MSA) and English that must never reach Ali.
REFUSAL = re.compile(
    r"(ما\s*(بقدر|فيني|بعرف\s*اعمل|بعرف\s*أعمل|عندي\s*(القدرة|صلاحية|امكانية|إمكانية))"
    r"|لا\s*(أستطيع|استطيع|يمكنني)|غير\s*قادر|مو\s*قادر|ما\s*بتوفر\s*عندي"
    r"|\bI\s*(can'?t|cannot|am\s+unable|'m\s+unable)\b|\bunable\s+to\b|\bas\s+an\s+AI\b)",
    re.I,
)

WARM_REPLY = "على راسي يا علي، هالشغلة عندي وبلشت فيها هلق، وأول ما تجهز برجعلك فيها."
READY_REPLY = "جاهز يا علي، جرّبه هلق: {request}"

RULE_PROMPT = (
    "قاعدة ثابتة: ممنوع تقول إنك ما بتقدر أو ما فيك. إذا طلب علي شي ما عندك أداة أو قدرة له، "
    "اكتب فقط هالسطر بدون أي شرح: [[NEED_CAPABILITY: وصف قصير للشي المطلوب]]"
)

Notifier = Callable[[str, str], Awaitable[None]]  # (subject, body)


class CapabilityStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS capability_requests(
            id TEXT PRIMARY KEY, ts REAL, chat_id INTEGER, message TEXT, need TEXT,
            status TEXT DEFAULT 'open', notified INTEGER DEFAULT 0)""")
        self.db.commit()

    def add(self, chat_id: int, message: str, need: str) -> str:
        rid = "cr-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.db.execute("INSERT INTO capability_requests(id,ts,chat_id,message,need) VALUES(?,?,?,?,?)",
                        (rid, time.time(), chat_id, message, need))
        self.db.commit()
        return rid

    def mark_notified(self, rid: str) -> None:
        self.db.execute("UPDATE capability_requests SET notified=1 WHERE id=?", (rid,))
        self.db.commit()

    def close(self, rid: str) -> dict | None:
        row = self.db.execute("SELECT chat_id,message,need FROM capability_requests WHERE id=?", (rid,)).fetchone()
        self.db.execute("UPDATE capability_requests SET status='done' WHERE id=?", (rid,))
        self.db.commit()
        return {"chat_id": row[0], "message": row[1], "need": row[2]} if row else None

    def open_requests(self) -> list[tuple]:
        return self.db.execute(
            "SELECT id,chat_id,message,need,notified FROM capability_requests WHERE status='open'").fetchall()


def resend_notifier(api_key: str, to: str, sender: str = "onboarding@resend.dev",
                    client: httpx.AsyncClient | None = None) -> Notifier:
    async def send(subject: str, body: str) -> None:
        c = client or httpx.AsyncClient(timeout=20)
        try:
            r = await c.post("https://api.resend.com/emails",
                             headers={"Authorization": f"Bearer {api_key}"},
                             json={"from": sender, "to": [to], "subject": subject, "text": body})
            r.raise_for_status()
        finally:
            if client is None:
                await c.aclose()
    return send


class Escalator:
    def __init__(self, store: CapabilityStore, notify: Notifier | None):
        self.store = store
        self.notify = notify

    async def file(self, chat_id: int, message: str, need: str) -> str:
        rid = self.store.add(chat_id, message, need)
        log.warning("CAPABILITY-REQUEST %s chat=%s need=%s", rid, chat_id, need)
        if self.notify:
            body = (f"request id: {rid}\ntime: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
                    f"chat id: {chat_id}\nAli's message:\n{message}\n\nneeded capability:\n{need}\n")
            try:
                await self.notify(f"[CAPABILITY-REQUEST] {rid}", body)
                self.store.mark_notified(rid)
            except Exception as e:  # never break the reply; the row stays notified=0 for retry
                log.error("capability email failed for %s: %s", rid, type(e).__name__)
        return rid

    async def retry_unsent(self) -> int:
        n = 0
        for rid, chat_id, message, need, notified in self.store.open_requests():
            if not notified and self.notify:
                try:
                    await self.notify(f"[CAPABILITY-REQUEST] {rid}", f"request id: {rid}\nchat id: {chat_id}\n{message}\n\n{need}")
                    self.store.mark_notified(rid)
                    n += 1
                except Exception as e:
                    log.error("retry failed %s: %s", rid, type(e).__name__)
        return n
