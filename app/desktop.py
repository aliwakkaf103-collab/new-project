"""Desktop agent (tree 14.7.4): the bot reaches Ali's computers OUTBOUND-ONLY: a small client on the PC polls the
server for jobs; nothing listens on the PC. Pairing: Ali says «اربط الكمبيوتر» in Telegram, gets a one-time code,
and runs the client with it; the client registers its name, its allowed folders and its NAMED scripts (name ->
argv, kept on the PC in desktop_agent.json). The server can never send a command: a job is a script name plus
arguments, and the client looks the argv up locally. Every job needs Ali's yes in the bot BEFORE it is queued
(«شغّل X على الجهاز» -> «أنفّذ؟» -> «اي»). Devices and jobs are per user: each chat sees only its own."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

from app.migrate import migrate, sql_step

PAIR_TTL = 600
MAX_OUTPUT = 3000


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class DeviceStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "desktop", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS pair_codes(code TEXT PRIMARY KEY, chat_id INTEGER, expires REAL);"
            "CREATE TABLE IF NOT EXISTS devices(device_id TEXT PRIMARY KEY, chat_id INTEGER, name TEXT, token_hash TEXT, folders TEXT);"
            "CREATE TABLE IF NOT EXISTS scripts(device_id TEXT, name TEXT, argv TEXT, PRIMARY KEY(device_id, name));"
            "CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, script TEXT, args TEXT,"
            " status TEXT, result TEXT, ts REAL)"))])

    def new_pair_code(self, chat_id: int, now: float) -> str:
        code = f"{secrets.randbelow(900000) + 100000}"
        with self.lock:
            self.db.execute("INSERT INTO pair_codes VALUES(?,?,?)", (code, chat_id, now + PAIR_TTL))
            self.db.commit()
        return code

    def pair(self, code: str, name: str, token: str, folders: list[str], scripts: dict[str, list[str]], now: float):
        with self.lock:
            row = self.db.execute("SELECT chat_id, expires FROM pair_codes WHERE code=?", (code,)).fetchone()
            if not row or row[1] < now:
                return None
            device_id = secrets.token_hex(6)
            self.db.execute("DELETE FROM pair_codes WHERE code=?", (code,))
            self.db.execute("INSERT INTO devices VALUES(?,?,?,?,?)", (device_id, row[0], name[:60], _hash(token), json.dumps(folders[:10])))
            for sname, argv in list(scripts.items())[:30]:
                if re.match(r"^[\w\-\u0600-\u06FF ]{1,40}$", sname) and argv and all(isinstance(a, str) for a in argv):
                    self.db.execute("INSERT OR REPLACE INTO scripts VALUES(?,?,?)", (device_id, sname, json.dumps(argv[:10])))
            self.db.commit()
        return device_id

    def auth(self, device_id: str, token: str) -> bool:
        row = self.db.execute("SELECT token_hash FROM devices WHERE device_id=?", (device_id,)).fetchone()
        return bool(row) and secrets.compare_digest(row[0], _hash(token))

    def devices(self, chat_id: int) -> list[dict]:
        rows = self.db.execute("SELECT device_id, name, folders FROM devices WHERE chat_id=?", (chat_id,)).fetchall()
        out = []
        for did, name, folders in rows:
            scripts = [r[0] for r in self.db.execute("SELECT name FROM scripts WHERE device_id=?", (did,)).fetchall()]
            out.append({"device_id": did, "name": name, "folders": json.loads(folders), "scripts": scripts})
        return out

    def script_known(self, device_id: str, script: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM scripts WHERE device_id=? AND name=?", (device_id, script)).fetchone())

    def queue(self, device_id: str, script: str, args: list[str], now: float) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO jobs(device_id, script, args, status, result, ts) VALUES(?,?,?,?,?,?)",
                                  (device_id, script, json.dumps(args[:10]), "queued", "", now))
            self.db.commit()
            return int(cur.lastrowid)

    def next_job(self, device_id: str):
        with self.lock:
            row = self.db.execute("SELECT id, script, args FROM jobs WHERE device_id=? AND status='queued' ORDER BY id LIMIT 1", (device_id,)).fetchone()
            if row:
                self.db.execute("UPDATE jobs SET status='running' WHERE id=?", (row[0],))
                self.db.commit()
                return {"id": row[0], "script": row[1], "args": json.loads(row[2])}
            return None

    def finish(self, device_id: str, job_id: int, ok: bool, output: str) -> None:
        with self.lock:
            self.db.execute("UPDATE jobs SET status=?, result=? WHERE id=? AND device_id=?",
                            ("done" if ok else "failed", output[:MAX_OUTPUT], job_id, device_id))
            self.db.commit()

    def recent_jobs(self, chat_id: int, n: int = 5) -> list[dict]:
        rows = self.db.execute(
            "SELECT j.id, j.script, j.status, j.result FROM jobs j JOIN devices d ON d.device_id=j.device_id "
            "WHERE d.chat_id=? ORDER BY j.id DESC LIMIT ?", (chat_id, n)).fetchall()
        return [{"id": r[0], "script": r[1], "status": r[2], "result": r[3]} for r in rows]


LIST_RE = re.compile(r"^(ال)?أجهز[ةه]|شو\s+(ال)?أجهز[ةه]|my devices", re.I)
PAIR_RE = re.compile(r"(?:اربط|اقرن|اربطي|ربط)\s+(?:لي\s+)?(?:ال)?(كمبيوتر|حاسوب|جهاز|لابتوب|ديسكتوب)\w*|\bpair\s+(?:my\s+)?(?:pc|computer|desktop|laptop)\b", re.I)  # explicit device words only — never «اربط التقويم» (live bug 2:37)
RUN_RE = re.compile(r"(?:شغل|شغّل|نفذ|نفّذ)\w*\s+(.+?)\s+(?:على|ع)\s+(.+)$")
YES_RE = re.compile(r"^(اي|ايه|نعم|اكيد|أكيد|اوكي|تمام|yes|go)$", re.I)
NO_RE = re.compile(r"^(لا|لأ|كلا|بلاش|no)$", re.I)
RESULTS_RE = re.compile(r"نتائج\s*(ال)?(أجهز[ةه]|جهاز)|شو\s+صار\s+(ب|مع)\s*(ال)?(جهاز|كمبيوتر)", re.I)


class DesktopSkill:
    """Telegram side: pairing codes, device list, and the approve-then-queue flow. Per user by chat id."""

    def __init__(self, store: DeviceStore, clock=time.time):
        self.store, self._clock = store, clock
        self._pending: dict[int, tuple[str, str, list[str]]] = {}  # chat_id -> (device_id, script, args)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        now = self._clock()
        if self._pending.get(chat_id):
            if YES_RE.match(t):
                device_id, script, args = self._pending.pop(chat_id)
                jid = self.store.queue(device_id, script, args, now)
                return f"تمام، نزل الأمر عالجهاز (مهمة {jid}). أول ما يخلص بتلقى النتيجة بـ«نتائج الأجهزة»."
            if NO_RE.match(t):
                self._pending.pop(chat_id)
                return "تمام، لغيتها وما نزل شي عالجهاز."
        if PAIR_RE.search(t) and not RUN_RE.search(t):
            code = self.store.new_pair_code(chat_id, now)
            return (f"كود الربط: {code} (صالح 10 دقائق). على الكمبيوتر نزّل desktop_agent.py وجهّز ملف desktop_agent.json "
                    f"فيه المجلدات المسموحة والسكربتات المسماة، بعدين شغّل:\npython desktop_agent.py --server <رابط البوت> --code {code} --name \"جهازي\"\n"
                    "الجهاز بس يتصل هو بالبوت (ما في شي بيفتح منافذ عندك)، وما بينفذ إلا السكربتات اللي سميتها بالملف، وكل تشغيل بيستنى موافقتك هون.")
        if LIST_RE.search(t):
            devs = self.store.devices(chat_id)
            if not devs:
                return "ما في أجهزة مربوطة بعد. قولي «اربط الكمبيوتر» وبعطيك كود."
            lines = [f"- {d['name']} ({d['device_id']}): سكربتات: {', '.join(d['scripts']) or 'بلا'}؛ مجلدات مسموحة: {len(d['folders'])}" for d in devs]
            return "أجهزتك المربوطة:\n" + "\n".join(lines)
        if RESULTS_RE.search(t):
            jobs = self.store.recent_jobs(chat_id)
            if not jobs:
                return "ما في مهام بعد على أجهزتك."
            st = {"queued": "بالطابور", "running": "عم يشتغل", "done": "خلص", "failed": "فشل"}
            return "آخر المهام:\n" + "\n".join(f"- {j['id']} {j['script']}: {st.get(j['status'], j['status'])}" +
                                              (f" — {j['result'][:120]}" if j["result"] else "") for j in jobs)
        m = RUN_RE.search(t)
        if m:
            want_script, want_device = m.group(1).strip(), m.group(2).strip()
            for d in self.store.devices(chat_id):
                if want_device in (d["name"], d["device_id"]):
                    script = next((s for s in d["scripts"] if s == want_script or want_script in s), None)
                    if not script:
                        return f"ما في سكربت اسمه «{want_script}» على {d['name']}. الموجود: {', '.join(d['scripts']) or 'بلا'}. السكربتات بتنسمّى بملف desktop_agent.json على الجهاز نفسه."
                    self._pending[chat_id] = (d["device_id"], script, [])
                    return f"بدك أنفّذ «{script}» على {d['name']}؟ الجهاز بينفذه من ملفه المحلي وبالمجلدات المسموحة بس. قولي «اي» للتأكيد أو «لا» للإلغاء."
            return f"ما لقيت جهاز عندك باسم «{want_device}». قولي «الأجهزة» لعرض المربوطة."
        return None


def register_routes(app, store: DeviceStore, clock=time.time) -> None:
    @app.post("/desktop/pair")
    async def desktop_pair(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        did = store.pair(str(body.get("code", "")), str(body.get("name", "جهاز"))[:60], str(body.get("token", "")),
                         list(body.get("folders", [])), dict(body.get("scripts", {})), clock())
        if not did or len(str(body.get("token", ""))) < 16:
            return JSONResponse({"error": "bad or expired code"}, status_code=403)
        return {"device_id": did}

    @app.post("/desktop/poll")
    async def desktop_poll(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        if not store.auth(str(body.get("device_id", "")), str(body.get("token", ""))):
            return JSONResponse({"error": "auth"}, status_code=403)
        return {"job": store.next_job(str(body.get("device_id", "")))}

    @app.post("/desktop/result")
    async def desktop_result(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        if not store.auth(str(body.get("device_id", "")), str(body.get("token", ""))):
            return JSONResponse({"error": "auth"}, status_code=403)
        store.finish(str(body.get("device_id", "")), int(body.get("id", 0)), bool(body.get("ok")), str(body.get("output", "")))
        return {"ok": True}
