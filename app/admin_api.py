"""Protected admin API: lets the operator (the lead) talk to the bot directly, without Telegram.

Auth: ADMIN_API_TOKEN (env). Header `Authorization: Bearer <token>` or `X-Admin-Token`. No token configured = disabled (503).
The token is never logged and never echoed; unexpected errors return a generic message.
Admin chats use their own chat id, so they never touch Ali's history or memory."""
import logging
import secrets
import time

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.logging_setup import register_secret

log = logging.getLogger("admin")
ADMIN_CHAT_ID = 9_000_000_001
STARTED = time.time()
MAX_LEN = 2000


class Ask(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_LEN)
    session: str = "default"


def extract_token(authorization: str | None, x_admin_token: str | None) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return (x_admin_token or "").strip()


def build_admin_router(token: str, assistant, health, router, escalator, version: str = "", convlog=None, allowlist=None, profiles=None,
                       companion=None, operator=None, memory=None, reminders_store=None, prefs=None) -> APIRouter:
    r = APIRouter(prefix="/admin")
    if token:
        register_secret(token)

    def auth(authorization: str | None, x_admin_token: str | None) -> None:
        if not token:
            raise HTTPException(503, "admin api disabled")
        if not secrets.compare_digest(extract_token(authorization, x_admin_token).encode(), token.encode()):
            raise HTTPException(401, "unauthorized")

    @r.get("/status")
    async def status(authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        auth(authorization, x_admin_token)
        try:
            checks = [{"name": n, "ok": ok, "detail": d} for n, ok, d in health.checks()]
            opened = len(escalator.store.list("open")) if escalator else 0
            return {"ok": all(c["ok"] for c in checks), "version": version, "uptime_s": int(time.time() - STARTED),
                    "checks": checks, "usage": router.stats(), "open_capability_requests": opened,
                    "providers": {k: router.available(k) for k in ("fast", "deep")}}
        except Exception as e:
            log.warning("admin status failed: %s", type(e).__name__)
            raise HTTPException(500, "status failed") from None

    @r.get("/users")
    async def users(authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        """The whitelist: chat ids, role, and the first name Telegram gave us (if the person has written to the bot)."""
        auth(authorization, x_admin_token)
        if allowlist is None:
            raise HTTPException(503, "whitelist not available")
        rows = [{"chat_id": i, "role": "owner" if allowlist.is_admin(i) else "user", "name": (profiles.name(i) if profiles else None)} for i in allowlist.list()]
        return {"count": len(rows), "users": rows}

    @r.post("/ask")
    async def ask(body: Ask, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        auth(authorization, x_admin_token)
        try:
            reply = await assistant.reply(ADMIN_CHAT_ID, body.message)
            return {"reply": reply}
        except Exception as e:
            log.warning("admin ask failed: %s", type(e).__name__)
            raise HTTPException(500, "ask failed") from None

    @r.post("/selftest")
    async def selftest(body: dict | None = None, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        """Run the built-in (or given) phrases through the real skill chains as the owner; no Telegram, full cleanup."""
        auth(authorization, x_admin_token)
        from app.selftest import run_selftest
        try:
            steps = (body or {}).get("steps")
            out = await run_selftest(assistant, allowlist=allowlist, companion=companion, operator=operator,
                                     memory=memory, reminders_store=reminders_store, prefs=prefs, steps=steps)
            out["version"] = version
            return out
        except Exception as e:
            log.warning("admin selftest failed: %s", type(e).__name__)
            raise HTTPException(500, "selftest failed") from None

    @r.get("/conversations")
    async def conversations(limit: int = 50, chat_id: int | None = None, include_admin: bool = False,
                            authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        """Recent user messages and bot replies, newest first (max 200). Admin-API chats are hidden unless include_admin."""
        auth(authorization, x_admin_token)
        if convlog is None:
            raise HTTPException(503, "conversation log disabled")
        try:
            rows = convlog.recent(limit, chat_id, None if include_admin else ADMIN_CHAT_ID)
            return {"count": len(rows), "conversations": rows}
        except Exception as e:
            log.warning("admin conversations failed: %s", type(e).__name__)
            raise HTTPException(500, "conversations failed") from None

    return r
