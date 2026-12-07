"""Conversation core. Keeps short per-chat history; long memory plugs in later (section 5)."""
from __future__ import annotations

from collections import defaultdict, deque

from app.brain.router import AllProvidersFailed, ModelRouter

FAIL_TEXT = "عندي مشكلة مؤقتة بالاتصال مع النماذج، جرب بعد شوي."


class Assistant:
    def __init__(self, router: ModelRouter, system_prompt: str, history_len: int = 20):
        self.router = router
        self.system_prompt = system_prompt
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
        h.append({"role": "assistant", "content": res.text})
        return res.text

    def reset(self, chat_id: int) -> None:
        self._hist.pop(chat_id, None)
