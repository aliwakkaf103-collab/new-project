import datetime

import pytest

from app.sun import Sun, SunSkill


def mk(payload, status=200):
    class R:
        def raise_for_status(self):
            if status != 200:
                raise RuntimeError(status)
            return self

        def json(self):
            return payload

    class C:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None):
            return R()

    return C()


DATA = {"data": {"timings": {"Sunrise": "05:42", "Sunset": "19:36", "Fajr": "04:10"}}}
NOW = datetime.datetime(2026, 6, 1, 12, 0)  # noon: both still ahead? no, sunset ahead


@pytest.mark.asyncio
async def test_both_by_default():
    s = Sun(client=mk(DATA), now=lambda: NOW)
    out = await s.answer("شروق وغروب الشمس اليوم")
    assert "5:42 صباحا" in out and "7:36 مساء" in out and "بدمشق" in out


@pytest.mark.asyncio
async def test_sunrise_only_with_remaining():
    s = Sun(client=mk(DATA), now=lambda: datetime.datetime(2026, 6, 1, 5, 12))
    out = await s.answer("متى الشروق؟")
    assert "الشروق اليوم بدمشق: 5:42 صباحا" in out and "ضل 30 دقيقة" in out
    assert "الغروب" not in out


@pytest.mark.asyncio
async def test_sunset_only_tomorrow():
    s = Sun(client=mk(DATA), now=lambda: NOW)
    out = await s.answer("متى بتغيب الشمس بكرا؟")
    assert "الغروب بكرا بدمشق: 7:36 مساء" in out and "ضل" not in out and "الشروق" not in out


@pytest.mark.asyncio
async def test_fail_line_on_error():
    s = Sun(client=mk({}, status=500), now=lambda: NOW)
    out = await s.answer("متى الشروق؟")
    assert "ما جاوبت" in out


@pytest.mark.asyncio
async def test_skill_passes_and_skips():
    sk = SunSkill(Sun(client=mk(DATA), now=lambda: NOW))
    assert await sk.try_handle(1, "متى بتغيب الشمس؟") is not None
    assert await sk.try_handle(1, "شو أخبار المدرسة؟") is None
