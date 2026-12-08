"""Spoken mail alert rules (7.2.1): Ali says «نبهني إذا إجاني إيميل من ...» (optionally «وعنوانه فيه ...»),
the rule is stored per chat id, and a poller checks his linked Gmail every few minutes for new messages
that match. Parsing is deterministic (no model): the sender pattern is whatever follows «من», the subject
pattern whatever follows «عنوانه فيه». Matching is case-insensitive substring on the From header (name or
address) and the Subject. Alerts quote sender and subject as inert text. First poll looks back 24 hours;
each chat has its own watermark and a fired-message set so an alert never repeats."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from app.migrate import durable_connect, migrate, sql_step

log = logging.getLogger("mailrules")

POLL_S, FIRST_LOOKBACK_S, MAX_MSGS = 600, 86400, 20

ADD_RE = re.compile(
    r"^(?:نبّ?هني|بلّ?غني|خبّ?رني)\s+(?:إذا|اذا|لما|لمّا|كلما|اول\s*ما)\s+"
    r"(?:إجاني|اجاني|يجيني|يوصلني|يوصل|وصلني|وصل|توصلني)\s+(?:إيميل|ايميل|بريد|ميل)\s+من\s+(.+)$", re.I | re.S)
SUBJ_RE = re.compile(r"^(.*?)\s*و?\s*(?:عنوانه|عنوانها|موضوعه|بعنوان)\s*(?:فيه|فيه كلام عن|يكون)?\s+(.+)$", re.S)
LIST_RE = re.compile(r"^(?:شو|اعرض|ورجيني)\s+تنبيهات\s+(?:الإيميل|الايميل|البريد)\s*[؟?]*$", re.I)
CANCEL_ALL_RE = re.compile(r"^(?:الغي|ألغِ|امسح|شيل|وقف)\s+تنبيهات\s+(?:الإيميل|الايميل|البريد)\s*[.!؟?]*$", re.I)
CANCEL_ONE_RE = re.compile(r"^(?:الغي|ألغِ|امسح|شيل|وقف)\s+تنبيه\s+(?:الإيميل|الايميل|البريد)\s+من\s+(.+?)\s*[.!؟?]*$", re.I | re.S)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower().replace("أ", "ا").replace("إ", "ا").replace("ى", "ي").replace("ة", "ه"))


def parse_add(text: str) -> tuple[str, str] | None:
    """(from_pat, subject_pat) or None. subject_pat may be ''."""
    m = ADD_RE.match(text.strip())
    if not m:
        return None
    rest = m.group(1).strip().strip(".!؟?")
    if not rest:
        return None
    sm = SUBJ_RE.match(rest)
    if sm and sm.group(1).strip() and sm.group(2).strip():
        return sm.group(1).strip()[:80], sm.group(2).strip()[:80]
    return rest[:80], ""


class MailRuleStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = durable_connect(path)
        migrate(self.db, "mailrules", [(1, sql_step("""
        CREATE TABLE IF NOT EXISTS mail_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER,
            from_pat TEXT, subject_pat TEXT DEFAULT '', active INTEGER DEFAULT 1, created REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS mail_rule_state(chat_id INTEGER PRIMARY KEY, last_ts REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS mail_rule_fired(chat_id INTEGER, msg_id TEXT, PRIMARY KEY(chat_id, msg_id));"""))])

    def add(self, chat_id: int, from_pat: str, subject_pat: str, now: float) -> int:
        c = self.db.execute("INSERT INTO mail_rules(chat_id,from_pat,subject_pat,created) VALUES(?,?,?,?)",
                            (chat_id, from_pat, subject_pat, now))
        self.db.commit()
        return int(c.lastrowid)

    def active(self, chat_id: int | None = None) -> list[tuple]:
        q = "SELECT id,chat_id,from_pat,subject_pat FROM mail_rules WHERE active=1"
        return self.db.execute(q + (" AND chat_id=?" if chat_id is not None else ""),
                               (chat_id,) if chat_id is not None else ()).fetchall()

    def cancel_all(self, chat_id: int) -> int:
        c = self.db.execute("UPDATE mail_rules SET active=0 WHERE chat_id=? AND active=1", (chat_id,))
        self.db.commit()
        return c.rowcount

    def cancel_from(self, chat_id: int, from_pat: str) -> int:
        n = _norm(from_pat)
        rows = self.db.execute("SELECT id,from_pat FROM mail_rules WHERE chat_id=? AND active=1", (chat_id,)).fetchall()
        hit = [rid for rid, fp in rows if _norm(fp) == n or n in _norm(fp) or _norm(fp) in n]
        for rid in hit:
            self.db.execute("UPDATE mail_rules SET active=0 WHERE id=?", (rid,))
        self.db.commit()
        return len(hit)

    def chats(self) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT chat_id FROM mail_rules WHERE active=1")]

    def watermark(self, chat_id: int) -> float:
        r = self.db.execute("SELECT last_ts FROM mail_rule_state WHERE chat_id=?", (chat_id,)).fetchone()
        return r[0] if r else 0.0

    def set_watermark(self, chat_id: int, ts: float) -> None:
        self.db.execute("INSERT INTO mail_rule_state VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET last_ts=excluded.last_ts",
                        (chat_id, ts))
        self.db.commit()

    def is_fired(self, chat_id: int, msg_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM mail_rule_fired WHERE chat_id=? AND msg_id=?",
                               (chat_id, msg_id)).fetchone() is not None

    def mark_fired(self, chat_id: int, msg_id: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO mail_rule_fired VALUES(?,?)", (chat_id, msg_id))
        self.db.commit()


def matches(from_pat: str, subject_pat: str, sender: str, subject: str) -> bool:
    if _norm(from_pat) not in _norm(sender):
        return False
    return not subject_pat or _norm(subject_pat) in _norm(subject)


def describe(from_pat: str, subject_pat: str) -> str:
    d = f"إيميل من «{from_pat}»"
    if subject_pat:
        d += f" وعنوانه فيه «{subject_pat}»"
    return d


class MailRules:
    def __init__(self, store: MailRuleStore, fetcher: Callable[[int, float], Awaitable[list[dict]]] | None = None,
                 clock: Callable[[], float] = time.time):
        self.store, self.fetcher, self.clock = store, fetcher, clock

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LIST_RE.match(t):
            rows = self.store.active(chat_id)
            if not rows:
                return "ما في تنبيهات بريد شغالة. قلي مثلا «نبهني إذا إجاني إيميل من مديري» وبنبّهك."
            return "تنبيهات بريدك الشغالة:\n" + "\n".join(f"- {describe(fp, sp)}" for _, _, fp, sp in rows) \
                + "\nلإلغاء واحد: «الغي تنبيه الإيميل من ...»، ولكلها: «الغي تنبيهات الإيميل»."
        if CANCEL_ALL_RE.match(t):
            n = self.store.cancel_all(chat_id)
            return f"ألغيت {n} تنبيه بريد." if n else "ما في تنبيهات بريد شغالة أصلا."
        m = CANCEL_ONE_RE.match(t)
        if m:
            n = self.store.cancel_from(chat_id, m.group(1))
            return f"ألغيت تنبيه البريد من «{m.group(1)[:60]}»." if n \
                else f"ما لقيت تنبيه بريد من «{m.group(1)[:60]}». ابعت «شو تنبيهات الإيميل» لتشوف الشغال."
        parsed = parse_add(t)
        if parsed:
            from_pat, subject_pat = parsed
            self.store.add(chat_id, from_pat, subject_pat, self.clock())
            note = "" if self.fetcher else "\nملاحظة: بريدك لسا مو مربوط — التنبيه محفوظ وبينفع أول ما تربطه بـ«اربط الإيميل»."
            return f"تمام، بنبّهك أول ما يوصل {describe(from_pat, subject_pat)}.{note}"
        return None

    async def poll_once(self, send: Callable[[int, str], Awaitable[None]]) -> int:
        """One pass over every chat with rules. Returns how many alerts were sent."""
        if self.fetcher is None:
            return 0
        sent = 0
        for chat_id in self.store.chats():
            rules = self.store.active(chat_id)
            if not rules:
                continue
            wm = self.store.watermark(chat_id) or (self.clock() - FIRST_LOOKBACK_S)
            try:
                msgs = await self.fetcher(chat_id, wm)
            except Exception as e:
                log.warning("mail rules fetch failed for %s: %s", chat_id, type(e).__name__)
                continue
            newest = wm
            for msg in sorted(msgs, key=lambda m: m.get("ts", 0)):
                mid, ts = str(msg.get("id", "")), float(msg.get("ts", 0))
                if not mid or ts <= wm or self.store.is_fired(chat_id, mid):
                    newest = max(newest, ts)
                    continue
                for _, _, fp, sp in rules:
                    if matches(fp, sp, str(msg.get("from", "")), str(msg.get("subject", ""))):
                        try:
                            await send(chat_id,
                                       f"📬 وصلك {describe(fp, sp)}:\nمن «{str(msg.get('from', ''))[:100]}»: «{str(msg.get('subject', ''))[:100]}»")
                            sent += 1
                        except Exception as e:
                            log.warning("mail rule alert send failed: %s", type(e).__name__)
                        break  # one alert per message even if several rules match
                self.store.mark_fired(chat_id, mid)
                newest = max(newest, ts)
            if newest > self.store.watermark(chat_id):
                self.store.set_watermark(chat_id, newest)
        return sent

    async def run_forever(self, send: Callable[[int, str], Awaitable[None]]) -> None:
        while True:
            try:
                await self.poll_once(send)
            except Exception as e:
                log.error("mail rules loop: %s", type(e).__name__)
            await asyncio.sleep(POLL_S)
