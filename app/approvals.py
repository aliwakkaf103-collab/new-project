"""Inline-button approvals (external review, item 6): a sensitive action never executes from bare text.
The skill wraps the request, the dispatcher sends it with موافق/إلغاء buttons, and the action runs only
when the same chat presses موافق within TTL. One-shot: a decided or expired id can never run twice.
First protected surface: whitelist changes (they grant another human access to the bot)."""
from __future__ import annotations

import hashlib
import re
import secrets
import time

from app.migrate import migrate, sql_step

TTL_S = 15 * 60
MARKER = "[[PENDING:"  # the dispatcher turns this trailing marker into inline buttons
_MARKED = re.compile(r"\s*\[\[PENDING:([A-Za-z0-9]{8}):([A-Za-z0-9]{16})\]\]\s*$")


def _arg_hash(kind: str, arg: str) -> str:
    return hashlib.sha256(f"{kind}:{arg}".encode("utf-8")).hexdigest()


class Approvals:
    def __init__(self, db, executors: dict[str, object] | None = None, ttl: float = TTL_S, activity=None):
        """executors: kind -> fn(arg, chat_id) -> reply text, run on approve."""
        self.db, self.executors, self.ttl = db, executors or {}, ttl
        migrate(self.db, "approvals", [
            (1, sql_step("CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, chat_id INTEGER, kind TEXT, arg TEXT, created REAL)")),
            (2, sql_step("ALTER TABLE approvals ADD COLUMN nonce TEXT NOT NULL DEFAULT '';"
                         "ALTER TABLE approvals ADD COLUMN arg_hash TEXT NOT NULL DEFAULT ''")),
        ])
        self._activity = activity

    def wrap(self, chat_id: int, kind: str, arg: str, prompt: str) -> str:
        """Store the pending action and return the prompt with the marker the dispatcher converts to buttons."""
        aid, nonce = secrets.token_hex(4), secrets.token_hex(8)
        self.db.execute("INSERT INTO approvals(id, chat_id, kind, arg, created, nonce, arg_hash) VALUES(?,?,?,?,?,?,?)",
                        (aid, chat_id, kind, arg, time.time(), nonce, _arg_hash(kind, arg)))
        self.db.commit()
        return f"{prompt}\n{MARKER}{aid}:{nonce}]]"

    @staticmethod
    def split(text: str) -> tuple[str, str | None, str | None]:
        """(visible text, approval id, nonce) — id+nonce when the reply ends with a pending marker."""
        m = _MARKED.search(text or "")
        return (text[: m.start()].rstrip(), m.group(1), m.group(2)) if m else (text, None, None)

    def resolve(self, aid: str, nonce: str, chat_id: int, approved: bool) -> str:
        """One-shot decision. The row is deleted on ANY resolve attempt so nothing replays."""
        row = self.db.execute("SELECT chat_id, kind, arg, created, nonce, arg_hash FROM approvals WHERE id=?", (aid,)).fetchone()
        self.db.execute("DELETE FROM approvals WHERE id=?", (aid,))
        self.db.commit()
        if row is None:
            return "هالطلب اتقرر من قبل أو ما عاد موجود."
        cid, kind, arg, created, want_nonce, want_hash = row
        if cid != chat_id:
            return "هالطلب مو لهالمحادثة."
        if not (want_nonce and secrets.compare_digest(want_nonce, nonce)):
            return "هالطلب ما عاد صالح. أعد الأمر من جديد."
        if time.time() - created > self.ttl:
            return "انتهت صلاحية الطلب (ربع ساعة). أعد الأمر إذا لسا بدك ياه."
        if approved and not secrets.compare_digest(want_hash, _arg_hash(kind, arg)):
            return "تغيّرت تفاصيل الطلب بعد ما انعرض، فألغيته احتياط. أعد الأمر من جديد."
        if self._activity is not None:
            self._activity.record("approval", f"{kind}: {'وافق' if approved else 'رفض'}")
        if not approved:
            return "تمام، ألغيت الطلب وما انعمل شي."
        fn = self.executors.get(kind)
        if fn is None:
            return "ما عندي منفّذ لهالنوع من الطلبات. سجلتها كفجوة."
        return fn(arg, chat_id)

    def sweep(self) -> int:
        cur = self.db.execute("DELETE FROM approvals WHERE created<?", (time.time() - 24 * 3600,))
        self.db.commit()
        return cur.rowcount


def whitelist_executor(allow):
    """approve a queued whitelist change; the admin's own removal stays impossible."""
    def run(arg: str, chat_id: int) -> str:
        op, uid_s = arg.split(":", 1)
        uid = int(uid_s)
        if op == "add":
            return f"تمام، ضفت {uid} للقائمة." if allow.add(uid) else f"{uid} موجود من قبل بالقائمة."
        if allow.is_admin(uid):
            return "هاد حساب المالك، ما بينشال من القائمة."
        return f"تمام، شلت {uid} من القائمة." if allow.remove(uid) else f"{uid} مو بالقائمة أصلا."
    return run
