"""Telegram bot (aiogram 3), webhook mode, allowlisted to Ali only."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageReactionUpdated,
    ReactionTypeEmoji,
)

from app.approvals import Approvals
from app.brain.assistant import Assistant
from app.conversation import Batcher
from app.digest import FWD_PREFIX, Collector, origin_label
from app.format import tidy
from app.killswitch import KILL_OFF, KILL_ON, MAINTENANCE_LINE
from app.voice import VOICE_MAX_CHARS, exact_items, spoken_clean, spoken_form, voice_ask

log = logging.getLogger("telegram")
MAX_LEN = 4096


MAX_LEN = 4096
_URL = re.compile(r"https?://\S+")


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split on paragraph, then line, then space, never mid-word unless unavoidable, and NEVER mid-URL
    (live N1: an OAuth link arrived cut in half and was dead). A URL that would be cut starts a new
    chunk instead, or stands alone when it is longer than the limit."""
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
        m = _URL.search(text)
        while m:  # if the cut lands inside a URL, move it out
            if m.start() < cut < m.end():
                cut = m.start() if m.start() >= limit // 4 else m.end()
                break
            m = _URL.search(text, m.end())
        if cut <= 0:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


async def send_chunks(message: Message, text: str, retries: int = 3, base_delay: float = 0.5) -> None:
    for chunk in split_message(tidy(text)):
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


