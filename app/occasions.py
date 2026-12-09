"""Islamic occasion for today or tomorrow, real and keyless, from the same Aladhan gToH feed the hijri
module uses (its payload carries the holidays list). «شو المناسبة اليوم» answers with the occasion when the
feed records one, and says plainly when it does not. The model never invents an occasion. A failed fetch says so
honestly. Damascus clock, like the prayer and hijri modules."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("occasions")

ASK = re.compile(r"^[\s\S]*?(مناسبة|مناسبات)")
TOMORROW = re.compile(r"بكرا|بكرة|غدا")
API = "https://api.aladhan.com/v1/gToH/{d}"
TZ = ZoneInfo("Asia/Damascus")

_FAIL = "خدمة التقويم الهجري ما جاوبت هلق، جرّب بعد شوي وبجيبك المناسبة الحقيقية."


class Occasions:
    def __init__(self, client: httpx.AsyncClient | None = None, now=None):
        self._client = client
        self._now = now or (lambda: datetime.now(TZ))

    async def _day(self, day) -> tuple[str, list] | None:
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                j = (await c.get(API.format(d=day.strftime("%d-%m-%Y")))).raise_for_status().json()
            h = j["data"]["hijri"]
            return f"{int(h['day'])} {h['month']['ar']} {h['year']} هجري", list(h.get("holidays") or [])
        except Exception as e:
            log.warning("occasions fetch failed: %s", type(e).__name__)
            return None

    async def answer(self, text: str) -> str:
        now = self._now()
        day = now.date() + timedelta(days=1) if TOMORROW.search(text) else now.date()
        when = "بكرا" if TOMORROW.search(text) else "اليوم"
        got = await self._day(day)
        if got is None:
            return _FAIL
        hijri, holidays = got
        if holidays:
            names = " و".join(holidays[:3])
            return f"{when} {hijri}: {names}. الله يعيده عليك بخير."
        return f"{when} {hijri}: ما في مناسبة إسلامية مسجلة بهاليوم."


class OccasionsSkill:
    def __init__(self, occasions: Occasions | None = None):
        self.occasions = occasions or Occasions()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.occasions.answer(work)
