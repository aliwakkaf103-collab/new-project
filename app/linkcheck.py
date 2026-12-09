"""12.3.3: verify that a link really opens before it is handed to Ali (or as he asks: «تأكد إن الرابط يفتح <url>»).
Uses the SSRF-guarded probe (public hosts only, every redirect hop re-checked), plus the local phishing flags from linkguard.
Reports what it saw (status, where it ended up) and never claims more: a 200 means the server answered, not that the page is right."""
from __future__ import annotations

import asyncio
import re

from app import safefetch
from app.linkguard import extract_urls, local_flags

ASK = re.compile(r"^(?:هل\s+(?:هالرابط|الرابط|هاد الرابط)\s+(?:شغال|يفتح|بيفتح)|(?:تأكد|تاكد|افحص|شوف|جرب)\s+(?:لي\s+)?(?:إن|ان|اذا|إذا)?\s*(?:هالرابط|الرابط|هاد الرابط)(?:\s+(?:شغال|يفتح|بيفتح))?)\s*[:：]?\s*(https?://\S+)\s*[؟?]*$", re.I)


async def verify(url: str, probe=None) -> tuple[bool, str]:
    """-> (opens, one honest sentence in Syrian Arabic). probe(url)->(status, final_url) is injectable for tests."""
    probe = probe or safefetch.guarded_probe
    flags = local_flags(url)
    try:
        status, final = await asyncio.to_thread(probe, url)
    except safefetch.UnsafeUrl:
        return False, "ما فحصت الرابط: بيشاور على عنوان غير عام أو منفذ غير اعتيادي، وهيك روابط ما بفتحها لأسباب أمان."
    except Exception as e:  # noqa: BLE001
        return False, f"الرابط ما فتح هلق ({type(e).__name__}): الموقع ما ردّ أو الاسم غلط. جرب بعد شوي أو تأكد من الكتابة."
    moved = f" وانتهى عند {final}" if final.rstrip("/") != url.rstrip("/") else ""
    note = ("\nتنبيه: " + "، ".join(flags)) if flags else ""
    if 200 <= status < 300:
        return True, f"الرابط فتح (الرد {status}){moved}. هاد معناه إن السيرفر ردّ، مو بالضرورة إن الصفحة هي يلي بدك.{note}"
    if status in (401, 403, 429):
        return False, f"السيرفر ردّ {status}{moved}: بيحتاج تسجيل دخول أو بيمنع الفحص الآلي، يعني ما قدرت أتأكد إنو بيفتح عندك.{note}"
    return False, f"الرابط ما فتح (الرد {status}){moved}.{note}"


class LinkCheckSkill:
    async def try_handle(self, chat_id: int, text: str) -> str | None:
        m = ASK.match(text.strip())
        if not m:
            return None
        urls = extract_urls(m.group(1))
        if not urls:
            return None
        _ok, msg = await verify(urls[0])
        return msg
