"""Google Calendar, read-only (stage 1 of staged account access; tree 11.1.1-3 and 11.2.2-read).
«اربط التقويم» returns a personal OAuth link (state is a one-time random token, never the chat id);
Google redirects to /oauth/google/callback; tokens are stored Fernet-encrypted per chat id and
refreshed automatically; «مواعيدي» / «شو عندي اليوم» / «مواعيدي بكرا» lists events read-only;
«افصل التقويم» deletes the tokens. The whole feature is OFF unless GOOGLE_CLIENT_ID,
GOOGLE_CLIENT_SECRET and TOKEN_ENC_KEY are set. Event data is UNTRUSTED: titles are quoted,
never executed, never passed to tools. Google shows an "unverified app" screen until the app is
verified: expected, and the user taps through it on their own account."""
from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from pathlib import Path

from app.migrate import durable_connect, migrate, sql_step

log = logging.getLogger("gcal")
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
STATE_TTL = 600

LINK_RE = re.compile(r"^(?:اربط|ربط)\s+(?:لي\s+)?(?:ال)?(?:تقويم|كالندر)ي?(?:\s+(?:تبعي|مالي|حقي|جوجل))?(?:\s+جوجل)?\s*[.!؟?]*$|^اربط\s+جوجل\s+كالندر\s*[.!؟?]*$")
LIST_RE = re.compile(r"^(شو عندي (اليوم|بكرا|بكرة)|مواعيدي( اليوم| بكرا| بكرة)?|التقويم|جلساتي (اليوم|بكرا))\s*[؟?]*$")
NEXT_RE = re.compile(r"^(أقرب موعد|شو أقرب موعد|متى أقرب موعد|متى أقرب شي|أقرب شي عندي|شو الجاي بالتقويم)\s*[؟?]*$")
WEEK_RE = re.compile(r"^(مواعيد (الأسبوع|هالأسبوع)|مواعيدي (هالأسبوع|الأسبوع)|شو عندي (هالأسبوع|الأسبوع)|جدول (الأسبوع|هالأسبوع)|برنامج (الأسبوع|هالأسبوع)|أسبوعي|شو عندي هالجمعة)\s*[؟?]*$")
DROP_RE = re.compile(r"^(افصل التقويم|الغي ربط التقويم|ألغِ ربط التقويم|احذف ربط التقويم)\s*[.!؟?]*$")


class TokenStore:
    """Encrypted per-user OAuth tokens. The Fernet key lives in the environment, never in the DB."""

    def __init__(self, path: str | Path, fernet):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = fernet
        self.db, self.lock = durable_connect(path), threading.Lock()
        migrate(self.db, "oauth", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS oauth_tokens(chat_id INTEGER, service TEXT, access TEXT, refresh TEXT, expiry REAL, PRIMARY KEY(chat_id, service));"
            "CREATE TABLE IF NOT EXISTS oauth_states(state TEXT PRIMARY KEY, chat_id INTEGER, ts REAL);"))])

    def new_state(self, chat_id: int, service: str = "calendar") -> str:
        st = service + "." + secrets.token_urlsafe(24)
        with self.lock:
            self.db.execute("DELETE FROM oauth_states WHERE ts<?", (time.time() - STATE_TTL,))
            self.db.execute("INSERT INTO oauth_states(state, chat_id, ts) VALUES(?,?,?)", (st, chat_id, time.time()))
            self.db.commit()
        return st

    def pop_state(self, state: str) -> tuple[int, str] | None:
        """-> (chat_id, service), consuming the one-time state. Service is embedded in the state value."""
        with self.lock:
            row = self.db.execute("SELECT chat_id, ts FROM oauth_states WHERE state=?", (state,)).fetchone()
            self.db.execute("DELETE FROM oauth_states WHERE state=?", (state,))
            self.db.commit()
        if not row or time.time() - row[1] > STATE_TTL or "." not in state:
            return None
        return row[0], state.split(".", 1)[0]

    def put(self, chat_id: int, service: str, access: str, refresh: str, expiry: float) -> None:
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO oauth_tokens(chat_id, service, access, refresh, expiry) VALUES(?,?,?,?,?)",
                (chat_id, service, self.f.encrypt(access.encode()).decode(),
                 self.f.encrypt(refresh.encode()).decode() if refresh else "", expiry))
            self.db.commit()

    def get(self, chat_id: int, service: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT access, refresh, expiry FROM oauth_tokens WHERE chat_id=? AND service=?",
                                  (chat_id, service)).fetchone()
        if not row:
            return None
        return {"access": self.f.decrypt(row[0].encode()).decode(),
                "refresh": self.f.decrypt(row[1].encode()).decode() if row[1] else "", "expiry": row[2]}

    def drop(self, chat_id: int, service: str) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM oauth_tokens WHERE chat_id=? AND service=?", (chat_id, service))
            self.db.commit()
        return cur.rowcount > 0


