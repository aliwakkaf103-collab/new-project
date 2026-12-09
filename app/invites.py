"""Invite-code onboarding for people Ali lets in (from the old test projects' consent + allowlist idea).
Flow: Ali says «سوي دعوة» -> a one-time code valid 48h. The invitee sends the code (or /start CODE) to the bot -> sees a bilingual
notice of what is stored and who can see it -> answers «موافق» / "I agree" -> joins the allowlist, consent time recorded.
Safety: only the SHA-256 of a code is stored; a code works once; wrong codes are rate-limited per user (5/hour, then silence);
strangers without a code get nothing except one short "private bot" line on /start. Ali stays the only admin; an invitee is a normal
user with their own memory and no owner powers. Revoking uses the existing «شيل <id>» command."""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from pathlib import Path

from app.conversation import normalize_ar
from app.migrate import durable_connect, migrate, sql_step

TTL_S = 48 * 3600
PENDING_S = 15 * 60
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
CODE = re.compile(r"\bKR-([A-Z2-9]{10})\b", re.I)
AGREE = re.compile(r"^(?:موافق|أوافق|اوافق|موافقه|موافقة|تمام موافق|i agree|agree|yes|ok|اوكي)\s*[.!]*$", re.I)
DECLINE = re.compile(r"^(?:لا|مش موافق|لا أوافق|لا اوافق|رفض|no|i disagree|cancel)\s*[.!]*$", re.I)
MAKE = re.compile(r"^(?:سوي|اعمل|اصنع|جهز|جهّز|اعطيني|هات)\s*(?:لي|لنا)?\s*(?:كود\s*)?دعوه?\s*(?:جديده?|لصاحبي|لصديقي)?\s*[.!؟?]*$|^(?:دعوه?\s*جديده?|new invite)\s*[.!]*$", re.I)

CONSENT = (
    "أهلا! علي دعاك تستعمل هالمساعد. قبل ما نبلش، هاد شو لازم تعرف:\n"
    "• بحفظ محادثاتك معي (مع إخفاء كلمات السر والمفاتيح) وبكوّن ذاكرة خاصة فيك. ذاكرتك منفصلة عن غيرك.\n"
    "• المالك (علي) بقدر يراجع سجل المحادثات لأسباب الجودة والأمان، وهو يلي بيقرر مين يستعمل البوت.\n"
    "• بتقدر بأي وقت تقول «انسَ كل شي» لمسح ذاكرتك، وعلي بيقدر يشيلك من القائمة.\n"
    "• أنا ذكاء اصطناعي وممكن غلط: لا تعتمد عليّ لقرارات صحية أو قانونية أو مالية مهمة.\n"
    "اكتب «موافق» للمتابعة، أو «لا» لإلغاء الدعوة.\n"
    "——\n"
    "Hi! Ali invited you to this assistant. Before we start: your chats with me are stored (secrets are masked) and build a private memory "
    "just for you. Ali, the owner, can review chat logs for quality and safety and decides who may use the bot. You can say "
    "\"forget everything\" any time to wipe your memory. I am an AI and can be wrong; do not rely on me for medical, legal or financial decisions. "
    "Reply \"I agree\" to continue, or \"no\" to cancel."
)
WELCOME = "تمام، أهلا فيك! صرت من المستخدمين. اسألني أو احكي معي متل ما بدك. / Welcome! You are in. Just talk to me."
STRANGER = "هالبوت خاص ومحتاج دعوة من صاحبه. / This bot is private and needs an invite from its owner."


