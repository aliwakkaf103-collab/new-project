"""A real Quran verse, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Alquran Cloud is
free and keyless. «آية اليوم» answers with a REAL verse (Asad recitation text) picked deterministically from the
date (same verse all day) with its sura name and number; the model never recites from memory. A failed fetch gets
an honest line. General Quran questions («كيف أحفظ القرآن») are not claimed and go to the model."""
from __future__ import annotations

import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("quran")

ASK = re.compile(r"^[\s\S]*?(آية\s+اليوم|آية\s+من\s+القرآن|اية\s+من\s+القران|اقرأ\s+علي\s+آية|اقرا\s+علي\s+اية|آية\s+قرآنية|آية\s+تريحني|ورد\s+اليوم)")
API = "https://api.alquran.cloud/v1/ayah/{n}/ar.asad"
TZ = ZoneInfo("Asia/Damascus")
TOTAL_AYAT = 6236

_FAIL = "خدمة الآيات ما جاوبت هلق، جرّب بعد شوي وبجيبلك الآية الحقيقية."


class Quran:
    """One verse fetch, deterministic per day. The httpx client and clock are injectable for tests."""

    def __init__(self, client: httpx.AsyncClient | None = None, now=None):
        self._client = client
        self._now = now or (lambda: datetime.now(TZ))

    async def answer(self, text: str) -> str:
        n = self._now().toordinal() % TOTAL_AYAT + 1
        try:
            async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
                j = (await c.get(API.format(n=n))).raise_for_status().json()
            d = j["data"]
            verse, sura, num = d["text"].strip(), d["surah"]["name"], d["numberInSurah"]
        except Exception as e:
            log.warning("quran fetch failed: %s", type(e).__name__)
            return _FAIL
        return f"﴿{verse}﴾\n{sura}، الآية {num}."


class QuranSkill:
    """Deterministic claim: verse requests get a real verse, never a model recitation."""

    def __init__(self, quran: Quran | None = None):
        self.quran = quran or Quran()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.quran.answer(work)
