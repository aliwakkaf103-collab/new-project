"""N9 (reviewer #2): profanity gets ONE consistent calm reply, never a clarification question.
Live failure: an angry message was answered with «ما فهمت قصدك، وضحلي أكتر؟» which read as tone-deaf.
The reply is fixed (no model): calm, moves the conversation back to the problem. Profanity inside a
longer real request still goes through the normal path: only messages that are MOSTLY insult land here."""
from __future__ import annotations

import re

from app.conversation import normalize_ar

_PROFANITY = re.compile(
    r"(كس\s*خت|كس\s*ام|شرموط|عيري|زبي|منيوك|منيك|ابن ال\s*كلب|يا\s*حيوان|يا\s*حمار|يا\s*غبي|"
    r"تفو|تف\s*عليك|fuck|shit|bitch|stupid\s*bot)",
    re.I)

REPLY = "واضح إنك منزعج يا علي. أنا هون لساعدك — قللي شو المشكلة باختصار وبشتغل عليها."


class CalmSkill:
    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = normalize_ar(text.strip())
        if not _PROFANITY.search(t):
            return None
        words = t.split()
        if len(words) > 8 and not all(_PROFANITY.search(w) or len(w) <= 3 for w in words):
            return None  # a real request that happens to contain an insult: the normal path answers it
        return REPLY
