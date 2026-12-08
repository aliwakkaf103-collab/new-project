"""Android bridge (tree 14.7.5): bot -> phone, outbound-only like the desktop agent. Tasker on Ali's phone polls
/tasker/poll every few minutes (HTTP Request action) and runs the NAMED task a job carries; the bot can never send
an arbitrary command, only a task name the phone registered at pairing. Tasks marked sensitive wait for Ali's
«اي» in the bot before queueing; the rest queue directly. Each user sees only their own phone and jobs."""
from __future__ import annotations

import hashlib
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
MAX_OUTPUT = 1500


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TaskerStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "tasker", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS pair_codes(code TEXT PRIMARY KEY, chat_id INTEGER, expires REAL);"
            "CREATE TABLE IF NOT EXISTS phones(phone_id TEXT PRIMARY KEY, chat_id INTEGER, name TEXT, token_hash TEXT);"
            "CREATE TABLE IF NOT EXISTS tasks(phone_id TEXT, name TEXT, sensitive INTEGER, PRIMARY KEY(phone_id, name));"
            "CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, phone_id TEXT, task TEXT, status TEXT, result TEXT, ts REAL)"))])

    def new_pair_code(self, chat_id: int, now: float) -> str:
        code = f"{secrets.randbelow(900000) + 100000}"
        with self.lock:
            self.db.execute("INSERT INTO pair_codes VALUES(?,?,?)", (code, chat_id, now + PAIR_TTL))
            self.db.commit()
        return code

    def pair(self, code: str, name: str, token: str, tasks: dict[str, bool], now: float):
        with self.lock:
            row = self.db.execute("SELECT chat_id, expires FROM pair_codes WHERE code=?", (code,)).fetchone()
            if not row or row[1] < now:
                return None
            phone_id = secrets.token_hex(6)
            self.db.execute("DELETE FROM pair_codes WHERE code=?", (code,))
            self.db.execute("INSERT INTO phones VALUES(?,?,?,?)", (phone_id, row[0], name[:60], _hash(token)))
            for tname, sensitive in list(tasks.items())[:30]:
                if re.match(r"^[\w\-\u0600-\u06FF ]{1,40}$", tname):
                    self.db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?)", (phone_id, tname, 1 if sensitive else 0))
            self.db.commit()
        return phone_id

    def auth(self, phone_id: str, token: str) -> bool:
        row = self.db.execute("SELECT token_hash FROM phones WHERE phone_id=?", (phone_id,)).fetchone()
        return bool(row) and secrets.compare_digest(row[0], _hash(token))

    def phones(self, chat_id: int) -> list[dict]:
        out = []
        for pid, name in self.db.execute("SELECT phone_id, name FROM phones WHERE chat_id=?", (chat_id,)).fetchall():
            tasks = {r[0]: bool(r[1]) for r in self.db.execute("SELECT name, sensitive FROM tasks WHERE phone_id=?", (pid,)).fetchall()}
            out.append({"phone_id": pid, "name": name, "tasks": tasks})
        return out

    def task_info(self, phone_id: str, task: str):
        row = self.db.execute("SELECT sensitive FROM tasks WHERE phone_id=? AND name=?", (phone_id, task)).fetchone()
        return {"sensitive": bool(row[0])} if row else None

    def queue(self, phone_id: str, task: str, now: float) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO jobs(phone_id, task, status, result, ts) VALUES(?,?,?,?,?)",
                                  (phone_id, task, "queued", "", now))
            self.db.commit()
            return int(cur.lastrowid)

    def next_job(self, phone_id: str):
        with self.lock:
            row = self.db.execute("SELECT id, task FROM jobs WHERE phone_id=? AND status='queued' ORDER BY id LIMIT 1", (phone_id,)).fetchone()
            if row:
                self.db.execute("UPDATE jobs SET status='running' WHERE id=?", (row[0],))
                self.db.commit()
                return {"id": row[0], "task": row[1]}
            return None

    def finish(self, phone_id: str, job_id: int, ok: bool, output: str) -> None:
        with self.lock:
            self.db.execute("UPDATE jobs SET status=?, result=? WHERE id=? AND phone_id=?",
                            ("done" if ok else "failed", output[:MAX_OUTPUT], job_id, phone_id))
            self.db.commit()

    def recent_jobs(self, chat_id: int, n: int = 5) -> list[dict]:
        rows = self.db.execute(
            "SELECT j.id, j.task, j.status, j.result FROM jobs j JOIN phones p ON p.phone_id=j.phone_id "
            "WHERE p.chat_id=? ORDER BY j.id DESC LIMIT ?", (chat_id, n)).fetchall()
        return [{"id": r[0], "task": r[1], "status": r[2], "result": r[3]} for r in rows]


