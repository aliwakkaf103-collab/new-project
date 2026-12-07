"""Telegram bot (aiogram 3), webhook mode, allowlisted to Ali only."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.types import Message

from app.brain.assistant import Assistant

log = logging.getLogger("telegram")
MAX_LEN = 4096


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split on paragraph, then line, then space, never mid-word unless unavoidable."""
    text = text.strip()
    if not text:
        return []
    parts: list[str] = []
    while len(text) > limit:
        cut = -1
        for sep in ("\n\n", "\n", " "):
            cut = text.rfind(sep, 0, limit)
            if cut >= limit // 2:
                break
            cut = -1
        if cut == -1:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


async def send_chunks(message: Message, text: str, retries: int = 3, base_delay: float = 0.5) -> None:
    for chunk in split_message(text):
        for attempt in range(retries):
            try:
                await message.answer(chunk)
                break
            except Exception as e:
                if attempt == retries - 1:
                    log.error("send failed after retries: %s", type(e).__name__)
                    raise
                await asyncio.sleep(base_delay * (2 ** attempt))


async def keep_typing(bot: Any, chat_id: int, stop: asyncio.Event, interval: float = 4.0) -> None:
    while not stop.is_set():
        try:
            await bot.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def build_router(assistant: Assistant, allowed_ids: list[int], router_stats=None) -> Router:
    r = Router()
    allowed = set(allowed_ids)

    # Only Ali gets any reply. Everyone else is ignored silently.
    r.message.filter(F.from_user.id.in_(allowed) if allowed else F.from_user.id == -1)

    @r.message(Command("start"))
    async def start(m: Message):
        await m.answer("أهلين علي، أنا جاهز. اكتب أي شي.")

    @r.message(Command("reset"))
    async def reset(m: Message):
        assistant.reset(m.chat.id)
        await m.answer("تم، بلشنا محادثة جديدة.")

    @r.message(Command("status"))
    async def status(m: Message):
        s = router_stats() if router_stats else {}
        await m.answer(f"شغال. إحصاء النماذج: {s}")

    @r.message(F.text)
    async def text(m: Message):
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            answer = await assistant.reply(m.chat.id, m.text)
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)

    @r.message()
    async def other(m: Message):
        await m.answer("هالنوع (صوت/صور/ملفات) لسا ما انضاف، قريبا.")

    return r


def build_dispatcher(assistant: Assistant, allowed_ids: list[int], router_stats=None) -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(build_router(assistant, allowed_ids, router_stats))
    return dp


def make_bot(token: str) -> Bot:
    return Bot(token=token)
