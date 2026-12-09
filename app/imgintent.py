"""Image-request intent (review P1/P2): Ali asks in many ways («عطيني صوره الشمس», «جبلي صوره فيل من النت», «ارسم قطة»), and
he must never need a magic phrase. classify(text) -> ("generate" | "find", subject) or None.
- generate: an AI image («عطيني/جبلي/هات/ارسم/ولد/سوي/بدي صورة X»), including the ه/ة spelling and typos of the verbs.
- find: a REAL picture from the web («... من النت / من الانترنت / حقيقية / من جوجل / من ويكيبيديا»).
Anchored on a request verb near the start and a bare noun «صورة» followed by a subject, so «صورتي», «بدي صورة شخصية للفيزا؟» (rules question),
and long chat stay normal text."""
from __future__ import annotations

import re

from app.conversation import normalize_ar

NOUN = r"(?:صوره|صور|صورة|image|picture|photo|pic)"
VERB = (r"(?:عطيني|اعطيني|عطني|اعطني|جبلي|جيبلي|جيب|جبلنا|جيبلنا|هات|هاتلي|هاتي|بعتلي|ابعتلي|ابعت|ارسللي|ارسل|ورجيني|وريني|"
        r"ارسم(?:لي|ني)?|رسم(?:لي)?|ولد(?:لي)?|ولّد(?:لي)?|سوي(?:لي)?|اعمل(?:لي)?|صمم(?:لي)?|انشئ(?:لي)?|بدي|بدّي|بدنا|اريد|ممكن|بتقدر|"
        r"show\s+me|give\s+me|get\s+me|send\s+me|draw|generate|create|make)")
LEAD = re.compile(rf"^(?:(?:لو\s*سمحت|من\s*فضلك|يا\s*\w+|طيب|ي[اه]\s*علي|هلق|ممكن|بليز|please)\s+)*{VERB}\s+(?:لي\s+|لنا\s+|me\s+|an?\s+)?(?:{NOUN}\s+)(?:ل|عن|ب)?(?P<subj>.+)$", re.I)
DRAW = re.compile(r"^(?:(?:لو\s*سمحت|من\s*فضلك|طيب|please)\s+)*(?:ارسم(?:لي|ني)?|رسم(?:لي)?|draw)\s+(?P<subj>.+)$", re.I)
ONLINE = re.compile(r"(?:من\s*(?:ال)?(?:نت|انترنت|إنترنت|ويب|جوجل|غوغل|google|ويكيبيديا|wikipedia)|حقيقي[هة]|حقيقيين|حقيقي|real\b|from\s+(?:the\s+)?(?:web|internet|google))", re.I)
NOT_REQUEST = re.compile(r"(?:فيزا|جواز|هوي[هة]|مقاس|شخصي[هة]|بطاق[هة]|ورق[هة]|كيف|ليش|لماذا|شو\s+معنى|\bwhat\s+is\b|\bhow\b|\bwhy\b)", re.I)
EXTRA = re.compile(r"\s*(?:من\s*(?:ال)?(?:نت|انترنت|إنترنت|ويب|جوجل|غوغل|ويكيبيديا)|حقيقي[هة]?|لو\s*سمحت|بليز|please|هلق|هلأ|فوراً|فورا|بسرعه|بسرعة|من\s*فضلك)\s*", re.I)


def classify(text: str) -> tuple[str, str] | None:
    """Arabic first; if the text is Arabizi (3.2.2), each bounded transliteration variant gets a turn."""
    t = " ".join((text or "").split())
    if not t or len(t.split()) > 14:
        return None
    r = _classify_norm(normalize_ar(t))
    if r is not None:
        return r
    from app.arabizi import candidates
    gen = None
    for cand in candidates(t):  # a "find" variant wins over an earlier "generate" one: «من النت» must not be missed
        r = _classify_norm(normalize_ar(cand))
        if r is None:
            continue
        if r[0] == "find":
            return r
        gen = gen or r
    return gen


def _classify_norm(t: str) -> tuple[str, str] | None:
    if not t:
        return None
    online = bool(ONLINE.search(t))
    m = LEAD.match(t)
    if m:
        subj = re.sub(r"^(?:of|ل|عن)\s+", "", EXTRA.sub(" ", m.group("subj")).strip(" .!؟?،,")).strip()
        if not subj or (NOT_REQUEST.search(t) and not online) or subj.split()[0] in ("شخصيه", "شخصية"):
            return None
        if re.match(r"^(?:ل|ب)?(?:ي|نا|ك|ه|ها)\b", subj):  # «صورتي»-like leftovers
            return None
        return ("find" if online else "generate", subj)
    m = DRAW.match(t)
    if m and not online:
        subj = EXTRA.sub(" ", m.group("subj")).strip(" .!؟?،,")
        subj = re.sub(rf"^{NOUN}\s+(?:ل|عن)?", "", subj).strip()
        if subj and not NOT_REQUEST.search(t):
            return ("generate", subj)
    return None
