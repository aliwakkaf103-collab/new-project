"""Memory control by voice/text (tree 5.3): "انسَ هذا" really deletes, "شو بتعرف عني" shows everything stored.

Wiping everything needs a second explicit confirmation message. Forgetting is by meaning: the closest stored
memories are deleted and listed back so a wrong match is visible immediately.
"""
from __future__ import annotations

import re
import time

FORGET_ALL = re.compile(r"^(انس[يى]?|امسح|احذف|forget)\s*(كل\s*(شي|شيء|ذاكرتك|الذاكرة|ما\s*تعرف)|الذاكرة\s*كلها|everything)\s*[.!؟?]*$", re.I)
FORGET = re.compile(r"^(?:انس[يى]|انسَ|انسى|امسح\s*من\s*ذاكرتك|احذف\s*من\s*ذاكرتك|forget(?:\s+that)?)\s+(.+)$", re.I | re.S)
SHOW = re.compile(r"^(/memory|شو\s*بتعرف\s*عني|اعرض\s*ذاكرتك|صدّ?ر\s*ذاكرتك|صدّ?ر\s*ذاكرتي|اعرض\s*ذاكرتي|شو\s*في\s*بذاكرتك|export\s+memory)\s*[؟?]*$", re.I)
CONFIRM = re.compile(r"^أكّ?د\s*المسح\s*[.!]*$")
CONFIRM_TTL = 120


class MemoryCommands:
    def __init__(self, memory, clock=time.time):
        self.memory, self.clock = memory, clock
        self._pending: dict[int, float] = {}

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if CONFIRM.match(t):
            ts = self._pending.pop(chat_id, None)
            if ts is None or self.clock() - ts > CONFIRM_TTL:
                return "ما في طلب مسح كامل بانتظار التأكيد."
            n = await self.memory.forget_all()
            return f"مسحت كل ذاكرتي عنك ({n} معلومة). بلّشنا من الصفر."
        if FORGET_ALL.match(t):
            self._pending[chat_id] = self.clock()
            return "هيك بمسح كل شي بعرفه عنك وما بيرجع. إذا متأكد اكتب «أكد المسح» خلال دقيقتين."
        if SHOW.match(t):
            items = await self.memory.list_all()
            if not items:
                return "ما عندي شي محفوظ عنك لسا."
            lines = [f"{i}. {x['memory']}" + (f" ({x['created_at']})" if x["created_at"] else "") for i, x in enumerate(items, 1)]
            return f"هاد كل اللي بعرفه عنك ({len(items)}):\n" + "\n".join(lines) + "\n\nلحذف شي قلي «انسى ...» وبوصفه."
        m = FORGET.match(t)
        if m:
            gone = await self.memory.forget(m.group(1).strip())
            if not gone:
                return "ما لقيت شي بذاكرتي يطابق هالشي، يعني ما في شي أنساه."
            return "نسيت (حذفتها فعلا):\n" + "\n".join(f"- {g}" for g in gone) + "\nإذا حذفت شي غلط قلي وبعيد حفظه."
        return None
