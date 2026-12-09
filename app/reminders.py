"""Reminders: Instructor parses the Arabic/English request, SQLite stores it, a loop delivers it."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.arabizi import candidates as _ar_cands
from app.conversation import normalize_ar
from app.migrate import add_column_step, durable_connect, migrate, sql_step

log = logging.getLogger("reminders")
TZ = ZoneInfo("Asia/Damascus")

# The Arabic verbs must start the word (optionally after the و/ف conjunction): «بتذكرني» / «يذكرني» (a song reminds me of...) is not a request.
TRIGGER = re.compile(r"(?:(?<![ء-ي])|(?<=\s[وف])|(?<=^[وف]))(ذكّ?رني|فكّ?رني|نبّ?هني|اسألني|إسألني)|(ask\s+me|remind\s+me|wake\s+me)|\b(zak+erni|fak+erni|nabb?ehni|nabehni)\b", re.I)  # Arabizi verbs match directly so task stripping works on the original text

CANCEL_REC = re.compile(r"(الغي|ألغي|الغ|وقف|شيل|امسح|cancel|stop)\s*.*(المتكرر|التكرار|الدورية|الأسبوعية|الاسبوعية|recurring)", re.I)
LIST_REC = re.compile(r"(شو|وين|اعرض|عرض|show|list)\s*.*(المتكررة|الدورية|recurring)", re.I)
# Arabizi management commands, matched on the original text (transliteration is too far from the Arabic regexes).
CANCEL_REC_ARZ = re.compile(r"\b(al8i|alghi|ilghi|w2ef|wa22ef|shil|emsah|imsi7)\b.*(tazkir\w*|reminder\w*).*(m\w*kar\w*|recurring)", re.I)
LIST_REC_ARZ = re.compile(r"\b(shu|shou|wien|wein|3arrij\w*|farij\w*)\b.*(tazkir\w*|reminder\w*).*(mo?u?kar+r\w*|recurring)", re.I)

def _rx_search(rx, text: str):
    """Regex on the text as written, then on Arabizi variants (matching only; parsing keeps the original)."""
    m = rx.search(text)
    if m:
        return m
    for cand in _ar_cands(text):
        m = rx.search(cand)
        if m:
            return m
    return None


CLARIFY_TASK = "ذكّرك بشو يا علي؟ احكيلي شو بدك ياني فكّرك فيه وبحطه فورا."
# Time-only words: a message that is trigger + these and nothing else is a BARE reminder request.
_TIME_ONLY = re.compile(
    r"(?:بكرا|بكرة|بعد\s+بكرا|اليوم|هلأ|هلا|هلق|الصبح|صباحا|المسا|مساء|العشية|الليلة|الليل|الظهر|الضهر|العصر|الفجر|"
    r"الساعة\s*[0-9٠-٩]{1,2}(?:\s*و\s*(?:نص|نصف|ربع|تله|تلت|ثلث))?(?:\s*(?:الصبح|صباحا|المسا|مساء|الظهر|العصر|الليل))?|"
    r"بعد\s+(?:ساعة|ساعتين|ربع\s*ساعة|نص\s*ساعة|نصف\s*ساعة|شوي|شوية|دقيقة|دقيقتين|دقايق|[0-9٠-٩]+\s*(?:دقيقة|دقايق|ساعة|ساعات|يوم|يومين|أيام|ايام)))",
    re.I)
_DAY_ONLY = re.compile(r"(?:ال)?(?:احد|أحد|اثنين|تنين|اثنان|ثلاثاء?|اربعاء?|أربعاء?|خميس|جمعه|جمعة|سبت)(?:\s+الجاي(?:ة)?)?")
# A clock time in the text: «الساعة ٩», a daypart (الصبح/المسا/الظهر...), or a relative «بعد ساعة/دقايق».
# Date words alone (بكرا، الجمعة) are NOT a time: a midnight parse then means "no time given".
_EXPLICIT_TIME = re.compile(
    r"الساعة\s*[0-9٠-٩]|"
    r"(?:الصبح|صباحا|المسا|مساء|العشية|الليلة|الليل|الظهر|الضهر|العصر|الفجر)|"
    r"بعد\s+(?:ساعة|ساعتين|ربع\s*ساعة|نص\s*ساعة|نصف\s*ساعة|شوي|شوية|دقيقة|دقيقتين|دقايق|[0-9٠-٩]+\s*(?:دقيقة|دقايق|ساعة|ساعات))",
    re.I)
DEFAULT_HOUR_NOTE = " (حطيتها الساعة ٩ الصبح — إذا بدك وقت تاني قلي)"


def bare_reminder(text: str) -> bool:
    """True when the message is trigger + time words only («ذكّرني بكرا», «فكرني الساعة ٩»): no task to
    save and no reason to call the model — the fast model once invented a task («الساعة ٩ أتصل بماما»,
    live 4:06) and the fuzzy suggester then echoed it. Bare requests get the plain question, deterministically."""
    t = TRIGGER.sub(" ", text)
    t = _TIME_ONLY.sub(" ", t)
    t = _DAY_ONLY.sub(" ", t)
    t = re.sub(r"[^\w]+", " ", t)  # punctuation and ؟
    return len(t.strip()) < 3


class ParsedReminder(BaseModel):
    is_reminder: bool = Field(description="true only if the user asks to be reminded of something at a time")
    task: str = Field(default="", description="what to remind, in the user's language, short")
    due_iso: str = Field(default="", description="local datetime ISO 8601 with offset, e.g. 2026-12-08T09:00:00+03:00; for a recurring one, its NEXT occurrence")
    repeat: str = Field(default="", description="'' for once, 'daily' for every day, 'weekly' for every week on the same weekday, 'every:N' for every N minutes («كل ساعتين» -> every:120، «كل نص ساعة» -> every:30)")
    ask: bool = Field(default=False, description="true if the user wants the bot to ASK them something at that time (e.g. 'ask me my weekend plan') rather than remind them of a task")


def parse_prompt(now: datetime) -> str:
    return (f"الوقت الحالي بدمشق: {now.strftime('%Y-%m-%dT%H:%M:%S%z')} ({now.strftime('%A')}). "
            "استخرج التذكير من رسالة علي. حوّل الأوقات النسبية (بكرا، بعد ساعة، الجمعة) إلى وقت مطلق بتوقيت دمشق "
            "(+03:00). إذا ما في وقت واضح خلّي is_reminder=false. إذا طلب تكرارا («كل خميس»، «كل يوم»، «كل أسبوع») حط repeat=weekly أو daily "
            "وإذا طلب فاصلا زمنيا («كل ساعتين»، «كل نص ساعة»، «كل ١٥ دقيقة») حط repeat=every:N حيث N الدقايق. "
            "وحط due_iso أول موعد قادم. إذا ذكر تاريخا بلا وقت (مثلا «بكرا» بس) حط الساعة 09:00 مو 00:00. "
            "إذا طلب أن تسأله أنت عن شي («اسألني عن خطة الويكند») حط ask=true والـ task هو السؤال نفسه.")


CLAIM_HOLD_S = 300  # seconds a claim blocks other workers / retries after a failed send
SNOOZE_WINDOW_S = 7200  # a «ذكرني بعد 10 دقايق» snoozes the reminder that fired within the last 2 hours

_AR_DIGIT = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
# After normalize_ar (ة->ه, أ->ا): exact duration phrases -> minutes.
_PHRASE_MIN = {
    "دقيقه": 1, "دقيقتين": 2, "دقتين": 2, "خمس دقايق": 5, "خمس دقائق": 5, "عشر دقايق": 10, "عشر دقائق": 10,
    "ربع ساعه": 15, "خمستعشر دقيقه": 15, "تلت ساعه": 20, "عشرين دقيقه": 20,
    "نص ساعه": 30, "نصف ساعه": 30,
    "ساعه": 60, "ساعه ونص": 90, "ساعه ونصف": 90, "ساعتين": 120, "يوم": 1440,
}
_SNOOZE_RE = re.compile(r"^(?:لو سمحت |ياريت |ممكن )?(?:رجع |عيد )?(?:ذك?رني|فك?رني|نب?هني) بعد (.+)$")
_SNOOZE_ARZ = re.compile(r"^(?:zak+erni|fak+erni|nabb?ehni)\s+ba3d\s+(.+)$", re.I)
_ARZ_MIN = {"da2i2a": 1, "da2ay2": 1, "da2a2eq": 1, "sa3a": 60, "sa3at": 60, "yom": 1440, "youm": 1440,
            "nos sa3a": 30, "noss sa3a": 30, "rbo3 sa3a": 15, "rbou3 sa3a": 15, "sa3tein": 120, "sa3ten": 120}


def snooze_minutes(text: str) -> int | None:
    """Minutes for a snooze-only message («ذكرني بعد 10 دقايق» / «رجع ذكرني بعد نص ساعة»), else None.
    The whole message must be trigger + «بعد» + duration: any extra words mean it is a normal request."""
    t = re.sub(r"[.!؟?]+$", "", normalize_ar(text)).strip()
    m = _SNOOZE_RE.match(t)
    if not m:  # Arabizi snooze («zakkerni ba3d 10 da2ay2») on the original text
        mz = _SNOOZE_ARZ.match(text.strip())
        if not mz:
            return None
        s = re.sub(r"\s+", " ", mz.group(1).lower()).strip()
        if s in _ARZ_MIN:
            return _ARZ_MIN[s]
        dz = re.fullmatch(r"(\d+)\s*(da2i2a|da2ay2|da2a2eq|sa3a|sa3at|yom|youm)", s)
        if not dz:
            return None
        n = int(dz.group(1))
        return n * 60 if dz.group(2) in ("sa3a", "sa3at") else (n * 1440 if dz.group(2) in ("yom", "youm") else n)
    s = re.sub(r"\s+", " ", m.group(1).translate(_AR_DIGIT)).strip()
    d = re.fullmatch(r"(\d+)\s*(دقيقه|دقايق|دقائق|ساعه|ساعات|يوم|يومين|ايام)", s)
    if d:
        n, u = int(d.group(1)), d.group(2)
        mins = n * (1440 if u in ("يوم", "يومين", "ايام") else 60 if u.startswith("ساع") else 1)
    else:
        mins = _PHRASE_MIN.get(s)
        if mins is None:
            return None
    return mins if 1 <= mins <= 1440 else None


def ar_duration(mins: int) -> str:
    """«10 دقايق» / «ساعة» / «ساعتين» / «3 ساعات» / «ساعة ونص» for a duration in minutes."""
    if mins < 60:
        return "دقيقة" if mins == 1 else ("دقيقتين" if mins == 2 else f"{mins} دقايق")
    h, m = divmod(mins, 60)
    base = "ساعة" if h == 1 else ("ساعتين" if h == 2 else f"{h} ساعات")
    if m == 0:
        return base
    return base + (" ونص" if m == 30 else (" وربع" if m == 15 else f" و{m} دقيقة"))


class ReminderStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = durable_connect(path)
        migrate(self.db, "reminders", [
            (1, sql_step("""CREATE TABLE IF NOT EXISTS reminders(
                id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, task TEXT, due REAL, sent INTEGER DEFAULT 0)""")),
            (2, add_column_step("reminders", "repeat TEXT DEFAULT ''")),
            (3, add_column_step("reminders", "ask INTEGER DEFAULT 0")),
            (4, add_column_step("reminders", "claimed REAL DEFAULT 0")),  # item 7: atomic claim (redeploy overlap guard)
            (5, sql_step("""CREATE TABLE IF NOT EXISTS fired(
                chat_id INTEGER PRIMARY KEY, task TEXT, ts REAL)""")),  # 9.1.3 snooze: last fired reminder per chat
            (6, add_column_step("reminders", "fails INTEGER DEFAULT 0")),  # 6.1.3: consecutive send failures
            (7, add_column_step("reminders", "next_retry REAL DEFAULT 0")),  # 6.1.3: backoff hold until this ts
        ])

    def add(self, chat_id: int, task: str, due_ts: float, repeat: str = "", ask: bool = False) -> int:
        cur = self.db.execute("INSERT INTO reminders(chat_id,task,due,repeat,ask) VALUES(?,?,?,?,?)", (chat_id, task, due_ts, repeat, int(ask)))
        self.db.commit()
        return int(cur.lastrowid)

    def due(self, now_ts: float) -> list[tuple[int, int, str]]:
        return self.db.execute("""SELECT id,chat_id,task FROM reminders
                                  WHERE sent=0 AND due<=? AND (claimed=0 OR claimed<?) AND (next_retry=0 OR next_retry<=?)
                                  ORDER BY due""",
                               (now_ts, now_ts - CLAIM_HOLD_S, now_ts)).fetchall()

    def claim(self, rid: int, now_ts: float) -> bool:
        """Atomic claim (review item 7): exactly one worker wins an occurrence, even if an old and a new
        deploy overlap. The loser rowcount is 0. A claim holds for CLAIM_HOLD_S so a failed send is
        retried a few minutes later, never in a tight loop."""
        cur = self.db.execute("UPDATE reminders SET claimed=? WHERE id=? AND sent=0 AND (claimed=0 OR claimed<?)",
                              (now_ts, rid, now_ts - CLAIM_HOLD_S))
        self.db.commit()
        return cur.rowcount == 1

    def info(self, rid: int) -> tuple[str, int, float]:
        return self.db.execute("SELECT repeat, ask, due FROM reminders WHERE id=?", (rid,)).fetchone()

    def reschedule(self, rid: int, due_ts: float) -> None:
        self.db.execute("UPDATE reminders SET due=?, claimed=0, fails=0, next_retry=0 WHERE id=?", (due_ts, rid))
        self.db.commit()

    def recurring(self, chat_id: int) -> list[tuple]:
        return self.db.execute("SELECT id,task,due,repeat FROM reminders WHERE chat_id=? AND sent=0 AND repeat!='' ORDER BY due", (chat_id,)).fetchall()

    def cancel_recurring(self, chat_id: int) -> int:
        c = self.db.execute("UPDATE reminders SET sent=1 WHERE chat_id=? AND sent=0 AND repeat!=''", (chat_id,))
        self.db.commit()
        return c.rowcount

    def drop_chat(self, chat_id: int) -> int:
        """Delete every reminder of a chat (self-test cleanup)."""
        cur = self.db.execute("DELETE FROM reminders WHERE chat_id=?", (chat_id,))
        self.db.commit()
        return cur.rowcount

    def note_fired(self, chat_id: int, task: str, ts: float) -> None:
        """Remember the last delivered reminder of a chat so «ذكرني بعد 10 دقايق» can snooze it."""
        self.db.execute("INSERT OR REPLACE INTO fired(chat_id,task,ts) VALUES(?,?,?)", (chat_id, task, ts))
        self.db.commit()

    def last_fired(self, chat_id: int, now_ts: float, window: float = SNOOZE_WINDOW_S) -> str | None:
        row = self.db.execute("SELECT task, ts FROM fired WHERE chat_id=?", (chat_id,)).fetchone()
        if not row or now_ts - row[1] > window:
            return None
        return row[0]

    def mark_sent(self, rid: int) -> None:
        self.db.execute("UPDATE reminders SET sent=1, claimed=0, fails=0, next_retry=0 WHERE id=?", (rid,))
        self.db.commit()

    def note_failure(self, rid: int, now_ts: float) -> float:
        """6.1.3: count the failed send and hold the next attempt by exponential backoff
        (1min, 2min, 4min, ... capped at 1h). Returns the hold so callers can log it."""
        from app.retry import backoff_seconds
        fails = (self.db.execute("SELECT fails FROM reminders WHERE id=?", (rid,)).fetchone() or (0,))[0] + 1
        hold = backoff_seconds(fails)
        self.db.execute("UPDATE reminders SET fails=?, next_retry=?, claimed=0 WHERE id=?",
                        (fails, now_ts + hold, rid))
        self.db.commit()
        return hold

    def pending(self) -> list[tuple]:
        return self.db.execute("SELECT id,chat_id,task,due FROM reminders WHERE sent=0 ORDER BY due").fetchall()


AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]  # weekday(): Monday=0

# Named weekdays in the message (normalized): bare «احد» is excluded (it also means "someone").
_WD = [("الاثنين", 0), ("اثنين", 0), ("التنين", 0), ("تنين", 0),
       ("الثلاثاء", 1), ("ثلاثاء", 1),
       ("الاربعاء", 2), ("اربعاء", 2),
       ("الخميس", 3), ("خميس", 3),
       ("الجمعة", 4), ("الجمعه", 4), ("جمعه", 4),  # normalize_ar turns ة into ه
       ("السبت", 5), ("سبت", 5),
       ("الاحد", 6)]


def mentioned_weekday(text: str) -> int | None:
    """The weekday a reminder text names, if it names exactly one (9.1.4: verified by computation, never guessed)."""
    t = " " + normalize_ar(text) + " "
    found = {wd for word, wd in _WD if f" {word} " in t}
    return found.pop() if len(found) == 1 else None


def fmt_local(ts: float) -> str:
    d = datetime.fromtimestamp(ts, TZ)
    return f"{AR_DAYS[d.weekday()]} {d:%Y-%m-%d %H:%M}"


_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_EVERY_RE = re.compile(
    r"كل\s+(?:(نص|نصف)\s*ساعة|(ربع)\s*ساعة|(ساعتين)|(ساعة)|([0-9٠-٩]+)\s*(?:دقيقة|دقايق|دقيقه)|([0-9٠-٩]+)\s*(?:ساعات|ساعة))")
_EVERY_ARZ = re.compile(
    r"(?:kel|kol|kull)\s+(?:(noss?|nosf|nus)\s+sa3a|(rbou3|rbo3|rub3)\s+sa3a|(sa3tein|sa3ten|sa3atayn)|(sa3a|saa3a)|"
    r"(\d+)\s*(?:da2i2a|da2ay2|da2a2eq|da2i2en)|(\d+)\s*(?:sa3at|sa3a))", re.I)  # Arabizi intervals, parsed on the original text


def every_phrase(text: str) -> tuple[int | None, tuple[int, int] | None]:
    """Deterministic interval parse («كل ساعتين» -> 120 minutes + the matched span), BEFORE any model call.
    Live 5:55: the model sometimes picked a PAST even hour as the first occurrence and the one-shot
    guard answered «هالوقت فات» - an interval phrase must never touch the one-shot parser."""
    m = _EVERY_RE.search(text) or _EVERY_ARZ.search(text)
    if not m:
        return None, None
    if m.group(1):
        mins = 30
    elif m.group(2):
        mins = 15
    elif m.group(3):
        mins = 120
    elif m.group(4):
        mins = 60
    elif m.group(5):
        mins = int(m.group(5).translate(_AR_DIGITS))
    else:
        mins = int(m.group(6).translate(_AR_DIGITS)) * 60
    if not 5 <= mins <= 1440:
        return None, None  # out of range: fall through to the model path (one-shot, honest)
    return mins, m.span()


def every_minutes(repeat: str) -> int | None:
    """«كل ساعتين» is stored as every:120 (minutes). Valid range 5..1440; anything else is dropped."""
    m = re.fullmatch(r"every:(\d+)", repeat or "")
    n = int(m.group(1)) if m else 0
    return n if 5 <= n <= 1440 else None


def every_ar(minutes: int) -> str:
    if minutes == 15:
        return "كل ربع ساعة"
    if minutes == 30:
        return "كل نص ساعة"
    if minutes == 60:
        return "كل ساعة"
    if minutes == 120:
        return "كل ساعتين"
    if minutes % 60 == 0:
        return f"كل {minutes // 60} ساعات"
    return f"كل {minutes} دقيقة"


class Reminders:
    def __init__(self, store: ReminderStore, router, clock: Callable[[], float] = time.time):
        self.store, self.router, self.clock = store, router, clock

    def looks_like_reminder(self, text: str) -> bool:
        return bool(_rx_search(TRIGGER, text))

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        """Returns the confirmation text if this message was a reminder, else None."""
        if _rx_search(CANCEL_REC, text) or CANCEL_REC_ARZ.search(text):
            n = self.store.cancel_recurring(chat_id)
            return f"ألغيت {n} تذكير متكرر." if n else "ما في تذكيرات متكررة شغالة."
        if _rx_search(LIST_REC, text) or LIST_REC_ARZ.search(text):
            rows = self.store.recurring(chat_id)
            if not rows:
                return "ما في تذكيرات متكررة شغالة."
            return "تذكيراتك المتكررة:\n" + "\n".join(
                f"- {t} ({every_ar(m) if (m := every_minutes(rp)) else ('كل أسبوع' if rp == 'weekly' else 'كل يوم')}، الجاي {fmt_local(d)})"
                for _, t, d, rp in rows)
        sn = snooze_minutes(text)
        if sn is not None:
            fired = self.store.last_fired(chat_id, self.clock())
            if fired:  # 9.1.3: snooze the reminder that just fired as a new one-shot, series untouched
                due = self.clock() + sn * 60
                self.store.add(chat_id, fired, due)
                return (f"تمام يا علي، برجع ذكّرك: {fired} بعد {ar_duration(sn)} "
                        f"({fmt_local(due)} بتوقيت دمشق).")
            # nothing fired recently: fall through, the normal path asks what to remind
        if not self.looks_like_reminder(text):
            return None
        if bare_reminder(text) or any(bare_reminder(v) for v in _ar_cands(text)):  # no model call, no invented task: ask what to remind
            return CLARIFY_TASK
        mins, span = every_phrase(text)  # deterministic: intervals never touch the model or the one-shot parser
        if mins is not None:
            rest = (text[:span[0]] + " " + text[span[1]:]) if span else text
            task = re.sub(r"\s+", " ", re.sub(r"[^\w\s]+", " ", TRIGGER.sub(" ", rest))).strip()
            if len(task) < 3:
                return CLARIFY_TASK
            due = datetime.fromtimestamp(self.clock(), TZ) + timedelta(minutes=mins)
            ask = bool(re.search(r"اسألني|إسألني", text))
            self.store.add(chat_id, task, due.timestamp(), f"every:{mins}", ask)
            what = f"بسألك: {task}" if ask else f"رح ذكّرك: {task}"
            return (f"تمام يا علي، {what} {every_ar(mins)}، أول مرة {fmt_local(due.timestamp())} بتوقيت دمشق. "
                    "لإلغائها قلي «الغي التذكيرات المتكررة».")
        now = datetime.fromtimestamp(self.clock(), TZ)
        try:
            p = await self.router.complete_structured(
                [{"role": "system", "content": parse_prompt(now)}, {"role": "user", "content": text}],
                ParsedReminder, kind="fast")
            if not p.is_reminder or not p.due_iso:
                return None
            due = datetime.fromisoformat(p.due_iso)
            if due.tzinfo is None:
                due = due.replace(tzinfo=TZ)
            # No clock time in the text but the model returned midnight: that is "no time given", not
            # midnight (live 5:28: «ذكّرني بكرا اتصل بالدكتور» was saved for 00:00). Default 09:00, say it.
            defaulted = (due.hour, due.minute) == (0, 0) and not _EXPLICIT_TIME.search(text)
            if defaulted:
                due = due.replace(hour=9)
        except Exception as e:  # parse failure falls back to normal chat
            log.warning("reminder parse failed: %s", type(e).__name__)
            return None
        if due.timestamp() <= self.clock():
            return "هالوقت فات يا علي، قلي وقت جديد وبحطه فورا."
        task = (p.task or "").strip()
        # Empty task ("ذكّرني بكرا" and nothing else): ask what to remind, never save an empty row (live bug, 3:56).
        # A short task that still carries the trigger words is the model echoing the request, not a task.
        if not task or (len(task) <= 25 and TRIGGER.search(task)):
            return CLARIFY_TASK
        named = mentioned_weekday(text)  # 9.1.4: if علي named a weekday, the parsed date must land on it
        if named is not None and due.weekday() != named:
            delta = (named - due.weekday()) % 7 or 7
            right = due + timedelta(days=delta)
            return (f"انت قلت «{AR_DAYS[named]}» بس التاريخ اللي فهمته ({fmt_local(due.timestamp())}) مو {AR_DAYS[named]}. "
                    f"تقصد {fmt_local(right.timestamp())}؟ إذا اي كرر الطلب بـ«{AR_DAYS[named]} الجاي» وبحطه.")
        rep = p.repeat if p.repeat in ("daily", "weekly") or every_minutes(p.repeat) else ""
        self.store.add(chat_id, task, due.timestamp(), rep, p.ask)
        if rep:
            mins = every_minutes(rep)
            every = every_ar(mins) if mins else ("كل أسبوع" if rep == "weekly" else "كل يوم")
            what = f"بسألك: {task}" if p.ask else f"رح ذكّرك: {task}"
            return f"تمام يا علي، {what} {every}، أول مرة {fmt_local(due.timestamp())} بتوقيت دمشق.{DEFAULT_HOUR_NOTE if defaulted else ''} لإلغائها قلي «الغي التذكيرات المتكررة»."
        if p.ask:
            return f"تمام يا علي، رح أسألك: {task} ({fmt_local(due.timestamp())} بتوقيت دمشق).{DEFAULT_HOUR_NOTE if defaulted else ''}"
        return f"تمام يا علي، رح ذكّرك: {task} ({fmt_local(due.timestamp())} بتوقيت دمشق).{DEFAULT_HOUR_NOTE if defaulted else ''}"

    async def deliver_due(self, send: Callable[[int, str], Awaitable[None]]) -> int:
        n = 0
        for rid, chat_id, task in self.store.due(self.clock()):
            if hasattr(self.store, "claim") and not self.store.claim(rid, self.clock()):
                continue  # another worker (redeploy overlap) owns this occurrence
            try:
                repeat, ask, due = self.store.info(rid)
                await send(chat_id, f"❓ {task}" if ask else f"⏰ تذكير: {task}")
                self.store.note_fired(chat_id, task, self.clock())
                if repeat:  # recurring: next slot in the future, same clock time (Damascus has no DST now)
                    mins = every_minutes(repeat)
                    step = timedelta(minutes=mins) if mins else timedelta(days=7 if repeat == "weekly" else 1)
                    nxt = datetime.fromtimestamp(due, TZ)
                    while nxt.timestamp() <= self.clock():
                        nxt = nxt + step
                    self.store.reschedule(rid, nxt.timestamp())
                else:
                    self.store.mark_sent(rid)
                n += 1
            except Exception as e:  # 6.1.3: stays unsent, retried after a growing hold (not every tick)
                hold = self.store.note_failure(rid, self.clock())
                log.error("reminder %s send failed: %s (retry in %.0fs)", rid, type(e).__name__, hold)
        return n

    async def run_forever(self, send, interval: float = 15.0) -> None:
        while True:
            await self.deliver_due(send)
            await asyncio.sleep(interval)
