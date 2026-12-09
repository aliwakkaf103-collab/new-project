import datetime

import pytest

from app.occasions import Occasions, OccasionsSkill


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


NOW = datetime.datetime(2026, 12, 9, 12, 0)
EID = {"data": {"hijri": {"day": "01", "month": {"ar": "شوال"}, "year": "1447", "holidays": ["عيد الفطر"]}}}
PLAIN = {"data": {"hijri": {"day": "28", "month": {"ar": "جمادى الآخرة"}, "year": "1447", "holidays": []}}}


@pytest.mark.asyncio
async def test_occasion_today():
    o = Occasions(client=mk(EID), now=lambda: NOW)
    out = await o.answer("شو المناسبة اليوم؟")
    assert "1 شوال 1447 هجري" in out and "عيد الفطر" in out and "الله يعيده" in out


@pytest.mark.asyncio
async def test_no_occasion_honest():
    o = Occasions(client=mk(PLAIN), now=lambda: NOW)
    out = await o.answer("فيه مناسبة إسلامية اليوم؟")
    assert "ما في مناسبة إسلامية مسجلة" in out and "28 جمادى الآخرة 1447 هجري" in out


@pytest.mark.asyncio
async def test_tomorrow():
    o = Occasions(client=mk(PLAIN), now=lambda: NOW)
    out = await o.answer("شو المناسبات بكرا؟")
    assert out.startswith("بكرا 28 جمادى الآخرة")


@pytest.mark.asyncio
async def test_fail_line():
    o = Occasions(client=mk({}, status=500), now=lambda: NOW)
    out = await o.answer("شو المناسبة اليوم؟")
    assert "ما جاوبت" in out


@pytest.mark.asyncio
async def test_skill_passes_and_skips():
    sk = OccasionsSkill(Occasions(client=mk(EID), now=lambda: NOW))
    assert await sk.try_handle(1, "شو المناسبة اليوم؟") is not None
    assert await sk.try_handle(1, "شو الطقس بدمشق؟") is None
