"""Telegram send queue (14.3.3): proactive bursts (feeds, alerts, reminders at midnight, team results,
long-task notifications) can hit Telegram's flood limits. This FIFO queue wraps the proactive send
callback: callers keep fire-and-forget, a single worker drains in order, and a flood-control answer
(retry_after) pauses that message instead of dropping it, retrying up to 3 times. Honest limits: the
queue is bounded (200); a full queue drops the NEW message and counts it (the worker keeps the old ones).
Interactive replies go through aiogram's message.answer directly at human pace and are not queued."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Awaitable, Callable

log = logging.getLogger("sendq")
MAX_LEN, MAX_ATTEMPTS = 200, 3


class SendQueue:
    def __init__(self, deliver: Callable[[int, str], Awaitable[None]], sleep: Callable[[float], Awaitable] = asyncio.sleep,
                 maxlen: int = MAX_LEN):
        self.deliver, self.sleep, self.maxlen = deliver, sleep, maxlen
        self.q: deque[tuple[int, str]] = deque()
        self.dropped = 0
        self._worker: asyncio.Task | None = None

    async def __call__(self, chat_id: int, text: str) -> None:
        if len(self.q) >= self.maxlen:
            self.dropped += 1
            log.warning("send queue full (%d), dropping message for %s", self.maxlen, chat_id)
            return
        self.q.append((chat_id, text))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while self.q:
            chat_id, text = self.q[0]
            ok = False
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    await self.deliver(chat_id, text)
                    ok = True
                    break
                except Exception as e:
                    wait = getattr(e, "retry_after", None)  # aiogram's TelegramRetryAfter carries it
                    if wait is None:
                        log.warning("send to %s failed permanently: %s", chat_id, type(e).__name__)
                        break
                    if attempt == MAX_ATTEMPTS:
                        log.warning("send to %s still flood-limited after %d tries", chat_id, MAX_ATTEMPTS)
                        break
                    await self.sleep(float(wait) + 0.5)
            if not ok:
                self.dropped += 1
            self.q.popleft()

    async def flush(self) -> None:
        if self._worker is not None:
            await self._worker