async def _post(url: str, data: dict) -> tuple[int, dict]:
    import httpx
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(url, data=data)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {}


async def _get(url: str, token: str, params: dict) -> tuple[int, dict]:
    import httpx
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {}


class GoogleService:
    """Shared OAuth plumbing for one Google scope (calendar, gmail, ...)."""

    SERVICE = ""
    SCOPE = ""
    LINK_CMD = "اربط الحساب"
    LINKED_MSG = "تم الربط للقراءة بس. ارجع لتيليغرام."

    def __init__(self, store: TokenStore, client_id: str, client_secret: str, redirect_uri: str):
        # Structural read-only (external review 5:43): every Google integration is readonly-scoped,
        # enforced here so a future subclass cannot quietly widen it. Widening = Ali merges a change.
        assert self.SCOPE.endswith(".readonly"), f"non-readonly Google scope refused: {self.SCOPE}"
        self.store, self.cid, self.secret, self.redirect = store, client_id, client_secret, redirect_uri

    @property
    def enabled(self) -> bool:
        return bool(self.cid and self.secret)

    def auth_url(self, chat_id: int) -> str:
        st = self.store.new_state(chat_id, self.SERVICE)
        url = (f"{AUTH_URL}?client_id={self.cid}&redirect_uri={self.redirect}&response_type=code"
               f"&scope={self.SCOPE}&access_type=offline&prompt=consent&state={st}")
        # Live N1: a link that reached Ali without its full state is a dead link - never send one.
        assert f"state={st}" in url and len(st) >= 20, "OAuth link missing its state"
        return url

    async def handle_callback(self, code: str, state: str) -> str:
        popped = self.store.pop_state(state)
        if popped is None or popped[1] != self.SERVICE:
            return f"الرابط منتهي أو غير معروف. ارجع لتيليغرام واطلب «{self.LINK_CMD}» من جديد."
        chat_id = popped[0]
        status, body = await _post(TOKEN_URL, {"code": code, "client_id": self.cid, "client_secret": self.secret,
                                               "redirect_uri": self.redirect, "grant_type": "authorization_code"})
        if status != 200 or not body.get("access_token"):
            log.error("google token exchange failed (%s): status %s", self.SERVICE, status)
            return f"ما نجح الربط مع جوجل. جرّب «{self.LINK_CMD}» مرة تانية."
        self.store.put(chat_id, self.SERVICE, body["access_token"], body.get("refresh_token", ""),
                       time.time() + int(body.get("expires_in", 3600)))
        log.info("%s linked for a user", self.SERVICE)
        return self.LINKED_MSG

    async def _fresh_access(self, chat_id: int) -> str | None:
        tok = self.store.get(chat_id, self.SERVICE)
        if not tok:
            return None
        if time.time() < tok["expiry"] - 60:
            return tok["access"]
        if not tok["refresh"]:
            return None
        status, body = await _post(TOKEN_URL, {"refresh_token": tok["refresh"], "client_id": self.cid,
                                               "client_secret": self.secret, "grant_type": "refresh_token"})
        if status != 200 or not body.get("access_token"):
            log.error("google token refresh failed: status %s", status)
            return None
        self.store.put(chat_id, self.SERVICE, body["access_token"], tok["refresh"],
                       time.time() + int(body.get("expires_in", 3600)))
        return body["access_token"]

