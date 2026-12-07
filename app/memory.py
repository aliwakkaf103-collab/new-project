"""Long-term memory on Mem0 (Apache-2.0): fact extraction, update and semantic search.

Our code is only glue: config, language rule, safe wrappers that never break a reply.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Protocol

log = logging.getLogger("memory")

INSTRUCTIONS = (
    "Write every memory in the same language as the user's message. Arabic stays Arabic (Syrian dialect "
    "wording is fine), never translate to English. Keep names, numbers and dates exact. Store lasting facts, "
    "preferences, plans, people and projects. Ignore small talk."
)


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
                 retry_delays: tuple[float, ...] = (3.0, 8.0)):
        self.backend = backend
        self.retry_delays = retry_delays
        self.user_id = user_id
        self.top_k = top_k

    async def recall(self, query: str) -> list[str]:
        if not self.backend:
            return []
        try:
            res = await asyncio.to_thread(self.backend.search, query, filters={"user_id": self.user_id},
                                          top_k=self.top_k)
            items = res["results"] if isinstance(res, dict) else res
            return [x["memory"] for x in items if x.get("memory")][: self.top_k]
        except Exception as e:  # memory trouble must never block an answer
            log.error("recall failed: %s", type(e).__name__)
            return []

    async def remember(self, user_text: str, assistant_text: str) -> None:
        """Save in the background. Free-tier models hit short 503/429 spikes, so retry with backoff."""
        if not self.backend:
            return
        msgs = [{"role": "user", "content": user_text}, {"role": "assistant", "content": assistant_text}]
        for attempt in range(len(self.retry_delays) + 1):
            try:
                await asyncio.to_thread(self.backend.add, msgs, user_id=self.user_id)
                return
            except Exception as e:
                log.error("remember failed (attempt %d): %s: %s", attempt + 1, type(e).__name__, str(e)[:300])
                if "NOT_FOUND" in str(e) or "404" in str(e)[:40]:
                    return  # wrong model id: retrying cannot help
                if attempt < len(self.retry_delays):
                    await asyncio.sleep(self.retry_delays[attempt])
