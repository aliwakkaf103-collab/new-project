"""Long writing in parts (review F8). After the assistant proposed a plan/outline for a long piece, "اكتب الكل / نفذ / اكتبها كاملة"
writes the WHOLE piece, part by part ("الجزء 1 من 4"), each part seeing the outline and the end of the previous one. Never one fragment.
Budget: at most 6 parts and 2 jobs per hour per user. Built only from the user's own earlier request and the assistant's own outline."""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque

from pydantic import BaseModel, Field

log = logging.getLogger("longwrite")
TRIGGER = re.compile(r"^\s*(?:اكتب(?:ها|ه)?\s*(?:ال)?(?:كل|كلها|كله|كاملة|كامل|بالكامل|كلو)|نفّ?ذ(?:ها|ه)?|كمّ?ل\s+الكتابة|اكتب\s+الباقي|كمّ?لها\s+كلها)\s*[.!؟]*\s*$")
MAX_PARTS, JOBS_PER_HOUR = 6, 2


class Outline(BaseModel):
    title: str = ""
    parts: list[str] = Field(default_factory=list, description="2 to 6 part titles/briefs in order, taken from the outline the assistant proposed")


PLAN_SYS = ("حوّل خطة الكتابة التي اقترحها المساعد إلى قائمة أجزاء مرتبة (من 2 إلى 6) لكتابة النص كاملا، مع عنوان للنص. التزم بالخطة المقترحة وبطلب علي الأصلي ولا تضف مواضيع جديدة.")
PART_SYS = ("اكتب الجزء المطلوب فقط من نص طويل، بنفس لغة طلب علي واللهجة أو الأسلوب المطلوب، بتفصيل كامل وبلا اختصار وبلا مقدمة عن عملك. "
            "لا تكرر ما كُتب في الأجزاء السابقة، وكمّل بسلاسة. لا تكتب ترقيم الجزء فهو يُضاف تلقائيا. لا تخترع أرقاما أو مصادر.")


class LongWriter:
    def __init__(self, router, clock=time.time):
        self.router, self._clock = router, clock
        self.history = None  # set by main: chat_id -> [{"role","content"}...]
        self._jobs: dict[int, deque] = defaultdict(deque)

    def _context(self, chat_id: int) -> tuple[str, str] | None:
        h = list(self.history(chat_id)) if self.history else []
        plan = next((m["content"] for m in reversed(h) if m["role"] == "assistant"), "")
        ask = next((m["content"] for m in reversed(h) if m["role"] == "user" and not TRIGGER.match(m["content"])), "")
        return (ask, plan) if plan and ask else None

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not TRIGGER.match(text):
            return None
        ctx = self._context(chat_id)
        if ctx is None:
            return "شو بدي أكتب بالضبط؟ قلي الموضوع أو اطلب مني خطة أول وبعدين قول «اكتب الكل»."
        q, now = self._jobs[chat_id], self._clock()
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= JOBS_PER_HOUR:
            return "كتبت نصين طويلين بآخر ساعة، جرب بعد شوي وبكمل معك."
        ask, plan = ctx
        try:
            o = await self.router.complete_structured([{"role": "system", "content": PLAN_SYS}, {"role": "user", "content": f"طلب علي:\n{ask}\n\nخطة المساعد:\n{plan}"}], Outline, kind="deep")
            parts = [p.strip() for p in o.parts if p.strip()][:MAX_PARTS]
            if len(parts) < 2:
                parts = [plan[:400]] if not parts else parts
            q.append(now)
            done: list[str] = []
            for i, brief in enumerate(parts, 1):
                tail = done[-1][-600:] if done else ""
                r = await self.router.complete([{"role": "system", "content": PART_SYS},
                                                {"role": "user", "content": f"طلب علي: {ask}\nالنص: {o.title}\nكل الأجزاء: " + " | ".join(parts) +
                                                 f"\n\nاكتب الآن الجزء {i} من {len(parts)}: {brief}" + (f"\n\nآخر ما كُتب بالجزء السابق:\n{tail}" if tail else "")}], kind="deep")
                done.append(r.text.strip())
        except Exception as e:
            log.warning("longwrite failed: %s", type(e).__name__)
            return "بلشت الكتابة وتعطلت بنص الطريق. جرب «اكتب الكل» كمان مرة وبعيدها من الأول."
        n = len(done)
        return (f"{o.title}\n\n" if o.title else "") + "\n\n".join(f"الجزء {i} من {n}\n{t}" for i, t in enumerate(done, 1))