def build_router(assistant: Assistant, allowed_ids: list[int], router_stats=None, voice=None, docs=None, expiry=None, images=None, keyflow=None, actionable=None, profiles=None, digest=None, ledger=None, hooks=None, webauth=None, docmaker=None, devagent=None, lab=None, medialab=None, webagent=None, vault=None, reactions=None, approvals=None, killswitch=None, quota=None, latency=None) -> Router:
    r = Router()
    allowed = allowed_ids.ids if hasattr(allowed_ids, "ids") else set(allowed_ids)  # live set: whitelist edits apply at once
    admins = getattr(allowed_ids, "admins", set())
    _maint_last: dict[int, float] = {}

    def _is_admin(m: Message) -> bool:
        return bool(m.from_user and m.from_user.id in admins)

    def kill_toggle(m: Message) -> str | None:
        """Owner-only «أوقف البوت» / «شغّل البوت» (review item 11). Answers before the gate so it can never lock the owner out."""
        if killswitch is None or not _is_admin(m):
            return None
        if KILL_ON.search(m.text or ""):
            killswitch.set(True)
            return "تم، وقّفت البوت عن الكل إلا عنك. لترجّعه قلّي: «شغّل البوت»."
        if KILL_OFF.search(m.text or ""):
            killswitch.set(False)
            return "رجع البوت شغال للكل."
        return None

    async def over_quota(m: Message) -> bool:
        """Daily per-chat turn budget (review item 11): counted even when exempt, blocked only past the limit."""
        if quota is None:
            return False
        allowed, _n = quota.hit(m.chat.id, exempt=_is_admin(m))
        if allowed:
            return False
        await m.answer(loc(m, quota.over_line()))
        return True

    async def killed(m: Message) -> bool:
        """True when the switch is on and the sender is not the owner: a short honest line, once an hour per chat."""
        if killswitch is None or _is_admin(m) or not killswitch.enabled():
            return False
        now = time.time()
        if now - _maint_last.get(m.chat.id, 0) >= 3600:
            _maint_last[m.chat.id] = now
            await m.answer(loc(m, MAINTENANCE_LINE))
        return True
    batcher = Batcher()
    collector = Collector()

    def voice_pref(chat_id: int) -> str:
        return assistant.prefs.get(chat_id)["voice"] if getattr(assistant, "prefs", None) else "auto"

    def quoted_of(m: Message) -> str | None:
        q = getattr(m, "reply_to_message", None)
        return (q.text or q.caption) if q else None

    # Only Ali gets any reply. Everyone else is ignored silently.
    r.message.filter(lambda m: bool(m.from_user) and m.from_user.id in allowed)

    if reactions is not None:  # 14.1.4: record the CURRENT emoji set per message; never reply to a reaction
        @r.message_reaction(lambda u: bool(u.user) and u.user.id in allowed)
        async def on_reaction(update: MessageReactionUpdated):
            emojis = [x.emoji for x in update.new_reaction if isinstance(x, ReactionTypeEmoji)]
            reactions.set(update.chat.id, update.message_id, emojis)

    if approvals is not None:  # item 6: inline موافق/إلغاء buttons; one-shot, TTL'd, same-chat only
        @r.callback_query(F.data.regexp(r"^(appr|deny):[A-Za-z0-9]{8}:[A-Za-z0-9]{16}$"))
        async def on_approval(cb: CallbackQuery):
            if not cb.from_user or cb.from_user.id not in allowed or cb.message is None:
                await cb.answer("هالطلب مو إلك.", show_alert=True)
                return
            decision, aid, nonce = cb.data.split(":", 2)
            result = approvals.resolve(aid, nonce, cb.message.chat.id, approved=(decision == "appr"))
            try:
                await cb.message.edit_text(f"{cb.message.text.splitlines()[0] if cb.message.text else ''}\n\n{result}")
            except Exception:
                await cb.message.answer(result)
            await cb.answer("تم" if decision == "appr" else "اتلغى")

    def tts_voice(chat_id: int):
        return assistant.prefs.get(chat_id)["tts"] if getattr(assistant, "prefs", None) else None

    async def speak(m: Message, text: str) -> bool:
        text = await spoken_form(getattr(assistant, "router", None), text)  # no links or [n]; a long answer is read as a short spoken summary
        if not text:
            return False
        ogg = await voice.synthesize(text, voice=tts_voice(m.chat.id))
        if ogg:
            await m.answer_voice(BufferedInputFile(ogg, filename="reply.ogg"))
            return True
        return False

    async def deliver_text(m: Message, answer: str) -> bool:
        """Send the answer text, except in voice-only mode where a short, plain answer goes out as a voice note alone.
        Anything that would lose content when spoken (long, code, lists with many lines) is also sent as text, and a failed TTS falls back to text.
        Returns True when the answer was already voiced."""
        if voice is not None and voice_pref(m.chat.id) == "only" and answer:
            plain = spoken_clean(answer)
            heavy = (len(plain) > VOICE_MAX_CHARS or "```" in answer or answer.count("\n•") + answer.count("\n1.") >= 4
                     or exact_items(answer) is not None)  # links/IDs/numbers are copyable text, never voice-only
            voiced = await speak(m, answer)
            if voiced and not heavy:
                return True
            await send_chunks(m, answer)
            return voiced
        await send_chunks(m, answer)
        return False

    def recent_context(chat_id: int) -> str:
        h = getattr(assistant, "_hist", {}).get(chat_id, [])
        return "\n".join(x["content"][:200] for x in h[-4:] if x.get("role") == "user")[-500:]

    def seen(m: Message) -> None:
        if profiles is not None and m.from_user is not None:
            profiles.seen(m.chat.id, m.from_user.first_name)

    def loc(m: Message, s: str) -> str:
        return profiles.localize(m.chat.id, s) if profiles is not None else s

    async def send_exact_copy(m: Message, answer: str) -> None:
        """Voice carried the conversation; the exact items (links, codes, IDs, numbers) go as copyable text."""
        items = exact_items(answer or "")
        if items:
            await m.answer(items)

    async def maybe_sample(m: Message) -> None:
        prefs = getattr(assistant, "prefs", None)
        if voice is not None and prefs is not None and prefs.sample.pop(m.chat.id, False):
            await speak(m, loc(m, "هيك صوتي الجديد يا علي. شو رأيك فيه؟"))

    async def guard_secret(m: Message, text: str | None) -> bool:
        """Key intake and key commands. A message holding a key is deleted FIRST, before validation, before anything
        else can see it; the reply only says it was deleted if the delete worked. Returns True when handled."""
        from app.vault import vault_intake
        if vault is not None and text and (vi := vault_intake(text)):
            try:
                await m.delete()
                vault.save(m.chat.id, vi[0], vi[1], vi[2])
                await m.answer("حذفت رسالتك فورا وحفظت السر بالخزنة مشفر. ما بطبعه أبدا، وبنستخدم بس على موقعه وبعد موافقتك. "
                               "المرة الجاية أأمنلك تبعته من رابط «الخزنة» الآمن بدل الشات.")
            except Exception:
                await m.answer("حذفت رسالتك لأنها فيها سر، بس ما قدرت أحفظه بالخزنة. ابعته من رابط «الخزنة» الآمن.")
            return True
        if keyflow is None or not text:
            return False
        from app.userkeys import fill_deleted
        deleted = None
        if keyflow.is_secret(text):
            try:
                await m.delete()
                deleted = True
            except Exception:
                deleted = False
        kr = await keyflow.handle(m.chat.id, text)
        if kr is None:
            return False
        await send_chunks(m, fill_deleted(kr.text, deleted))
        return True

    from app.snapshot import SnapStore, snap_answer
    snap = SnapStore()

    async def reply_to(m: Message, text: str) -> str:
        shot = await snap_answer(docs, snap, m.chat.id, text)
        if shot is not None:
            return shot
        q = quoted_of(m)
        return await (assistant.reply(m.chat.id, text, quoted=q) if q else assistant.reply(m.chat.id, text))

    @r.message(Command("start"))
    async def start(m: Message):
        seen(m)
        await m.answer(loc(m, "أهلين علي، أنا جاهز. اكتب أي شي."))

    @r.message(Command("web"))
    async def web(m: Message):
        seen(m)
        link = webauth.login_link(m.chat.id) if webauth is not None else None
        if not link:
            await m.answer(loc(m, "رابط المتصفح لسا مو مفعّل عندي."))
            return
        await m.answer(loc(m, "هاد رابط دخولك للمحادثة على المتصفح (مرة وحدة، صالح 10 دقائق):\n" + link + "\nلا تشاركه مع حدا."))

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

    @r.message(F.forward_origin, F.text)
    async def on_forward(m: Message):
        """Forwarded pile -> one digest (decisions, asks, short summary). A single forward is just a normal turn."""
        seen(m)
        if await guard_secret(m, m.text):
            return
        if await killed(m):
            return
        if await over_quota(m):
            return
        lines = await collector.submit(m.chat.id, f"[{origin_label(m)}]: {m.text}")
        if lines is None:
            return
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            if len(lines) == 1 or digest is None:
                answer = await reply_to(m, FWD_PREFIX + "\n".join(lines))
            else:
                answer = await digest.run(m.chat.id, lines)
        except Exception:
            log.exception("digest failed")
            answer = "ثواني وبرجعلك، عم أرتب التلخيص."
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)

    @r.message(F.text)
    async def text(m: Message):
        seen(m)
        if await guard_secret(m, m.text):
            return
        toggle = kill_toggle(m)
        if toggle is not None:
            await m.answer(toggle)
            return
        if await killed(m):
            return
        if await over_quota(m):
            return
        if hooks is not None:  # token issuing answers directly: it never enters assistant history or the conversation log
            reply = hooks.handle_command(m.chat.id, m.text)
            if reply is not None:
                await m.answer(reply)
                return
        merged = await batcher.submit(m.chat.id, m.text)
        if merged is None:
            return  # folded into the first message of this burst
        ask_voice, merged, read_last = voice_ask(merged) if voice is not None else (False, merged, False)
        if read_last:  # "اقرأها بصوتك": read the previous answer aloud, no new model call
            prev = next((x["content"] for x in reversed(getattr(assistant, "_hist", {}).get(m.chat.id, [])) if x.get("role") == "assistant"), "")
            await (speak(m, prev) if prev else m.answer(loc(m, "ما عندي جواب سابق أقرأه، اسألني شي وبجاوبك بالصوت.")))
            return
        t0 = latency.start() if latency is not None else None
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            kind_ = images.intent(merged) if images is not None and hasattr(images, "intent") else None
            if kind_ == "find":  # a REAL picture from the web (never "I have no internet")
                img, note = await images.find(merged)
                if img:
                    await m.answer_photo(BufferedInputFile(img, filename="image.jpg"), caption=note)
                    return
                answer = note
            elif images is not None and images.wants_generation(merged):
                img, note = await images.generate(merged)
                if img:
                    if getattr(assistant, "prefs", None) and assistant.prefs.get(m.chat.id)["saver"]:
                        from app.images import shrink
                        img = await asyncio.to_thread(shrink, img)
                    await m.answer_photo(BufferedInputFile(img, filename="image.jpg"), caption=note)
                    return
                answer = note
            else:
                answer = await reply_to(m, merged)
                if images is not None and answer and getattr(images, "wants_promise", None) and images.wants_promise(answer):
                    # the model PROMISED a picture ("جاري توليد صورة..."): deliver it for real, or say it failed (review P1)
                    img, note = await images.generate(merged)
                    if img:
                        await m.answer_photo(BufferedInputFile(img, filename="image.jpg"), caption=note)
                        return
                    answer = "حاولت أولّد الصورة وما نجحت هلق: " + note
        finally:
            stop.set()
            await task
        if approvals is not None and answer:
            visible, aid, nonce = Approvals.split(answer)
            if aid is not None:  # pending approval: the decision happens from the buttons, never from text
                kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="موافق", callback_data=f"appr:{aid}:{nonce}"),
                    InlineKeyboardButton(text="إلغاء", callback_data=f"deny:{aid}:{nonce}")]])
                await m.answer(visible, reply_markup=kb)
                return
        voiced = await deliver_text(m, answer)
        if latency is not None and t0 is not None:
            latency.record(t0)
        if ledger is not None:
            xf = ledger.take_file(m.chat.id)
            if xf is not None:
                await m.answer_document(BufferedInputFile(xf.read_bytes(), filename=xf.name))
        if docmaker is not None:
            made = docmaker.take_file(m.chat.id)
            if made is not None:
                await m.answer_document(BufferedInputFile(made[1], filename=made[0]))
        if devagent is not None:
            proj = devagent.take_file(m.chat.id)
            if proj is not None:
                await m.answer_document(BufferedInputFile(proj[1], filename=proj[0]))
        if webagent is not None:
            shot = webagent.take_file(m.chat.id)
            if shot is not None:
                await m.answer_photo(BufferedInputFile(shot[1], filename=shot[0]))
        if voice is not None and not voiced and (ask_voice or voice_pref(m.chat.id) == "always") and answer:
            if await speak(m, answer):
                await send_exact_copy(m, answer)
        await maybe_sample(m)

    @r.message(F.voice)
    async def on_voice(m: Message):
        seen(m)
        if await killed(m):
            return
        if await over_quota(m):
            return
        if voice is None:
            await m.answer("وصلتني رسالتك الصوتية، بس الصوت لسا ما اشتغل عندي، اكتبلي هلق.")
            return
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            buf = await m.bot.download(m.voice)
            try:
                heard = await voice.transcribe(buf.read(), m.voice.mime_type or "audio/ogg", context=recent_context(m.chat.id))
            except Exception:
                heard = ""
            if not heard or heard.startswith("[غير مفهوم"):
                await m.answer("ما قدرت أسمع التسجيل منيح، فيك تعيده أو تكتبلي؟")
                return
            if keyflow is not None and keyflow.is_secret(heard):
                await guard_secret(m, heard)  # a key spoken aloud: remove the voice note, never echo the transcript
                return
            await m.answer(f"سمعتك: {heard}")
            answer = await reply_to(m, heard)
        finally:
            stop.set()
            await task
        voiced = await deliver_text(m, answer)
        if voice_pref(m.chat.id) != "never" and answer and not voiced:
            if await speak(m, answer):
                await send_exact_copy(m, answer)
        await maybe_sample(m)

    @r.message(F.document | F.photo | F.video | F.video_note | F.audio)
    async def on_file(m: Message):
        seen(m)
        if await killed(m):
            return
        if await over_quota(m):
            return
        if docs is None:
            await m.answer("وصلني الملف بس قراءة الملفات لسا ما اشتغلت عندي.")
            return
        if await guard_secret(m, m.caption):
            return
        mem = getattr(assistant, "memory", None)

        def _note(desc: str) -> None:
            # record the file/photo event for later recall; background, never delays the reply
            if mem is not None:
                asyncio.create_task(mem.remember_event(desc, chat_id=m.chat.id))

        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(m.bot, m.chat.id, stop))
        try:
            vid = getattr(m, "video", None) or getattr(m, "video_note", None)
            aud = getattr(m, "audio", None)
            if m.document:
                f, name, mime = m.document, m.document.file_name or "file", m.document.mime_type
            elif vid or aud:  # 13.3.1: Telegram video / round video / audio sent as media, not as a document
                f = vid or aud
                name = getattr(f, "file_name", None) or ("video.mp4" if vid else "audio.mp3")
                mime = getattr(f, "mime_type", None) or ("video/mp4" if vid else "audio/mpeg")
            else:
                f, name, mime = m.photo[-1], "photo.jpg", "image/jpeg"
            if (f.file_size or 0) > 19 * 1024 * 1024:
                answer = "الملف أكبر من 19 ميغا، ما قدرت أحمّله. ابعته مضغوط أكتر وبقرأه."
            else:
                buf = await m.bot.download(f)
                if (mime or "").startswith("image/"):
                    snap.set(m.chat.id, buf.getvalue())
                is_media = (mime or "").startswith(("audio/", "video/")) or (m.document and (m.document.file_name or "").lower().endswith((".mp3", ".ogg", ".wav", ".m4a", ".mp4", ".mkv", ".webm", ".mov")))
                if medialab is not None and is_media and medialab.wants(m.caption):
                    files, note = await medialab.run(buf.read(), name, m.caption)
                    for i, (blob, fname) in enumerate(files):
                        await m.answer_document(BufferedInputFile(blob, filename=fname), caption=note if i == 0 else None)
                    if files:
                        _note(f"حوّل ملف وسائط «{name}» بطلب: {(m.caption or '')[:200]}")
                        return
                    answer = note
                elif lab is not None and (mime or "").startswith("image/") and lab.wants(m.caption):
                    files, note = await lab.run(buf.read(), m.caption)
                    for i, (blob, fname) in enumerate(files):
                        await m.answer_document(BufferedInputFile(blob, filename=fname), caption=note if i == 0 else None)
                    if files:
                        _note(f"عالج صورة بطلب: {(m.caption or '')[:200]}")
                        return
                    answer = note
                elif images is not None and images.wants_edit(m.caption) and (mime or "").startswith("image/"):
                    out, fname, desc = await images.edit(buf.read(), m.caption)
                    if out:
                        await m.answer_document(BufferedInputFile(out, filename=fname), caption=desc)
                        _note(f"عدّل صورة بطلب: {(m.caption or '')[:200]}")
                        return
                    answer = desc
                elif expiry is not None and expiry.wants_document(m.caption):
                    from app.docs import detect_mime
                    answer = await expiry.from_document(m.chat.id, buf.read(), detect_mime(name, mime))
                    _note(f"سجّل مستند «{name}» عند المؤقّتات: {answer[:200]}")
                else:
                    on = ledger is not None and ledger.active(m.chat.id)
                    from app.docs import VIDEO_SUMMARY_ASK
                    from app.ledger import EXTRACT_NOTE
                    from app.snapshot import DEFAULT_SNAP_PROMPT
                    base = m.caption or (DEFAULT_SNAP_PROMPT if (mime or "").startswith("image/") else VIDEO_SUMMARY_ASK if (mime or "").startswith("video/") else "")
                    answer = await docs.read(buf.read(), name, mime, base + (EXTRACT_NOTE if on else ""), chat_id=m.chat.id)
                    if on:
                        answer += await ledger.offer(m.chat.id, answer)
                    if actionable is not None:
                        answer += await actionable.offer(m.chat.id, answer)
                    _note(f"قرأ «{name}»: {answer[:400]}")
        except Exception:
            answer = "ما قدرت أحمّل الملف هلق، ابعته مرة تانية."
        finally:
            stop.set()
            await task
        await send_chunks(m, answer)

    @r.message()
    async def other(m: Message):
        if killswitch is not None and not _is_admin(m) and killswitch.enabled():
            return  # silent for unknown content types during maintenance
        await m.answer("هالنوع (صوت/صور/ملفات) لسا ما انضاف، قريبا.")

    return r


