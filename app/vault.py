"""Secrets vault (Ali 78212072; with the connections system). Owner-only. Website logins are
collected via a ONE-TIME secure web form link — never typed in chat; a secret pasted in chat with
«احفظ سر: name | site | value» is deleted first, saved, and the user is warned to use the form.
Values are Fernet-encrypted at rest (key in TOKEN_ENC_KEY env) and WRITE-ONLY: no command, page or
log ever prints a saved value; «الخزنة» lists names and sites only. A value is used only on its
listed site (get_for_site refuses a different host), any sensitive use asks the owner first
(per-use approval, wired when the first site action needs it), and money actions are out of scope.
Per chat id: one user's secrets are never reachable by another."""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from app.migrate import migrate, sql_step

log = logging.getLogger("vault")
TOKEN_TTL = 600
STATUS_RE = re.compile(r"^(الخزنة|خزنتي|خزنة الأسرار|أسراري|كلمات السر|كلماتي السرية|أضف سر|اضف سر|خزنة)\s*[؟?]*$")
SAVE_ASK_RE = re.compile(r"(كلمة\s*(ال)?سر|باسورد|باسوورد|كلمة\s*(ال)?مرور).*(احفظ|خزن|خزّن|خزنلي|احفظلي|بدي\s*احفظ|بدي\s*اخزن)|(احفظ|خزن|خزّن|خزنلي|احفظلي|بدي\s*(احفظ|اخزن)).*(كلمة\s*(ال)?سر|باسورد|باسوورد|كلمة\s*(ال)?مرور)|^(احفظ|خزن|خزّن)\s+(سر|كلمة\s*(ال)?سر|باسورد)\s*$")
DROP_RE = re.compile(r"^(?:احذف سر|امسح سر|احذف من الخزنة)\s+(.+?)\s*[.!؟?]*$")
ADD_RE = re.compile(r"^احفظ سر\s*[:：]\s*([^|]+)\|([^|]+)\|(.+)$", re.S)


def vault_intake(text: str) -> tuple[str, str, str] | None:
    """Chat intake «احفظ سر: name | site | value» -> (name, site, value). Caller deletes the message FIRST."""
    m = ADD_RE.match(text.strip())
    if not m:
        return None
    name, site, value = (x.strip() for x in m.groups())
    if not name or not value or len(name) > 60 or len(value) > 500:
        return None
    return name[:60], site[:200], value[:500]


def _host(url: str) -> str:
    h = urlparse(url if "://" in url else "https://" + url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


class VaultStore:
    def __init__(self, path: str | Path, fernet):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.f = fernet
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "vault", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS vault(chat_id INTEGER, name TEXT, site TEXT, value TEXT, created REAL, PRIMARY KEY(chat_id, name));"
            "CREATE TABLE IF NOT EXISTS vault_tokens(hash TEXT PRIMARY KEY, chat_id INTEGER, ts REAL);"))])

    def save(self, chat_id: int, name: str, site: str, value: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO vault(chat_id, name, site, value, created) VALUES(?,?,?,?,?)",
                            (chat_id, name, site, self.f.encrypt(value.encode()).decode(), time.time()))
            self.db.commit()
        log.info("vault secret saved (chat, name only)")

    def list(self, chat_id: int) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT name, site, created FROM vault WHERE chat_id=? ORDER BY name", (chat_id,)).fetchall()
        return [{"name": n, "site": s, "created": c} for n, s, c in rows]  # never the value

    def drop(self, chat_id: int, name: str) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM vault WHERE chat_id=? AND name=?", (chat_id, name))
            self.db.commit()
        return cur.rowcount > 0

    def get_for_site(self, chat_id: int, name: str, url: str) -> str | None:
        """Internal use only, never for display: returns the value only when the stored site matches the URL host."""
        with self.lock:
            row = self.db.execute("SELECT site, value FROM vault WHERE chat_id=? AND name=?", (chat_id, name)).fetchone()
        if not row or not row[0] or _host(row[0]) != _host(url):
            return None
        return self.f.decrypt(row[1].encode()).decode()

    def new_form_token(self, chat_id: int) -> str:
        tok = secrets.token_urlsafe(24)
        with self.lock:
            self.db.execute("DELETE FROM vault_tokens WHERE ts<?", (time.time() - TOKEN_TTL,))
            self.db.execute("INSERT INTO vault_tokens(hash, chat_id, ts) VALUES(?,?,?)",
                            (hashlib.sha256(tok.encode()).hexdigest(), chat_id, time.time()))
            self.db.commit()
        return tok

    def burn_form_token(self, token: str) -> int | None:
        h = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            row = self.db.execute("SELECT chat_id, ts FROM vault_tokens WHERE hash=?", (h,)).fetchone()
            self.db.execute("DELETE FROM vault_tokens WHERE hash=?", (h,))
            self.db.commit()
        if not row or time.time() - row[1] > TOKEN_TTL:
            return None
        return row[0]


