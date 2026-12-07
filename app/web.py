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
from fastapi.responses import HTMLResponse, JSONResponse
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
        self.db.commit()

    def add_session(self, chat_id: int, now: float) -> str:
        tok = secrets.token_urlsafe(32)
        with self.lock:
            self.db.execute("DELETE FROM web_sessions WHERE exp<?", (now,))
            self.db.execute("INSERT INTO web_sessions VALUES(?,?,?)", (_h(tok), chat_id, now + SESSION_TTL))
            self.db.commit()
        return tok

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


def build_web_router(assistant, allowed, store: WebStore, send_code, profiles=None, is_secret=None, base_url: str = "", clock=time.time) -> APIRouter:
    r = APIRouter()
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

    def start_session(resp: Response, chat_id: int) -> None:
        resp.set_cookie(COOKIE, store.add_session(chat_id, clock()), max_age=SESSION_TTL, httponly=True, secure=secure, samesite="lax", path="/")

    def nostore(resp: Response) -> None:
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"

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
        start_session(resp, body.chat_id)
        nostore(resp)
        return resp

    @r.post("/web/api/link")
    async def use_link(body: Link):
        cid = store.use_link(body.t, clock())
        if cid is None or cid not in allowed:
            raise HTTPException(401, "link expired or used")
        resp = JSONResponse({"ok": True})
        start_session(resp, cid)
        nostore(resp)
        return resp

    @r.get("/web/api/me")
    async def me(wsid: str | None = Cookie(default=None)):
        cid = user(wsid)
        name = (profiles.name(cid) if profiles else None) or ""
        bot = (profiles.bot_name(cid) if profiles else None) or ""
        resp = JSONResponse({"name": name, "bot": bot})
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

    @r.post("/web/api/logout")
    async def logout(response: Response, wsid: str | None = Cookie(default=None)):
        store.drop_session(wsid)
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    return r
