"""Google Drive, read-only (tree 11.2.3-read). Same OAuth plumbing (app/gcal.GoogleService) with
scope drive.readonly only. «ملفاتي بدرايف» lists recent files; «ابحث بدرايف عن …» searches by name.
Names, types and dates only this stage: file contents are never downloaded. Listing content is
UNTRUSTED: file names are quoted as inert text, never executed, never passed to tools."""
from __future__ import annotations

import logging
import re

from app.gcal import GoogleService, _get

log = logging.getLogger("gdrive")
FILES_URL = "https://www.googleapis.com/drive/v3/files"
LIST_RE = re.compile(r"^(ملفاتي بدرايف|ملفات درايف|شو عندي بدرايف|شو موجود ع ?درايف|شو في ع ?درايف|شو في ب?درايف|اقرا درايف|اقرأ درايف|افتح درايف|رسائل درايف|درايف)\s*[؟?]*$")  # N5: every «list my Drive» phrasing lands here
SEARCH_RE = re.compile(r"^(?:ابحث ب?درايف عن|فتش ب?درايف عن|دور ب?درايف على)\s+(.+)$")
LINK_RE = re.compile(r"^اربط درايف\s*[.!؟?]*$")  # canonical phrase from ConnectSkill (N2/N3)


def _clean(s: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", s or "")[:80].strip() or "(بلا اسم)"


class GoogleDrive(GoogleService):
    SERVICE = "drive"
    SCOPE = "https://www.googleapis.com/auth/drive.readonly"
    LINK_CMD = "اربط درايف"
    LINKED_MSG = "تم ربط درايف للقراءة بس. ارجع لتيليغرام واسأل «ملفاتي بدرايف»."

    async def files(self, chat_id: int, query: str = "", n: int = 8) -> str:
        access = await self._fresh_access(chat_id)
        if not access:
            return "درايف مو مربوط (أو انقطع الربط). ابعت «اربط درايف» وبرجعلك رابط ربط للقراءة بس."
        params = {"pageSize": str(n), "fields": "files(name,mimeType,modifiedTime)",
                  "orderBy": "modifiedTime desc"}
        if query:
            safe = query[:100].replace("'", "\\'")
            params["q"] = f"name contains '{safe}' and trashed = false"
        else:
            params["q"] = "trashed = false"
        status, body = await _get(FILES_URL, access, params)
        if status in (401, 403):
            self.store.drop(chat_id, self.SERVICE)
            return "جوجل سحبت الإذن (أو انتهى). ابعت «اربط درايف» لنربطه من جديد."
        if status != 200:
            return f"ما قدرت أقرأ درايف هلق (خطأ {status}). بجرب بعدين."
        files = body.get("files") or []
        if not files:
            return f"ما لقيت ملفات تطابق «{query}»." if query else "درايف فاضي حاليا."
        lines = [f"- «{_clean(f.get('name'))}» ({(f.get('modifiedTime') or '?')[:10]})" for f in files[:n]]
        head = f"نتائج البحث بدرايف عن «{query[:60]}»" if query else "آخر ملفاتك بدرايف"
        return head + " (قراءة بس، الأسماء نص مُقتبس):\n" + "\n".join(lines)


class DriveSkill:
    def __init__(self, drive: GoogleDrive | None):
        self.drive = drive

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LINK_RE.match(t):
            if not self.drive or not self.drive.enabled:
                return "ربط درايف لسا ما اشتغل عندي (ناقص إعداد عند المطوّر). سجّلتها وبشتغل عليها — بدك شي تاني؟"
            return ("تمام، هاد رابط ربط خاص فيك لدرايف، للقراءة بس (بشوف الأسماء والأنواع والتواريخ، ما بنزّل محتوى):\n\n"
                    + self.drive.auth_url(chat_id)
                    + "\n\nملاحظة: جوجل رح يحذّر أن التطبيق «غير مُتحقق منه» لأنه لسا جديد — طبيعي، كبس متابعة على حسابك."
                    + "\nشغلتين مهمات: حسابك لازم يكون مضاف بقائمة Test users بوحدة تحكم جوجل (وإلا الربط ما بيكمّل)، والربط بيبطل بعد 7 أيام لأنو التطبيق لسا بوضع التجربة — إذا انقطع، اطلب الربط من جديد.")
        if LIST_RE.match(t):
            if not self.drive or not self.drive.enabled:
                return "قراءة درايف لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.drive.files(chat_id)
        m = SEARCH_RE.match(t)
        if m:
            if not self.drive or not self.drive.enabled:
                return "قراءة درايف لسا ما اشتغلت عندي. سجّلتها وبخبرك أول ما تجهز — بدك شي تاني؟"
            return await self.drive.files(chat_id, m.group(1))
        return None
