from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.prayer import Prayer, PrayerSkill

TZ = ZoneInfo("Asia/Damascus")
TIMINGS = {"Fajr": "05:05", "Sunrise": "06:28", "Dhuhr": "12:30", "Asr": "15:32", "Maghrib": "18:52", "Isha": "20:15"}


def client(fail=False):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": {"timings": TIMINGS}})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def skill(at="2026-12-09 16:00", fail=False):
    now = datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    return PrayerSkill(Prayer(client(fail), now=lambda: now))


async def test_full_listing():
    out = await skill().try_handle(1, "مواقيت الصلاة اليوم؟")
    assert "الفجر 5:05 صباحا" in out and "المغرب 6:52 مساء" in out and "العشاء 8:15 مساء" in out and "دمشق" in out


async def test_specific_prayer_with_remaining():
    out = await skill("2026-12-09 17:22").try_handle(1, "متى أذان المغرب؟")
    assert "المغرب" in out and "6:52 مساء" in out and "ضل ساعة و30 دقيقة" in out


async def test_tomorrow_listing():
    out = await skill().try_handle(1, "أوقات الصلاة بكرا")
    assert "بكرا" in out and "الفجر 5:05 صباحا" in out


async def test_failure_is_honest():
    out = await skill(fail=True).try_handle(1, "مواقيت الصلاة")
    assert "ما جاوبت" in out and "صباحا" not in out


async def test_non_prayer_passes_through():
    assert await skill().try_handle(1, "كيف أصلّي الوتر؟") is None
    assert await skill().try_handle(1, "شو الطقس اليوم") is None


async def test_arabizi_prayer_question():
    out = await skill().try_handle(1, "2adeesh dall 3a l azan")
    assert out and ("العشاء" in out or "المغرب" in out)
