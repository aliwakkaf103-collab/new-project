"""Real exchange rates, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). open.er-api.com is
free and keyless. «سعر الدولار» / «قديش اليورو» answer with REAL numbers against the Syrian pound and friends; the
model never invents a rate. A failed fetch gets an honest line. The answer says plainly these are international
rates, since street rates differ. Arabizi «se3r el dolar» works via the matching variants (3 -> ع)."""
from __future__ import annotations

import logging
import re
import time

import httpx

log = logging.getLogger("rates")

ASK = re.compile(r"^[\s\S]*?(سعر\s+صرف|سعر\s+ال|أسعار\s+الصرف|اسعار\s+الصرف|قديش\s+(الدولار|اليورو)|كم\s+سعر|الدولار\s+(قديش|بكم)|اللير[ةه]\s+(قديش|بكم))")
API = "https://open.er-api.com/v6/latest/USD"

CURRENCIES = {
    "دولار": ("USD", "الدولار الأميركي"),
    "يورو": ("EUR", "اليورو"),
    "تركي": ("TRY", "الليرة التركية"),
    "سعودي": ("SAR", "الريال السعودي"),
    "أردني": ("JOD", "الدينار الأردني"),
    "اردني": ("JOD", "الدينار الأردني"),
    "مصري": ("EGP", "الجنيه المصري"),
    "إماراتي": ("AED", "الدرهم الإماراتي"),
    "اماراتي": ("AED", "الدرهم الإماراتي"),
    "كويتي": ("KWD", "الدينار الكويتي"),
}
HOME = ("SYP", "الليرة السورية")

_FAIL = "خدمة أسعار الصرف ما جاوبت هلق، جرّب بعد شوي وبجيبك الأرقام الحقيقية."
_NOTE = "(سعر الصرف العالمي، مو بالضرورة سعر السوق المحلية)"


def _fmt(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".") if x < 1000 else f"{x:,.0f}"


class Rates:
    """One rates fetch (cached 6h per process), formatted in Syrian Arabic. The httpx client is injectable."""

    def __init__(self, client: httpx.AsyncClient | None = None, now=time.monotonic):
        self._client, self._now = client, now
        self._cache: tuple[float, dict] | None = None

    async def answer(self, text: str) -> str:
        try:
            rates = await self._rates()
        except Exception as e:
            log.warning("rates fetch failed: %s", type(e).__name__)
            return _FAIL
        if not rates or "SYP" not in rates:
            return _FAIL
        want = [v for k, v in CURRENCIES.items() if k in text]
        if not want:
            want = [CURRENCIES["دولار"], CURRENCIES["يورو"]]
        seen, lines = set(), []
        for code, label in want:
            if code in seen:
                continue
            seen.add(code)
            r = rates.get(code)
            if r is None:
                continue
            per_unit = rates["SYP"] / r  # SYP per 1 unit of the currency (base is USD)
            lines.append(f"{label}: {_fmt(per_unit)} ليرة سورية")
        if not lines:
            return _FAIL
        return "أسعار الصرف اليوم " + _NOTE + ":\n" + "\n".join(lines)

    async def _rates(self) -> dict:
        if self._cache and self._now() - self._cache[0] < 6 * 3600:
            return self._cache[1]
        async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
            j = (await c.get(API)).raise_for_status().json()
        rates = j.get("rates") or {}
        self._cache = (self._now(), rates)
        return rates


class RatesSkill:
    """Deterministic claim: rate questions get real numbers, never a model guess."""

    def __init__(self, rates: Rates | None = None):
        self.rates = rates or Rates()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.rates.answer(work)
