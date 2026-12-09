import httpx

from app.qibla import Qibla, QiblaSkill, _sector

PAYLOAD = {"data": {"latitude": 33.5138, "longitude": 36.2765, "direction": 164.97}}


def skill(fail=False, payload=PAYLOAD):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json=payload)
    return QiblaSkill(Qibla(httpx.AsyncClient(transport=httpx.MockTransport(handler))))


async def test_bearing_and_sector():
    out = await skill().try_handle(1, "وين القبلة من هون؟")
    assert "165 درجة" in out and "جنوب" in out and "الشمال الحقيقي" in out


async def test_sector_map():
    assert _sector(0) == "شمال" and _sector(45) == "شمال شرقي" and _sector(165) == "جنوب"
    assert _sector(200) == "جنوب" and _sector(270) == "غرب" and _sector(300) == "شمال غربي"


async def test_failure_is_honest():
    out = await skill(fail=True).try_handle(1, "اتجاه القبلة؟")
    assert "ما جاوبت" in out and "درجة" not in out


async def test_time_phrases_pass_through():
    assert await skill().try_handle(1, "جاي قبل ساعة") is None
    assert await skill().try_handle(1, "قبل ما تروح ذكّرني") is None
    assert await skill().try_handle(1, "شو الطقس اليوم") is None


async def test_kaaba_word():
    out = await skill().try_handle(1, "قديش بيبعد اتجاه الكعبة")
    assert "درجة" in out
