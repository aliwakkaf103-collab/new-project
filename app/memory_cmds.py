"""Memory control by voice/text (tree 5.3): "انسَ هذا" really deletes, "شو بتعرف عني" shows everything stored.

Wiping everything needs a second explicit confirmation message. Forgetting is by meaning: the closest stored
memories are deleted and listed back so a wrong match is visible immediately.
"""
from __future__ import annotations

import re
import time

from app.arabizi import candidates as _ar_cands
from app.arabizi import looks_arabizi as _looks_arabizi
from app.conversation import _TASHKEEL, normalize_ar
from app.memory_quality import strip_dates

FORGET_ALL = re.compile(r"^(انس[يى]?|امسح|احذف|forget)\s*(كل\s*(شي|شيء|ذاكرتك|الذاكره|ما\s*تعرف)|الذاكره\s*كلها|everything)\s*[.!؟?]*$", re.I)
FORGET = re.compile(r"^(?:انس[يى]?|امسح\s*من\s*ذاكرتك|احذف\s*من\s*ذاكرتك|forget(?:\s+that)?)\s+(.+)$", re.I | re.S)
RAW = re.compile(r"^(/memory\s*raw|اعرض\s*ذاكرتك\s*(كامله|الخام)|الذاكره\s*الخام|القايمه\s*الكامله)\s*[؟?]*$", re.I)
CLEAN = re.compile(r"^(/memory\s*clean|شيل\s*المكرر\w*|نظف\s*(ذاكرتك|ذاكرتي|الذاكره)|رتب\s*(ذاكرتك|الذاكره))\s*[؟?.!]*$", re.I)
SHOW = re.compile(r"^(/memory|شو\s*بتعرف\s*عني|اعرض\s*ذاكرتك|صدر\s*ذاكرتك|صدر\s*ذاكرتي|اعرض\s*ذاكرتي|شو\s*في\s*بذاكرتك|export\s+memory)\s*[؟?]*$", re.I)
SOURCE = re.compile(r"^(?:من\s*وين\s*(?:عرفت|جبت|عرفتي|جبتي)|شو\s*مصدر\s*(?:معلومه|معلومتك|معلوماتك)(?:\s*عن)?|وين\s*سمعت)\s+(.+?)\s*[؟?]*$", re.I | re.S)
CONFIRM = re.compile(r"^اكد\s*المسح\s*[.!]*$")
CONFIRM_TTL = 120


class MemoryCommands:
    def __init__(self, memory, clock=time.time, summarize=None):
        self.memory, self.clock = memory, clock
        self.summarize = summarize
        self._pending: dict[int, float] = {}

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        orig = _TASHKEEL.sub("", text.strip())  # same length as the normalized text, original letters kept
        cands = [orig] + (_ar_cands(orig) if _looks_arabizi(orig) else [])  # Arabizi variants are for matching only
        for cand in cands:
            raw = cand is orig  # raw keeps the original letters for the forget/source query slice
            t = normalize_ar(cand)
            r = await self._handle_one(chat_id, cand if raw else t, t)
            if r is not None:
                return r
        return None

    async def _handle_one(self, chat_id: int, orig: str, t: str) -> str | None:
        if CONFIRM.match(t):
            ts = self._pending.pop(chat_id, None)
            if ts is None or self.clock() - ts > CONFIRM_TTL:
                return "ما في طلب مسح كامل بانتظار التأكيد."
            n = await self.memory.forget_all(chat_id=chat_id)
            return f"مسحت كل ذاكرتي عنك ({n} معلومة). بلّشنا من الصفر."
        if FORGET_ALL.match(t):
            self._pending[chat_id] = self.clock()
            return "هيك بمسح كل شي بعرفه عنك وما بيرجع. إذا متأكد اكتب «أكد المسح» خلال دقيقتين."
        if CLEAN.match(t):
            n = await self.memory.dedupe_exact(chat_id=chat_id)
            return f"شلت {n} معلومة مكررة بالنص، وباقي ذاكرتك متل ما هي." if n else "ما لقيت أي تكرار، ذاكرتك نظيفة."
        if RAW.match(t) or SHOW.match(t):
            items = await self.memory.list_all(chat_id=chat_id)
            if not items:
                return "ما عندي شي محفوظ عنك لسا."
            facts = [strip_dates(x["memory"]) for x in items]
            if SHOW.match(t) and not RAW.match(t) and self.summarize:
                try:
                    dated = [f"{strip_dates(x['memory'])} ({x['created_at']})" if x["created_at"] else strip_dates(x["memory"]) for x in items]
                    return await (self.summarize(dated, chat_id) if getattr(self.summarize, "per_user", False) else self.summarize(dated))
                except Exception:
                    pass  # fall through to the plain list
            lines = [f"{i}. {f}" for i, f in enumerate(facts, 1)]
            return f"هاد كل اللي بعرفه عنك ({len(items)}):\n" + "\n".join(lines) + "\n\nلحذف شي قلي «انسى ...» وبوصفه."
        ms = SOURCE.match(t)
        if ms:
            q = (orig[ms.start(1):ms.end(1)] if len(orig) == len(t) else ms.group(1)).strip()
            if re.match(r"^(?:[اإأ]نك|[اأ]نت|حالك|عليك|عندك|فيك|عنك|صوتك|قدراتك)\b", q):
                return None  # a question about the BOT («من وين عرفت إنك شاطر؟»), not about a stored fact: normal chat
            found = await self.memory.sources(q, chat_id=chat_id) if hasattr(self.memory, "sources") else []
            if not found:
                return ("ما لقيت شي محفوظ عنك بهالموضوع. يعني إذا جاوبتك عنه قبل فمو من ذاكرتي عنك: يا من معلومات عامة عندي يا من بحث وقتها. "
                        "اسألني عن جواب محدد وبقلك من وين.")
            lines = []
            for x in found:
                when = f"انحفظت بتاريخ {x['created_at']}" if x.get("created_at") else "بلا تاريخ مسجّل"
                lines.append(f"• {strip_dates(x['memory'])} — من كلامك أنت، {when}")
            return "هاي أقرب المعلومات المحفوظة عن هالموضوع ومصدرها:\n" + "\n".join(lines) + "\nأنا بحفظ من كلامك أنت بس، مو من كلامي ولا من المحتوى المحوَّل."
        m = FORGET.match(t)
        if m:
            q = orig[m.start(1):m.end(1)] if len(orig) == len(t) else m.group(1)
            gone = await self.memory.forget(q.strip(), chat_id=chat_id)
            if not gone:
                return "ما لقيت شي بذاكرتي يطابق هالشي، يعني ما في شي أنساه."
            return "نسيت (حذفتها فعلا):\n" + "\n".join(f"- {g}" for g in gone) + "\nإذا حذفت شي غلط قلي وبعيد حفظه."
        return None
