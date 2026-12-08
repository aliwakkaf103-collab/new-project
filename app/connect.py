"""Deterministic connect router (reviewer #2, N2/N3): «اربط X» always reaches the right Google service.

Live failures: «اربط التقويم» once returned a desktop pairing code, bare «ربط/اربط» fell into the email
digest, typos (اربك، ربوط، ربطني) and Latin aliases (drive, gmail) matched nothing. This pre-skill runs
before the calendar/gmail/drive skills, detects the service by an alias table, and delegates to that
service's own skill with its canonical phrase so its wording and read-only honesty stay untouched.
Desktop pairing is NEVER guessed: explicit computer/device words return None for the desktop skill."""
from __future__ import annotations

import re
import time

from app.conversation import normalize_ar

# typo-tolerant verb: the common slips plus edit distance 1 from اربط/ربط
_VERB = re.compile(r"^(اربط|اربك|اربد|ربط|ربوط|روبط|ربطني|ربطنا|وصل|وصّل|وصلني|connect|link)\b", re.I)
_UNLINK = re.compile(r"افصل|احذف|امسح|الغي|ألغي|الغ|فك\s*ربط|disconnect|unlink")
_ALIASES = [
    ("calendar", re.compile(r"تقويم|كالندر|calendar|cal\b", re.I)),
    ("gmail", re.compile(r"ايميل|إيميل|بريد|جيميل|gmail|ميل\b|mail", re.I)),
    ("drive", re.compile(r"درايف|drive", re.I)),
    ("desktop", re.compile(r"كمبيوتر|حاسوب|جهاز|لابتوب|ديسكتوب|desktop|computer|pc\b", re.I)),
]
_CANONICAL = {"calendar": "اربط التقويم", "gmail": "اربط الإيميل", "drive": "اربط درايف"}
ASK = "شو بدك تربط بالضبط؟ تقويم، إيميل، ولا درايف؟"
_DONE = re.compile(r"^(تم|خلصت|عملت|عملتها|done|تمام)[!.؟?]*$", re.I)
DONE_REPLY = "تمام."


def _lev1(word: str, target: str) -> bool:
    """Edit distance <= 1 (one substitution, insertion or deletion)."""
    if abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        return sum(a != b for a, b in zip(word, target)) <= 1
    short, long = sorted((word, target), key=len)
    i = j = 0
    skips = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i, j = i + 1, j + 1
        else:
            skips += 1
            j += 1
            if skips > 1:
                return False
    return True


class ConnectSkill:
    def __init__(self, calendar=None, gmail=None, drive=None):
        self.targets = {"calendar": calendar, "gmail": gmail, "drive": drive}
        self._pending: dict[int, float] = {}  # asked "which service?": the next service word answers it (2 min)
        self._link_sent: dict[int, float] = {}  # an OAuth link went out: «تم» next is a short ack (N11)

    def _service(self, t: str) -> str | None:
        for name, rx in _ALIASES:
            if rx.search(t):
                return name
        return None

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = normalize_ar(text.strip())
        pending = self._pending.get(chat_id, 0) > time.time()
        first = t.split(" ", 1)[0] if t else ""
        verb = bool(_VERB.match(t)) or any(_lev1(first, v) for v in ("اربط", "ربط"))
        if _UNLINK.search(t):
            return None  # «احذف ربط الإيميل» is unlinking: the gmail skill's DROP_RE owns it
        if _DONE.match(t) and self._link_sent.pop(chat_id, 0) > time.time():
            return DONE_REPLY  # N11: «تم» after a link is never an OAuth lecture
        svc = self._service(t)
        if svc == "desktop":
            return None  # never guess pairing: the desktop skill requires explicit device words
        if svc and (verb or pending):
            self._pending.pop(chat_id, None)
            target = self.targets.get(svc)
            if target is None:
                return None
            reply = await target.try_handle(chat_id, _CANONICAL[svc])
            if reply and "https://" in reply:
                self._link_sent[chat_id] = time.time() + 600
            return reply
        if verb and svc is None:
            self._pending[chat_id] = time.time() + 120
            return ASK
        return None
