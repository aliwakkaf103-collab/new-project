"""Gold and currency prices from live sources. Answers are built from numbers, never from model memory.

Gold: three spot feeds (gold-api.com, Swissquote, currency-api) cross-checked; an outlier is dropped and said so.
Currency: open.er-api.com (has SYP, official rate) cross-checked with Frankfurter where it covers the pair.
The Syrian parallel (street) market is NOT covered: no reliable open feed, said in every SYP answer.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("gold")
OZ_G = 31.1034768
TZ = ZoneInfo("Asia/Damascus")

GOLD_RE = re.compile(r"(ذهب|الذهب|غرام\s*ذهب|عيار|gold|XAU)", re.I)
FX_RE = re.compile(r"(سعر\s*(ال)?(دولار|يورو|ليرة|تركي|صرف)|(دولار|يورو|الليرة)\s*(اليوم|كم|شو|بكم)|"
                   r"(كم|شو|بكم)\s*(ال)?(دولار|يورو)|exchange\s*rate|usd|eur\s+to|dollar\s+rate)", re.I)
CODES = {"دولار": "USD", "usd": "USD", "يورو": "EUR", "eur": "EUR", "تركي": "TRY", "ليرة تركية": "TRY",
         "جنيه": "GBP", "استرليني": "GBP", "ريال": "SAR", "درهم": "AED", "دينار": "JOD"}


@dataclass
class Quote:
    source: str
    price: float
    at: str


async def _gold_api(c: httpx.AsyncClient) -> Quote:
    j = (await c.get("https://api.gold-api.com/price/XAU")).raise_for_status().json()
    return Quote("gold-api.com", float(j["price"]), j.get("updatedAt", ""))


async def _swissquote(c: httpx.AsyncClient) -> Quote:
    j = (await c.get("https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD")
         ).raise_for_status().json()
    p = j[0]["spreadProfilePrices"][0]
    return Quote("Swissquote", (float(p["bid"]) + float(p["ask"])) / 2, datetime.now(timezone.utc).isoformat())


async def _fawaz(c: httpx.AsyncClient) -> Quote:
    """Third spot source: fawazahmed0 currency-api (free, keyless, CDN-hosted JSON). xau.usd is already USD per 1 XAU.
    stooq was tried first and returned 404 live, so it was replaced."""
    last: Exception | None = None
    for url in ("https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/xau.json",
                "https://latest.currency-api.pages.dev/v1/currencies/xau.json"):
        try:
            j = (await c.get(url)).raise_for_status().json()
            rate = float(j["xau"]["usd"])
            if rate <= 0:
                raise ValueError("bad rate")
            return Quote("currency-api (fawazahmed0)", rate, str(j.get("date", "")))
        except Exception as e:  # try the mirror, then report honestly
            last = e
    raise last or RuntimeError("no mirror")


async def gold_quotes(c: httpx.AsyncClient) -> tuple[list[Quote], list[str]]:
    qs, notes = [], []
    for fn in (_gold_api, _swissquote, _fawaz):
        try:
            qs.append(await fn(c))
        except Exception as e:
            label = {"_gold_api": "gold-api.com", "_swissquote": "Swissquote", "_fawaz": "currency-api"}.get(fn.__name__, fn.__name__)
            notes.append(f"مصدر {label} ما رد هلق ({type(e).__name__})، حسبت من الباقي")
    return qs, notes


def pick_price(qs: list[Quote], tol: float = 0.01) -> tuple[float | None, list[str]]:
    """Cross-check the feeds. With 3+, a quote more than tol from the median is dropped as an outlier
    (and said so); the rest are averaged. With 2, a spread over tol is reported and averaged anyway."""
    if not qs:
        return None, []
    if len(qs) == 1:
        return qs[0].price, ["مصدر واحد فقط، ما قدرت أقارن"]
    prices = sorted(q.price for q in qs)
    med = prices[len(prices) // 2] if len(prices) % 2 else (prices[len(prices) // 2 - 1] + prices[len(prices) // 2]) / 2
    keep, dropped = [], []
    for q in qs:
        (dropped if abs(q.price - med) / med > tol else keep).append(q)
    if dropped and keep:
        names = "، ".join(q.source for q in dropped)
        note = [f"مصدر طالع برا المقارنة ({names}: {dropped[0].price:.2f} مقابل وسيط {med:.2f})، انحذف وانأخد متوسط الباقي"]
        return sum(q.price for q in keep) / len(keep), note
    a, b = prices[0], prices[-1]
    if abs(a - b) / max(a, b) > tol:
        return sum(prices) / len(prices), [f"المصادر مختلفة أكتر من {tol*100:.0f}% ({a:.2f} مقابل {b:.2f})، أخدت المتوسط"]
    return sum(prices) / len(prices), []


async def fx_rate(c: httpx.AsyncClient, base: str, quote: str) -> tuple[float, list[str], list[str]]:
    srcs, notes = [], []
    j = (await c.get(f"https://open.er-api.com/v6/latest/{base}")).raise_for_status().json()
    r1 = j["rates"].get(quote)
    if r1 is None:
        raise ValueError("pair not covered")
    srcs.append("open.er-api.com")
    price = float(r1)
    if quote != "SYP" and base != "SYP":
        try:
            f = (await c.get(f"https://api.frankfurter.dev/v1/latest?base={base}&symbols={quote}")
                 ).raise_for_status().json()
            r2 = float(f["rates"][quote])
            srcs.append("Frankfurter")
            if abs(r1 - r2) / max(r1, r2) > 0.02:
                notes.append(f"فرق بين المصدرين ({r1:.4f} مقابل {r2:.4f})")
            price = (price + r2) / 2
        except Exception:
            notes.append("المصدر الثاني ما رد، الرقم من مصدر واحد")
    else:
        notes.append("الليرة السورية: هاد السعر الرسمي، سعر السوق الموازي ما عندي مصدر موثوق له")
    return price, srcs, notes


def now_local() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def format_gold(qs: list[Quote], extra_notes: list[str], syp: float | None) -> str:
    price, notes = pick_price(qs)
    if price is None:
        return "ما قدرت أجيب سعر الذهب هلق من أي مصدر، بحاول كمان شوي."
    g24 = price / OZ_G
    lines = [f"سعر الذهب العالمي هلق (بتوقيت دمشق {now_local()}):",
             f"- الأونصة: {price:,.2f} دولار",
             f"- غرام عيار 24: {g24:,.2f} دولار | عيار 21: {g24*21/24:,.2f} | عيار 18: {g24*18/24:,.2f}"]
    if syp:
        lines.append(f"- غرام عيار 21 بالليرة (على السعر الرسمي {syp:,.2f} للدولار): {g24*21/24*syp:,.0f}")
    lines.append("المصادر: " + "، ".join(f"{q.source}" for q in qs))
    for n in [*notes, *extra_notes]:
        lines.append(f"ملاحظة: {n}")
    if syp:
        lines.append("ملاحظة: سعر الغرام بالليرة محسوب على السعر الرسمي، والسوق المحلي ممكن يختلف (مع مصاغة ومصنعية).")
    return "\n".join(lines)


def parse_pair(text: str) -> tuple[str, str]:
    t = text.lower()
    base = "USD"
    for k, v in CODES.items():
        if k in t:
            base = v
            break
    quote = "SYP"
    if base == "SYP":
        base = "USD"
    elif re.search(r"(مقابل|الى|إلى|to)\s*(ال)?(يورو|eur)", t):
        quote = "EUR"
    elif re.search(r"(بالتركي|التركي|التركية|try)", t):
        quote = "TRY"
    if base == "USD" and quote == "USD":
        quote = "SYP"
    return base, quote


class GoldSkill:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client

    def matches(self, text: str) -> bool:
        return bool(GOLD_RE.search(text) or FX_RE.search(text))

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not self.matches(text):
            return None
        c = self.client or httpx.AsyncClient(timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        try:
            if GOLD_RE.search(text):
                qs, notes = await gold_quotes(c)
                syp = None
                try:
                    syp, _, _ = await fx_rate(c, "USD", "SYP")
                except Exception:
                    notes.append("ما جبت سعر الليرة هلق")
                return format_gold(qs, notes, syp)
            base, quote = parse_pair(text)
            try:
                p, srcs, notes = await fx_rate(c, base, quote)
            except Exception:
                return "هالزوج من العملات ما عندي له مصدر موثوق هلق."
            lines = [f"1 {base} = {p:,.4f} {quote} (بتوقيت دمشق {now_local()})", "المصادر: " + "، ".join(srcs)]
            lines += [f"ملاحظة: {n}" for n in notes]
            return "\n".join(lines)
        finally:
            if self.client is None:
                await c.aclose()
