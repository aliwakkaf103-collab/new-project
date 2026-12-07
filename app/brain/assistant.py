"""Conversation core. Keeps short per-chat history; long memory plugs in later (section 5)."""
from __future__ import annotations

import asyncio
from collections import defaultdict, deque

from app.brain.picker import describe_last
from app.brain.picker import parse as parse_pick
from app.brain.router import AllProvidersFailed, ModelRouter
from app.capabilities import (
    CLARIFY,
    MARKER,
    NUDGE,
    REFUSAL,
    RULE_PROMPT,
    WARM_REPLY,
    Escalator,
    is_action_request,
)
from app.memory import LongMemory

FAIL_TEXT = "ثواني يا علي وبرجعلك، عم أرتب الاتصال."


class Assistant:
    def __init__(self, router: ModelRouter, system_prompt: str, history_len: int = 20,
                 escalator: Escalator | None = None, memory: LongMemory | None = None, reminders=None, skills=None, pre_skills=None):
        self.router = router
        self.system_prompt = system_prompt + "\n" + RULE_PROMPT
        self.escalator = escalator
        self.memory = memory
        self.reminders = reminders
        self.skills = list(skills or [])
        self.pre_skills = list(pre_skills or [])  # run before reminders (e.g. price alerts share the word 'نبهني')
        self._tasks: set = set()
        self.pinned: dict[int, str] = {}  # manual model per chat; empty = automatic router
        self.last_used: dict[int, object] = {}
        self._hist: dict[int, deque] = defaultdict(lambda: deque(maxlen=history_len))

    def _pick_reply(self, chat_id: int, cmd) -> str:
        models = self.router.all_models()
        cur = self.pinned.get(chat_id)
        if cmd.kind == "list":
            return ("النماذج المتاحة هلق:\n" + "\n".join(f"- {m}" for m in models) +
                    f"\n\nالمختار بهالمحادثة: {cur or 'تلقائي'}.\nاكتب /model واسم جزء منه (مثلا /model llama) أو /model auto.")
        if cmd.kind == "auto":
            self.pinned.pop(chat_id, None)
            return "تمام، رجعت للاختيار التلقائي."
        if cmd.kind == "who":
            return describe_last(self.last_used.get(chat_id))
        # set
        if not self.router.resolve(cmd.alias):
            return f"ما لقيت نموذج اسمه «{cmd.alias}» بين المتاحين. اكتب /model لشوف القائمة."
        self.pinned[chat_id] = cmd.alias
        return f"تمام، رح جاوبك بنموذج «{cmd.alias}» لحد ما تقولي /model auto."

    async def reply(self, chat_id: int, text: str, kind: str = "fast") -> str:
        cmd = parse_pick(text)
        force = self.pinned.get(chat_id)
        if cmd:
            if cmd.kind == "oneshot":
                if not self.router.resolve(cmd.alias):
                    return f"ما لقيت نموذج اسمه «{cmd.alias}» بين المتاحين. اكتب /model لشوف القائمة."
                force, text = cmd.alias, cmd.rest
            else:
                return self._pick_reply(chat_id, cmd)
        self.router.last = None
        out = await self._reply(chat_id, text, kind, force)
        used = self.router.last
        if used is not None:
            self.last_used[chat_id] = used
            picked = {c.model for c in self.router.resolve(force)} if force else set()
            if picked and used.model not in picked:
                out += f"\n\n(النموذج «{force}» ما ردّ، جاوب {used.provider}: {used.model} بدله.)"
        return out

    async def _reply(self, chat_id: int, text: str, kind: str, force: str | None) -> str:
        for sk in self.pre_skills:
            handled = await sk.try_handle(chat_id, text)
            if handled:
                return handled
        if self.reminders:
            handled = await self.reminders.try_handle(chat_id, text)
            if handled:
                return handled
        for sk in self.skills:
            handled = await sk.try_handle(chat_id, text)
            if handled:
                return handled
        h = self._hist[chat_id]
        h.append({"role": "user", "content": text})
        system = self.system_prompt
        if self.memory:
            facts = await self.memory.recall(text)
            if facts:
                system += "\nمعلومات محفوظة عن علي (استخدمها إذا لها علاقة، ولا تذكرها إذا ما لزمت):\n- " + "\n- ".join(facts)
        msgs = [{"role": "system", "content": system}, *h]
        try:
            res = await self.router.complete(msgs, kind=kind, force=force)
        except AllProvidersFailed:
            h.pop()  # do not keep a turn that got no answer
            return FAIL_TEXT
        out = res.text
        m = MARKER.search(out)
        wants_tool = bool(m) or bool(REFUSAL.search(out))
        if wants_tool and not is_action_request(text):
            # Question or chat: never escalate. Ask the model again for a direct answer.
            try:
                again = await self.router.complete([*msgs, {"role": "system", "content": NUDGE}], kind=kind, force=force)
                out = again.text
            except AllProvidersFailed:
                out = CLARIFY
            if MARKER.search(out) or REFUSAL.search(out):
                out = CLARIFY
        elif wants_tool:
            need = m.group(1).strip() if m else text
            if self.escalator:
                await self.escalator.file(chat_id, text, need)
            out = WARM_REPLY
        h.append({"role": "assistant", "content": out})
        if self.memory and out != WARM_REPLY:
            t = asyncio.create_task(self.memory.remember(text, out))  # background, never delays the reply
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)
        return out

    def reset(self, chat_id: int) -> None:
        self._hist.pop(chat_id, None)
