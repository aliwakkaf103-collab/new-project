"""Sunrise and sunset for Damascus, real and keyless, from the same Aladhan timings feed the prayer
module uses. «متى الشروق» answers one, «متى بتغيب الشمس» the other, and «شروق وغروب اليوم» both. Deterministic
claim: the model never invents a time. A failed fetch says so honestly. «أذان الشروق» stays with PrayerSkill,
which is registered first."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("sun")
TZ = ZoneInfo("Asia/Damascus")

ASK = re.compile(r"^[\s\S]*?(شروق|غروب|بتشرق|بتغيب|تشرق\s+الشمس|تغيب\s+الشمس)")
RISE = re.compile(r"شروق|بتشرق|تشرق")
SET = re.compile(r"غروب|بتغيب|تغيب")
TOMORROW = re.compile(r"بكرا|بكرة|غدا")
API = "https://api.aladhan.com/v1/timings/{d:%d-%m-%Y}"
HOME = (33.5138, 36.2765)  # Damascus

_FAIL = "خدمة المواقيت ما جاوبت هلق، جرّب بعد شوي وبجيبك أوقات الشمس الحقيقية."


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


class Sun:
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
            log.warning("sun fetch failed: %s", type(e).__name__)
            return None

    def _line(self, label: str, verb: str, h: int, m: int, when: str, now) -> str:
        line = f"{label} {when} بدمشق: {_fmt(h, m)}"
        if when == "اليوم":
            mins = (h * 60 + m) - (now.hour * 60 + now.minute)
            if 0 < mins <= 900:
                line += f" (ضل {_dur(mins)})"
            elif mins == 0:
                line += " (هلق)"
        return line

    async def answer(self, text: str) -> str:
        now = self._now()
        day = now.date() + timedelta(days=1) if TOMORROW.search(text) else now.date()
        t = await self._timings(day)
        if not t or "Sunrise" not in t or "Sunset" not in t:
            return _FAIL
        when = "بكرا" if TOMORROW.search(text) else "اليوم"
        rise = _hm(t["Sunrise"])
        set_ = _hm(t["Sunset"])
        want_rise = bool(RISE.search(text))
        want_set = bool(SET.search(text))
        if want_rise and not want_set:
            return self._line("الشروق", "بتشرق", *rise, when, now) + "."
        if want_set and not want_rise:
            return self._line("الغروب", "بتغيب", *set_, when, now) + "."
        return f"الشمس {when} بدمشق: الشروق {_fmt(*rise)} والغروب {_fmt(*set_)}."


class SunSkill:
    def __init__(self, sun: Sun | None = None):
        self.sun = sun or Sun()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.sun.answer(work)
