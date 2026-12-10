"""Protected admin API: lets the operator (the lead) talk to the bot directly, without Telegram.

Auth: ADMIN_API_TOKEN (env). Header `Authorization: Bearer <token>` or `X-Admin-Token`. No token configured = disabled (503).
The token is never logged and never echoed; unexpected errors return a generic message.
Admin chats use their own chat id, so they never touch Ali's history or memory."""
import logging
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Response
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


def make_key_diagnostic(settings, internal_secret):
    admin = settings.admin_api_token
    # Never expose the diagnostic if the affected credential also grants admin access.
    if not admin or (internal_secret and secrets.compare_digest(admin.encode(), internal_secret.encode())):
        return None

    dedicated = settings.user_keys_secret
    if dedicated:
        role = "dedicated"
        if internal_secret and secrets.compare_digest(dedicated.encode(), internal_secret.encode()):
            role = "dedicated_reuses_internal_api_value"
    elif settings.internal_api_secret:
        role = "internal_api_fallback"
    elif settings.telegram_webhook_secret:
        role = "webhook_fallback"
    else:
        role = "unset"
    uri = Path(settings.data_dir, "app.db").resolve().as_uri() + "?mode=ro"

    def check():
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only = ON")
            count = db.execute("SELECT COUNT(*) FROM user_keys").fetchone()[0]
        return {"encryption_configuration": role, "credential_record_count": count}

    return check


def build_admin_router(token: str, assistant, health, router, escalator, version: str = "", convlog=None, allowlist=None, profiles=None, latency=None,
                       companion=None, operator=None, memory=None, reminders_store=None, prefs=None, key_diagnostic=None) -> APIRouter:
    r = APIRouter(prefix="/admin")
    if token:
        register_secret(token)

    fails: list[float] = []  # item 10: repeated bad tokens close the door for everyone for a cooldown

    def auth(authorization: str | None, x_admin_token: str | None) -> None:
        if not token:
            raise HTTPException(503, "admin api disabled")
        now = time.monotonic()
        fails[:] = [t for t in fails if now - t < 60]
        if len(fails) >= 10:
            raise HTTPException(status_code=429, detail="too many failed attempts")
        if not secrets.compare_digest(extract_token(authorization, x_admin_token).encode(), token.encode()):
            fails.append(now)
            raise HTTPException(401, "unauthorized")

    @r.get("/status")
    async def status(authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        auth(authorization, x_admin_token)
        try:
            checks = [{"name": n, "ok": ok, "detail": d} for n, ok, d in health.checks()]
            opened = len(escalator.store.list("open")) if escalator else 0
            return {"ok": all(c["ok"] for c in checks), "version": version, "uptime_s": int(time.time() - STARTED),
                    "checks": checks, "usage": router.stats(), "open_capability_requests": opened,
                    "providers": {k: router.available(k) for k in ("fast", "deep")},
                    "reply_ms": latency.stats() if latency else {"count": 0}}
        except Exception as e:
            log.warning("admin status failed: %s", type(e).__name__)
            raise HTTPException(500, "status failed") from None

    # In production the app factory and this router use the same cached Settings.
    if key_diagnostic is None and token:
        from app.config import get_settings

        settings = get_settings()
        if settings.app_env == "production" and secrets.compare_digest(token.encode(), settings.admin_api_token.encode()):
            key_diagnostic = make_key_diagnostic(settings, settings.internal_api_secret or settings.telegram_webhook_secret)

    if key_diagnostic is not None:
        @r.get("/key-configuration-check", include_in_schema=False)
        def key_configuration_check(response: Response, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
            auth(authorization, x_admin_token)
            try:
                response.headers["Cache-Control"] = "no-store"
                return key_diagnostic()
            except Exception:
                raise HTTPException(503, "diagnostic unavailable") from None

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

    @r.post("/probe-models")
    async def probe_models(authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        """ONE minimal "hi" per selectable model, sent directly (no router fallback), always fresh. Keys never leave the app;
        provider messages are redacted. Free-tier cost: one tiny request per model."""
        auth(authorization, x_admin_token)
        try:
            res = await router.probe_models(ttl_s=0, message="hi")
            rows = []
            for key in router.all_models():
                ok, cls = res.get(key, (False, "other"))
                status = "works" if ok else {"quota": "429", "retired": "404"}.get(cls, cls)
                rows.append({"model": key, "status": status, "works": ok, "class": cls,
                             "message": "" if ok else router.probe_detail.get(key, "")})
            return {"models": rows, "working": sum(1 for x in rows if x["works"]), "total": len(rows)}
        except Exception as e:
            log.warning("probe-models failed: %s", type(e).__name__)
            raise HTTPException(500, "probe failed") from None

    selftest_jobs: dict[str, dict] = {}

    @r.post("/selftest")
    async def selftest(body: dict | None = None, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        """Start the owner-context self-test as a background job (it outlives any HTTP timeout).
        Returns {job_id}; poll GET /admin/selftest/{job_id} for {status, result}."""
        auth(authorization, x_admin_token)
        import asyncio as _asyncio
        import uuid as _uuid

        from app.selftest import run_selftest
        job_id = _uuid.uuid4().hex[:12]
        steps = (body or {}).get("steps")
        selftest_jobs[job_id] = {"status": "running", "result": None}

        async def _run() -> None:
            try:
                out = await run_selftest(assistant, allowlist=allowlist, companion=companion, operator=operator,
                                         memory=memory, reminders_store=reminders_store, prefs=prefs, steps=steps)
                out["version"] = version
                selftest_jobs[job_id] = {"status": "done", "result": out}
            except Exception as e:
                log.warning("admin selftest failed: %s", type(e).__name__)
                selftest_jobs[job_id] = {"status": "failed", "result": None}
        _asyncio.create_task(_run())
        return {"job_id": job_id, "poll": f"/admin/selftest/{job_id}"}

    @r.get("/selftest/{job_id}")
    async def selftest_result(job_id: str, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
        auth(authorization, x_admin_token)
        job = selftest_jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "unknown job")
        return job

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
