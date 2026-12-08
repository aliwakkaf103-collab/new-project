"""Web search with sources. No recent claim without a real link: the answer is built ONLY from fetched
page text, and the links are appended by code, not by the model."""
from __future__ import annotations

import asyncio
import logging
import re

import httpx

log = logging.getLogger("search")

SEARCH_RE = re.compile(r"(ابحث|دور|فتش|دورلي|بحث\s*عن|اخر\s*اخبار|آخر\s*أخبار|اخبار|أخبار|شو\s*صار|"
                       r"search|look\s*up|latest|news)", re.I)

PROMPT = ("جاوب بالعربية (لهجة سورية بسيطة) على سؤال علي اعتماداً فقط على المقتطفات التالية. "
          "إذا المقتطفات ما بتكفي قل هيك بصراحة. ممنوع تضيف معلومة مو موجودة فيها. "
          "اذكر رقم المصدر [1] [2] بجانب كل معلومة. اختصر.")


FALLBACK = ("جاوب علي بالعربية (لهجة سورية بسيطة) من معرفتك العامة على طلبه. ابدأ بجملة قصيرة تقول إنك ما قدرت توصل لمصادر حية هلق "
            "فالجواب من معلوماتك وممكن ما يكون محدّث، وبعدها أعطه الخلاصة المفيدة مباشرة. لا تخترع أرقاما أو أخبارا حديثة؛ "
            "إذا السؤال عن شي حديث جدا قل بصراحة إنك مو متأكد واقترح كيف يتحقق.")


def _ddg(query: str, n: int) -> list[dict]:
    from ddgs import DDGS
    for be in ("bing", "yahoo", "brave", "auto"):
        try:
            r = DDGS().text(query, max_results=n, backend=be)
            if r:
                return r
        except Exception as e:
            log.warning("ddgs %s failed: %s", be, type(e).__name__)
    return []


def _extract(html: str) -> str:
    import trafilatura
    return (trafilatura.extract(html, include_comments=False) or "")[:2500]


def clean_query(text: str) -> str:
    return re.sub(r"^(ابحث|دور|فتش|دورلي)\s*(لي|عن|على)?\s*", "", text.strip()).strip() or text


class SearchSkill:
    def __init__(self, router, client: httpx.AsyncClient | None = None, search_fn=None, n: int = 4):
        self.router, self.client, self.n = router, client, n
        self.search_fn = search_fn or _ddg

    def matches(self, text: str) -> bool:
        return bool(SEARCH_RE.search(text)) and not re.search(r"حلقة\s*(?:ال)?بحث|ورقة\s*بحث|بحث\s*(?:علمي|مدرسي|جامعي)", text)

    async def find(self, q: str) -> list[dict]:
        """ONE search call (a second one right after often comes back empty from rate limits); retried once after a pause."""
        for attempt in range(2):
            hits = [h for h in await asyncio.to_thread(self.search_fn, q, self.n) if str(h.get("href", "")).startswith("http")]
            if hits:
                return hits
            await asyncio.sleep(0 if attempt else 1.0)
        return []

    async def read(self, hits: list[dict]) -> list[tuple[str, str, str]]:
        """Read the pages, falling back to the search snippet per page: [(title, url, text)]."""
        c = self.client or httpx.AsyncClient(timeout=12, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        try:
            async def grab(h):
                try:
                    r = await c.get(h["href"])
                    body = await asyncio.to_thread(_extract, r.text) if r.status_code == 200 else ""
                except Exception:
                    body = ""
                return body or h.get("body", "") or h.get("title", "")
            bodies = await asyncio.gather(*(grab(h) for h in hits))
        finally:
            if self.client is None:
                await c.aclose()
        return [(h.get("title", h["href"]), h["href"], b) for h, b in zip(hits, bodies) if b]

    async def gather(self, q: str) -> list[tuple[str, str, str]]:
        hits = await self.find(q)
        return await self.read(hits) if hits else []

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        """Explicit "ابحث عن ..." requests. Always answers: from the pages, else the snippets, else (clearly labelled) general knowledge."""
        if not self.matches(text):
            return None
        q = clean_query(text)
        srcs = await self.gather(q)
        if not srcs:
            try:
                res = await self.router.complete([{"role": "system", "content": FALLBACK},
                                                  {"role": "user", "content": q}], kind="deep")
                return res.text.strip()
            except Exception:
                return "حاولت أدور بس ما طلعلي نتائج هلق، جرب صياغة تانية أو بعيد المحاولة بعد شوي."
        ctx = "\n\n".join(f"[{i}] {t}\n{b}" for i, (t, _, b) in enumerate(srcs, 1))
        try:
            res = await self.router.complete([{"role": "system", "content": PROMPT},
                                              {"role": "user", "content": f"السؤال: {q}\n\nالمقتطفات:\n{ctx}"}],
                                             kind="deep")
            ans = res.text.strip()
        except Exception:
            ans = "ما قدرت ألخص هلق، هي المصادر اللي لقيتها:"
        return f"{ans}\n\nالمصادر:\n{links_text(srcs)}"


def links_text(srcs) -> str:
    return "\n".join(f"[{i}] {t[:70]} - {u}" for i, (t, u, _) in enumerate(srcs, 1))
