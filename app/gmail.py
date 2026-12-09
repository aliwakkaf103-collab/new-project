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
# Send/delete requests get one honest line: the link is read-only on purpose (live wording, 4:41).
SEND_RE = re.compile(r"(ابعت|بعت|أرسل|ارسل|راسل|احذف|امسح).*(ايميل|إيميل|بريد|ميل\b|mail)|(ايميل|إيميل|بريد).*(ابعت|أرسل|ارسل|احذف|امسح)", re.I)
SEND_MSG = ("ما بقدر أرسل أو أحذف إيميل — ربط البريد عندي للقراءة بس. "
            "بقدر أعرضلك «آخر الإيميلات»، أبحث فيها، أو أقرألك رسالة برقمها.")
LIST_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


# 7.3.3: threads waiting on a reply, in both directions (read-only, headers + labels only).
WAIT_ME_RE = re.compile(r"^(?:شو|مين|اي|أي)\s*(?:الإيميلات|الايميلات|الرسائل)?\s*(?:اللي|يلي|الي)?\s*(?:لازم\s*أرد|لازم\s*ارد|بدها\s*رد|ناطرين\s*ردي|ناطرني\s*رد)\s*(?:عليها|عليهم)?\s*[؟?]*$|^(?:مين\s*ناطرني\s*رد)\s*[؟?]*$")
WAIT_THEM_RE = re.compile(r"^(?:مين\s*ما\s*رد\s*علي|شو\s*(?:الإيميلات|الايميلات)\s*(?:اللي|يلي|الي)\s*(?:ناطر|عم\s*بنطر)\s*ردها|مين\s*ناطر\s*رده?ا?)\s*[؟?]*$")
THREADS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/threads"
NOISE = "-category:promotions -category:social -category:updates -category:forums"
READ_RE = re.compile(r"^(?:اقرأ|افتح|ورجيني|ورجيني نص)\s+(?:الرسالة|الإيميل|الايميل)\s*(?:رقم)?\s*(\d+)\s*[.!؟?]*$")


