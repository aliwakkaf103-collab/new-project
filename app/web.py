"""Web chat: the same assistant brain as Telegram, in a browser, sharing the user's history, memory and preferences (same chat id).
Sign-in needs no password and no SMS: the user proves they own their Telegram chat. Two ways: (1) /web in Telegram sends a one-time link
(valid 10 minutes; opening it only shows a button, so link-preview bots cannot burn it), (2) type the chat id on the page, the bot sends a 6-digit
code to that Telegram chat. Only whitelisted ids can sign in. Sessions are random tokens stored hashed, in an HttpOnly cookie."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.format import tidy
from app.web_page import PAGE

log = logging.getLogger("web")
COOKIE = "wsid"
CODE_TTL, LINK_TTL, SESSION_TTL = 300, 600, 30 * 86400
MAX_TEXT, MAX_TRIES, MSG_PER_MIN, REPLY_TIMEOUT = 4000, 5, 20, 150
CODES_PER_10MIN, LOGIN_PER_HOUR_IP = 3, 20


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class WebStore:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS web_sessions(h TEXT PRIMARY KEY, chat_id INTEGER, exp REAL);
        CREATE TABLE IF NOT EXISTS web_codes(chat_id INTEGER PRIMARY KEY, h TEXT, exp REAL, tries INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS web_links(h TEXT PRIMARY KEY, chat_id INTEGER, exp REAL);""")
        for col in ("created REAL DEFAULT 0", "ua TEXT DEFAULT ''"):  # older deployments: add the columns in place
            try:
                self.db.execute(f"ALTER TABLE web_sessions ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        self.db.commit()

    def add_session(self, chat_id: int, now: float, ua: str = "") -> str:
        tok = secrets.token_urlsafe(32)
        with self.lock:
            self.db.execute("DELETE FROM web_sessions WHERE exp<?", (now,))
            self.db.execute("INSERT INTO web_sessions(h,chat_id,exp,created,ua) VALUES(?,?,?,?,?)", (_h(tok), chat_id, now + SESSION_TTL, now, ua[:200]))
            self.db.commit()
        return tok

    def sessions(self, chat_id: int, now: float) -> list[dict]:
        rows = self.db.execute("SELECT h, created, ua FROM web_sessions WHERE chat_id=? AND exp>? ORDER BY created DESC", (chat_id, now)).fetchall()
        return [{"id": r[0][:16], "h": r[0], "created": r[1], "ua": r[2] or ""} for r in rows]

    def revoke(self, chat_id: int, sid: str, keep_h: str | None = None) -> int:
        """Drop one of this user's sessions by its short id; sid '*' drops all except keep_h. Never touches another user's sessions."""
        with self.lock:
            if sid == "*":
                cur = self.db.execute("DELETE FROM web_sessions WHERE chat_id=? AND h<>?", (chat_id, keep_h or ""))
            else:
                cur = self.db.execute("DELETE FROM web_sessions WHERE chat_id=? AND substr(h,1,16)=? AND h<>?", (chat_id, sid[:16], keep_h or ""))
            self.db.commit()
            return cur.rowcount

    def session(self, tok: str | None, now: float) -> int | None:
        if not tok:
            return None
        r = self.db.execute("SELECT chat_id, exp FROM web_sessions WHERE h=?", (_h(tok),)).fetchone()
        return int(r[0]) if r and r[1] > now else None

    def drop_session(self, tok: str | None) -> None:
        if tok:
            with self.lock:
                self.db.execute("DELETE FROM web_sessions WHERE h=?", (_h(tok),))
                self.db.commit()

    def drop_all(self, chat_id: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM web_sessions WHERE chat_id=?", (chat_id,))
            self.db.commit()

    def put_code(self, chat_id: int, code: str, now: float) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO web_codes VALUES(?,?,?,0)", (chat_id, _h(f"{chat_id}:{code}"), now + CODE_TTL))
            self.db.commit()

    def check_code(self, chat_id: int, code: str, now: float) -> bool:
        with self.lock:
            r = self.db.execute("SELECT h, exp, tries FROM web_codes WHERE chat_id=?", (chat_id,)).fetchone()
            if not r or r[1] < now or r[2] >= MAX_TRIES:
                return False
            if not hmac.compare_digest(r[0], _h(f"{chat_id}:{code}")):
                self.db.execute("UPDATE web_codes SET tries=tries+1 WHERE chat_id=?", (chat_id,))
                self.db.commit()
                return False
            self.db.execute("DELETE FROM web_codes WHERE chat_id=?", (chat_id,))  # single use
            self.db.commit()
            return True

    def put_link(self, chat_id: int, now: float) -> str:
        tok = secrets.token_urlsafe(24)
        with self.lock:
            self.db.execute("DELETE FROM web_links WHERE exp<?", (now,))
            self.db.execute("INSERT INTO web_links VALUES(?,?,?)", (_h(tok), chat_id, now + LINK_TTL))
            self.db.commit()
        return tok

    def use_link(self, tok: str, now: float) -> int | None:
        with self.lock:
            r = self.db.execute("SELECT chat_id, exp FROM web_links WHERE h=?", (_h(tok),)).fetchone()
            if not r:
                return None
            self.db.execute("DELETE FROM web_links WHERE h=?", (_h(tok),))  # single use, even when expired
            self.db.commit()
            return int(r[0]) if r[1] > now else None


class WebAuth:
    """What Telegram's /web command talks to."""

    def __init__(self, store: WebStore, base_url: str, clock=time.time):
        self.store, self.base_url, self._clock = store, base_url.rstrip("/"), clock

    def login_link(self, chat_id: int) -> str | None:
        if not self.base_url:
            return None
        return f"{self.base_url}/web/login#t={self.store.put_link(chat_id, self._clock())}"


class Code(BaseModel):
    chat_id: int
    code: str = Field(default="", max_length=12)


class Link(BaseModel):
    t: str = Field(max_length=100)


class Msg(BaseModel):
    text: str = Field(max_length=MAX_TEXT)


FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#4a2e2a"/>'
           '<text x="32" y="45" font-family="Georgia,serif" font-size="38" text-anchor="middle" fill="#f6f3ee">K</text></svg>')


class Settings(BaseModel):
    bot: str | None = Field(default=None, max_length=40)
    voice: str | None = None
    length: str | None = None


class Revoke(BaseModel):
    id: str = Field(max_length=40)


class UserId(BaseModel):
    id: int = Field(gt=0, lt=10**15)


VOICE_MODES = {"auto", "always", "only", "never"}
LENGTHS = {"short", "normal", "detailed"}
STARTED = time.time()


def ua_label(ua: str) -> str:
    u = ua.lower()
    dev = "iPhone" if "iphone" in u else "iPad" if "ipad" in u else "Android" if "android" in u else "Mac" if "mac os" in u else "Windows" if "windows" in u else "Linux" if "linux" in u else "جهاز"
    br = "Edge" if "edg/" in u else "Chrome" if "chrome" in u or "crios" in u else "Firefox" if "firefox" in u else "Safari" if "safari" in u else "متصفح"
    return f"{br} على {dev}"


def build_web_router(assistant, allowed, store: WebStore, send_code, profiles=None, is_secret=None, base_url: str = "", clock=time.time,
                     prefs=None, allowlist=None, version: str = "", started: float | None = None) -> APIRouter:
    """prefs: PrefStore (reply mode, length). allowlist: AllowList (owner's user management). Both optional: the page hides what is missing."""
    r = APIRouter()
    t0 = started or STARTED
    secure = base_url.startswith("https")
    locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
    code_log: dict[int, deque] = defaultdict(deque)
    ip_log: dict[str, deque] = defaultdict(deque)
    msg_log: dict[int, deque] = defaultdict(deque)

    def hit(q: deque, limit: int, window: float) -> bool:
        now = clock()
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def user(wsid: str | None) -> int:
        cid = store.session(wsid, clock())
        if cid is None or cid not in allowed:  # removed from the whitelist = locked out at once
            raise HTTPException(401, "not signed in")
        return cid

    def owner(wsid: str | None) -> int:
        cid = user(wsid)
        if allowlist is None or not allowlist.is_admin(cid):
            raise HTTPException(403, "owner only")
        return cid

    def ajax(request: Request) -> None:  # state-changing calls need the custom header: a cross-site form cannot set it
        if request.headers.get("x-requested-with") != "web-chat":
            raise HTTPException(403, "bad request")

    def start_session(resp: Response, chat_id: int, request: Request | None = None) -> None:
        ua = request.headers.get("user-agent", "") if request else ""
        resp.set_cookie(COOKIE, store.add_session(chat_id, clock(), ua), max_age=SESSION_TTL, httponly=True, secure=secure, samesite="lax", path="/")

    def nostore(resp: Response) -> None:
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"

    @r.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse("/chat", status_code=307)

    @r.get("/favicon.ico")
    @r.get("/favicon.svg")
    async def favicon():
        return Response(FAVICON, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    @r.get("/chat", response_class=HTMLResponse)
    @r.get("/web/login", response_class=HTMLResponse)
    async def page():
        h = HTMLResponse(PAGE)
        nostore(h)
        h.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        return h

    @r.post("/web/api/code")
    async def request_code(body: Code, request: Request):
        ip = request.client.host if request.client else "?"
        if not hit(ip_log[ip], LOGIN_PER_HOUR_IP, 3600) or not hit(code_log[body.chat_id], CODES_PER_10MIN, 600):
            raise HTTPException(429, "too many tries")
        if body.chat_id in allowed:
            code = f"{secrets.randbelow(10**6):06d}"
            store.put_code(body.chat_id, code, clock())
            try:
                await send_code(body.chat_id, code)
            except Exception as e:
                log.warning("web code send failed: %s", type(e).__name__)
        return {"ok": True}  # the same answer whether the id exists or not

    @r.post("/web/api/verify")
    async def verify(body: Code, request: Request):
        ip = request.client.host if request.client else "?"
        if not hit(ip_log["v" + ip], 30, 3600):
            raise HTTPException(429, "too many tries")
        if body.chat_id not in allowed or not store.check_code(body.chat_id, body.code.strip(), clock()):
            raise HTTPException(401, "wrong or expired code")
        resp = JSONResponse({"ok": True})
        start_session(resp, body.chat_id, request)
        nostore(resp)
        return resp

    @r.post("/web/api/link")
    async def use_link(body: Link, request: Request):
        cid = store.use_link(body.t, clock())
        if cid is None or cid not in allowed:
            raise HTTPException(401, "link expired or used")
        resp = JSONResponse({"ok": True})
        start_session(resp, cid, request)
        nostore(resp)
        return resp

    @r.get("/web/api/me")
    async def me(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        name = (profiles.name(cid) if profiles else None) or ""
        bot = (profiles.bot_name(cid) if profiles else None) or ""
        resp = JSONResponse({"name": name, "bot": bot, "owner": bool(allowlist and allowlist.is_admin(cid)), "has_settings": prefs is not None, "has_admin": allowlist is not None})
        nostore(resp)
        return resp

    @r.get("/web/api/history")
    async def history(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        h = getattr(assistant, "_hist", {}).get(cid, [])
        out = [{"role": x["role"], "text": tidy(str(x.get("content", "")))[:MAX_TEXT]} for x in h[-40:] if x.get("role") in ("user", "assistant")]
        resp = JSONResponse({"messages": out})
        nostore(resp)
        return resp

    @r.post("/web/api/send")
    async def send(body: Msg, request: Request, wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        if request.headers.get("x-requested-with") != "web-chat":  # a plain cross-site form post cannot set this header
            raise HTTPException(403, "bad request")
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "empty")
        if not hit(msg_log[cid], MSG_PER_MIN, 60):
            raise HTTPException(429, "slow down")
        if is_secret is not None and is_secret(text):
            return {"reply": "هالنص شكله مفتاح أو سر، ما بستقبله بالمتصفح. أرسله على تيليغرام حيث بينحذف تلقائيا."}
        async with locks[cid]:  # one message at a time per user, like Telegram
            try:
                answer = await asyncio.wait_for(assistant.reply(cid, text), REPLY_TIMEOUT)
            except Exception as e:
                log.warning("web reply failed: %s", type(e).__name__)
                answer = "صار عندي تأخير، جرب كمان مرة بعد شوي."
        resp = JSONResponse({"reply": tidy(answer or "")})
        nostore(resp)
        return resp

    # ---- settings (per user) ----
    @r.get("/web/api/settings")
    async def get_settings(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        p = prefs.get(cid) if prefs else {}
        resp = JSONResponse({"bot": (profiles.bot_name(cid) if profiles else None) or "", "voice": p.get("voice", "auto"), "length": p.get("length", "normal")})
        nostore(resp)
        return resp

    @r.post("/web/api/settings")
    async def set_settings(body: Settings, request: Request, wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        ajax(request)
        if body.voice is not None and body.voice not in VOICE_MODES or body.length is not None and body.length not in LENGTHS:
            raise HTTPException(400, "bad value")
        if prefs is not None:
            kw = {k: v for k, v in (("voice", body.voice), ("length", body.length)) if v is not None}
            if kw:
                prefs.set(cid, **kw)
        saved = None
        if body.bot is not None and profiles is not None:
            saved = profiles.set_bot_name(cid, body.bot) or ""
        resp = JSONResponse({"ok": True, "bot": saved})
        nostore(resp)
        return resp

    # ---- this user's signed-in browsers ----
    @r.get("/web/api/sessions")
    async def sessions(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        cur = _h(wsid or "")
        out = [{"id": x["id"], "since": int(x["created"]), "device": ua_label(x["ua"]), "current": x["h"] == cur} for x in store.sessions(cid, clock())]
        resp = JSONResponse({"sessions": out})
        nostore(resp)
        return resp

    @r.post("/web/api/sessions/revoke")
    async def revoke(body: Revoke, request: Request, wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        ajax(request)
        n = store.revoke(cid, body.id, _h(wsid or ""))  # the current browser stays signed in (use logout for that)
        return {"ok": True, "revoked": n}

    # ---- owner only: who may use the bot ----
    def people() -> list[dict]:
        ids = sorted(allowed)
        return [{"id": i, "name": (profiles.name(i) if profiles else None) or "", "owner": bool(allowlist and allowlist.is_admin(i))} for i in ids]

    @r.get("/web/api/admin/users")
    async def admin_users(wsid: str | None = Cookie(default=None)):
        owner(wsid)
        resp = JSONResponse({"users": people()})
        nostore(resp)
        return resp

    @r.post("/web/api/admin/users/add")
    async def admin_add(body: UserId, request: Request, wsid: str | None = Cookie(default=None)):
        owner(wsid)
        ajax(request)
        new = allowlist.add(body.id)
        return {"ok": True, "new": new, "users": people()}

    @r.post("/web/api/admin/users/remove")
    async def admin_remove(body: UserId, request: Request, wsid: str | None = Cookie(default=None)):
        owner(wsid)
        ajax(request)
        if allowlist.is_admin(body.id):
            raise HTTPException(400, "the owner cannot be removed")
        had = allowlist.remove(body.id)
        store.drop_all(body.id)  # remove = lock out at once
        return {"ok": True, "removed": had, "users": people()}

    @r.get("/web/api/status")
    async def status(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        d = {"version": version, "uptime_s": int(clock() - t0), "users": len(allowed) if allowlist and allowlist.is_admin(cid) else None}
        resp = JSONResponse(d)
        nostore(resp)
        return resp

    @r.post("/web/api/logout")
    async def logout(response: Response, wsid: str | None = Cookie(default=None)):
        store.drop_session(wsid)
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    return r
