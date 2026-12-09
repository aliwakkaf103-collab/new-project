"""Message language detection for answer routing (no library, deterministic, Syrian-first).
detect(text) -> "en" | "arabizi" | "ar_levant" | "ar_msa" | "ar" | "other".
Used to add ONE system-prompt hint so the reply matches how Ali wrote: English in, English out; Arabizi in, Arabic script out;
formal Arabic in, still Syrian dialect out (his standing preference) but without slang overload."""
from __future__ import annotations

import re

_AR = re.compile(r"[\u0600-\u06FF]")
_LAT = re.compile(r"[A-Za-z]")
LEVANT = re.compile(r"(?:^|\s)(?:شو|هلق|هلأ|كتير|هيك|هاد|هاي|هادا|ليش|منيح|لسا|بدي|بدك|بدنا|عم|رح|مرة|يلي|يلّي|شلون|وين|قديش|كيفك|ازا|إذا كان|بس|مشان|لحد|هون|هناك|تعا|خلص|يعني|والله|دغري|حلو|شي|شغلة|عنّا|عندي|عندك|ما\s+في)(?=\s|$|[؟?!.,،])")
MSA = re.compile(r"(?:^|\s)(?:ماذا|لماذا|هل|الذي|التي|الذين|يجب|ينبغي|كيف\s+يمكن|بإمكاني|أريد|أرغب|لدي|لديك|سوف|لكن|حيث|علاوة|بالإضافة|وذلك|إنني|أنني|هذا|هذه|ذلك|يمكنك|يمكنني|رجاء|من\s+فضلك)(?=\s|$|[؟?!.,،])")
_KW = re.compile(r"(?:shu|shou|chou|kif|kifak|kifik|habibi|yalla|mnih|mni7|hala|inshallah|bdi|bade|badi|mesh|msh|ktir|ktiir|lesh|leish|7aki|shi|hayda|halla2|hlq|hallaq|enta|enti|3am|3ala|3end|ma3|insa|zakerni|zakkerni|fakkerni|fakerni|nabehni|nabbehni)", re.I)
_DIGIT_WORD = re.compile(r"\b(?=[A-Za-z0-9]*[23567])(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]+\b")  # a digit letter anywhere in the word: 3tini, habib2, la3be
_DIGIT_STRONG = re.compile(r"\b(?:[23567][A-Za-z0-9]*|[A-Za-z0-9]*[A-Za-z][23567][A-Za-z]+)\b")  # digit first or medial (3tini, la3be); trailing-digit tech tokens (mp3, h264) stay weak


def detect(text: str) -> str:
    t = (text or "").strip()
    if len(t) < 2:
        return "other"
    ar = len(_AR.findall(t))
    lat = len(_LAT.findall(t))
    if ar == 0 and lat == 0:
        return "other"
    lv, ms = len(LEVANT.findall(t)), len(MSA.findall(t))
    if ar >= lat or (ar and lv + ms):  # Arabic leads; technical English terms inside Arabic text do not flip it
        if lv > ms:
            return "ar_levant"
        if ms > lv:
            return "ar_msa"
        return "ar"
    # Latin script leads: Arabizi (Arabic written in Latin letters) or real English
    words = re.findall(r"[A-Za-z0-9']+", t)
    kw = sum(1 for w in words if _KW.fullmatch(w))
    dg = sum(1 for w in words if _DIGIT_WORD.fullmatch(w))  # Arabizi digits: 3 ع, 7 ح, 2 ء, 5 خ, 6 ط (mp3 alone is not Arabizi)
    strong = sum(1 for w in words if _DIGIT_STRONG.fullmatch(w))
    if (kw >= 1 or strong >= 1 or dg >= 2) and (kw + dg) * 3 >= len(words) - 1:
        return "arabizi"
    return "en"


HINTS = {
    "en": "كتب علي هالرسالة بالإنجليزي: جاوبه بالإنجليزي بوضوح، وأبقِ الأسماء والمصطلحات كما هي.",
    "arabizi": "كتب علي بحروف لاتينية (Arabizi): افهمها كعربي شامي وجاوبه بالعربي بالحروف العربية، إلا إذا طلب غير هيك.",
    "ar_msa": "كتب علي بفصحى رسمية: جاوبه بنفس الوضوح لكن بلهجة شامية بسيطة (تفضيله الدائم)، من غير مبالغة بالعامية.",
}


def hint_for(text: str) -> str:
    return HINTS.get(detect(text), "")
