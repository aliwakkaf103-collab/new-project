"""Real Hijri date, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Aladhan's gToH endpoint
is free and keyless (same host the prayer skill uses). «التاريخ الهجري» / «شو التاريخ اليوم» answer with the REAL
Hijri and Gregorian dates for Damascus; the Gregorian half comes from the clock, the model never invents a date.
A failed fetch still answers the Gregorian half and says the Hijri service did not answer. Arabizi «shu tareekh» works via the matching
variants (t -> ت/ط)."""
from __future__ import annotations

import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("hijri")

ASK = re.compile(r"^[\s\S]*?(هجري|تاريخ\s+اليوم|شو\s+التاريخ|قديش\s+التاريخ|شو\s+تاريخ|اليوم\s+قديش|شو\s+اليوم|أي\s+يوم\s+اليوم|اي\s+يوم\s+اليوم)")
API = "https://api.aladhan.com/v1/gToH/{d}"
TZ = ZoneInfo("Asia/Damascus")

DAYS_AR = {"Monday": "الاثنين", "Tuesday": "الثلاثاء", "Wednesday": "الأربعاء", "Thursday": "الخميس",
           "Friday": "الجمعة", "Saturday": "السبت", "Sunday": "الأحد"}


class Hijri:
    """One gToH fetch, formatted in Syrian Arabic. The httpx client and clock are injectable for tests."""

    def __init__(self, client: httpx.AsyncClient | None = None, now=None):
        self._client = client
        self._now = now or (lambda: datetime.now(TZ))

    async def answer(self, text: str) -> str:
        now = self._now()
        day = DAYS_AR[now.strftime("%A")]
        greg = f"{day} {now.day}/{now.month}/{now.year}"
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                j = (await c.get(API.format(d=now.strftime("%d-%m-%Y")))).raise_for_status().json()
            h = j["data"]["hijri"]
            hijri = f"{int(h['day'])} {h['month']['ar']} {h['year']} هجري"
        except Exception as e:
            log.warning("hijri fetch failed: %s", type(e).__name__)
            return f"اليوم {greg} ميلادي. خدمة التقويم الهجري ما جاوبت هلق، جرّب بعد شوي وبجيبك الهجري الحقيقي."
        return f"اليوم {greg} ميلادي، الموافق {hijri}."


class HijriSkill:
    """Deterministic claim: date questions get the real date, never a model guess."""

    def __init__(self, hijri: Hijri | None = None):
        self.hijri = hijri or Hijri()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.hijri.answer(work)
