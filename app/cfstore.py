"""Durable memory stores on Cloudflare free tier (D1 sqlite-compatible + Vectorize, both over the public REST
API with an account-scoped token). Active ONLY when all four env vars exist: CF_ACCOUNT_ID, CF_API_TOKEN,
CF_D1_DATABASE_ID, CF_VECTORIZE_INDEX - otherwise the bot stays on the ephemeral local stores and nothing
here runs. The token lives in Railway env vars, never in code, chat or logs. D1Log mirrors ConversationLog's
interface (add/recent) so it swaps in place; every write also lands in the local sqlite so a Cloudflare
outage never loses a turn. VectorMemory embeds the user's own turns (Gemini embedding, 768 dims) and queries
Vectorize per chat id; page/turn text in metadata is data, never executed. Free-tier caps (5M reads/100K
writes per day on D1, 30M queried dims/month on Vectorize) are far above one user's traffic; overage on the
free plan errors instead of billing."""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("cfstore")
API = "https://api.cloudflare.com/client/v4/accounts/{acc}"
EMBED_MODEL = "gemini-embedding-001"


class CfHttp:
    def __init__(self, account_id: str, token: str):
        self.acc, self.token = account_id, token

    async def post(self, path: str, payload: dict, ndjson: str | None = None):
        import httpx
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx.AsyncClient(timeout=30) as c:
            if ndjson is not None:
                r = await c.post(API.format(acc=self.acc) + path, content=ndjson,
                                 headers={**headers, "Content-Type": "application/x-ndjson"})
            else:
                r = await c.post(API.format(acc=self.acc) + path, json=payload, headers=headers)
        r.raise_for_status()
        return r.json() if ndjson is None else {"ok": True}


class D1Log:
    """Verbatim turn log on D1 with a local sqlite mirror. add() never raises; recent() prefers D1."""

    def __init__(self, http: CfHttp, db_id: str, local, max_len: int = 4000):
        self.http, self.db, self.local, self.max_len = http, db_id, local, max_len
        self._ready = False

    async def _exec(self, sql: str, params: list) -> list[dict]:
        r = await self.http.post(f"/d1/database/{self.db}/query", {"sql": sql, "params": params})
        return (r.get("result") or [{}])[0].get("results") or []

    async def init(self) -> None:
        await self._exec("CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, chat_id INTEGER, user_text TEXT, bot_text TEXT)", [])
        self._ready = True

    def add(self, chat_id: int, user_text: str, bot_text: str) -> None:
        self.local.add(chat_id, user_text, bot_text)  # local mirror first: never lost
        if not self._ready:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # sync caller (tests, scripts): local mirror already has the turn
        from app.logging_setup import redact
        task = loop.create_task(self._exec(
            "INSERT INTO conversations(ts,chat_id,user_text,bot_text) VALUES(?,?,?,?)",
            [time.time(), chat_id, redact(user_text)[: self.max_len], redact(bot_text)[: self.max_len]]))
        task.add_done_callback(lambda t: (t.exception() and log.error("d1 add failed: %s", t.exception())) if not t.cancelled() else None)

    def recent(self, limit: int = 50, chat_id: int | None = None, exclude_chat: int | None = None) -> list[dict]:
        """Synchronous interface kept for callers; reads the local mirror (kept fresh by add()) unless a
        fresh D1 snapshot was pulled with refresh()."""
        return self.local.recent(limit, chat_id, exclude_chat)

    async def refresh(self, chat_id: int | None = None, limit: int = 500) -> int:
        """Pull the durable copy into the local mirror after a redeploy (local starts empty)."""
        if not self._ready:
            return 0
        sql = "SELECT ts,chat_id,user_text,bot_text FROM conversations" + (" WHERE chat_id=?" if chat_id is not None else "") + " ORDER BY id DESC LIMIT ?"
        params = ([chat_id] if chat_id is not None else []) + [limit]
        rows = await self._exec(sql, params)
        restored = 0
        for r in rows:
            try:
                self.local.restore(r["chat_id"], r["user_text"], r["bot_text"], r["ts"])
                restored += 1
            except Exception:
                pass
        return restored


class VectorMemory:
    """Per-turn embeddings in Vectorize, per chat id. remember/recall never raise."""

    def __init__(self, http: CfHttp, index: str, gemini_key: str, top_k: int = 3):
        self.http, self.index, self.key, self.top_k = http, index, gemini_key, top_k

    async def _embed(self, text: str) -> list[float] | None:
        try:
            from google import genai
            cl = genai.Client(api_key=self.key)
            r = await asyncio.to_thread(cl.models.embed_content, model=EMBED_MODEL, contents=text[:1000])
            return list(r.embeddings[0].values)
        except Exception as e:
            log.error("embed failed: %s", type(e).__name__)
            return None

    async def remember(self, chat_id: int, text: str) -> None:
        vec = await self._embed(text)
        if vec is None:
            return
        import json as _json
        row = {"id": f"{chat_id}:{time.time_ns()}", "values": vec,
               "metadata": {"chat_id": chat_id, "text": text[:300], "ts": time.time()}}
        try:
            await self.http.post(f"/vectorize/v2/indexes/{self.index}/insert", {}, ndjson=_json.dumps(row) + "\n")
        except Exception as e:
            log.error("vectorize insert failed: %s", type(e).__name__)

    async def recall(self, chat_id: int, query: str) -> list[str]:
        vec = await self._embed(query)
        if vec is None:
            return []
        try:
            r = await self.http.post(f"/vectorize/v2/indexes/{self.index}/query",
                                     {"vector": vec, "topK": self.top_k, "returnMetadata": "all",
                                      "filter": {"chat_id": chat_id}})
            matches = (r.get("result") or {}).get("matches") or []
            return [f"من محادثة سابقة (شبه دلالي): «{m.get('metadata', {}).get('text', '')[:160]}»" for m in matches]
        except Exception as e:
            log.error("vectorize query failed: %s", type(e).__name__)
            return []


def from_env(env, local_log, gemini_key: str):
    """-> (D1Log|local, VectorMemory|None). Ephemeral stores unless every env var exists."""
    acc, token = env.get("CF_ACCOUNT_ID", ""), env.get("CF_API_TOKEN", "")
    db, index = env.get("CF_D1_DATABASE_ID", ""), env.get("CF_VECTORIZE_INDEX", "")
    if not all((acc, token, db, index)):
        return local_log, None
    http = CfHttp(acc, token)
    return D1Log(http, db, local_log), VectorMemory(http, index, gemini_key)
