"""Real encyclopedia lookups, no key, no user step (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Wikipedia is
free and keyless. «معلومات عن X» / «من هو X» / «شو يعني X» answer with the REAL first paragraph of the Arabic
Wikipedia article (English as fallback when Arabic has no article); the model never invents the fact. A failed
fetch gets an honest line. Arabizi «ma3lomat 3an» works via the matching variants (3 -> ع, o -> و)."""
from __future__ import annotations

import logging
import re

import httpx

log = logging.getLogger("wiki")

ASK = re.compile(r"^[\s\S]*?(معلومات\s+عن|شو\s+يعني|من\s+هو\b|من\s+هي\b|عرفني\s+على|عرفني\s+ع|احكيلي\s+عن|احكي\s+لي\s+عن|حدثني\s+عن|لخصلي|لخص\s+لي|ويكيبيديا)")
TOPIC = re.compile(r"(?:معلومات\s+عن|شو\s+يعني|من\s+هو\b|من\s+هي\b|عرفني\s+على|عرفني\s+ع|احكيلي\s+عن|احكي\s+لي\s+عن|حدثني\s+عن|لخصلي|لخص\s+لي|ويكيبيديا\s+عن|ويكيبيديا)\s+(.+?)\s*[؟?.!]*$")
_SELF = re.compile(r"صانعك|خالقك|منشئك|مبرمجك|كورونا|البوت|انت\b|إنت\b|حالك|اسمك")

API = "https://{lang}.wikipedia.org/w/api.php"
UA = "KoronaBot/4.42 (https://github.com/aliwakkaf103-collab/new-project)"  # Wikimedia 403s the default httpx UA; a descriptive UA is required


def default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10.0, headers={"User-Agent": UA})
_PARAMS = {"action": "query", "format": "json", "prop": "extracts", "exintro": "1", "explaintext": "1",
           "exchars": "700", "redirects": "1", "generator": "search", "gsrlimit": "1", "gsrnamespace": "0"}

_FAIL = "ويكيبيديا ما جاوبت هلق، جرّب بعد شوي وبجيبك المعلومة الحقيقية."


def _cut(text: str, cap: int = 550) -> str:
    text = " ".join(text.split())
    if len(text) <= cap:
        return text
    cut = text[:cap]
    end = max(cut.rfind(". "), cut.rfind("۔ "), cut.rfind("! "), cut.rfind("؟ "))
    return cut[: end + 1] if end > cap // 2 else cut.rstrip() + "…"


class Wiki:
    """One Wikipedia lookup, summarized in Syrian Arabic framing. The httpx client is injectable for tests."""

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def answer(self, text: str) -> str:
        m = TOPIC.search(text)
        topic = m.group(1).strip() if m else ""
        if not topic or len(topic) > 60:
            return "قلي شو الموضوع بالضبط وبجيبك ملخصه من ويكيبيديا، مثلا «معلومات عن دمشق»."
        try:
            async with (self._client or default_client()) as c:
                hit = await self._fetch(c, "ar", topic)
                lang = "العربية"
                if hit is None:
                    hit = await self._fetch(c, "en", topic)
                    lang = "الإنجليزية"
        except Exception as e:
            log.warning("wiki fetch failed: %s", type(e).__name__)
            return _FAIL
        if hit is None:
            return f"ما لقيت مقالا عن «{topic}» بويكيبيديا العربية ولا الإنجليزية. جرّب صياغة تانية للاسم."
        title, extract = hit
        return f"{title} (ويكيبيديا {lang}): {_cut(extract)}"

    @staticmethod
    async def _fetch(c: httpx.AsyncClient, lang: str, topic: str) -> tuple[str, str] | None:
        p = dict(_PARAMS, gsrsearch=topic)
        j = (await c.get(API.format(lang=lang), params=p)).raise_for_status().json()
        pages = (j.get("query") or {}).get("pages") or {}
        for page in pages.values():
            extract = (page.get("extract") or "").strip()
            if extract and "missing" not in page:
                return page.get("title", topic), extract
        return None


class WikiSkill:
    """Deterministic claim: encyclopedia questions get a real Wikipedia extract, never a model guess."""

    def __init__(self, wiki: Wiki | None = None):
        self.wiki = wiki or Wiki()

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if _SELF.search(work):
            return None  # questions about the bot itself belong to BotNameSkill/smalltalk
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return await self.wiki.answer(work)
