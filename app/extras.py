"""Per-user extras: notes, saved skills, multi-model council, and reminder offers for photos/documents.

Everything is keyed by chat id (each friend gets their own notes, skills and offers); nothing here is shared."""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.brain.router import AllProvidersFailed
from app.conversation import normalize_ar
from app.migrate import migrate, sql_step

log = logging.getLogger("extras")
TZ = ZoneInfo("Asia/Damascus")
FLAGS = re.S


def _db(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(path), check_same_thread=False)


# ---------------------------------------------------------------- notes
class NotesStore:
    MAX_NOTES = 500

    def __init__(self, path: str | Path = ":memory:"):
        self.db, self.lock = _db(path), threading.Lock()
        migrate(self.db, "notes", [(1, sql_step("CREATE TABLE IF NOT EXISTS notes(chat_id INTEGER, n INTEGER, text TEXT, ts REAL, PRIMARY KEY(chat_id, n))"))])

    def add(self, chat_id: int, text: str) -> int | None:
        with self.lock:
            cnt, top = self.db.execute("SELECT COUNT(*), COALESCE(MAX(n),0) FROM notes WHERE chat_id=?", (chat_id,)).fetchone()
            if cnt >= self.MAX_NOTES:
                return None
            self.db.execute("INSERT INTO notes VALUES(?,?,?,?)", (chat_id, top + 1, text[:2000], time.time()))
            self.db.commit()
            return top + 1

    def list(self, chat_id: int) -> list[tuple[int, str]]:
        return self.db.execute("SELECT n,text FROM notes WHERE chat_id=? ORDER BY n", (chat_id,)).fetchall()

    def delete(self, chat_id: int, n: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM notes WHERE chat_id=? AND n=?", (chat_id, n))
            self.db.commit()
            return cur.rowcount > 0

    def edit(self, chat_id: int, n: int, text: str) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE notes SET text=? WHERE chat_id=? AND n=?", (text[:2000], chat_id, n))
            self.db.commit()
            return cur.rowcount > 0

    def clear(self, chat_id: int) -> int:
        with self.lock:
            cur = self.db.execute("DELETE FROM notes WHERE chat_id=?", (chat_id,))
            self.db.commit()
            return cur.rowcount


_N_ADD = re.compile(r"^\s*(?:(?:سجل|سجّل|دون|دوّن|اكتب|ضيف|أضف|اضف|احفظ)\s+(?:لي\s+|لي)?)?ملاحظ[ةه]\s*[:：\-]\s*(.+)$|"
                    r"^\s*(?:سجل|سجّل|دون|دوّن|اكتب|ضيف|أضف|اضف|احفظ)\s+(?:لي\s+)?ملاحظ[ةه]\s+(.+)$", FLAGS)
_N_LIST = re.compile(r"^\s*(?:شو|ايش|إيش|وش|اعرض|اعرضلي|وري|ورجيني|عرض|اظهر)?\s*ملاحظاتي\s*[؟?]?\s*$")
_N_DEL = re.compile(r"^\s*(?:احذف|امسح|شيل|الغي|ألغي)\s+ملاحظ[ةه]\s*(?:رقم\s*)?(\d{1,4})\s*$")
_N_EDIT = re.compile(r"^\s*(?:عدل|عدّل|غير|غيّر|بدل)\s+ملاحظ[ةه]\s*(?:رقم\s*)?(\d{1,4})\s*[:：\-]\s*(.+)$", FLAGS)
_N_CLEAR = re.compile(r"^\s*(?:احذف|امسح|شيل)\s+(?:كل\s+)?ملاحظاتي\s*$")
_N_CONFIRM = re.compile(r"^\s*(?:أكد|اكد)\s+(?:حذف|مسح)\s+(?:كل\s+)?ملاحظاتي\s*$")


class NotesSkill:
    def __init__(self, store: NotesStore, clock=time.time):
        self.store, self.clock = store, clock
        self._pending: dict[int, float] = {}

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if len(text) > 4000:
            return None
        t = text.strip()
        if _N_CONFIRM.match(t):
            ts = self._pending.pop(chat_id, None)
            if ts is None or self.clock() - ts > 120:
                return "ما في طلب حذف كامل بانتظار التأكيد."
            return f"تمام، حذفت كل ملاحظاتك ({self.store.clear(chat_id)})."
        if _N_CLEAR.match(t):
            self._pending[chat_id] = self.clock()
            return "هيك بحذف كل ملاحظاتك وما بترجع. إذا متأكد اكتب «أكد حذف ملاحظاتي» خلال دقيقتين."
        m = _N_ADD.match(t)
        if m:
            body = (m.group(1) or m.group(2) or "").strip()
            n = self.store.add(chat_id, body) if body else None
            if n is None:
                return "ما قدرت أسجلها: إما فاضية أو ملاحظاتك وصلت الحد (500)."
            return f"سجلتها، ملاحظة رقم {n}."
        if _N_LIST.match(t):
            rows = self.store.list(chat_id)
            if not rows:
                return "ما عندك ملاحظات لسا. قلي «سجل ملاحظة: ...» وبسجلها."
            return "ملاحظاتك:\n" + "\n".join(f"{n}. {x}" for n, x in rows) + "\n\nللحذف: «احذف ملاحظة 2»، للتعديل: «عدل ملاحظة 2: ...»."
        m = _N_DEL.match(t)
        if m:
            n = int(m.group(1))
            return f"حذفت ملاحظة {n}." if self.store.delete(chat_id, n) else f"ما في ملاحظة رقم {n}."
        m = _N_EDIT.match(t)
        if m:
            n = int(m.group(1))
            return f"عدلت ملاحظة {n}." if self.store.edit(chat_id, n, m.group(2).strip()) else f"ما في ملاحظة رقم {n}."
        return None


# ---------------------------------------------------------------- saved skills
class SkillStore:
    MAX_SKILLS, MAX_PROMPT = 30, 2000

    def __init__(self, path: str | Path = ":memory:"):
        self.db, self.lock = _db(path), threading.Lock()
        migrate(self.db, "skills", [(1, sql_step("CREATE TABLE IF NOT EXISTS skills(chat_id INTEGER, name TEXT, prompt TEXT, PRIMARY KEY(chat_id, name))"))])

    @staticmethod
    def key(name: str) -> str:
        return normalize_ar(name.strip()).lower().replace(" ", "_")

    def save(self, chat_id: int, name: str, prompt: str) -> str:
        k = self.key(name)
        if not k or len(k) > 40:
            return "bad_name"
        with self.lock:
            cnt = self.db.execute("SELECT COUNT(*) FROM skills WHERE chat_id=?", (chat_id,)).fetchone()[0]
            exists = self.db.execute("SELECT 1 FROM skills WHERE chat_id=? AND name=?", (chat_id, k)).fetchone()
            if cnt >= self.MAX_SKILLS and not exists:
                return "full"
            self.db.execute("INSERT OR REPLACE INTO skills VALUES(?,?,?)", (chat_id, k, prompt[: self.MAX_PROMPT]))
            self.db.commit()
        return "updated" if exists else "saved"

    def get(self, chat_id: int, name: str) -> str | None:
        r = self.db.execute("SELECT prompt FROM skills WHERE chat_id=? AND name=?", (chat_id, self.key(name))).fetchone()
        return r[0] if r else None

    def names(self, chat_id: int) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT name FROM skills WHERE chat_id=? ORDER BY name", (chat_id,))]

    def delete(self, chat_id: int, name: str) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM skills WHERE chat_id=? AND name=?", (chat_id, self.key(name)))
            self.db.commit()
            return cur.rowcount > 0


_S_SAVE = re.compile(r"^\s*احفظ\s+مهار[ةه]\s*[\(\[«\"]?\s*([^\)\]»\"\n:：]{1,40}?)\s*[\)\]»\"]?\s*[:：]\s*(.+)$", FLAGS)
_S_LIST = re.compile(r"^\s*(?:شو|اعرض|وري|ورجيني)?\s*مهاراتي\s*[؟?]?\s*$")
_S_DEL = re.compile(r"^\s*(?:احذف|امسح|شيل)\s+مهار[ةه]\s*[\(\[«\"]?\s*(.{1,40}?)\s*[\)\]»\"]?\s*$")
_S_RUN = re.compile(r"^\s*(?:شغل|شغّل|استخدم|نفذ)\s+مهار[ةه]\s*[\(\[«\"]?\s*([^\)\]»\"\n:：]{1,40}?)\s*[\)\]»\"]?\s*[:：]\s*(.*)$", FLAGS)
_S_SLASH = re.compile(r"^/([^\s/@]{1,40})(?:\s+(.*))?$", FLAGS)
SKILL_SYS = ("أنت تنفّذ مهارة شخصية حفظها المستخدم باسم «{name}». تعليمات المهارة:\n{prompt}\n\n"
             "طبّق التعليمات على النص اللي يبعته المستخدم فقط، وجاوب بنفس لغته ولهجته، بدون مقدمات.")


class SkillsSkill:
    def __init__(self, store: SkillStore, router):
        self.store, self.router = store, router

    async def _run(self, chat_id: int, name: str, text: str) -> str:
        prompt = self.store.get(chat_id, name)
        if prompt is None:
            return f"ما عندك مهارة اسمها «{name}». «مهاراتي» بيعرض القائمة."
        if not text.strip():
            return f"اكتب النص بعد الاسم، مثلا: /{name} النص هون."
        try:
            res = await self.router.complete([{"role": "system", "content": SKILL_SYS.format(name=name, prompt=prompt)},
                                              {"role": "user", "content": text[:6000]}], kind="deep")
            return res.text
        except AllProvidersFailed:
            return "النماذج مشغولة هلق، جرب بعد شوي."

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        m = _S_SAVE.match(t)
        if m:
            name, prompt = m.group(1).strip(), m.group(2).strip()
            r = self.store.save(chat_id, name, prompt)
            if r == "full":
                return f"وصلت الحد ({SkillStore.MAX_SKILLS} مهارة). احذف وحدة وبحفظ الجديدة."
            if r == "bad_name":
                return "الاسم لازم يكون قصير وواضح."
            k = self.store.key(name)
            return f"{'حدّثت' if r == 'updated' else 'حفظت'} المهارة «{name}». استخدمها هيك: /{k} النص"
        if _S_LIST.match(t):
            ns = self.store.names(chat_id)
            return ("مهاراتك:\n" + "\n".join(f"- /{n}" for n in ns)) if ns else "ما عندك مهارات محفوظة. جرب: «احفظ مهارة (تدقيق): صحّح الأخطاء اللغوية بالنص»."
        m = _S_DEL.match(t)
        if m:
            return f"حذفت المهارة «{m.group(1)}»." if self.store.delete(chat_id, m.group(1)) else f"ما عندك مهارة اسمها «{m.group(1)}»."
        m = _S_RUN.match(t)
        if m and self.store.get(chat_id, m.group(1)) is not None:
            return await self._run(chat_id, m.group(1).strip(), m.group(2))
        m = _S_SLASH.match(t)
        if m and self.store.get(chat_id, m.group(1)) is not None:  # only the user's own skill names; other "/x" falls through
            return await self._run(chat_id, m.group(1), m.group(2) or "")
        return None


# ---------------------------------------------------------------- council
_C_RE = re.compile(r"^\s*(?:(?:اسأل|اسال)\s+(?:ال)?كل(?:هم)?|قارن\s+(?:ال)?آراء|قارن\s+الاراء|مجلس\s+الحكماء)\s*[:：\-]?\s*(.+)$", FLAGS)
PANEL_SYS = "جاوب باختصار ودقة وباللغة العربية الواضحة. إذا مو متأكد قل ذلك. بدون مقدمات."
MERGE_SYS = ("عندك إجابات عدة نماذج على نفس السؤال. اكتب بالعربية (لهجة سورية بسيطة) ثلاثة أقسام قصيرة: "
             "«المتفق عليه»، «الاختلافات» (مين قال شو بالضبط)، «خلاصتي». لا تخترع معلومة مو بالإجابات أو المصادر، "
             "وإذا اختلفوا بمعلومة واقعية قل إنها تحتاج تأكيد.")


class CouncilSkill:
    def __init__(self, router, researcher=None, n: int = 3):
        self.router, self.researcher, self.n = router, researcher, n

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        m = _C_RE.match(text.strip())
        if not m:
            return None
        q = m.group(1).strip()[:2000]
        sys_p, srcs = PANEL_SYS, []
        if self.researcher is not None:
            plan = await self.researcher.plan(q, [])
            if plan.needs_search:
                srcs = await self.researcher.gather(plan.queries)
                if srcs:
                    sys_p += "\n\n" + self.researcher.context(srcs)
        answers = await self.router.complete_panel([{"role": "system", "content": sys_p}, {"role": "user", "content": q}], n=self.n)
        if not answers:
            return "ما حدا من النماذج ردّ هلق، جرب بعد شوي."
        names = ", ".join(a.provider for a in answers)
        if len(answers) == 1:
            out = answers[0].text + f"\n\n(رد مزود واحد بس: {names}، فما في مقارنة هالمرة.)"
        else:
            body = "\n\n".join(f"[{a.provider}]\n{a.text[:3000]}" for a in answers)
            try:
                merged = await self.router.complete([{"role": "system", "content": MERGE_SYS},
                                                     {"role": "user", "content": f"السؤال: {q}\n\n{body}"}], kind="deep")
                out = merged.text + f"\n\n(الآراء من: {names})"
            except AllProvidersFailed:
                out = "\n\n".join(f"— {a.provider}:\n{a.text}" for a in answers)
        if srcs:
            from app.tools.search import links_text
            out += "\n\nالمصادر:\n" + links_text(srcs)
        return out


# ---------------------------------------------------------------- reminder offers from photos / documents
class Deadline(BaseModel):
    has_deadline: bool = Field(default=False, description="true only if the text states a FUTURE date/time worth a reminder: event date, payment due date, appointment, expiry")
    what: str = Field(default="", description="short label in the user's language, e.g. 'فاتورة الكهرباء' or 'حفلة التخرج'")
    kind: str = Field(default="other", description="invoice | event | appointment | other")
    due_iso: str = Field(default="", description="local ISO 8601 datetime with +03:00; if only a date is given use 09:00")


YES = re.compile(r"^\s*(?:ايه|إيه|اه|آه|ايوه|أيوه|نعم|تمام|اي|يلا|اوك|أوك|ok|yes|ذكرني|حطه|حطو|ضيفه)\s*[.!؟?]*\s*$", re.I)
NO = re.compile(r"^\s*(?:لا|لأ|لاء|no|بلاش|ما بدي|مابدي|خلص|لا شكرا|لا تشكرا)\s*[.!؟?]*\s*$", re.I)
OFFER_TTL = 1800


class Actionable:
    def __init__(self, router, reminder_store, clock=time.time):
        self.router, self.store, self.clock = router, reminder_store, clock
        self._pending: dict[int, tuple[str, float, float]] = {}  # chat -> (task, remind_ts, expires)

    async def offer(self, chat_id: int, text: str) -> str:
        """Extra text to append after a photo/document answer ('' when nothing actionable). Never raises."""
        now = datetime.fromtimestamp(self.clock(), TZ)
        try:
            d = await self.router.complete_structured(
                [{"role": "system", "content": f"الوقت الحالي بدمشق: {now:%Y-%m-%dT%H:%M:%S%z}. استخرج موعدا مستقبليا واضحا من وصف الملف أو الصورة. "
                  "لا تخمّن: إذا ما في تاريخ صريح بالمستقبل has_deadline=false."},
                 {"role": "user", "content": text[:3000]}], Deadline, kind="fast")
            if not d.has_deadline or not d.due_iso:
                return ""
            due = datetime.fromisoformat(d.due_iso)
            if due.tzinfo is None:
                due = due.replace(tzinfo=TZ)
            remind = due
            if d.kind == "invoice":  # a payment is reminded the morning before it is due
                remind = (due - timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
            if remind.timestamp() <= self.clock():
                remind = due
            if remind.timestamp() <= self.clock():
                return ""
        except Exception as e:
            log.warning("offer failed: %s", type(e).__name__)
            return ""
        task = (d.what or "موعد")[:120]
        self._pending[chat_id] = (task, remind.timestamp(), self.clock() + OFFER_TTL)
        return (f"\n\nلاحظت موعد «{task}» ({due:%Y-%m-%d %H:%M}). تحب أذكرك فيه يوم {remind:%Y-%m-%d} الساعة {remind:%H:%M} بتوقيت دمشق؟ "
                "اكتب «إيه» وبحطه، أو «لا».")

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        p = self._pending.get(chat_id)
        if not p:
            return None
        task, ts, exp = p
        if self.clock() > exp:
            self._pending.pop(chat_id, None)
            return None
        if YES.match(text):
            self._pending.pop(chat_id, None)
            self.store.add(chat_id, task, ts)
            return f"تمام، رح ذكّرك: {task} ({datetime.fromtimestamp(ts, TZ):%Y-%m-%d %H:%M} بتوقيت دمشق)."
        if NO.match(text):
            self._pending.pop(chat_id, None)
            return "تمام، ما حطيت شي."
        return None
