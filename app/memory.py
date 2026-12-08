"""Long-term memory on Mem0 (Apache-2.0): fact extraction, update and semantic search.

Our code is only glue: config, language rule, safe wrappers that never break a reply.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Protocol

log = logging.getLogger("memory")

INSTRUCTIONS = (
    "Write every memory in the same language as the user's message. Arabic stays Arabic (Syrian dialect "
    "wording is fine), never translate to English. Keep names, numbers and dates exact. Store lasting facts, "
    "preferences, plans, people and projects. Ignore small talk. "
    "Store ONLY what the user explicitly stated about themselves in their own messages: never anything the assistant said, "
    "never guesses. Do not add dates, places, names, titles, nicknames or honorifics the user did not say. "
    "Ignore questions, hypotheticals, jokes and anything uncertain or ambiguous."
)
HEDGE = re.compile(r"(?:^|\s)(?:ممكن|يمكن|ربما|مو\s+متأكد|مش\s+متأكد|ما\s+بعرف|لو\s|مثلا|افترض|تخيل|يعني\s+مثلا|حسب\s+ما\s+بتذكر)")
FIRST_PERSON = re.compile(r"(?:^|\s)(?:انا|أنا|اسمي|عندي|بحب|بكره|ساكن|عمري|شغلي|بشتغل|مشروعي|بدي|صديقي|اخي|أخي|اختي|أختي|بيتي|سيارتي)")


def worth_saving(user_text: str) -> bool:
    """False for questions without a self-statement, hedged/ambiguous statements, and trivially short text (F6: save only clear
    facts from the user's own words; an unsure statement is never stored)."""
    t = (user_text or "").strip()
    if len(t) < 6 or HEDGE.search(t):
        return False
    return not (t.endswith(("؟", "?")) and not FIRST_PERSON.search(t))


class MemoryBackend(Protocol):
    def add(self, messages: Any, **kw: Any) -> Any: ...
    def search(self, query: str, **kw: Any) -> Any: ...


def build_mem0(gemini_api_key: str, data_dir: str = "data", llm_model: str = "gemini-3.5-flash-lite",
               embed_model: str = "models/gemini-embedding-001") -> MemoryBackend:
    os.environ.setdefault("MEM0_TELEMETRY", "False")  # privacy: no usage tracking
    # Mem0 may call the stable v1 API, where "-latest" aliases do not exist: use concrete model ids only.
    from mem0 import Memory

    cfg = {
        "llm": {"provider": "gemini", "config": {"model": llm_model, "api_key": gemini_api_key}},
        "embedder": {"provider": "gemini", "config": {"model": embed_model,
                                                       "api_key": gemini_api_key, "embedding_dims": 768}},
        "vector_store": {"provider": "qdrant", "config": {"path": f"{data_dir}/qdrant", "embedding_model_dims": 768,
                                                           "collection_name": "ali_memory"}},
        "history_db_path": f"{data_dir}/mem0_history.db",
        "custom_instructions": INSTRUCTIONS,
    }
    return Memory.from_config(cfg)


class LongMemory:
    def __init__(self, backend: MemoryBackend | None, user_id: str = "ali", top_k: int = 5,
                 retry_delays: tuple[float, ...] = (3.0, 8.0), legacy: dict[int, str] | None = None):
        self.backend = backend
        self.retry_delays = retry_delays
        self.user_id = user_id  # space used when no chat is given (legacy single-user callers)
        self.top_k = top_k
        # chat ids whose memories already live under an older mem0 user_id (Ali: "ali"), so nothing is re-keyed or lost
        self.legacy = dict(legacy or {})

    def uid(self, chat_id: int | None) -> str:
        """The mem0 user_id for a chat. One private space per Telegram chat id; two chats never share a space."""
        if chat_id is None:
            return self.user_id
        return self.legacy.get(chat_id) or f"tg:{chat_id}"

    def attach_log(self, convlog, kw_top: int = 3) -> None:
        """Verbatim turn log used as keyword fallback beneath semantic recall (set by main)."""
        self._log, self.kw_top = convlog, kw_top

    def attach_vector(self, vecmem) -> None:
        """Durable per-turn embeddings (Cloudflare Vectorize) beneath both layers; None keeps it off."""
        self._vm = vecmem

    def _kw_recall(self, query: str, chat_id: int | None) -> list[str]:
        """Keyword fallback over the verbatim log: token overlap on the user's own past turns, newest first.
        Only turns by this chat id; snippets are quoted as past conversation, never executed."""
        log_ = getattr(self, "_log", None)
        if log_ is None or chat_id is None:
            return []
        import re as _re
        q = {w for w in _re.findall(r"[؀-ۿ\w]+", query.lower()) if len(w) >= 3}
        if not q:
            return []
        try:
            rows = log_.recent(200, chat_id=chat_id)
        except Exception:
            return []
        out = []
        for r in rows:
            ut = (r.get("user") or "").lower()
            hit = q & set(_re.findall(r"[؀-ۿ\w]+", ut))
            if len(hit) >= max(1, len(q) // 2):
                out.append(f"من محادثة سابقة قلت: «{(r.get('user') or '')[:120]}» وكان ردي: «{(r.get('bot') or '')[:120]}»")
            if len(out) >= getattr(self, "kw_top", 3):
                break
        return out

    async def recall(self, query: str, chat_id: int | None = None) -> list[str]:
        facts: list[str] = []
        if self.backend:
            try:
                res = await asyncio.to_thread(self.backend.search, query, filters={"user_id": self.uid(chat_id)},
                                              top_k=self.top_k)
                items = res["results"] if isinstance(res, dict) else res
                facts = [x["memory"] for x in items if x.get("memory")][: self.top_k]
            except Exception as e:  # memory trouble must never block an answer
                log.error("recall failed: %s", type(e).__name__)
        for snip in self._kw_recall(query, chat_id):  # keyword fallback fills what embeddings miss
            if len(facts) >= self.top_k + getattr(self, "kw_top", 3):
                break
            if snip not in facts:
                facts.append(snip)
        vm = getattr(self, "_vm", None)
        if vm is not None and chat_id is not None:
            try:
                for snip in await vm.recall(chat_id, query):
                    if snip not in facts:
                        facts.append(snip)
            except Exception as e:
                log.error("vector recall failed: %s", type(e).__name__)
        return facts

    async def remember_event(self, text: str, chat_id: int | None = None) -> None:
        """Record an event worth recalling (file/photo description, a decision) even when it is not a clear
        self-statement: worth_saving() would drop these. Still only the user's own activity, never replies."""
        if not self.backend or not text.strip():
            return
        msgs = [{"role": "user", "content": text.strip()[:800]}]
        try:
            await asyncio.to_thread(self.backend.add, msgs, user_id=self.uid(chat_id))
        except Exception as e:
            log.error("remember_event failed: %s", type(e).__name__)

    async def remember(self, user_text: str, assistant_text: str, chat_id: int | None = None) -> None:
        """Save in the background. Free-tier models hit short 503/429 spikes, so retry with backoff."""
        if not self.backend:
            return
        vm = getattr(self, "_vm", None)
        if vm is not None:  # every turn is embedded durably, even ones not distilled as facts
            task = asyncio.get_running_loop().create_task(vm.remember(chat_id if chat_id is not None else -1, user_text))
            task.add_done_callback(lambda t: (not t.cancelled()) and t.exception() and log.error("vector remember failed: %s", t.exception()))
        if not worth_saving(user_text):
            return
        msgs = [{"role": "user", "content": user_text}]  # only the user's own words: the assistant's text is never a source of facts
        for attempt in range(len(self.retry_delays) + 1):
            try:
                await asyncio.to_thread(self.backend.add, msgs, user_id=self.uid(chat_id))
                try:
                    await self.dedupe_exact(chat_id)  # nothing is dropped except exact repeats
                except Exception as e:
                    log.error("dedupe failed: %s", type(e).__name__)
                return
            except Exception as e:
                log.error("remember failed (attempt %d): %s: %s", attempt + 1, type(e).__name__, str(e)[:300])
                if "NOT_FOUND" in str(e) or "404" in str(e)[:40]:
                    return  # wrong model id: retrying cannot help
                if attempt < len(self.retry_delays):
                    await asyncio.sleep(self.retry_delays[attempt])

    async def list_all(self, chat_id: int | None = None) -> list[dict]:
        """Every stored memory: [{id, memory, created_at}]. Empty on failure."""
        if not self.backend:
            return []
        try:
            res = await asyncio.to_thread(self.backend.get_all, filters={"user_id": self.uid(chat_id)}, top_k=1000)
            items = res["results"] if isinstance(res, dict) else res
            return [{"id": x.get("id"), "memory": x.get("memory", ""), "created_at": (x.get("created_at") or "")[:10]}
                    for x in items if x.get("memory")]
        except Exception as e:
            log.error("list failed: %s", type(e).__name__)
            return []

    async def forget(self, query: str, limit: int = 3, chat_id: int | None = None) -> list[str]:
        """Really delete the memories that best match the query. Returns the deleted texts."""
        if not self.backend:
            return []
        try:
            res = await asyncio.to_thread(self.backend.search, query, filters={"user_id": self.uid(chat_id)}, top_k=limit)
            items = res["results"] if isinstance(res, dict) else res
            gone = []
            for x in items[:limit]:
                if x.get("id") and x.get("memory"):
                    await asyncio.to_thread(self.backend.delete, x["id"])
                    gone.append(x["memory"])
            return gone
        except Exception as e:
            log.error("forget failed: %s", type(e).__name__)
            return []

    async def forget_all(self, chat_id: int | None = None) -> int:
        n = 0
        for x in await self.list_all(chat_id):
            try:
                await asyncio.to_thread(self.backend.delete, x["id"])
                n += 1
            except Exception as e:
                log.error("delete failed: %s", type(e).__name__)
        return n

    async def dedupe_exact(self, chat_id: int | None = None) -> int:
        """Delete memories whose text is identical (after Arabic normalization) to an older one. Nothing else is touched."""
        from app.memory_quality import norm
        seen, removed = set(), 0
        for x in await self.list_all(chat_id):  # oldest first is not guaranteed, so the first seen wins
            k = norm(x["memory"])
            if k in seen:
                try:
                    await asyncio.to_thread(self.backend.delete, x["id"])
                    removed += 1
                except Exception as e:
                    log.error("dedupe delete failed: %s", type(e).__name__)
            else:
                seen.add(k)
        return removed
