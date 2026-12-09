"""Manual model picker (Ali's request). Default stays the automatic router.

/model                      -> list available models + what is selected
/model gpt-4.1              -> use this model for this chat until /model auto
/model gpt-4.1 سؤالي هون      -> only for this one message
/model auto                 -> back to automatic
Arabic: «جاوبني بنموذج llama» (sticky), «جاوبني بنموذج llama: سؤالي» (one message), «رجع تلقائي»,
«شو النموذج اللي جاوب» (which model answered last).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CMD = re.compile(r"^/model(?:@\w+)?\s*(.*)$", re.S | re.I)
AR_SET = re.compile(r"^(?:جاوبني|جاوب|استخدم|اشتغل|خلي\s*الرد)\s*(?:ب|بـ)?\s*(?:ال)?نموذج\s+([^\s:：]+(?:[ \-][^\s:：]+)?)\s*(?:[:：]\s*(.+))?$", re.S)
AR_AUTO = re.compile(r"^(?:رجع|ارجع|خلي|رجّع)\w*\s*(?:ال)?(?:نموذج\s*)?(?:ع\s*|على\s*)?تلقائي|^نموذج\s*تلقائي", re.S)
# natural ways to ask for the list (anchored: the whole message is the ask, so «نماذج امتحانات» or «شو النماذج الرياضية» stay normal chat)
AR_LIST = re.compile(r"^(?:شو|ايش|اعرض|ورجيني|وريني|هات|عرض|اي|أي)?\s*(?:هي\s*)?(?:ال)?نماذج(?:ك|ي)?(?:\s+(?:ال)?(?:متاح[ةه]|شغال[ةه]|عندك|الموجود[ةه]))?\s*[؟?!.]*$|^(?:list\s+)?(?:available\s+)?models\s*[?!.]*$", re.I)
AR_WHO = re.compile(r"(?:شو|أي|اي|مين)\s*(?:هو\s*)?(?:ال)?نموذج\s*(?:اللي|الي|يلي)?\s*(?:جاوب|رد|استخدمت|استخدمته)|which\s+model", re.I)


@dataclass
class Cmd:
    kind: str  # list | set | auto | who | oneshot
    alias: str = ""
    rest: str = ""


def parse(text: str) -> Cmd | None:
    t = text.strip()
    m = CMD.match(t)
    if m:
        arg = m.group(1).strip()
        if not arg:
            return Cmd("list")
        head, _, rest = arg.partition(" ")
        if head.lower() in ("auto", "تلقائي"):
            return Cmd("auto")
        return Cmd("oneshot", head, rest.strip()) if rest.strip() else Cmd("set", head)
    if AR_WHO.search(t):
        return Cmd("who")
    if AR_AUTO.search(t):
        return Cmd("auto")
    if AR_LIST.match(t.replace("ة", "ه")):
        return Cmd("list")
    m = AR_SET.match(t)
    if m:
        alias, rest = m.group(1).strip(), (m.group(2) or "").strip()
        return Cmd("oneshot", alias, rest) if rest else Cmd("set", alias)
    return None


def describe_last(res, trace: dict | None = None) -> str:
    if res is None:
        return "لسا ما جاوبتك بنموذج بهالمحادثة (أو كان الجواب مباشر من مصدر بيانات)."
    out = f"آخر جواب كان من {res.provider}، النموذج: {res.model}."
    if not trace or trace.get("selected") != f"{res.provider}:{res.model}":
        return out
    from app.brain.router import REASON_AR
    if trace.get("failed"):
        out += "\nجرّبت قبله: " + "؛ ".join(f"{k} ({REASON_AR.get(v, REASON_AR['other'])})" for k, v in trace["failed"].items()) + "."
    if trace.get("cooling"):
        out += "\nمستريحة مؤقتا بعد فشل سابق: " + "، ".join(trace["cooling"]) + "."
    if not trace.get("failed") and not trace.get("cooling"):
        out += " هو أول خيار بالسلسلة وجاوب من أول مرة."
    return out
