"""Real weather, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Open-Meteo is free and
keyless. «شو الطقس» answers with REAL numbers for Damascus (his area) or a named city, today or tomorrow; the
model never sees the question, so no invented degrees. A failed fetch gets an honest line, never "no internet".
Arabizi «shu l jaw» works via the matching variants (l jaw -> الجو); «ta2s» (طقس) does not transliterate yet."""
from __future__ import annotations

import logging
import re

import httpx

log = logging.getLogger("weather")

ASK = re.compile(r"^[\s\S]*?(طقس|الجو\b|أحوال\s+الجو|احوال\s+الجو|درج[ةه]\s+الحرار[ةه])")  # anchored: match() and search() behave alike
TOMORROW = re.compile(r"بكرا|بكرة|غدا")
CITY = re.compile(r"(?:طقس|الجو)(?:\s+(?:ب|في|لـ|ل))?\s+([ء-ي]{2,}(?:\s+[ء-ي]{2,})?)\s*[؟?]*$")

HOME = ("دمشق", 33.5138, 36.2765)  # Ali's area (Damascus) when no city is named
GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"

WMO = {0: "صافي", 1: "صافي غالبا", 2: "غائم جزئيا", 3: "غائم", 45: "ضباب", 48: "ضباب",
       51: "رذاذ خفيف", 53: "رذاذ", 55: "رذاذ كثيف", 56: "رذاذ متجمد", 57: "رذاذ متجمد",
       61: "مطر خفيف", 63: "مطر", 65: "مطر غزير", 66: "مطر متجمد", 67: "مطر متجمد غزير",
       71: "ثلج خفيف", 73: "ثلج", 75: "ثلج كثيف", 77: "حبوب ثلج",
       80: "زخات مطر خفيفة", 81: "زخات مطر", 82: "زخات مطر غزيرة", 85: "زخات ثلج", 86: "زخات ثلج غزيرة",
       95: "عاصفة رعدية", 96: "عاصفة رعدية مع برد", 99: "عاصفة رعدية مع برد غزير"}

_FAIL = "خدمة الطقس ما جاوبت هلق، جرّب بعد شوي وبجيبك الأرقام الحقيقية."
_TIME_WORDS = {"اليوم", "بكرا", "بكرة", "غدا", "هلق", "هلأ", "الآن", "الان", "الليلة", "الصبح", "المسا", "الظهر", "العشية"}


def _desc(code: int) -> str:
    return WMO.get(int(code), "متغير")


class Weather:
    """One forecast fetch, formatted in Syrian Arabic. The httpx client is injectable for tests."""

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def answer(self, text: str) -> str:
        tomorrow = bool(TOMORROW.search(text))
        city_tries: list[str] = []
        m = CITY.search(text)
        if m:
            toks = [t for t in m.group(1).strip().split() if t not in _TIME_WORDS]  # «بحلب بكرة»: بكرة is a day, not part of the city
            cand = " ".join(toks)
            if cand:
                city_tries.append(cand)
                if cand.startswith("ب") and len(cand) > 2:  # «بدمشق»: باء الجر is not part of the name
                    city_tries.insert(0, cand[1:])
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                name, lat, lon = HOME
                if city_tries and city_tries[0] != HOME[0]:
                    hits = []
                    for attempt in city_tries:
                        g = (await c.get(GEOCODE, params={"name": attempt, "count": 1, "language": "ar"})).raise_for_status().json()
                        hits = g.get("results") or []
                        if hits:
                            break
                    if not hits:
                        return f"ما لقيت منطقة باسم «{city_tries[-1]}» عند خدمة الطقس. جرّب اسمها بشكل تاني، وإذا بدك طقس دمشق قلي «شو الطقس»."
                    name, lat, lon = hits[0].get("name", city_tries[0]), hits[0]["latitude"], hits[0]["longitude"]
                j = (await c.get(FORECAST, params={
                    "latitude": lat, "longitude": lon, "timezone": "Asia/Damascus", "forecast_days": 2,
                    "current": "temperature_2m,apparent_temperature,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})).raise_for_status().json()
        except Exception as e:
            log.warning("weather fetch failed: %s", type(e).__name__)
            return _FAIL
        day = 1 if tomorrow else 0
        try:
            hi = round(j["daily"]["temperature_2m_max"][day])
            lo = round(j["daily"]["temperature_2m_min"][day])
            rain = j["daily"]["precipitation_probability_max"][day]
            code = j["daily"]["weather_code"][day]
        except (KeyError, IndexError, TypeError):
            return _FAIL
        when = "بكرا" if tomorrow else "اليوم"
        rain_txt = f"، واحتمال المطر {rain}%" if rain is not None else ""
        if tomorrow:
            return f"طقس {when} ب{name}: {_desc(code)}، العظمى {hi}° والصغرى {lo}°{rain_txt}."
        cur = j.get("current") or {}
        now = cur.get("temperature_2m")
        feels = cur.get("apparent_temperature")
        now_txt = f"هلق {round(now)}°" + (f" (حاسّة {round(feels)}°)" if feels is not None else "") if now is not None else ""
        head = f"{name} هلق: {now_txt}، {_desc(cur.get('weather_code', code))}. " if now_txt else ""
        return f"{head}{when}: {_desc(code)}، العظمى {hi}° والصغرى {lo}°{rain_txt}."


class WeatherSkill:
    """Deterministic claim: weather questions get real numbers, never a model guess."""

    def __init__(self, weather: Weather | None = None):
        self.weather = weather or Weather()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.weather.answer(work)
