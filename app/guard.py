"""Output guards that run on what the bot is about to say (review #1: F1, F10).
- promises: "هلق بعمل / بجهزلك / برجعلك" is only honest when the turn really started a task. In a plain model answer it is a lie
  by omission, so the answer is regenerated once with a hard rule (do it now, in this reply, or say what can be done instead).
- openers: stock "تكرم يا زلمة" style openers are removed from the start of replies.
- script mixing: stray Korean/Chinese/Cyrillic/Thai/Devanagari runs inside an Arabic answer are removed, unless the user wrote in that script."""
from __future__ import annotations

import re

PROMISE = re.compile(
    r"(برجع(?:ل|)[ّ]?لك|برجعلك|بخبرك أول ما|بعلمك أول ما|بوصلك (?:أول|اول) ما|بشتغل عليه|بشتغل عليها"
    r"|(?:هلق|حالا|حاليا|بعد شوي|ثواني|لحظة)\s*(?:و\s*)?ب(?:عمل|جهز|حضر|ظبط|شتغل|كتب|سوي|بعت|حول)"
    r"|ب(?:جهز|حضر|عمل|سوي|ظبط)(?:لك|لّك)(?=\s|[.،!?؟]|$))")
NO_PROMISE = ("قاعدة صارمة: لا تعد بتنفيذ لاحق ولا تقل «هلق بعمل/بجهز/برجعلك». ما في مهمة انبدأت بهالدور. إما نفّذ الطلب فعلا ضمن هالرد نفسه "
              "(اكتب النتيجة كاملة)، أو إذا ما بتقدر ضمن الرد قل بوضوح شو اللي بتقدر تعمله هلق، وعدّد بدائل عملية واسأل علي أي واحد بده.")
OPENER = re.compile(r"^\s*(?:تكرم|تكرمي|تكرموا|أبشر|ابشر)\s+(?:يا\s+)?(?:زلمة|علي|صديقي|غالي|حبيبي|بطل|أخي|اخي|عيوني)?\s*[،,!.:\-]*\s*")
FOREIGN = re.compile(r"[\u0400-\u04ff\u0900-\u097f\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u1100-\u11ff]+")
WANTS_FOREIGN = re.compile(r"ترجم|ترجمة|كوري|صيني|ياباني|روسي|هندي|تايلند|korean|chinese|japanese|russian|hindi|thai|translat|cyrillic|كيريل", re.I)
ARABIC = re.compile(r"[\u0621-\u064a]")


def has_promise(text: str) -> bool:
    return bool(PROMISE.search(text or ""))


def strip_opener(text: str) -> str:
    out = OPENER.sub("", text, count=1)
    return out if out.strip() else text


def clean_script(user_text: str, out: str) -> str:
    """Remove foreign-script runs from an Arabic reply when the user did not write in that script."""
    if not out or not ARABIC.search(out) or FOREIGN.search(user_text or "") or WANTS_FOREIGN.search(user_text or ""):
        return out
    cleaned = re.sub(r"[ \t]{2,}", " ", FOREIGN.sub("", out))
    cleaned = re.sub(r"\(\s*\)|«\s*»", "", cleaned)
    return cleaned


def strip_promise_sentences(text: str) -> str:
    """Last resort when the regenerated answer still promises: drop the promising sentences, keep the rest."""
    parts = re.split(r"(?<=[.!؟?\n])\s+", text)
    kept = [p for p in parts if not PROMISE.search(p)]
    return " ".join(kept).strip() or text
