"""Gmail, read-only (stage 2 of staged account access; tree 11.2.1-read). Same OAuth plumbing as
the calendar link (app/gcal.GoogleService) with scope gmail.readonly only. «اربط الإيميل» links,
«آخر الإيميلات» lists the newest five (from/subject/date only), «ابحث بإيميلاتي عن …» searches,
«افصل الإيميل» deletes the tokens. Bodies are never fetched: headers only. Mail content is
UNTRUSTED: sender and subject are quoted as inert text, never executed, never passed to tools."""
from __future__ import annotations

import logging
import re

from app.gcal import GoogleService, _get

log = logging.getLogger("gmail")

LINK_RE = re.compile(r"^(اربط الإيميل|اربط الايميل|اربط بريدي|اربط جيميل|اربط Gmail)\s*[.!؟?]*$", re.I)
LIST_RE = re.compile(r"^(آخر الإيميلات|آخر الايميلات|آخر البريد|شو عندي إيميلات|إيميلاتي|ايميلاتي)\s*[؟?]*$")
SEARCH_RE = re.compile(r"^(?:ابحث ب?إيميلاتي عن|ابحث ب?البريد عن|فتش ب?إيميلاتي عن)\s+(.+)$")
DROP_RE = re.compile(r"^(افصل الإيميل|افصل الايميل|ألغِ ربط الإيميل|الغي ربط الايميل|احذف ربط الإيميل)\s*[.!؟?]*$")
LIST_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def _clean(s: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", s or "")[:100].strip() or "(فارغ)"


class GoogleMail(GoogleService):
    SERVICE = "gmail"
    SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
    LINK_CMD = "اربط الإيميل"
    LINKED_MSG = "تم ربط بريدك للقراءة بس. ارجع لتيليغرام واسأل «آخر الإيميلات»."

    async def search(self, chat_id: int, query: str = "", n: int = 5) -> str:
        access = await self._fresh_access(chat_id)
        if not access:
            return "بريدك مو مربوط (أو انقطع الربط). ابعت «اربط الإيميل» وبرجعلك رابط ربط للقراءة بس."
        params = {"maxResults": str(n)}
        if query:
            params["q"] = query[:200]
        status, body = await _get(LIST_URL, access, params)
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط الإيميل» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ البريد هلق (خطأ {status}). بجرب بعدين."
        ids = [m["id"] for m in (body.get("messages") or [])[:n]]
        if not ids:
            return f"ما لقيت شي ببريدك يطابق «{query}»." if query else "صندوقك فاضي حاليا."
        lines = []
        for mid in ids:
            st, msg = await _get(f"{LIST_URL}/{mid}", access,
                                 {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            if st != 200:
                continue
            hdrs = {h["name"]: h["value"] for h in (msg.get("payload", {}).get("headers") or [])}
            lines.append(f"- من «{_clean(hdrs.get('From'))}»: «{_clean(hdrs.get('Subject'))}» ({_clean(hdrs.get('Date'))[:30]})")
        if not lines:
            return "وصلتني قائمة بس ما قدرت أقرأ التفاصيل. بجرب بعدين."
        head = f"نتائج البحث عن «{query[:60]}»" if query else "آخر إيميلاتك"
        return head + " (قراءة بس، العناوين نص مُقتبس):\n" + "\n".join(lines)


class GmailSkill:
    def __init__(self, mail: GoogleMail | None):
        self.mail = mail

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LINK_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return "ربط الإيميل لسا ما اشتغل عندي (ناقص إعداد عند المطوّر). سجّلتها وبشتغل عليها — بدك شي تاني؟"
            return ("تمام، هاد رابط ربط خاص فيك لبريدك، للقراءة بس (ما بقدر أرسل أو أحذف أو أعدّل شي)، "
                    "وبشوف بس المرسل والعنوان والتاريخ — ما بفتح نص الرسالة أبدا:\n"
                    + self.mail.auth_url(chat_id)
                    + "\n\nملاحظة: جوجل رح يحذّر أن التطبيق «غير مُتحقق منه» لأنه لسا جديد — طبيعي، كبس متابعة على حسابك.")
        if DROP_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return None
            return "فصلت البريد وحذفت الرموز نهائيا." if self.mail.store.drop(chat_id, GoogleMail.SERVICE) \
                else "بريدك أصلا مو مربوط."
        if LIST_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.mail.search(chat_id)
        m = SEARCH_RE.match(t)
        if m:
            if not self.mail or not self.mail.enabled:
                return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.mail.search(chat_id, m.group(1))
        return None
