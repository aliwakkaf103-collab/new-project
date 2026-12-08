"""Live-snapshot improvement (tree 14.7.6): a photo Ali just sent is the subject of the next short question.
«شو هاد؟» within 10 minutes of a photo is answered about THAT photo (typed or voiced; a voiced question already
gets a voiced reply from the voice path). A caption-less photo gets a useful default prompt instead of a bare dump.
One photo per chat, in memory only, 6 MB cap."""
from __future__ import annotations

import re
import time

WINDOW = 600
MAX_BYTES = 6 * 1024 * 1024
SNAP_Q = re.compile(r"^(?:شو|ايش|إيش|مين|من)\s+(?:هاد|هي|هذي|هاي)\s*[؟?]*$|^شو\s+مكتوب\s*[؟?]*$|"
                    r"بالصور[ةه]|بهالصور[ةه]|^(?:اوصف|وصف|اقرا|اقرأ)\w*\s+(?:لي\s+)?(?:ال)?صور[ةه]", re.I)
DEFAULT_SNAP_PROMPT = ("اوصف هالصورة بجملتين أو ثلاث: شو الشي الرئيسي فيها وأي تفصيل مهم. "
                       "إذا فيها نص مقروء اكتبه كما هو، وإذا فيها شخص لا تحزر هويته. آخر شي سؤال واحد عرضي إذا في شي تقدر تساعد فيه أكتر.")


class SnapStore:
    def __init__(self, clock=time.time):
        self._d: dict[int, tuple[bytes, float]] = {}
        self._clock = clock

    def set(self, chat_id: int, data: bytes) -> None:
        if 0 < len(data) <= MAX_BYTES:
            self._d[chat_id] = (data, self._clock())

    def fresh(self, chat_id: int) -> bytes | None:
        item = self._d.get(chat_id)
        if item is None or self._clock() - item[1] > WINDOW:
            return None
        return item[0]

    def asks_about_snapshot(self, text: str) -> bool:
        t = (text or "").strip()
        return bool(t) and len(t) <= 80 and bool(SNAP_Q.search(t))


async def snap_answer(docs, store: SnapStore, chat_id: int, text: str) -> str | None:
    """Answer a short «شو هاد؟» about the last photo, or None when it does not apply."""
    if docs is None or not store.asks_about_snapshot(text):
        return None
    photo = store.fresh(chat_id)
    if photo is None:
        return None
    return await docs.read(photo, "photo.jpg", "image/jpeg", text.strip())
