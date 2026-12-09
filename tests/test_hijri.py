from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.hijri import Hijri, HijriSkill

TZ = ZoneInfo("Asia/Damascus")
PAYLOAD = {"data": {"hijri": {"day": "19", "month": {"ar": "جمادى الآخرة"}, "year": "1447"}}}


def skill(fail=False, at="2026-12-09 16:00"):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json=PAYLOAD)
    now = datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    return HijriSkill(Hijri(httpx.AsyncClient(transport=httpx.MockTransport(handler)), now=lambda: now))


async def test_full_answer_both_calendars():
    out = await skill().try_handle(1, "شو التاريخ اليوم؟")
    assert "الأربعاء 9/12/2026 ميلادي" in out and "19 جمادى الآخرة 1447 هجري" in out


async def test_hijri_word_alone():
    out = await skill().try_handle(1, "قديش التاريخ الهجري؟")
    assert "1447 هجري" in out


async def test_failure_still_gives_gregorian_honestly():
    out = await skill(fail=True).try_handle(1, "شو التاريخ؟")
    assert "9/12/2026 ميلادي" in out and "ما جاوبت" in out and "1447" not in out


async def test_history_questions_pass_through():
    assert await skill().try_handle(1, "معلومات عن تاريخ سوريا") is None
    assert await skill().try_handle(1, "شو الطقس اليوم") is None


async def test_arabizi_date_question():
    out = await skill().try_handle(1, "shu tareekh")
    assert out and "ميلادي" in out