class VaultSkill:
    def __init__(self, store: VaultStore | None, is_owner, base_url: str = ""):
        self.store, self.is_owner, self.base = store, is_owner, base_url.rstrip("/")

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if STATUS_RE.match(t):
            if not self.is_owner(chat_id):
                return None
            if self.store is None:
                return "الخزنة لسا ما اشتغلت (ناقص مفتاح تشفير بإعدادات الخادم). سجّلتها."
            rows = self.store.list(chat_id)
            listing = "\n".join(f"- {r['name']} ({r['site'] or 'بلا موقع'})" for r in rows) if rows else "- فاضية بعد"
            out = ("خزنتك (للك بس): القيم ما بتنعرض أبدا، لا هون ولا بأي مكان — بس الأسماء:\n" + listing
                   + "\n\nالقيمة بتنحفظ مشفرة وما بيطبعها البوت أبدا، وبتنستخدم بس على موقعها المذكور وبعد موافقتك كل مرة، وبلا أي شي فيه مصاري.")
            if self.base:
                out += "\n\nلإضافة سر جديد افتح هالرابط (لمرة وحدة، ١٠ دقائق):\n" + self.base + "/vault/add?t=" + self.store.new_form_token(chat_id)
            return out
        if SAVE_ASK_RE.search(t):
            if not self.is_owner(chat_id):
                return None
            out = ("أكيد بحفظلك أسرارك، بس ما بقبلها بالشات أبدا — أي كلمة سر تُبعث هون بحذفها فورا. "
                   "الطريقة الآمنة: رابط نموذج لمرة واحدة ينحفظ فيه السر مشفّر، وما بينطبع ولا بينشاف لا برد ولا بسجل. "
                   "وبنستخدم بس على موقعه المذكور وبعد موافقتك كل مرة، وبلا أي شي فيه مصاري.")
            if self.base and self.store is not None:
                out += "\n\nهاي رابط الإضافة (لمرة وحدة، ١٠ دقائق):\n" + self.base + "/vault/add?t=" + self.store.new_form_token(chat_id)
            elif self.store is None:
                out = "الخزنة لسا ما اشتغلت (ناقص مفتاح تشفير بإعدادات الخادم). سجّلتها."
            return out
        m = DROP_RE.match(t)
        if m:
            if not self.is_owner(chat_id) or self.store is None:
                return None
            name = m.group(1)
            return f"حذفت «{name}» من الخزنة نهائيا." if self.store.drop(chat_id, name) else f"ما في سر اسمه «{name}» بخزنتك."
        return None


FORM_PAGE = """<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>إضافة سر للخزنة</title>
<body style="font-family:sans-serif;max-width:26em;margin:3em auto;padding:0 1em">
<h2>إضافة سر لخزنة البوت</h2>
<p>القيمة بتنحفظ مشفرة وما بيشوفها حدا، ولا البوت بيطبعها. بتنستخدم بس على الموقع يلي بتكتبه، وبعد موافقتك كل مرة. الرابط لمرة وحدة.</p>
<form method=post>
<p>الاسم (مثال: دخول فيسبوك)<br><input name=name required maxlength=60 style="width:100%"></p>
<p>الموقع (مثال: facebook.com)<br><input name=site required maxlength=200 style="width:100%"></p>
<p>السر (كلمة السر)<br><input name=value type=password required maxlength=500 style="width:100%"></p>
<button style="padding:.6em 2em">احفظ بالخزنة</button>
</form></body>"""


def register_vault_routes(app, store: VaultStore | None):
    from fastapi import Form
    from fastapi.responses import HTMLResponse, PlainTextResponse

    @app.get("/vault/add", response_class=HTMLResponse)
    async def vault_form(t: str = ""):
        if store is None or store.burn_form_token.__self__ is None:
            return PlainTextResponse("الخزنة غير مفعّلة.", status_code=503)
        # peek without burning: re-insert after check is racy, so validate then keep until POST
        h = hashlib.sha256(t.encode()).hexdigest()
        with store.lock:
            row = store.db.execute("SELECT ts FROM vault_tokens WHERE hash=?", (h,)).fetchone()
        if not t or not row or time.time() - row[0] > TOKEN_TTL:
            return PlainTextResponse("الرابط منتهي أو مُستخدم. اطلب رابطا جديدا بأمر «الخزنة».", status_code=403)
        return FORM_PAGE

    @app.post("/vault/add")
    async def vault_save(t: str = Form(""), name: str = Form(""), site: str = Form(""), value: Form = Form("")):
        if store is None:
            return PlainTextResponse("الخزنة غير مفعّلة.", status_code=503)
        chat_id = store.burn_form_token(t)
        if chat_id is None:
            return PlainTextResponse("الرابط منتهي أو مُستخدم. اطلب رابطا جديدا بأمر «الخزنة».", status_code=403)
        name, site, value = name.strip()[:60], site.strip()[:200], str(value).strip()[:500]
        if not name or not site or not value:
            return PlainTextResponse("كل الحقول مطلوبة.", status_code=400)
        store.save(chat_id, name, site, value)
        return HTMLResponse("<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><body style='font-family:sans-serif;text-align:center;margin-top:4em'>"
                            "<h2>تم. السر انحفظ مشفر بالخزنة.</h2><p>سكّر الصفحة وارجع لتيليغرام. «الخزنة» بتعرض الأسماء بس.</p></body>")
