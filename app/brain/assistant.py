"""Conversation core. Keeps short per-chat history; long memory plugs in later (section 5)."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from app.arabizi import candidates as _ar_cands
from app.arabizi import looks_arabizi as _looks_arabizi
from app.brain.picker import describe_last
from app.brain.picker import parse as parse_pick
from app.brain.research import COMPARE_NOTE, INSUFFICIENT, critique
from app.brain.router import AllProvidersFailed, ModelRouter
from app.capabilities import (
    CLARIFY,
    KNOWN_REPLIES,
    MARKER,
    NUDGE,
    REFUSAL,
    REOPEN_REPLY,
    REPEAT_REPLY,
    RULE_PROMPT,
    RULE_PROMPT_GENERIC,
    SELF_KNOWLEDGE,
    STALE_RULE,
    WARM_REPLY,
    Escalator,
    is_action_request,
)
from app.conversation import LENGTH_RULES, with_reply_context
from app.digest import FWD_PREFIX
from app.guard import NO_PROMISE, clean_script, has_promise, strip_opener, strip_promise_sentences
from app.langdetect import hint_for
from app.memory import LongMemory
from app.persona import GENERIC_PERSONA
from app.textlab import (
    normalize as _norm_text,  # matching-only form: tashkeel/alef variants stripped
)
from app.tools.search import links_text

FAIL_TEXT = "ثواني يا علي وبرجعلك، عم أرتب الاتصال."

# N5: pure greetings / smalltalk never trigger web research (the planner is a model and sometimes searches anyway).
_GREETING = re.compile(
    r"^(مرحبا|مرحبتين|اهلا|أهلا|اهلين|هلا|هاي|هلو|hello|hi|hey|سلام|السلام عليكم|صباح الخير|صباح النور|"
    r"مساء الخير|مساء النور|كيفك|كيفك\b.*|شلونك|شلونك\b.*|شو اخبارك|شو أخبارك|اخبارك|أخبارك|كيف الحال|"
    r"عامل شو|شو مسوي|كيف الصحة|شكرا|شكرا الك|تسلم|تسلملي|يعطيك العافية|باي|مع السلامة|تصبح على خير)(?:\s+(?:اليوم|هلق|هلأ|هالايام|هالأيام|معك|عندك))?[!.؟? ]*$",
    re.I)
# N4: a bare affirmative continues the pending question; it is never a new query and never answered from memory.
_AFFIRM = re.compile(r"^(اي|أي|اه|آه|نعم|أكيد|اكيد|تمام|اوكي|أوكي|ok|okay|yes|صح|مظبوط|هاي|ee|ey|ah|aiwa|aiwaa|mashi|tamam|tayyeb|tayeb|yep|yeah|sure)[!.؟?]*$", re.I)  # Arabizi/English acks continue the pending question too
# N6: bare references (المشكلة/الموضوع) resolve to the last 1-2 turns, never to the summary or saved memory.
_REF = re.compile(r"المشكلة|المشكله|هالموضوع|هاد الموضوع|الموضوع\b|هالحكي|هاد الحكي|نفس الشي|شو الحل|كيف احلها|كيف حلها")
# N6: stale hallucinated fragments (e.g. a truncated Latin draft like "Wor…") never reach the prompt.
_FRAGMENT = re.compile(r"^[\x00-\x7F]+$")  # pure ASCII/Latin; Arabic facts always pass
# Item 9: time-sensitive asks must never hit the answer cache (stale prices/inbox/dates read as truth).
_VOLATILE = re.compile(
    r"ذهب|دهب|سعر|أسعار|اسعار|دولار|يورو|ليرة|صرف|بورصة|سوق|إيميل|ايميل|بريد|رسائل|تقويم|موعد|مواعيد|"
    r"طقس|حرارة|اليوم|هلق|هلأ|الآن|الان|الساعة|التاريخ|أخبار|اخبار|خبر|جديد|آخر|اخر|"
    r"price|gold|usd|weather|today|now|news|mail|inbox|calendar", re.I)

def _volatile_hit(text: str) -> bool:
    """Time-sensitive asks never hit the answer cache; Arabizi phrasings count too (matching only, original kept)."""
    if _VOLATILE.search(text):
        return True
    return _looks_arabizi(text) and any(_VOLATILE.search(v) for v in _ar_cands(text))


log = logging.getLogger("assistant")


AUDIT_READS = {"GmailSkill": "البريد", "CalendarSkill": "التقويم", "DriveSkill": "درايف", "GHubSkill": "GitHub"}
AUDIT_CHANGES = {"Reminders": "التذكيرات", "NotesSkill": "الملاحظات", "PrefSkill": "التفضيلات", "BotNameSkill": "اسم البوت",
                 "WhitelistSkill": "القائمة المسموحة", "ConnectSkill": "ربط الحسابات", "VaultSkill": "الخزنة"}


class Assistant:
    def __init__(self, router: ModelRouter, system_prompt: str, history_len: int = 24,
                 escalator: Escalator | None = None, memory: LongMemory | None = None, reminders=None, skills=None, pre_skills=None,
                 prefs=None, compress_chunk: int = 12, keys=None, researcher=None, profiles=None, tools=None):
        self.router = router
        self.system_prompt = system_prompt + "\n" + RULE_PROMPT + "\n" + SELF_KNOWLEDGE + "\n" + STALE_RULE
        self.generic_prompt = GENERIC_PERSONA + "\n" + RULE_PROMPT_GENERIC + "\n" + SELF_KNOWLEDGE + "\n" + STALE_RULE
        self.tools = tools  # ToolRegistry (FastMCP): one tool step for action requests that would otherwise be escalated
        self.profiles = profiles  # None = single-owner behaviour (every chat is the owner)
        self.escalator = escalator
        self.memory = memory
        self.reminders = reminders
        self.skills = list(skills or [])
        self.pre_skills = list(pre_skills or [])
        self.suggester = None  # set by main: TextLab fuzzy "did you mean" before the model
        self.agent_loop = None  # set by main: AgentLoop (plan/execute/verify/answer) replaces one-shot try_tool  # run before reminders (e.g. price alerts share the word 'نبهني')
        self._tasks: set = set()
        self.pinned: dict[int, str] = {}  # manual model per chat; empty = automatic router
        self.pins = None  # optional PinStore: keeps the picks across restarts and redeploys
        self.last_used: dict[int, object] = {}
        self.researcher = researcher  # plans a web search for anything current/uncertain, any phrasing
        self.convlog = None  # ConversationLog, set by main
        self.audit = None  # ActivityLog, set by main: every skill that acts is recorded by name (6.3.3), never with message text
        self.keys = keys  # KeyFlow: per-user API keys tried before the shared chain
        self.prefs = prefs  # PrefStore or None
        self.history_len, self.compress_chunk = history_len, compress_chunk
        self._hist: dict[int, list] = defaultdict(list)
        self._summary: dict[int, str] = {}

    def _mine(self, chat_id: int, kind: str) -> dict:
        mine = self.keys.candidates(chat_id, kind) if self.keys else []
        return {"prepend": mine} if mine else {}

    def _loc(self, chat_id: int, text: str) -> str:
        """Canned text and prompt wording written for the owner is rewritten for everyone else (see profiles.py)."""
        return text if self.profiles is None else self.profiles.localize(chat_id, text)

    async def _compress(self, chat_id: int) -> None:
        """Long context: when the recent window is full, fold the oldest turns into a running summary."""
        h = self._hist[chat_id]
        if len(h) <= self.history_len:
            return
        old, rest = h[: self.compress_chunk], h[self.compress_chunk:]
        convo = "\n".join(f"{'علي' if m['role'] == 'user' else 'المساعد'}: {m['content']}" for m in old)
        prev = self._summary.get(chat_id, "")
        prompt = ("لخّص هالمحادثة بنقاط قصيرة تحفظ كل الوقائع والقرارات والأسماء والأرقام والمهام المفتوحة. "
                  "ادمجها مع الملخص السابق إن وجد. اكتب الملخص فقط.\n\nالملخص السابق:\n" + (prev or "(لا يوجد)") +
                  "\n\nالمحادثة:\n" + convo)
        try:
            res = await self.router.complete([{"role": "user", "content": prompt}], kind="fast")
            self._summary[chat_id] = res.text.strip()[:3000]
        except Exception:
            pass  # keep the old summary; still trim so memory never grows without bound
        self._hist[chat_id] = rest if len(rest) <= self.history_len * 2 else rest[-self.history_len:]

    async def _pick_reply(self, chat_id: int, cmd) -> str:
        models = self.router.all_models()
        cur = self.pinned.get(chat_id)
        if cmd.kind == "list":
            tail = f"\n\nالمختار بهالمحادثة: {cur or 'تلقائي'}.\nاكتب /model واسم جزء منه (مثلا /model llama) أو /model auto."
            probe = getattr(self.router, "probe_models", None)
            if probe is None:
                return "النماذج المتاحة هلق:\n" + "\n".join(f"- {m}" for m in models) + tail
            res = await probe()
            from app.brain.router import REASON_AR
            good = [m for m in models if res.get(m, (False, ""))[0]]
            bad = [(m, res[m][1]) for m in models if m in res and not res[m][0]]
            out = "النماذج يلي بتجاوب هلق (فحصتها حيا):\n" + ("\n".join(f"✓ {m}" for m in good) or "ولا نموذج ردّ على الفحص هلق.")
            if bad:
                out += "\n\nما اشتغلت هلق:\n" + "\n".join(f"✗ {m}: {REASON_AR.get(c, REASON_AR['other'])}" for m, c in bad)
            return out + "\n(الفحص بنحفظه 10 دقايق، وما بيظهر بالاختيار إلا يلي ردّ.)" + tail
        if cmd.kind == "auto":
            self.pinned.pop(chat_id, None)
            if self.pins is not None:
                self.pins.clear(chat_id)
            return "تمام، رجعت للاختيار التلقائي."
        if cmd.kind == "who":
            return describe_last(self.last_used.get(chat_id), getattr(self.router, "last_trace", None))
        # set
        if not self.router.resolve(cmd.alias):
            return f"ما لقيت نموذج اسمه «{cmd.alias}» بين المتاحين. اكتب /model لشوف القائمة."
        self.pinned[chat_id] = cmd.alias
        if self.pins is not None:
            self.pins.set(chat_id, cmd.alias)
        return f"تمام، رح جاوبك بنموذج «{cmd.alias}» لحد ما تقولي /model auto (وبتضل محفوظة حتى بعد إعادة التشغيل)." if self.pins is not None else f"تمام، رح جاوبك بنموذج «{cmd.alias}» لحد ما تقولي /model auto."

    async def reply(self, chat_id: int, text: str, kind: str | None = None, quoted: str | None = None) -> str:
        cmd = parse_pick(text)
        force = self.pinned.get(chat_id)
        if cmd:
            if cmd.kind == "oneshot":
                if not self.router.resolve(cmd.alias):
                    return f"ما لقيت نموذج اسمه «{cmd.alias}» بين المتاحين. اكتب /model لشوف القائمة."
                force, text = cmd.alias, cmd.rest
            else:
                return await self._pick_reply(chat_id, cmd)
        self.router.last = None
        out = await self._reply(chat_id, text, kind, force, quoted)
        out = clean_script(text, strip_opener(out))  # F1 openers, F10 stray foreign-script runs
        if self.convlog is not None:
            self.convlog.add(chat_id, text, out)
        used = self.router.last
        if used is not None:
            self.last_used[chat_id] = used
            picked = {c.model for c in self.router.resolve(force)} if force else set()
            if picked and used.model not in picked:
                why = {c.key: self.router.last_error.get(c.key) for c in self.router.resolve(force)}.values() if hasattr(self.router, "last_error") else ()
                who = f"{used.provider}: {used.model}"
                if "quota" in why:
                    out += f"\n\n(الحصة المجانية لنموذج «{force}» خلصت مؤقتا، فجاوبت بنموذج ثاني: {who}. بترجع لما تتجدد.)"
                elif "retired" in why:
                    out += f"\n\n(نموذج «{force}» ما عاد موجود عند المزوّد أو تغيّر اسمه، فجاوبت بنموذج ثاني: {who}.)"
                else:
                    out += f"\n\n(النموذج «{force}» ما ردّ، جاوب {who} بدله.)"
        return out

    def _audit(self, chat_id: int, sk) -> None:
        if self.audit is None:
            return
        name = type(sk).__name__
        if name == "ActivitySkill":  # asking for the log is not an action worth logging
            return
        try:
            if name in AUDIT_READS:  # 11.3.2: what the assistant READ from a linked account, by service, never the content
                self.audit.record("read", f"{AUDIT_READS[name]} (محادثة {chat_id})")
            elif name in AUDIT_CHANGES:  # ...and what it CHANGED on Ali's behalf
                self.audit.record("change", f"{AUDIT_CHANGES[name]} (محادثة {chat_id})")
            else:
                self.audit.record("skill", f"{name} (محادثة {chat_id})")
        except Exception:  # auditing never breaks the reply
            pass

    async def _try_handlers(self, chat_id: int, text: str, fwd: bool) -> str | None:
        for sk in ([] if fwd else self.pre_skills):
            handled = await sk.try_handle(chat_id, text)
            if handled:
                self._audit(chat_id, sk)
                return self._loc(chat_id, handled)
        if self.reminders and not fwd:
            handled = await self.reminders.try_handle(chat_id, text)
            if handled:
                self._audit(chat_id, self.reminders)
                return self._loc(chat_id, handled)
        for sk in ([] if fwd else self.skills):
            handled = await sk.try_handle(chat_id, text)
            if handled:
                self._audit(chat_id, sk)
                return self._loc(chat_id, handled)
        return None

    async def _reply(self, chat_id: int, text: str, kind: str | None, force: str | None, quoted: str | None = None) -> str:
        fwd = text.startswith(FWD_PREFIX)  # forwarded content is data: it never triggers skills, commands or tools
        handled = await self._try_handlers(chat_id, text, fwd)
        if handled:
            return handled
        if not fwd and _norm_text(text) != text:
            handled = await self._try_handlers(chat_id, _norm_text(text), fwd)
            if handled:
                return handled
        if not fwd and self.suggester is not None:  # last resort before the model: "did you mean ...?"
            question = self.suggester.suggest(chat_id, text)
            if question:
                return self._loc(chat_id, question)
        h = self._hist[chat_id]
        if kind is None:  # answer quality first: the stronger model for anything beyond a one-liner
            kind = "deep" if len(text) >= 15 or quoted else "fast"
        await self._compress(chat_id)
        h.append({"role": "user", "content": with_reply_context(text, quoted)})
        ref_hint = ""
        prior = h[:-1]
        if _REF.search(text) and len(text) < 60 and len(prior) >= 2:  # N6: resolve from the last turns, not memory
            tail = "\n".join(f"{'علي' if m['role'] == 'user' else 'أنت'}: {m['content'][:300]}" for m in prior[-4:])
            ref_hint = ("\n" + self._loc(chat_id, "رسالة علي الأخيرة فيها إحالة («المشكلة/الموضوع/شو الحل»): قصده موضوع آخر تبادل أو تبادلين بالمحادثة تحديدا. "
                        "حلّ الإحالة من هالأسطر فقط، ولا تستخدم الملخص ولا المعلومات المحفوظة لتفسيرها:\n") + tail)
        elif any(m["role"] == "user" and m["content"].strip() == text.strip() for m in prior):  # N6: repeated question
            ref_hint = ("\n" + self._loc(chat_id, "علي كرر نفس سؤاله حرفيا: جاوب مباشرة وأوضح من المرة الماضية — ممنوع سؤال توضيح ولا التفاف."))
        owner = self.profiles is None or self.profiles.is_owner(chat_id)
        base = self.system_prompt if owner else self.generic_prompt.replace("{name}", self.profiles.who(chat_id))
        bn = self.profiles.bot_name(chat_id) if self.profiles is not None else None
        if bn:
            base += f"\nالمستخدم سمّاك «{bn}»: هذا اسمك عنده، استعمله إذا عرّفت عن نفسك أو سألك عن اسمك."
        system = base + f"\nتاريخ اليوم: {datetime.now(ZoneInfo('Asia/Damascus')):%Y-%m-%d}."
        if not fwd and (lang_hint := hint_for(text)):  # reply style follows how Ali wrote (English / Arabizi / formal Arabic)
            system += "\n" + lang_hint
        if self.prefs:
            rule = LENGTH_RULES.get(self.prefs.get(chat_id)["length"])
            if rule:
                system += "\n" + self._loc(chat_id, rule)
        if self._summary.get(chat_id):
            system += "\nملخص ما سبق من هالمحادثة (للسياق):\n" + self._summary[chat_id]
        if self.memory and not _GREETING.match(text.strip()) and not _AFFIRM.match(text.strip()):
            facts = await self.memory.recall(text, chat_id=chat_id)
            facts = [f for f in facts if not (_FRAGMENT.match(f.strip()) and len(f.split()) <= 3 and not any(c.isdigit() for c in f))]  # N6
            if facts:
                system += "\n" + self._loc(chat_id, "معلومات محفوظة عن علي") + " (استخدمها إذا لها علاقة، ولا تذكرها إذا ما لزمت):\n- " + "\n- ".join(facts)
        srcs, plan, ctx = [], None, ""
        affirm = bool(_AFFIRM.match(text.strip())) and any(m["role"] == "assistant" for m in h)
        if affirm:  # N4: continue the pending question; never a fresh query, never memory-state answers
            system += "\n" + self._loc(chat_id, "رد علي تأكيد قصير: المقصود متابعة آخر سؤال بهالمحادثة (آخر رسالة منك). جاوب بناء عليه مباشرة وباختصار، مو كطلب جديد، ولا تستخدم المعلومات المحفوظة كجواب.")
        if self.researcher and len(text) >= 8 and not affirm and not _GREETING.match(text.strip()):
            plan = await self.researcher.plan(with_reply_context(text, quoted), list(h[:-1]))
            if plan.needs_search:
                srcs = await self.researcher.gather(plan.queries)
                if srcs:
                    ctx = self.researcher.context(srcs)
                    system += "\n\n" + ctx
                else:
                    system += "\n\n" + self._loc(chat_id, "حاولت أبحث وما لقيت مصادر هلق: قل لعلي بصراحة إنك ما قدرت تتأكد وما تجاوب أرقام أو ترتيب من حفظك.")
            if plan.compare:
                system += "\n" + self._loc(chat_id, COMPARE_NOTE)
        system += ref_hint
        msgs = [{"role": "system", "content": system}, *h]
        try:
            res = await self.router.complete(msgs, kind=kind, force=force, use_cache=not srcs and not _volatile_hit(text), **self._mine(chat_id, kind))  # cache plain answers; fresh-source and volatile asks never cached
        except AllProvidersFailed:
            h.pop()  # do not keep a turn that got no answer
            return self._loc(chat_id, FAIL_TEXT)
        out = res.text
        m = MARKER.search(out)
        wants_tool = bool(m) or bool(REFUSAL.search(out))
        if wants_tool and not is_action_request(text):
            # Question or chat: never escalate. Ask the model again for a direct answer.
            try:
                again = await self.router.complete([*msgs, {"role": "system", "content": NUDGE}], kind=kind, force=force, **self._mine(chat_id, kind))
                out = again.text
            except AllProvidersFailed:
                out = self._loc(chat_id, CLARIFY)
            if MARKER.search(out) or REFUSAL.search(out):
                out = self._loc(chat_id, CLARIFY)
        elif wants_tool:
            need = m.group(1).strip() if m else text
            via_tool = None
            if self.tools is not None and not fwd:
                via_tool = await (self.agent_loop.run(chat_id, text) if self.agent_loop is not None
                                  else self.tools.try_tool(self.router, chat_id, text))
            if via_tool:
                h.append({"role": "assistant", "content": via_tool})
                return self._loc(chat_id, via_tool)
            gk = "new"
            if self.escalator:
                gk, _rid = await self.escalator.gap(chat_id, text, need)
            out = self._loc(chat_id, {"new": WARM_REPLY, "repeat": REPEAT_REPLY, "reopened": REOPEN_REPLY}[gk])
        if srcs and INSUFFICIENT.search(out):  # irrelevant results: never show "snippets not enough" plus a source list
            srcs = []
            try:
                out = (await self.router.complete([{"role": "system", "content": system.replace(ctx, "")}, *h], kind=kind, force=force, **self._mine(chat_id, kind))).text
            except AllProvidersFailed:
                out = self._loc(chat_id, CLARIFY)
        if not wants_tool and has_promise(out):  # F1: a plain answer may not promise later work that nothing started
            try:
                out = (await self.router.complete([*msgs, {"role": "assistant", "content": out}, {"role": "system", "content": NO_PROMISE}], kind=kind, force=force, **self._mine(chat_id, kind))).text
            except AllProvidersFailed:
                pass
            if has_promise(out):
                out = strip_promise_sentences(out)
        if plan is not None and plan.deep_check and not wants_tool and out not in (self._loc(chat_id, CLARIFY), self._loc(chat_id, FAIL_TEXT)):
            out = await critique(self.router, text, out, ctx)
        if (out == self._loc(chat_id, CLARIFY) and len(h) >= 2 and h[-1]["role"] == "user"
                and h[-2]["role"] == "assistant" and h[-2]["content"] == self._loc(chat_id, CLARIFY)):
            # N7 loop guard: a second identical clarification never ships. Commit to the best guess, said openly.
            try:
                out = (await self.router.complete(
                    [*msgs, {"role": "system", "content": self._loc(chat_id,
                        "علي وضّح مرتين ولسا السؤال مو واضح: ممنوع سؤال توضيح تالت. اختر أفضل تفسير عندك لقصده، "
                        "ابدأ الرد بـ«حاسب قصدك …» بصراحة، وجاوب على هالتفسير كاملا.")}],
                    kind=kind, force=force, **self._mine(chat_id, kind))).text
            except AllProvidersFailed:
                pass
        h.append({"role": "assistant", "content": out})
        canned = {self._loc(chat_id, r) for r in KNOWN_REPLIES} | {self._loc(chat_id, CLARIFY), self._loc(chat_id, FAIL_TEXT)}
        if srcs and out not in canned:  # N5: a clarification/fallback never carries a sources block
            out += "\n\nالمصادر:\n" + links_text(srcs)
        if self.memory and not fwd and out not in {self._loc(chat_id, r) for r in KNOWN_REPLIES}:  # item 5: owner-typed only
            t = asyncio.create_task(self.memory.remember(text, out, chat_id=chat_id))  # background, never delays the reply
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)
        return out

    async def drain_memory(self, timeout: float = 30.0) -> None:
        """Await pending background memory writes. Chat replies never wait on memory (fire-and-forget is
        correct there); tests and the self-test drain so a write probe cannot race a recall probe (live
        miss, 3:56: the recall ran before mem0's extraction+upsert finished)."""
        pending = [t for t in self._tasks if not t.done()]
        if pending:
            try:
                await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout)
            except Exception as e:
                log.error("drain_memory failed: %s", type(e).__name__)

    def reset(self, chat_id: int) -> None:
        self._hist.pop(chat_id, None)
        self._summary.pop(chat_id, None)
