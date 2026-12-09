"""Smalltalk and capability questions (review P4/P5). «شو فيك تساعدني» must go straight to the capability answer, never a
yes/no clarification; the answer speaks masculine «أنا» and says مشاريعك. «شو اخبارك» (even with a tail like «شو اخبارك
اليوم») gets one of a fixed Syrian reply set: the model was appending a "no live sources" disclaimer and inventing
nonsense dialect. Both answers are deterministic, so they cannot drift."""
from __future__ import annotations

import re

from app.conversation import normalize_ar

CAPABILITY_RE = re.compile(
    r"^(?:طيب\s+)?(?:شو\s+(?:فيك|بتقدر|بتعرف|بفيك|ممكن)\s*\w*\s*(?:تساعدني|تعمل|تسوي|ساعدني)?|شو\s+قدراتك|قلي\s+قدراتك|"
    r"شو\s+بتساعدني|بشو\s+بتساعدني|كيف\s+بتساعدني|شو\s+ممكن\s+تساعدني\s*(?:فيه|بي)?|what\s+can\s+you\s+do|your\s+capabilities)"
    r"[!.؟? ]*$", re.I)

CAPABILITY_ANSWER = (
    "أنا مساعدك الشخصي، وهي شو بقدر ساعدك فيه:\n"
    "• بذكّرك بمواعيدك ومهامك، وبحفظ ملاحظاتك وأطلعها وقت ما بدك\n"
    "• بقرا وبنلّخص ملفاتك وصورك وصوتياتك وفيديوهاتك (PDF وWord وExcel وغيرن)\n"
    "• بكتب وبرتّب نصوص ورسايل وترجمة، وبجهّزلك ملفات Word وExcel وPDF وعروض\n"
    "• ببحث بالنت وأجاوبك من مصادر حالية مع الروابط\n"
    "• برسم وبولّد صور، وأجيبلك صور حقيقية من النت\n"
    "• بحكي معك عن مشاريعك: شو انعمل وشو باقي، وبنفّذ تحسينات عليها\n"
    "قلّي شو بخاطرك وبنفّذ.")

_GREET = r"(?:مرحبا|مرحبتين|اهلا|اهلين|هلا|هلا والله|هاي|هلو|سلام|السلام عليكم|صباح الخير|صباح النور|مساء الخير|مساء النور|hello|hi|hey)"
_SMALL = r"(?:كيفك|شلونك|شو\s+اخبارك|اخبارك|كيف\s+الحال|كيف\s+صحتك|عامل\s+شو|شو\s+مسوي|عميل\s+شو)"
TAIL = r"(?:\s+(?:اليوم|هلق|هلأ|هالايام|هالأيام|معك|عندك|إنت|انت))?"
GREETING_RE = re.compile(rf"^(?:{_GREET}(?:\s+و?\s*{_SMALL})?|{_SMALL}){TAIL}[!.؟?،, ]*$", re.I)
THANKS_RE = re.compile(r"^(?:شكرا|شكرا الك|شكرا جزيلا|تسلم|تسلملي|يعطيك العافية|ممنونك|thanks|thank\s+you)[!.؟? ]*$", re.I)
BYE_RE = re.compile(r"^(?:باي|مع السلام[ةه]|تصبح على خير|يلا باي|bye|good\s*night)[!.؟? ]*$", re.I)

GREETING_REPLIES = (
    "الحمد لله تمام، جاهز لأي شي بخاطرك. شو بدك؟",
    "منيح والحمد لله، شغال عمهامك كالعادة. كيفك إنت؟",
    "تمام، وأهلين فيك. قلي شو بتحتاج.",
)
MORNING = "صباح النور، كيف بقدر ساعدك الصبح؟"
EVENING = "مساء النور، شو بخاطرك المسا؟"
THANKS_REPLY = "العفو، أي وقت."
BYE_REPLY = "مع السلامة، بتمنالك يوم حلو."


class SmalltalkSkill:
    """Fixed answers for greetings/thanks/bye and the capability question. Per-chat rotation for the generic greeting."""

    def __init__(self):
        self._n: dict[int, int] = {}

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        raw = " ".join((text or "").split())
        if not raw or len(raw) > 60:
            return None
        from app.arabizi import candidates
        for cand in [raw, *candidates(raw)]:  # Arabizi (3.2.2): «shu fiik tsa3edni» must hit the same fixed answers
            out = self._answer(normalize_ar(cand), chat_id)
            if out is not None:
                return out
        return None

    def _answer(self, t: str, chat_id: int) -> str | None:
        if not t:
            return None
        if CAPABILITY_RE.match(t):
            return CAPABILITY_ANSWER
        if THANKS_RE.match(t):
            return THANKS_REPLY
        if BYE_RE.match(t):
            return BYE_REPLY
        if GREETING_RE.match(t):
            if "صباح" in t:
                return MORNING
            if "مساء" in t:
                return EVENING
            i = self._n.get(chat_id, 0)
            self._n[chat_id] = i + 1
            return GREETING_REPLIES[i % len(GREETING_REPLIES)]
        return None
