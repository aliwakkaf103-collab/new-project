from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.quran import Quran, QuranSkill

TZ = ZoneInfo("Asia/Damascus")
PAYLOAD = {"data": {"text": "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ", "numberInSurah": 255,
                   "surah": {"name": "سُورَةُ البَقَرَةِ"}}}


def skill(fail=False, at="2026-12-09 16:00"):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json=PAYLOAD)
    now = datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    return QuranSkill(Quran(httpx.AsyncClient(transport=httpx.MockTransport(handler)), now=lambda: now))


async def test_verse_with_reference():
    out = await skill().try_handle(1, "آية اليوم؟")
    assert "﴿اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ﴾" in out and "سُورَةُ البَقَرَةِ، الآية 255." in out


async def test_same_day_same_verse():
    seen = []
    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200, json=PAYLOAD)
    now = datetime(2026, 12, 9, tzinfo=TZ)
    q = Quran(httpx.AsyncClient(transport=httpx.MockTransport(handler)), now=lambda: now)
    await q.answer("آية اليوم")
    now2 = datetime(2026, 12, 10, tzinfo=TZ)
    q2 = Quran(httpx.AsyncClient(transport=httpx.MockTransport(handler)), now=lambda: now2)
    await q2.answer("آية اليوم")
    assert seen[0] != seen[1]  # next day, next verse


async def test_failure_is_honest():
    out = await skill(fail=True).try_handle(1, "آية من القرآن")
    assert "ما جاوبت" in out and "﴿" not in out


async def test_general_quran_questions_pass_through():
    assert await skill().try_handle(1, "كيف أحفظ القرآن؟") is None
    assert await skill().try_handle(1, "معلومات عن القرآن الكريم") is None
    assert await skill().try_handle(1, "شو الطقس اليوم") is None
