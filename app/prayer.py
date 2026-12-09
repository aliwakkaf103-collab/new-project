"""Prayer times, real and keyless (Aladhan API), for Damascus by default. «مواقيت الصلاة» lists today,
«متى أذان المغرب» answers one, and «قديش ضل عالأذان» gives the remaining time. Deterministic claim: the model
never invents a time. A failed fetch says so honestly. Method 5 (Egyptian Authority) is the closest standard
calculation for Syria; the API is free without a key."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("prayer")
TZ = ZoneInfo("Asia/Damascus")

ASK = re.compile(r"^[\s\S]*?(مواقيت|أوقات\s+الصلاة|اوقات\s+الصلاة|أذان|اذان|قديش\s+ضل)")
WHICH = re.compile(r"(الفجر|الشروق|الظهر|العصر|المغرب|العشاء)")
TOMORROW = re.compile(r"بكرا|بكرة|غدا")
NAMES = [("Fajr", "الفجر"), ("Sunrise", "الشروق"), ("Dhuhr", "الظهر"), ("Asr", "العصر"), ("Maghrib", "المغرب"), ("Isha", "العشاء")]
AR2KEY = {ar: k for k, ar in NAMES}
API = "https://api.aladhan.com/v1/timings/{d:%d-%m-%Y}"
HOME = (33.5138, 36.2765)  # Damascus

_FAIL = "خدمة المواقيت ما جاوبت هلق، جرّب بعد شوي وبجيبك الأوقات الحقيقية."


def _hm(s: str) -> tuple[int, int]:
    h, m = s.strip().split(":")[:2]
    return int(h), int(m)


def _fmt(h: int, m: int) -> str:
    part = "صباحا" if h < 12 else "مساء"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {part}"


def _dur(mins: int) -> str:
    h, m = divmod(mins, 60)
    if h and m:
        return f"ساعة و{m} دقيقة" if h == 1 else f"{h} ساعات و{m} دقيقة"
    if h:
        return "ساعة" if h == 1 else ("ساعتين" if h == 2 else f"{h} ساعات")
    return "دقيقة" if m == 1 else f"{m} دقيقة"


class Prayer:
    def __init__(self, client: httpx.AsyncClient | None = None, now=None):
        self._client = client
        self._now = now or (lambda: datetime.now(TZ))

    async def _timings(self, day) -> dict | None:
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                j = (await c.get(API.format(d=day), params={
                    "latitude": HOME[0], "longitude": HOME[1], "method": 5})).raise_for_status().json()
            return j["data"]["timings"]
        except Exception as e:
            log.warning("prayer fetch failed: %s", type(e).__name__)
            return None

    async def answer(self, text: str) -> str:
        now = self._now()
        day = now.date() + timedelta(days=1) if TOMORROW.search(text) else now.date()
        t = await self._timings(day)
        if not t:
            return _FAIL
        times = {ar: _hm(t[k]) for k, ar in NAMES if k in t}
        when = "بكرا" if TOMORROW.search(text) else "اليوم"
        m = WHICH.search(text)
        if m:
            ar = m.group(1)
            if ar not in times:
                return _FAIL
            h, mm = times[ar]
            line = f"أذان {ar} {when} بدمشق: {_fmt(h, mm)}"
            if when == "اليوم":
                mins = (h * 60 + mm) - (now.hour * 60 + now.minute)
                if 0 < mins <= 720:
                    line += f" (ضل {_dur(mins)})"
                elif mins == 0:
                    line += " (هلق)"
            return line + "."
        listing = "، ".join(f"{ar} {_fmt(*hm)}" for ar, hm in times.items())
        return f"مواقيت الصلاة {when} بدمشق: {listing}."


class PrayerSkill:
    def __init__(self, prayer: Prayer | None = None):
        self.prayer = prayer or Prayer()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.prayer.answer(work)
