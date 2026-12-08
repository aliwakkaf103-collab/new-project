"""Connections hub (tree 11.3.1, command form): one registry for linked accounts, so adding a
service is one entry. «الحسابات» lists every service with its status and its connect/disconnect
commands; «اربط <خدمة>» and «افصل <خدمة>» work generically by Arabic service name. Per-service
skills keep their own read commands and their nicer link texts and run BEFORE this skill, so this
hub only serves the listing, unknown service names, and services without a dedicated skill.
Same rules everywhere: read-only first, approvals for actions, tokens encrypted in the shared store."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.gcal import GoogleService, TokenStore

STATUS_RE = re.compile(r"^(الحسابات|حساباتي|الروابط|روابطي|الخدمات المربوطة|شو مربوط|حالة الربط)\s*[؟?]*$")
CONNECT_RE = re.compile(r"^اربط\s+(.+?)\s*[.!؟?]*$")
DROP_RE = re.compile(r"^(?:افصل|ألغِ ربط|الغي ربط|احذف ربط)\s+(.+?)\s*[.!؟?]*$")


@dataclass
class ServiceEntry:
    key: str                    # token store service key
    names: tuple[str, ...]      # Arabic names the user types («درايف», «جوجل درايف»)
    label: str                  # display name
    obj: GoogleService | None   # None = not configured server-side

    @staticmethod
    def _norm(s: str) -> str:
        s = s.strip()
        for junk in ("جوجل ", "جوجل", "لي "):
            s = s.replace(junk, " ")
        s = " ".join(s.split())
        if s.startswith("ال"):
            s = s[2:]
        if s.endswith("ي") and len(s) > 2:
            s = s[:-1]
        return s

    def matches(self, name: str) -> bool:
        n = self._norm(name)
        return any(n == self._norm(x) for x in self.names)


class ConnectionsSkill:
    def __init__(self, store: TokenStore | None, entries: list[ServiceEntry]):
        self.store, self.entries = store, entries

    def _find(self, name: str) -> ServiceEntry | None:
        return next((e for e in self.entries if e.matches(name)), None)

    def status_text(self, chat_id: int) -> str:
        if not self.entries:
            return "ما في خدمات قابلة للربط مسجلة هالمرحلة."
        lines = []
        for e in self.entries:
            if e.obj is None:
                lines.append(f"- {e.label}: غير متاحة بعد (إعداد ناقص عند المطوّر)")
            else:
                linked = self.store is not None and self.store.get(chat_id, e.key) is not None
                lines.append(f"- {e.label}: {'✅ مربوطة (قراءة بس)' if linked else '❌ غير مربوطة — ابعت «اربط ' + e.names[0] + '»'}")
        return ("حساباتك المربوطة (كلها قراءة فقط هالمرحلة، وما بيتم أي فعل بلا موافقتك):\n" + "\n".join(lines)
                + "\n\nلفصل أي خدمة: «افصل " + self.entries[0].names[0] + "» أو اسم الخدمة يلي بدك ياها.")

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if STATUS_RE.match(t):
            return self.status_text(chat_id)
        m = CONNECT_RE.match(t)
        if m:
            e = self._find(m.group(1))
            if e is None:
                names = "، ".join(x.names[0] for x in self.entries)
                return f"ما بعرف خدمة اسمها «{m.group(1)}». المتاح حاليا: {names}. ابعت «الحسابات» لتشوف الحالة."
            if e.obj is None or not e.obj.enabled:
                return f"ربط {e.label} لسا ما اشتغل عندي (ناقص إعداد عند المطوّر). سجّلتها — بدك شي تاني؟"
            return (f"تمام، هاد رابط ربط خاص فيك لـ {e.label}، للقراءة بس:\n" + e.obj.auth_url(chat_id)
                    + "\n\nملاحظة: جوجل رح يحذّر أن التطبيق «غير مُتحقق منه» لأنه لسا جديد — طبيعي، كبس متابعة على حسابك.")
        m = DROP_RE.match(t)
        if m:
            e = self._find(m.group(1))
            if e is None:
                return None  # unknown service: let other skills try
            if e.obj is None:
                return f"{e.label} أصلا غير متاحة هلق."
            return f"فصلت {e.label} وحذفت الرموز نهائيا." if self.store.drop(chat_id, e.key) \
                else f"{e.label} أصلا غير مربوطة."
        return None
