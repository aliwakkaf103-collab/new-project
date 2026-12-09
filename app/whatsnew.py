"""Owner-only «شو في جديد» / «شو تغيّر»: what shipped recently, read from the project's own changelog (the tree's
«سجل التغييرات» paragraphs, bundled in app/assets/project). Honest by construction: it only repeats what the changelog
says, in short, and names the running version. Not a live diff against GitHub."""
from __future__ import annotations

import json
import re
from pathlib import Path

ASSETS = Path(__file__).parent / "assets" / "project"
ASK = re.compile(r"^\s*(?:شو|شو في|شو في شي|ايش|إيش)\s*(?:في\s*)?(?:جديد|تغيّ?ر|تغيّر|اتغير|تغير|انضاف|أُضيف|اضيف)(?:\s+(?:بالبوت|عندك|بالمشروع|مؤخرا|مؤخراً|اليوم))?\s*[؟?!]*\s*$", re.I)
ENTRY = re.compile(r"\*\*سجل التغييرات \(([^)]*?)\s*،\s*([^)]*)\):\*\*\s*(.+)")


def _short(text: str, limit: int = 260) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in (". ", "؛ ", ": "):
        i = cut.rfind(sep)
        if i > limit // 2:
            return cut[:i].rstrip(".؛:") + " …"
    return cut.rsplit(" ", 1)[0] + " …"


def latest(md: str, n: int = 3) -> list[tuple[str, str, str]]:
    """-> [(versions, date, short text)] newest first (the file lists newest first)."""
    out = []
    for line in md.splitlines():
        m = ENTRY.match(line.strip())
        if m:
            out.append((m.group(1).strip(), m.group(2).strip(), _short(m.group(3))))
        if len(out) == n:
            break
    return out


class WhatsNewSkill:
    def __init__(self, is_owner, assets: Path = ASSETS):
        self.is_owner, self.assets = is_owner, assets

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not ASK.match(text) or not self.is_owner(chat_id):
            return None
        try:
            md = (self.assets / "PROJECT_TREE.md").read_text(encoding="utf-8")
            prog = json.loads((self.assets / "progress.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "ما لقيت سجل التغييرات المرفق مع هالنسخة هلق. اسألني بعد النشر الجاي أو شوف docs/WORKLOG.md بالمستودع."
        items = latest(md)
        if not items:
            return f"أنا على النسخة {prog.get('version', '?')} بس ما لقيت بالسجل فقرات تغيير أعرضها."
        lines = [f"أنا هلق على النسخة {prog.get('version', '?')}. آخر ما تغيّر (من سجل المشروع):"]
        for vers, date, body in items:
            lines.append(f"\n• {vers} ({date}): {body}")
        lines.append("\nهاد مأخوذ من سجل التغييرات المرفق مع النسخة، مو من فحص حي لـ GitHub. بدك تفاصيل نسخة معينة قلّي.")
        return "\n".join(lines)
