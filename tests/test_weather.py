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


async def test_ba_prefix_and_trailing_time_words():
    import httpx as _h

    from app.weather import Weather, WeatherSkill
    seen = []
    def handler(req):
        seen.append(req.url.params.get("name", ""))
        if "geocoding" in req.url.host:
            return _h.Response(200, json=GEO)
        return _h.Response(200, json=PAYLOAD)
    out = await WeatherSkill(Weather(_h.AsyncClient(transport=_h.MockTransport(handler)))).try_handle(1, "شو الجو بحلب بكرة؟")
    assert "بكرا" in out and "حلب" in out and seen[0] == "حلب"


async def test_ba_prefix_home_city_skips_geocode():
    import httpx as _h

    from app.weather import Weather, WeatherSkill
    calls = []
    def handler(req):
        calls.append(req.url.host)
        return _h.Response(200, json=PAYLOAD)
    out = await WeatherSkill(Weather(_h.AsyncClient(transport=_h.MockTransport(handler)))).try_handle(1, "شو الطقس بدمشق هلأ؟")
    assert "دمشق" in out and all("geocoding" not in h for h in calls)


async def test_city_fallback_to_unstripped_name():
    import httpx as _h

    from app.weather import Weather, WeatherSkill
    tries = []
    def handler(req):
        if "geocoding" in req.url.host:
            tries.append(req.url.params.get("name", ""))
            if tries[-1] == "بنت جبيل":
                return _h.Response(200, json={"results": [{"name": "بنت جبيل", "latitude": 33.27, "longitude": 35.43}]})
            return _h.Response(200, json={"results": []})
        return _h.Response(200, json=PAYLOAD)
    out = await WeatherSkill(Weather(_h.AsyncClient(transport=_h.MockTransport(handler)))).try_handle(1, "شو الطقس ببنت جبيل")
    assert "بنت جبيل" in out and tries == ["بنت جبيل"]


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