class InviteStore:
    def __init__(self, path: str | Path, clock=time.time):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock, self.clock = durable_connect(path), threading.Lock(), clock
        migrate(self.db, "invites", [(1, sql_step("""CREATE TABLE IF NOT EXISTS invites(code_hash TEXT PRIMARY KEY, created_ts REAL, expires_ts REAL, used_by INTEGER);
        CREATE TABLE IF NOT EXISTS consents(user_id INTEGER PRIMARY KEY, ts REAL, code_hash TEXT);"""))])

    @staticmethod
    def _h(code: str) -> str:
        return hashlib.sha256(code.upper().encode()).hexdigest()

    def create(self) -> str:
        code = "".join(secrets.choice(ALPHABET) for _ in range(10))
        now = self.clock()
        with self.lock:
            self.db.execute("DELETE FROM invites WHERE expires_ts<?", (now - 7 * 86400,))
            self.db.execute("INSERT INTO invites VALUES(?,?,?,NULL)", (self._h(code), now, now + TTL_S))
            self.db.commit()
        return f"KR-{code}"

    def valid(self, code: str) -> str | None:
        """-> code hash if the code exists, is unused and unexpired."""
        h = self._h(code)
        r = self.db.execute("SELECT expires_ts, used_by FROM invites WHERE code_hash=?", (h,)).fetchone()
        return h if r and r[1] is None and r[0] > self.clock() else None

    def redeem(self, h: str, user_id: int) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE invites SET used_by=? WHERE code_hash=? AND used_by IS NULL AND expires_ts>?", (user_id, h, self.clock()))
            if cur.rowcount != 1:
                return False
            self.db.execute("INSERT OR REPLACE INTO consents VALUES(?,?,?)", (user_id, self.clock(), h))
            self.db.commit()
        return True

    def consented(self, user_id: int) -> float | None:
        r = self.db.execute("SELECT ts FROM consents WHERE user_id=?", (user_id,)).fetchone()
        return r[0] if r else None


class InviteFlow:
    """Handles messages from users who are NOT on the allowlist. Returns the reply text, or None to stay silent."""

    def __init__(self, store: InviteStore, allow, clock=time.time):
        self.store, self.allow, self.clock = store, allow, clock
        self.pending: dict[int, tuple[str, float]] = {}
        self.fails: dict[int, list[float]] = {}
        self.greeted: dict[int, float] = {}

    def _limited(self, uid: int) -> bool:
        now = self.clock()
        self.fails[uid] = [t for t in self.fails.get(uid, []) if now - t < 3600]
        return len(self.fails[uid]) >= 5

    def handle(self, uid: int, text: str) -> str | None:
        t = (text or "").strip()
        now = self.clock()
        if uid in self.pending and now - self.pending[uid][1] < PENDING_S:
            h = self.pending[uid][0]
            if AGREE.match(t):
                del self.pending[uid]
                if not self.store.redeem(h, uid):
                    return "الدعوة انتهت أو انستعملت. اطلب من علي دعوة جديدة. / This invite expired or was used."
                self.allow.add(uid)
                return WELCOME
            if DECLINE.match(t):
                del self.pending[uid]
                return "تمام، لغيت. إذا غيرت رأيك ابعت الكود من جديد. / Cancelled."
            return "اكتب «موافق» للمتابعة أو «لا» للإلغاء. / Reply \"I agree\" or \"no\"."
        self.pending.pop(uid, None)
        m = CODE.search(t)
        if m:
            if self._limited(uid):
                return None  # silent after 5 bad tries in an hour
            h = self.store.valid(m.group(1))
            if h is None:
                self.fails.setdefault(uid, []).append(now)
                return "هالكود مو صحيح أو انتهت صلاحيته. / This code is invalid or expired."
            self.pending[uid] = (h, now)
            return CONSENT
        if t.lower().startswith("/start") and now - self.greeted.get(uid, 0) > 3600:
            self.greeted[uid] = now
            return STRANGER
        return None


class InviteSkill:
    """Owner-only: «سوي دعوة» -> a fresh one-time code."""

    def __init__(self, store: InviteStore, is_owner):
        self.store, self.is_owner = store, is_owner

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = normalize_ar(text.strip())
        if len(t) > 40 or not MAKE.match(t):
            return None
        if not self.is_owner(chat_id):
            return "هالأمر للمالك بس يا غالي."
        code = self.store.create()
        return (f"هاي دعوة جديدة، بتنفع مرة وحدة وبتنتهي بعد 48 ساعة:\n{code}\n"
                "ابعتها لصاحبك، وهو بيرسلها للبوت وبيشوف ملاحظة الخصوصية ويوافق. "
                "ما بخزّن الكود نفسه، بس بصمته، فإذا ضاع اطلب غيره.")
