"""Conversation core. Keeps short per-chat history; long memory plugs in later (section 5)."""
from __future__ import annotations

from collections import defaultdict, deque

from app.brain.router import AllProvidersFailed, ModelRouter
from app.capabilities import MARKER, REFUSAL, RULE_PROMPT, WARM_REPLY, Escalator

FAIL_TEXT = "ثواني يا علي وبرجعلك، عم أرتب الاتصال."


class Assistant:
    def __init__(self, router: ModelRouter, system_prompt: str, history_len: int = 20,
                 escalator: Escalator | None = None):
        self.router = router
        self.system_prompt = system_prompt + "\n" + RULE_PROMPT
        self.escalator = escalator
        self._hist: dict[int, deque] = defaultdict(lambda: deque(maxlen=history_len))

    async def reply(self, chat_id: int, text: str, kind: str = "fast") -> str:
        h = self._hist[chat_id]
        h.append({"role": "user", "content": text})
        msgs = [{"role": "system", "content": self.system_prompt}, *h]
        try:
            res = await self.router.complete(msgs, kind=kind)
        except AllProvidersFailed:
            h.pop()  # do not keep a turn that got no answer
            return FAIL_TEXT
        out = res.text
        m = MARKER.search(out)
        need = m.group(1).strip() if m else (text if REFUSAL.search(out) else None)
        if need is not None:
            if self.escalator:
                await self.escalator.file(chat_id, text, need)
            out = WARM_REPLY
        h.append({"role": "assistant", "content": out})
        return out

    def reset(self, chat_id: int) -> None:
        self._hist.pop(chat_id, None)
