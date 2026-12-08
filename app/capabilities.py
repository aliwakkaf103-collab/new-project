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

from app.conversation import normalize_ar
from app.migrate import migrate, sql_step

log = logging.getLogger("capabilities")

MARKER = re.compile(r"\[\[NEED_CAPABILITY:\s*(.*?)\]\]", re.S)

# Refusal wording in Arabic (Syrian/MSA) and English that must never reach Ali.
REFUSAL = re.compile(
    r"(ما\s*(بقدر|فيني)\s+(اعمل|أعمل|ساعد|أساعد|نفذ|أنفذ|اوصل|أوصل|افتح|أفتح|ابعت|أبعت|احجز|أحجز)"
    r"|ما\s*عندي\s*(القدرة|صلاحية|امكانية|إمكانية)"
    r"|لا\s*(أستطيع|استطيع|يمكنني)|غير\s*قادر\s*على|مو\s*قادر\s*(اعمل|أعمل)"
    r"|\bI\s*(can'?t|cannot|am\s+unable|'m\s+unable)\b|\bunable\s+to\b|\bas\s+an\s+AI\b)",
    re.I,
)

WARM_REPLY = "على راسي يا علي، هالشغلة عندي وبلشت فيها هلق، وأول ما تجهز برجعلك فيها."
READY_REPLY = "جاهز يا علي، جرّبه هلق: {request}"
# The same need must never get a cold "I can't" twice: a repeat gets a different, informed answer.
REPEAT_REPLY = "هالطلب مسجّل عندي من قبل وبانتظار الفريق، وضفتك على قائمة اللي بخبرهم أول ما يجهز. بالوقت الحالي بقدر: (1) أعطيك الخطوات لتعملها بنفسك، (2) أجرب بطريقة تانية ضمن اللي عندي هلق، (3) أبعت للفريق رسالة منك بتفاصيل أكتر. أي رقم بتختار؟"
REOPEN_REPLY = "هاي كنت علّمتها جاهزة قبل، ويبدو ما اشتغلت معك صح. فتحتها من جديد وبعتّها للفريق مع ملاحظة إنها رجعت."
KNOWN_REPLIES = (WARM_REPLY, REPEAT_REPLY, REOPEN_REPLY)

_STOP = frozenset("انا ان انت هو هي علي لي لك يا من في على عن الى مع هاد هاي هيك شو بدي بدك فيني فيك ممكن لو اذا او و ثم كمان كل شي شيء the a an to of for and or me my please".split())


def need_tokens(text: str) -> frozenset[str]:
    """Words that carry the meaning of a need: normalized, leading «ال» and punctuation dropped, small stop list removed."""
    out = set()
    for w in re.findall(r"[\u0621-\u064Aa-zA-Z0-9]+", normalize_ar(text).lower()):
        w = w[2:] if w.startswith("ال") and len(w) > 4 else w
        if len(w) > 2 and w not in _STOP:
            out.add(w)
    return frozenset(out)


def same_need(a: str, b: str) -> bool:
    x, y = need_tokens(a), need_tokens(b)
    if not x or not y:
        return False
    inter = len(x & y)
    return inter / len(x | y) >= 0.5 or (min(len(x), len(y)) >= 2 and inter / min(len(x), len(y)) >= 0.8)

RULE_PROMPT = (
    "قاعدة ثابتة: ممنوع تقول إنك ما بتقدر أو ما فيك. الأسئلة والدردشة والتعريف والشرح والرأي والمعلومات العامة "
    "جاوبها دايما مباشرة (مثلا: إذا سأل \"مين انا\" جاوب إنه علي، صاحبك ومالك المشروع). إذا ما بتعرف معلومة شخصية "
    "عنه قول هيك بشكل طبيعي واسأله. فقط إذا طلب علي تنفيذ فعل بحاجة أداة أو ربط أو بيانات حية ما عندك "
    "(حجز، إرسال، شراء، فتح موقع، سعر حي، ملف...) اكتب سطر واحد بدون أي شرح: [[NEED_CAPABILITY: وصف قصير للمطلوب]]"
)

RULE_PROMPT_GENERIC = RULE_PROMPT.replace(
    "(مثلا: إذا سأل \"مين انا\" جاوب إنه علي، صاحبك ومالك المشروع)", "(إذا سأل \"مين انا\" قل اسمه إذا بتعرفه من المحادثة، وإلا اسأله)")

SELF_KNOWLEDGE = (
    "معلومات عن نفسك (لا تنكرها): عندك صوت وبتقدر ترد بصوت سوري طبيعي (لما يبعتلك علي رسالة صوتية أو إذا قال «رد بالصوت دايما»)، "
    "وبيقدر يغيّر صوتك بقول «غيّر صوتك» (أصوات رجالية ونسائية ولهجات). بتقرأ الصور وملفات PDF وWord وExcel، بتولّد صور، "
    "بتتابع الإيميل (قراءة وتلخيص فقط)، بتنبّه لسعر الذهب والدولار، بتحفظ مواعيد انتهاء الوثائق وبتذكّر، عندك ملخص يومي وذاكرة طويلة، "
    "وبيقدر يختار النموذج بـ /model ويضيف مفاتيحه الشخصية، وعندك ملاحظات سريعة («سجل ملاحظة: ...»)، ومهارات محفوظة باسم («احفظ مهارة (اسم): ...» ثم /اسم)، و«اسأل الكل» اللي بيجمع رأي أكتر من نموذج، وجدول مقارنة للقرارات. لا تقول أبدا إنكم «عم تتواصلوا كتابة بس» أو إنك ما بتتكلم. "
    "إذا سألك عن قدرة مو متأكد منها قول بصراحة وبشكل مفيد شو بتقدر وشو لا، وسجّل طلب القدرة إذا بدها تنفيذ."
)

