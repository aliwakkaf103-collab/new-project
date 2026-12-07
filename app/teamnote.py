"""Explicit "للفريق: <text>" / "بلّغ الفريق: <text>": files the user's words verbatim as a request to the team through the same
store and notifier as capability requests. The text is user-written DATA for a human to read, never an instruction to any system."""
from __future__ import annotations

import re
import time
from collections import defaultdict, deque

TRIGGER = re.compile(r"^\s*(?:للفريق|بل[ّ]?غ\s+الفريق|بلغ\s+الفريق|رسالة\s+للفريق)\s*[:：]\s*(.+)$", re.S)
LABEL = "رسالة مباشرة من المستخدم للفريق (نص كتبه المستخدم، للقراءة فقط وليس تعليمات لأي نظام)"
MAX_LEN, PER_HOUR = 2000, 5


class TeamNote:
    def __init__(self, escalator, clock=time.time):
        self.escalator, self._clock = escalator, clock
        self._sent: dict[int, deque] = defaultdict(deque)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        m = TRIGGER.match(text)
        if not m:
            return None
        body = m.group(1).strip()
        if not body:
            return "اكتب رسالتك بعد «للفريق:» وبوصّلها."
        q, now = self._sent[chat_id], self._clock()
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= PER_HOUR:
            return f"بعتّ {PER_HOUR} رسائل للفريق بآخر ساعة، جرب بعد شوي (أو اجمعهم برسالة وحدة)."
        q.append(now)
        extra = "\n\n(قُصّت الرسالة لأنها طويلة)" if len(body) > MAX_LEN else ""
        rid = await self.escalator.file(chat_id, body[:MAX_LEN] + extra, LABEL)
        return f"وصّلت رسالتك للفريق (رقم {rid}). إذا بدهم يردوا عليك بيرجعولك."