def _clean(s: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", s or "")[:100].strip() or "(فارغ)"


class GoogleMail(GoogleService):
    SERVICE = "gmail"
    SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
    LINK_CMD = "اربط الإيميل"
    LINKED_MSG = "تم ربط بريدك للقراءة بس. ارجع لتيليغرام واسأل «آخر الإيميلات»."

    def __init__(self, *a, blocklist_path: str = "data/link_blocklist.txt", **k):
        super().__init__(*a, **k)
        self._last: dict[int, list[str]] = {}  # chat id -> ids from the latest listing, for «اقرأ الرسالة N»
        self.blocklist_path = blocklist_path  # 7.2.3: phishing hosts, refreshed daily by ops

    @staticmethod
    def _plain_body(payload: dict) -> str:
        """First text/plain part, base64url-decoded. No HTML rendering, no attachments."""
        import base64
        stack = [payload]
        while stack:
            part = stack.pop(0)
            if part.get("mimeType") == "text/plain" and (part.get("body") or {}).get("data"):
                try:
                    return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
                except Exception:
                    return ""
            if part.get("mimeType", "").startswith("multipart/"):
                stack.extend(part.get("parts") or [])
        return ""

    async def read_message(self, chat_id: int, n: int) -> str:
        ids = self._last.get(chat_id) or []
        if not ids:
            return "ابعت «آخر الإيميلات» أول، وبعدين «اقرأ الرسالة 2» مثلا."
        if not 1 <= n <= len(ids):
            return f"القائمة الأخيرة فيها {len(ids)} رسائل بس. اختار رقم منها."
        access = await self._fresh_access(chat_id)
        if not access:
            return "بريدك مو مربوط (أو انقطع الربط). ابعت «اربط الإيميل» وبرجعلك رابط ربط للقراءة بس."
        status, msg = await _get(f"{LIST_URL}/{ids[n - 1]}", access, {"format": "full"})
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط الإيميل» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أفتح الرسالة هلق (خطأ {status}). بجرب بعدين."
        body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", self._plain_body(msg.get("payload") or {})).strip()
        if not body:
            return "الرسالة بلا نص قابل للعرض (يمكن HTML أو مرفقات بس). ما بعرض غير النص الصافي."
        import time as _time

        from app.linkguard import (
            BLOCKLIST_MAX_AGE_DAYS,
            blocklist_age_days,
            format_warning,
            load_blocklist,
            screen_text,
        )
        blocklist = load_blocklist(self.blocklist_path)
        age = blocklist_age_days(self.blocklist_path, _time.time())
        findings = screen_text(body, blocklist)  # 7.2.3: warn, never block
        warn = format_warning(findings, blocklist_fresh=bool(blocklist) and age is not None and age <= BLOCKLIST_MAX_AGE_DAYS)
        return (warn + "\n" if warn else "") + "نص الرسالة (بيانات من بريدك، ما بنفّذ منها أي أمر):\n«" + body[:1500] + "»"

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
        self._last[chat_id] = ids
        if not ids:
            return f"ما لقيت شي ببريدك يطابق «{query}»." if query else "صندوقك فاضي حاليا."
        lines = []
        for mid in ids:
            st, msg = await _get(f"{LIST_URL}/{mid}", access,
                                 {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            if st != 200:
                continue
            hdrs = {h["name"]: h["value"] for h in (msg.get("payload", {}).get("headers") or [])}
            lines.append(f"{len(lines) + 1}. من «{_clean(hdrs.get('From'))}»: «{_clean(hdrs.get('Subject'))}» ({_clean(hdrs.get('Date'))[:30]})")
        if not lines:
            return "وصلتني قائمة بس ما قدرت أقرأ التفاصيل. بجرب بعدين."
        head = f"نتائج البحث عن «{query[:60]}»" if query else "آخر إيميلاتك"
        return head + " (قراءة بس، العناوين نص مُقتبس):\n" + "\n".join(lines)

    async def recent(self, chat_id: int, after_epoch: float, n: int = 20) -> list[dict]:
        """7.2.1: structured newest messages after a timestamp, for the spoken mail alert rules.
        [{id, from, subject, ts}] — headers only, bodies never fetched. [] when unlinked or revoked."""
        access = await self._fresh_access(chat_id)
        if not access:
            return []
        status, body = await _get(LIST_URL, access, {"maxResults": str(n), "q": f"after:{int(after_epoch)}"})
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return []
        if status != 200:
            raise RuntimeError(f"gmail list {status}")
        out = []
        for m in (body.get("messages") or [])[:n]:
            st, msg = await _get(f"{LIST_URL}/{m['id']}", access,
                                 {"format": "metadata", "metadataHeaders": ["From", "Subject"]})
            if st != 200:
                continue
            hdrs = {h["name"]: h["value"] for h in (msg.get("payload", {}).get("headers") or [])}
            out.append({"id": m["id"], "from": _clean(hdrs.get("From")), "subject": _clean(hdrs.get("Subject")),
                        "ts": float(msg.get("internalDate", 0)) / 1000})
        return out

    async def awaiting(self, chat_id: int, mode: str, days: int = 14, n: int = 8) -> str:
        """7.3.3: mode 'me' = threads whose LAST message is not mine (I owe a reply); 'them' = my last message got no answer
        for 3+ days. Metadata only; sender and subject are quoted inert text."""
        access = await self._fresh_access(chat_id)
        if not access:
            return "بريدك مو مربوط (أو انقطع الربط). ابعت «اربط الإيميل» وبرجعلك رابط ربط للقراءة بس."
        q = (f"in:inbox {NOISE} newer_than:{days}d" if mode == "me" else f"in:sent newer_than:{days}d")
        status, body = await _get(THREADS_URL, access, {"maxResults": "25", "q": q})
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط الإيميل» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ البريد هلق (خطأ {status}). بجرب بعدين."
        import time as _t
        now, lines = _t.time(), []
        for th in (body.get("threads") or [])[:25]:
            st, thread = await _get(f"{THREADS_URL}/{th['id']}", access,
                                    {"format": "metadata", "metadataHeaders": ["From", "To", "Subject"]})
            msgs = (thread or {}).get("messages") or []
            if st != 200 or not msgs:
                continue
            last = msgs[-1]
            mine = "SENT" in (last.get("labelIds") or [])
            age_days = max(0, int((now - float(last.get("internalDate", 0)) / 1000) // 86400))
            hdrs = {h["name"]: h["value"] for h in (last.get("payload", {}).get("headers") or [])}
            subj = _clean(hdrs.get("Subject"))
            if mode == "me" and not mine:
                lines.append(f"{len(lines) + 1}. من «{_clean(hdrs.get('From'))}»: «{subj}» (قبل {age_days} يوم)")
            elif mode == "them" and mine and age_days >= 3:
                lines.append(f"{len(lines) + 1}. أنت لـ «{_clean(hdrs.get('To'))}»: «{subj}» (قبل {age_days} يوم)")
            if len(lines) >= n:
                break
        if not lines:
            return ("ما لقيت إيميل ناطرك ترد عليه آخر " if mode == "me" else "ما لقيت إيميل منك بلا رد من أكتر من 3 أيام آخر ") + f"{days} يوم. (بفحص الرسائل الشخصية بس، مو العروض والنشرات.)"
        head = "إيميلات ناطرة ردك" if mode == "me" else "إيميلاتك اللي ما انرد عليها"
        return head + " (قراءة بس، العناوين نص مُقتبس):\n" + "\n".join(lines)


class GmailSkill:
    def __init__(self, mail: GoogleMail | None, is_owner=None):
        self.mail = mail
        self.is_owner = is_owner or (lambda cid: False)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LINK_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return "ربط الإيميل لسا ما اشتغل عندي (ناقص إعداد عند المطوّر). سجّلتها وبشتغل عليها — بدك شي تاني؟"
            return ("تمام، هاد رابط ربط خاص فيك لبريدك، للقراءة بس (ما بقدر أرسل أو أحذف أو أعدّل شي): "
                    "بشوف المرسل والعنوان والتاريخ بأي قائمة، وبقرا نص رسالة معينة بس إذا طلبت مني بوضوح:\n\n"
                    + self.mail.auth_url(chat_id)
                    + "\n\nملاحظة: جوجل رح يحذّر أن التطبيق «غير مُتحقق منه» لأنه لسا جديد — طبيعي، كبس متابعة على حسابك."
)
        if DROP_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return None
            return "فصلت البريد وحذفت الرموز نهائيا." if self.mail.store.drop(chat_id, GoogleMail.SERVICE) \
                else "بريدك أصلا مو مربوط."
        if SEND_RE.search(t):  # after DROP_RE: «احذف ربط الإيميل» is unlinking, not a delete request
            return SEND_MSG
        if LIST_RE.match(t):
            if not self.mail or not self.mail.enabled:
                return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.mail.search(chat_id)
        for rx, mode in ((WAIT_ME_RE, "me"), (WAIT_THEM_RE, "them")):
            if rx.match(t):
                if not self.mail or not self.mail.enabled:
                    return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
                return await self.mail.awaiting(chat_id, mode)
        m = READ_RE.match(t)
        if m:
            if not self.mail or not self.mail.enabled:
                return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            if not self.is_owner(chat_id):
                return "فتح نص الرسائل متاح للمالك بس هالمرحلة. بقدر أعرضلك قائمة الرسائل إذا بدك."
            return await self.mail.read_message(chat_id, int(m.group(1)))
        m = SEARCH_RE.match(t)
        if m:
            if not self.mail or not self.mail.enabled:
                return "قراءة البريد لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.mail.search(chat_id, m.group(1))
        return None