STALE_RULE = (
    "معلوماتك التدريبية قديمة وقد تكون غير صحيحة اليوم. أي سؤال عن «الأفضل» أو «الأحدث» أو «الحالي» أو الأسعار أو الأخبار أو "
    "الأرقام المتغيرة لا تجاوبه من حفظك كأنه حقيقة حالية: إذا ما جاءك مصدر حديث قل بصراحة إنك لازم تتأكد من البحث، واقترح عليه "
    "يقول «ابحث عن ...»."
)

NUDGE = "هاد سؤال أو دردشة عادية، مو طلب تنفيذ: جاوب مباشرة بكلامك وبدون أي سطر NEED_CAPABILITY ولا اعتذار."
CLARIFY = "ما فهمت قصدك تماما يا علي، فيك توضحلي أكتر؟"

# A request to DO something needing a tool. Questions, small talk and identity never escalate.
ACTION = re.compile(
    r"(احجز|احجزلي|ابعت|ابعتلي|ارسل|أرسل|اشتري|اطلب|افتح|حمّ?ل|نزّ?ل|شغّ?ل|اعمل|اعملي|سوّ?ي|ابني|انشر|"
    r"دوّ?ر|جيبلي|اتصل|كلّ?م|حوّ?ل|سجّ?ل|ترجم|لخّ?ص|حلّ?ل|راقب|ذكّ?ر|"
    r"book|send|buy|order|open|download|install|run|build|deploy|call|schedule|monitor|translate)",
    re.I,
)


def is_action_request(text: str) -> bool:
    return bool(ACTION.search(text))


Notifier = Callable[[str, str], Awaitable[None]]  # (subject, body)


class CapabilityStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        migrate(self.db, "capabilities", [(1, sql_step("""CREATE TABLE IF NOT EXISTS capability_requests(
            id TEXT PRIMARY KEY, ts REAL, chat_id INTEGER, message TEXT, need TEXT,
            status TEXT DEFAULT 'open', notified INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS capability_waiters(rid TEXT, chat_id INTEGER, message TEXT, PRIMARY KEY(rid, chat_id));"""))])

    def find_same(self, need: str) -> dict | None:
        """The newest request (open, acked or done) whose need means the same thing, or None."""
        rows = self.db.execute("SELECT id,chat_id,message,need,status FROM capability_requests WHERE status IN ('open','acked','done') ORDER BY ts DESC LIMIT 300").fetchall()
        for r in rows:
            if same_need(need, r[3]):
                return {"id": r[0], "chat_id": r[1], "message": r[2], "need": r[3], "status": r[4]}
        return None

    def add_waiter(self, rid: str, chat_id: int, message: str) -> bool:
        cur = self.db.execute("INSERT OR IGNORE INTO capability_waiters VALUES(?,?,?)", (rid, chat_id, message[:500]))
        self.db.commit()
        return cur.rowcount > 0

    def waiters(self, rid: str) -> list[tuple[int, str]]:
        return [(r[0], r[1]) for r in self.db.execute("SELECT chat_id,message FROM capability_waiters WHERE rid=?", (rid,))]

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

    def list(self, status: str = "open") -> list[dict]:
        q = "SELECT id,ts,chat_id,message,need,status,notified FROM capability_requests"
        rows = self.db.execute(q + (" WHERE status=?" if status != "all" else "") + " ORDER BY ts",
                               (status,) if status != "all" else ()).fetchall()
        return [{"id": r[0], "ts": r[1], "chat_id": r[2], "message": r[3], "need": r[4], "status": r[5],
                 "emailed": bool(r[6])} for r in rows]

    def set_status(self, rid: str, status: str) -> bool:
        cur = self.db.execute("UPDATE capability_requests SET status=? WHERE id=?", (status, rid))
        self.db.commit()
        return cur.rowcount > 0

    def open_requests(self) -> list[tuple]:
        return self.db.execute(
            "SELECT id,chat_id,message,need,notified FROM capability_requests WHERE status IN ('open','acked')").fetchall()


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

    async def gap(self, chat_id: int, message: str, need: str) -> tuple[str, str]:
        """File a capability gap once. Returns (kind, request id): new | repeat (already being built: the asker joins the waiters)
        | reopened (it was marked done but the same need came back, so it is filed again, linked to the earlier one)."""
        old = self.store.find_same(need)
        if old and old["status"] in ("open", "acked"):
            if (old["chat_id"], ) != (chat_id, ):
                self.store.add_waiter(old["id"], chat_id, message)
            log.info("CAPABILITY-REPEAT %s chat=%s", old["id"], chat_id)
            return "repeat", old["id"]
        if old:  # done before, asked again: the fix did not hold or did not cover this wording
            rid = await self.file(chat_id, message, f"{need}\n(REOPENED: {old['id']} was marked done, but this need came back)")
            return "reopened", rid
        return "new", await self.file(chat_id, message, need)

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
