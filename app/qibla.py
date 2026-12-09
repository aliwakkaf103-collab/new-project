"""Real Qibla direction, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Aladhan's qibla
endpoint is free and keyless (same host the prayer and Hijri skills use). «وين القبلة» answers with the REAL
bearing from Damascus in degrees from true north plus a plain compass hint; the model never invents a direction.
A failed fetch gets an honest line. «قبل ساعة» (an hour ago) is not a Qibla question and passes through."""
from __future__ import annotations

import logging
import re

import httpx

log = logging.getLogger("qibla")

ASK = re.compile(r"^[\s\S]*?(القبلة|الكعبة|اتجاه\s+الصلاة|وين\s+أصلي|وين\s+اصلي)")
API = "https://api.aladhan.com/v1/qibla/{lat:.4f}/{lon:.4f}"
HOME = (33.5138, 36.2765)  # Damascus

_SECTORS = [("شمال", 337.5), ("شمال غربي", 292.5), ("غرب", 247.5), ("جنوب غربي", 202.5),
            ("جنوب", 157.5), ("جنوب شرقي", 112.5), ("شرق", 67.5), ("شمال شرقي", 22.5), ("شمال", -1)]

_FAIL = "خدمة اتجاه القبلة ما جاوبت هلق، جرّب بعد شوي وبجيبك الاتجاه الحقيقي."


def _sector(deg: float) -> str:
    for name, low in _SECTORS:
        if deg >= low:
            return name
    return "شمال"


class Qibla:
    """One qibla fetch, formatted in Syrian Arabic. The httpx client is injectable for tests."""

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def answer(self, text: str) -> str:
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                j = (await c.get(API.format(lat=HOME[0], lon=HOME[1]))).raise_for_status().json()
            deg = float(j["data"]["direction"])
        except Exception as e:
            log.warning("qibla fetch failed: %s", type(e).__name__)
            return _FAIL
        return (f"القبلة من دمشق: {deg:.0f} درجة عن الشمال الحقيقي، يعني باتجاه {_sector(deg)} تقريبا. "
                "وجّه البوصلة من الشمال الحقيقي مو الشمال المغناطيسي ليكون الاتجاه أدق.")


class QiblaSkill:
    """Deterministic claim: Qibla questions get the real bearing, never a model guess."""

    def __init__(self, qibla: Qibla | None = None):
        self.qibla = qibla or Qibla()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.qibla.answer(work)