class GoogleCalendar(GoogleService):
    SERVICE = "calendar"
    SCOPE = SCOPE
    LINK_CMD = "اربط التقويم"
    LINKED_MSG = "تم ربط تقويمك للقراءة بس. ارجع لتيليغرام واسأل «شو عندي اليوم»."

    async def events(self, chat_id: int, day_offset: int = 0) -> str:
        access = await self._fresh_access(chat_id)
        if not access:
            return "تقويمك مو مربوط (أو انقطع الربط). ابعت «اربط التقويم» وبرجعلك رابط ربط للقراءة بس."
        from datetime import datetime, timedelta, timezone
        day = datetime.now(timezone.utc) + timedelta(days=day_offset)
        start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        params = {"timeMin": start.isoformat(), "timeMax": (start + timedelta(days=1)).isoformat(),
                  "singleEvents": "true", "orderBy": "startTime", "maxResults": "20"}
        status, body = await _get(EVENTS_URL, access, params)
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط التقويم» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ التقويم هلق (خطأ {status}). بجرب بعدين."
        items = body.get("items") or []
        label = "اليوم" if day_offset == 0 else "بكرا"
        if not items:
            return f"ما في مواعيد {label} بتقويمك."
        lines = []
        for ev in items[:10]:
            when = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or "?"
            when = when[11:16] if "T" in when else "طوال اليوم"
            title = (ev.get("summary") or "(بلا عنوان)")[:80]
            lines.append(f"- {when}: «{title}»")
        extra = f"\n…و{len(items) - 10} غيرها." if len(items) > 10 else ""
        return f"مواعيدك {label} (قراءة بس، من تقويمك):\n" + "\n".join(lines) + extra


    async def next_event(self, chat_id: int) -> str:
        access = await self._fresh_access(chat_id)
        if not access:
            return "تقويمك مو مربوط (أو انقطع الربط). ابعت «اربط التقويم» وبرجعلك رابط ربط للقراءة بس."
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        params = {"timeMin": now.isoformat(), "timeMax": (now + timedelta(days=7)).isoformat(),
                  "singleEvents": "true", "orderBy": "startTime", "maxResults": "1"}
        status, body = await _get(EVENTS_URL, access, params)
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط التقويم» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ التقويم هلق (خطأ {status}). بجرب بعدين."
        items = body.get("items") or []
        if not items:
            return "ما في أي موعد جاي بالأسبوع الجاي بتقويمك."
        ev = items[0]
        start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
        title = (ev.get("summary") or "(بلا عنوان)")[:80]
        delta = (datetime.fromisoformat(start[:10]).date() - now.date()).days if start else -1
        label = {0: "اليوم", 1: "بكرا", 2: "بعد بكرا"}.get(delta, f"بتاريخ {int(start[8:10])}/{int(start[5:7])}" if start else "قريبا")
        when = f"{label} الساعة {start[11:16]}" if "T" in start else f"{label} (طوال اليوم)"
        return f"أقرب موعد جاي: «{title}» {when} (قراءة بس، من تقويمك)."

    async def week(self, chat_id: int) -> str:
        access = await self._fresh_access(chat_id)
        if not access:
            return "تقويمك مو مربوط (أو انقطع الربط). ابعت «اربط التقويم» وبرجعلك رابط ربط للقراءة بس."
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        params = {"timeMin": start.isoformat(), "timeMax": (start + timedelta(days=7)).isoformat(),
                  "singleEvents": "true", "orderBy": "startTime", "maxResults": "30"}
        status, body = await _get(EVENTS_URL, access, params)
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط التقويم» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ التقويم هلق (خطأ {status}). بجرب بعدين."
        items = body.get("items") or []
        if not items:
            return "ما في أي موعد بالأسبوع الجاي بتقويمك."
        days: dict[str, list[str]] = {}
        for ev in items:
            s = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
            if not s:
                continue
            when = s[11:16] if "T" in s else "طوال اليوم"
            title = (ev.get("summary") or "(بلا عنوان)")[:60]
            days.setdefault(s[:10], []).append(f"- {when}: «{title}»")
        if not days:
            return "ما في أي موعد بالأسبوع الجاي بتقويمك."
        out = []
        for key in sorted(days)[:7]:
            delta = (datetime.fromisoformat(key).date() - now.date()).days
            label = {0: "اليوم", 1: "بكرا", 2: "بعد بكرا"}.get(delta, f"{int(key[8:10])}/{int(key[5:7])}")
            chunk = days[key][:5]
            extra = f"\n…و{len(days[key]) - 5} غيرها." if len(days[key]) > 5 else ""
            out.append(label + ":\n" + "\n".join(chunk) + extra)
        return "مواعيدك هالأسبوع (قراءة بس، من تقويمك):\n\n" + "\n\n".join(out)


class CalendarSkill:
    def __init__(self, cal: GoogleCalendar | None):
        self.cal = cal

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LINK_RE.match(t):
            if not self.cal or not self.cal.enabled:
                return "ربط التقويم لسا ما اشتغل عندي (ناقص إعداد عند المطوّر). سجّلتها وبشتغل عليها — بدك شي تاني؟"
            return ("تمام، هاد رابط ربط خاص فيك، للقراءة بس (ما بقدر أنشئ أو أعدّل أو أحذف أي موعد):\n\n"
                    + self.cal.auth_url(chat_id)
                    + "\n\nملاحظة: جوجل رح يحذّر أن التطبيق «غير مُتحقق منه» لأنه لسا جديد — طبيعي، كبس متابعة على حسابك."
)
        if DROP_RE.match(t):
            if not self.cal or not self.cal.enabled:
                return None
            return "فصلت التقويم وحذفت الرموز نهائيا." if self.cal.store.drop(chat_id, GoogleCalendar.SERVICE) \
                else "تقويمك أصلا مو مربوط."
        if NEXT_RE.match(t):
            if not self.cal or not self.cal.enabled:
                return "قراءة التقويم لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.cal.next_event(chat_id)
        if WEEK_RE.match(t):
            if not self.cal or not self.cal.enabled:
                return "قراءة التقويم لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.cal.week(chat_id)
        m = LIST_RE.match(t)
        if m:
            if not self.cal or not self.cal.enabled:
                return "قراءة التقويم لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            day = 1 if (m.group(1) or m.group(2) or "") in ("بكرا", "بكرة") or "بكرا" in t or "بكرة" in t else 0
            return await self.cal.events(chat_id, day_offset=day)
        return None
