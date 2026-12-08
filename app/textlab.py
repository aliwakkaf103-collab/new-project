"""Arabic text understanding (library catalog batch 7: pyarabic + rapidfuzz).
Two behaviors: 1) matching normalization: tashkeel/tatweel/alef variants are stripped BEFORE skills try to match,
so «نَبِّهْنِي» triggers reminders exactly like «نبهني» (the original text is what gets remembered, quoted and
answered about; only matching sees the normalized form). 2) fuzzy "did you mean": when no skill matches, rapidfuzz
compares the text against example phrases of known commands, and a close hit becomes «قصدك ...؟» pending اي/لا;
اي re-runs the full pipeline on the canonical phrase, لا drops it. Never triggers on forwarded content."""
from __future__ import annotations

import re

from pyarabic import araby
from rapidfuzz import fuzz, process

YES_RE = re.compile(r"^(اي|ايه|أيوه|اه|نعم|yes|أي|تمام|صح)$", re.I)
NO_RE = re.compile(r"^(لا|لأ|no|مو هيك|غلط)$", re.I)
ARABIC_RE = re.compile(r"[؀-ۿ]")

# example phrases users actually type -> the canonical phrasing the pipeline understands
SUGGESTIONS: list[tuple[str, ...]] = [
    ("نبهني عن سعر البيتكوين", "نبهني عن السعر", "خبرني اذا نزل سعر الذهب", "راسلني لما يوصل السعر"),
    ("ذكرني بكرا الساعة ٩ أتصل بماما", "فكرني كل يوم الصبح", "سويلي تذكير الساعة ٥"),
    ("تابع هالمصدر", "اشترك بأخبار هالموقع", "ابعتلي الجديد من هالموقع"),
    ("لخص هالصفحة", "اختصري هالنص", "عطيني خلاصة"),
    ("اعملي عرض تقديمي", "سويلي عرض تقديمي", "سويلي ملف word", "اكتبلي تقرير pdf"),
    ("حول هالتسجيل لـ mp3", "قص المقطع من 0:10 لـ 1:00", "طلعلي الصوت من الفيديو"),
    ("شو سعر الذهب اليوم", "كم سعر الدولار", "اخبار اليوم"),
    ("غير طريقة ردودك للصوت", "رد عليي صوت بس", "خليك ترد كتابة"),
    ("شو بتعرف تعمل", "قلي قدراتك", "شو ممكن تساعدني فيه"),
    ("سجل هالملاحظة", "احفظلني هالشغلة", "خزن هالمعلومة"),
    ("نفذ هالمهمة عالتليفون", "افتحلي التطبيق عالموبايل", "شغل الوضع الصامت عالتليفون"),
    ("نفذ سكربت عالكمبيوتر", "شغل هالأمر عالديسكتوب"),
    ("قارن بين هالخيارين", "ساعدني اقرر", "سويلي محاكاة قرار"),
]
CANONICAL = [s[0] for s in SUGGESTIONS]
CUT_OFF = 68


def normalize(text: str) -> str:
    """Form used for MATCHING only: no tashkeel, no tatweel, plain alef. Never stored or quoted."""
    t = araby.strip_tashkeel(araby.strip_tatweel(text))
    t = araby.normalize_alef(t)
    for lig in ("ﻷ", "ﻹ", "ﻵ", "ﻻ"):  # lam-alef presentation forms survive normalize_alef
        t = t.replace(lig, "لا")
    return t.replace("ى", "ي").replace("ة", "ه")  # alef maqsura / taa marbuta spelling drift


class TextLab:
    """Fuzzy suggestion layer. Pending suggestions are per chat id."""

    def __init__(self, cutoff: int = CUT_OFF):
        self.cutoff, self._pending = cutoff, {}
        self._rerun = None  # async (chat_id, text) -> reply; set by main after Assistant exists

    def set_rerun(self, rerun) -> None:
        self._rerun = rerun

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        pending = self._pending.get(chat_id)
        if pending is None:
            return None
        t = text.strip()
        if YES_RE.match(t):
            self._pending.pop(chat_id, None)
            if self._rerun is None:
                return f"خلاص، اعتبرها «{pending}» وأعد كتابتها لو سمحت."
            return await self._rerun(chat_id, pending)
        if NO_RE.match(t):
            self._pending.pop(chat_id, None)
            return "تمام، تجاهلتها. شو كنت تقصد بالضبط؟"
        self._pending.pop(chat_id, None)  # user moved on: stale suggestion never sticks
        return None

    def suggest(self, chat_id: int, text: str) -> str | None:
        """Question to ask before falling back to the model, or None when nothing is close enough."""
        t = text.strip()
        if len(t) < 6 or len(t) > 90 or "http" in t or not ARABIC_RE.search(t):
            return None
        flat = [p for group in SUGGESTIONS for p in group]
        hit = process.extractOne(normalize(t), [normalize(p) for p in flat], scorer=fuzz.token_set_ratio,
                                 score_cutoff=self.cutoff)
        if hit is None:
            return None
        phrase = flat[hit[2]]
        self._pending[chat_id] = phrase
        return f"ما فهمتها تمام. قصدك: «{phrase}»؟ جاوبني اي أو لا."
