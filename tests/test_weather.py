import httpx

from app.weather import Weather, WeatherSkill

PAYLOAD = {
    "current": {"temperature_2m": 17.6, "apparent_temperature": 15.9, "weather_code": 2},
    "daily": {"weather_code": [2, 61], "temperature_2m_max": [21.4, 18.2], "temperature_2m_min": [11.0, 9.7],
              "precipitation_probability_max": [5, 70]},
}
GEO = {"results": [{"name": "حلب", "latitude": 36.2, "longitude": 37.13}]}


def client(payload=PAYLOAD, geo=GEO, fail=False):
    def handler(req):
        if fail:
            return httpx.Response(503)
        if "geocoding" in str(req.url):
            return httpx.Response(200, json=geo)
        return httpx.Response(200, json=payload)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_today_damascus_real_numbers():
    out = await WeatherSkill(Weather(client())).try_handle(1, "شو الطقس اليوم؟")
    assert "دمشق" in out and "18°" in out and "العظمى 21°" in out and "الصغرى 11°" in out and "غائم جزئيا" in out


async def test_tomorrow_named_city():
    out = await WeatherSkill(Weather(client())).try_handle(1, "طقس حلب بكرة")
    assert "حلب" in out and "بكرا" in out and "العظمى 18°" in out and "مطر خفيف" in out and "70%" in out


async def test_unknown_city_is_honest():
    out = await WeatherSkill(Weather(client(geo={}))).try_handle(1, "طقس الزبداني")
    assert "ما لقيت منطقة" in out and "الزبداني" in out


async def test_failure_never_invents():
    out = await WeatherSkill(Weather(client(fail=True))).try_handle(1, "شو الطقس؟")
    assert "ما جاوبت" in out and "°" not in out


async def test_non_weather_passes_through():
    assert await WeatherSkill(Weather(client())).try_handle(1, "شو أخبار المباراة؟") is None
    assert await WeatherSkill(Weather(client())).try_handle(1, "عندي برد اليوم") is None  # a cold, not weather


async def test_arabizi_weather_question():
    out = await WeatherSkill(Weather(client())).try_handle(1, "shu l jaw l yom")
    assert out and "دمشق" in out
    assert await WeatherSkill(Weather(client())).try_handle(1, "shu a5bar l match") is None