def build_dispatcher(assistant: Assistant, allowed_ids: list[int], router_stats=None, voice=None, docs=None, expiry=None, images=None, keyflow=None, actionable=None, profiles=None, digest=None, ledger=None, hooks=None, webauth=None, docmaker=None, devagent=None, lab=None, medialab=None, webagent=None, vault=None, reactions=None, approvals=None, killswitch=None, quota=None, latency=None) -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(build_router(assistant, allowed_ids, router_stats, voice, docs, expiry, images, keyflow, actionable, profiles, digest, ledger, hooks, webauth, docmaker, devagent, lab, medialab, webagent, vault, reactions, approvals, killswitch, quota, latency))
    return dp


def build_invite_router(flow) -> Router:
    """Messages from people NOT on the allowlist: only the invite flow answers (code, consent notice, agree). Otherwise silent.
    Included after the main router, so allowlisted users never reach it."""
    r = Router()

    @r.message(F.text)
    async def stranger(m: Message):
        if not m.from_user or m.chat.type != "private":
            return
        out = flow.handle(m.from_user.id, m.text or "")
        if out:
            await m.answer(out)
    return r


def make_bot(token: str) -> Bot:
    return Bot(token=token)


def build_project_dispatcher(companion) -> Dispatcher:
    """Dispatcher for the project companion bot: text only, owner only."""
    dp = Dispatcher()
    r = Router()

    @r.message(F.text)
    async def on_text(message: Message):
        cid = message.chat.id
        stop = asyncio.Event()
        task = asyncio.create_task(keep_typing(message.bot, cid, stop))
        try:
            quoted = ""
            if message.reply_to_message is not None:
                quoted = (message.reply_to_message.text or message.reply_to_message.caption or "")[:500]
            out = await companion.reply(cid, message.text or "", reply_to=quoted or None)
        finally:
            stop.set()
            await task
        await send_chunks(message, out)

    dp.include_router(r)
    return dp
