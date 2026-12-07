"""Telegram bot (aiogram 3), webhook mode, allowlisted to Ali only."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from app.brain.assistant import Assistant
from app.conversation import Batcher
from app.voice import should_speak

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


def build_router(assistant: Assistant, allowed_ids: list[int], router_stats=None, voice=None, docs=None, expiry=None, images=None, keyflow=None) -> Router:
    r = Router()
    allowed = set(allowed_ids)
    batcher = Batcher()

    def voice_pref(chat_id: int) -> str:
        return assistant.prefs.get(chat_id)["voice"] if getattr(assistant, "prefs", None) else "auto"

    def quoted_of(m: Message) -> str | None:
        q = getattr(m, "reply_to_message", None)
        return (q.text or q.caption) if q else None

    # Only Ali gets any reply. Everyone else is ignored silently.
    r.message.filter(F.from_user.id.in_(allowed) if allowed else F.from_user.id == -1)

    async def reply_to(m: Message, text: str) -> str:
        q = quoted_of(m)
        return await (assistant.reply(m.chat.id, text, quoted=q) if q else assistant.reply(m.chat.id, text))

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

    @r.message(Command("model"))
    async def model_cmd(m: Message):
        await send_chunks(m, await assistant.reply(m.chat.id, m.text))

    @r.message(F.text)
    async def text(m: Message):
        if keyflow is not None:  # before batching/assistant/memory: a pasted key must never reach them
            kr = await keyflow.handle(m.chat.id, m.text)
            if kr is not None:
                if kr.delete_message:
                    try:
                        await m.delete()
                    except Exception:
                        pass  # no permission/too old: the reply still tells the user to delete it
                await send_chunks(m, kr.text)
                return
        merged = await batcher.submit(m.chat.id, m.text)
        if merged is None:
            return  # folded into the first message of this burst
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            if images is not None and images.wants_generation(merged):
                img, note = await images.generate(merged)
                if img:
                    await m.answer_photo(BufferedInputFile(img, filename="image.jpg"), caption=note)
                    return
                answer = note
            else:
                answer = await reply_to(m, merged)
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)
        if voice is not None and voice_pref(m.chat.id) == "always" and should_speak(answer, True):
            ogg = await voice.synthesize(answer)
            if ogg:
                await m.answer_voice(BufferedInputFile(ogg, filename="reply.ogg"))

    @r.message(F.voice)
    async def on_voice(m: Message):
        if voice is None:
            await m.answer("وصلتني رسالتك الصوتية، بس الصوت لسا ما اشتغل عندي، اكتبلي هلق.")
            return
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            buf = await m.bot.download(m.voice)
            try:
                heard = await voice.transcribe(buf.read(), m.voice.mime_type or "audio/ogg")
            except Exception:
                heard = ""
            if not heard or heard.startswith("[غير مفهوم"):
                await m.answer("ما قدرت أسمع التسجيل منيح، فيك تعيده أو تكتبلي؟")
                return
            await m.answer(f"سمعتك: {heard}")
            answer = await reply_to(m, heard)
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)
        if voice_pref(m.chat.id) != "never" and should_speak(answer, True):
            ogg = await voice.synthesize(answer)
            if ogg:
                await m.answer_voice(BufferedInputFile(ogg, filename="reply.ogg"))

    @r.message(F.document | F.photo)
    async def on_file(m: Message):
        if docs is None:
            await m.answer("وصلني الملف بس قراءة الملفات لسا ما اشتغلت عندي.")
            return
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            if m.document:
                f, name, mime = m.document, m.document.file_name or "file", m.document.mime_type
            else:
                f, name, mime = m.photo[-1], "photo.jpg", "image/jpeg"
            if (f.file_size or 0) > 19 * 1024 * 1024:
                answer = "الملف أكبر من 19 ميغا، ما قدرت أحمّله. ابعته مضغوط أكتر وبقرأه."
            else:
                buf = await m.bot.download(f)
                if images is not None and images.wants_edit(m.caption) and (mime or "").startswith("image/"):
                    out, fname, desc = await images.edit(buf.read(), m.caption)
                    if out:
                        await m.answer_document(BufferedInputFile(out, filename=fname), caption=desc)
                        return
                    answer = desc
                elif expiry is not None and expiry.wants_document(m.caption):
                    from app.docs import detect_mime
                    answer = await expiry.from_document(m.chat.id, buf.read(), detect_mime(name, mime))
                else:
                    answer = await docs.read(buf.read(), name, mime, m.caption or "")
        except Exception:
            answer = "ما قدرت أحمّل الملف هلق، ابعته مرة تانية."
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)

    @r.message()
    async def other(m: Message):
        await m.answer("هالنوع (صوت/صور/ملفات) لسا ما انضاف، قريبا.")

    return r


def build_dispatcher(assistant: Assistant, allowed_ids: list[int], router_stats=None, voice=None, docs=None, expiry=None, images=None, keyflow=None) -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(build_router(assistant, allowed_ids, router_stats, voice, docs, expiry, images, keyflow))
    return dp


def make_bot(token: str) -> Bot:
    return Bot(token=token)