PAIR_RE = re.compile(r"(اربط|اقرن|ربط)\s*(ال)?(تليفون|جوال|موبايل|هاتف|تاسكر)|pair\s*(my\s*)?phone", re.I)
LIST_RE = re.compile(r"مهام\s*(ال)?(تليفون|جوال|موبايل|هاتف)|شو\s*بيقدر\s*(ال)?(تليفون|جوال)", re.I)
RUN_RE = re.compile(r"(?:نفذ|نفّذ|شغل|شغّل|اعمل|سوي)\w*\s+(.+?)\s+(?:على|ب|ع)\s+(?:ال)?(تليفون|جوال|موبايل|هاتف)\s*$", re.I)
RESULTS_RE = re.compile(r"نتائج\s*(ال)?(تليفون|جوال|موبايل)|شو\s+صار\s+(ب|مع)\s*(ال)?(تليفون|جوال)", re.I)
YES_RE = re.compile(r"^(اي|ايه|نعم|اكيد|أكيد|اوكي|تمام|yes)$", re.I)
NO_RE = re.compile(r"^(لا|لأ|كلا|بلاش|no)$", re.I)


class TaskerSkill:
    def __init__(self, store: TaskerStore, clock=time.time):
        self.store, self._clock = store, clock
        self._pending: dict[int, tuple[str, str]] = {}

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        now = self._clock()
        if self._pending.get(chat_id):
            if YES_RE.match(t):
                phone_id, task = self._pending.pop(chat_id)
                jid = self.store.queue(phone_id, task, now)
                return f"تمام، نزلت عالتليفون (مهمة {jid}). بتشوف النتيجة بـ«نتائج التليفون»."
            if NO_RE.match(t):
                self._pending.pop(chat_id)
                return "تمام، لغيتها."
        if PAIR_RE.search(t):
            code = self.store.new_pair_code(chat_id, now)
            return (f"كود ربط التليفون: {code} (10 دقائق، مرة واحدة). الخطوات كاملة بملف docs/TASKER_SETUP.md بالمشروع، "
                    "باختصار: مهمة Tasker تستعلم كل 5 دقائق عن /tasker/poll بالكود أول مرة لتسجيل اسماء المهام (والحساس منها يُعلَّم)، "
                    "وبعدين التليفون ينفذ فقط المهام المسماة عنده. المهام الحساسة ما بتنزل إلا بموافقتك هون.")
        if LIST_RE.search(t):
            phones = self.store.phones(chat_id)
            if not phones:
                return "ما في تليفون مربوط. قولي «اربط التليفون» وبعطيك كود."
            lines = []
            for p in phones:
                names = [("🔒" + n) if s else n for n, s in p["tasks"].items()]
                lines.append(f"- {p['name']} ({p['phone_id']}): {', '.join(names) or 'بلا مهام'}")
            return "مهام تليفونك (🔒 = حساسة، بتحتاج موافقتك كل مرة):\n" + "\n".join(lines)
        if RESULTS_RE.search(t):
            jobs = self.store.recent_jobs(chat_id)
            if not jobs:
                return "ما في مهام بعد."
            st = {"queued": "بالطابور", "running": "عم تنفذ", "done": "خلصت", "failed": "فشلت"}
            return "آخر مهام التليفون:\n" + "\n".join(f"- {j['id']} {j['task']}: {st.get(j['status'], j['status'])}" +
                                                     (f" — {j['result'][:100]}" if j["result"] else "") for j in jobs)
        m = RUN_RE.search(t)
        if m:
            want = m.group(1).strip()
            phones = self.store.phones(chat_id)
            if not phones:
                return "ما في تليفون مربوط. قولي «اربط التليفون» أولا."
            p = phones[0]
            task = next((n for n in p["tasks"] if n == want or want in n), None)
            if not task:
                return f"ما في مهمة اسمها «{want}» بالتليفون. الموجود: {', '.join(p['tasks']) or 'بلا'}. المهام بتنسمّى بالتليفون نفسه عند الربط."
            if p["tasks"][task]:
                self._pending[chat_id] = (p["phone_id"], task)
                return f"«{task}» مهمة حساسة. أكيد بدك أنفّذها على {p['name']}؟ قولي «اي» للتأكيد أو «لا»."
            jid = self.store.queue(p["phone_id"], task, now)
            return f"تمام، نزلت «{task}» عالتليفون (مهمة {jid}). بتشوف النتيجة بـ«نتائج التليفون»."
        return None


def register_routes(app, store: TaskerStore, clock=time.time) -> None:
    @app.post("/tasker/pair")
    async def tasker_pair(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        pid = store.pair(str(body.get("code", "")), str(body.get("name", "تليفون"))[:60], str(body.get("token", "")),
                         dict(body.get("tasks", {})), clock())
        if not pid or len(str(body.get("token", ""))) < 16:
            return JSONResponse({"error": "bad or expired code"}, status_code=403)
        return {"phone_id": pid}

    @app.post("/tasker/poll")
    async def tasker_poll(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        if not store.auth(str(body.get("phone_id", "")), str(body.get("token", ""))):
            return JSONResponse({"error": "auth"}, status_code=403)
        return {"job": store.next_job(str(body.get("phone_id", "")))}

    @app.post("/tasker/result")
    async def tasker_result(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "auth"}, status_code=403)  # unparseable body: never a 500, never internals
        if not store.auth(str(body.get("phone_id", "")), str(body.get("token", ""))):
            return JSONResponse({"error": "auth"}, status_code=403)
        store.finish(str(body.get("phone_id", "")), int(body.get("id", 0)), bool(body.get("ok")), str(body.get("output", "")))
        return {"ok": True}
