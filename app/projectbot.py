"""Project companion: a second Telegram bot for project talk only (status, decisions, roadmap).

Same service and model router as the main bot, separate persona, separate memory (its own SQLite tables),
owner only. It reads the bundled tree and progress files, so it never invents status. It records notes and
ideas but never builds, deploys or changes the main bot."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from app.migrate import durable_connect, migrate, sql_step

ASSETS = Path(__file__).parent / "assets" / "project"
NOTE_RE = re.compile(r"^\s*(سجّ?ل\s+(?:قرار|ملاحظة|فكرة)|قرار|ملاحظة|فكرة)\s*[:：]\s*(.+)$", re.S)
NOTE_KINDS = {"قرار": "decision", "ملاحظة": "note", "فكرة": "idea"}
HIST_MAX = 12

PERSONA = (
    "أنت رفيق مشروع علي: بوت تيليغرام مخصص لحديث المشروع فقط (الحالة، القرارات، الخارطة، ما تغيّر في كل إصدار). "
    "تحكي بلهجة شامية دافئة وقصيرة وواضحة، بلا مجاملات فارغة. "
    "أجب فقط من السياق المرفق (الشجرة وسجل التغييرات والملاحظات). إذا المعلومة مو بالسياق قل بصراحة إنها غير مسجلة عندك وسَمِّ مين بيساعد فيها. "
    "لا تقل أبدا إنك لا تقدر بدون أن تسمّي أين يُنجز الطلب؛ ولا تخترع تقدما ولا قدرة ولا بديلا من عندك. "
    "لا تدّعي أنك بنيت أو نشرت أو غيّرت شي: أنت تسجل وتخبر فقط، والبناء يتم عند الفريق. "
    "أي طلب مو من حديث المشروع (تذكير، ربط حساب، خزنة، ذاكرة شخصية) وجّهه بسطر واحد للبوت الأساسي ولا تجاوب عليه بنفسك. "
    "ما بُني ولم يُجرَّب حيا اذكره كما هو. بند ○ يعني غير منجز، ✓ منجز، وحالة جزئي كما في الملف."
)

# Deterministic redirects (live bugs, 4:31): anything the project bot cannot do gets one honest line naming
# where it IS done — never a model improvisation, which invented saves ("الطلب وصل وصار بالسيستم" with no
# row saved), garbled roadmap items, and an odd «استثناء» for passwords.
REDIRECTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(كلمة\s+(?:سر|مرور)|باسو?رد|password)", re.I),
     "كلمات السر ما بتنقال بالشات أبدا ولا أي بوت بيطلبها. إذا بدك تخزّن سرا، البوت الأساسي عنده خزنة آمنة: قله «خزنتي»."),
    (re.compile(r"(ابعت|بعت|أرسل|ارسل|راسل|احذف|امسح).*(ايميل|إيميل|بريد|mail)|(ايميل|إيميل|بريد).*(ابعت|أرسل|ارسل|احذف|امسح)", re.I),
     "ما في إرسال أو حذف إيميل عند أي بوت، الربط للقراءة بس."),
    (re.compile(r"(ذكّ?رني|ذكرني|فكّ?رني|نبّ?هني|نبهني|remind\s+me)", re.I),
     "التذكيرات شغل البوت الأساسي مو هون: ابعتله نفس الطلب وهو بذكّرك بوقته."),
    (re.compile(r"(خزنتي|الخزنة|خزنة|احفظ\s+(?:سر|كلمة)|vault)", re.I),
     "الخزنة عند البوت الأساسي: قله «خزنتي» وبيعطيك الرابط الآمن."),
    (re.compile(r"(اربط|افصل|ربط\s|وصّل)", re.I),
     "ربط الحسابات والأجهزة (تقويم، إيميل، درايف، كمبيوتر) بيتم عند البوت الأساسي: ابعتله «اربط» وهو بيرتبها."),
    (re.compile(r"(شو\s+(?:بتعرف|حافظ|عندك)\s+عني|انس[ىهي]|مين\s+انا|ذاكرتك)", re.I),
     "ذاكرتك الشخصية عند البوت الأساسي مو هون: اسأله «شو بتعرف عني؟» وبيعرضلك المحفوظ."),
]


def redirect_line(text: str) -> str | None:
    for pat, line in REDIRECTS:
        if pat.search(text):
            return line
    return None


# Main-bot side: project-progress questions belong to the project companion, which reads the real tree and
# progress files. The main bot redirects instead of inventing progress (live bug, 4:31).
_PROJ_WORD = re.compile(r"مشروع|رودماب|roadmap|إصدار|نسخة|خارطة")
_ASK_WORD = re.compile(r"وين\s+وصلنا|شو|حالة|وضع|تقدّ?م|آخر|رقم|متى|مين")
MAIN_REDIRECT_LINE = ("حالة المشروع وآخر ما انبنى عند بوت المشروع التاني: هو بيقرأ الشجرة والتقدم الحقيقيين "
                      "وبيجاوبك منهم حرفيا. هون ما بحكي عن المشروع حتى ما أخترع شي.")


class ProjectQuestionRedirect:
    """Main-bot pre-skill: project-progress questions go to the project companion bot, never to the model."""

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        return MAIN_REDIRECT_LINE if _PROJ_WORD.search(text) and _ASK_WORD.search(text) else None


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w.]+", text.lower()) if len(t) > 2}


class ProjectStore:
    def __init__(self, path: str | Path = ":memory:"):
        self.db = durable_connect(path)
        migrate(self.db, "project", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS project_notes(id INTEGER PRIMARY KEY, chat_id INTEGER, ts REAL, kind TEXT, text TEXT)"))])

    def add(self, chat_id: int, kind: str, text: str) -> int:
        cur = self.db.execute("INSERT INTO project_notes(chat_id,ts,kind,text) VALUES(?,?,?,?)", (chat_id, time.time(), kind, text.strip()[:2000]))
        self.db.commit()
        return cur.lastrowid

    def recent(self, chat_id: int, n: int = 15) -> list[tuple[str, str]]:
        rows = self.db.execute("SELECT kind,text FROM project_notes WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, n)).fetchall()
        return list(reversed(rows))


class ProjectCompanion:
    def __init__(self, router, store: ProjectStore, owners, requests=None, assets: Path = ASSETS):
        self.router, self.store, self.owners, self.requests = router, store, owners, requests
        self.assets = assets
        self._hist: dict[int, list[dict]] = {}
        self.operator = None  # set by main when the Operator runs

    def is_owner(self, chat_id: int) -> bool:
        return chat_id in self.owners

    def _read(self, name: str) -> str:
        p = self.assets / name
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def progress(self) -> dict:
        try:
            return json.loads(self._read("progress.json") or "{}")
        except ValueError:
            return {}

    def context(self, question: str, chat_id: int) -> str:
        prog, tree = self.progress(), self._read("PROJECT_TREE.md")
        lines = tree.splitlines()
        q = _tokens(question)
        scored = sorted(((len(q & _tokens(ln)), i) for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("**سجل")), reverse=True)
        picked = [lines[i][:300] for s, i in scored[:25] if s > 0]
        log = [ln[:900] for ln in lines if ln.startswith("**سجل التغييرات")][:3]
        parts = [f"الإصدار الحالي: {prog.get('version', '?')} ({prog.get('date', '')}). منجز: {len(prog.get('done', []))} بند، جزئي: {len(prog.get('partial', []))}."]
        if picked:
            parts.append("بنود الشجرة ذات الصلة:\n" + "\n".join(picked))
        if log:
            parts.append("آخر التغييرات:\n" + "\n".join(log))
        notes = self.store.recent(chat_id)
        if notes:
            parts.append("ملاحظات وقرارات سجلها علي:\n" + "\n".join(f"- [{k}] {t}" for k, t in notes))
        if self.requests is not None:
            try:
                op = self.requests.list("open")[:8]
            except Exception:
                op = []
            if op:
                parts.append("طلبات قدرة مفتوحة:\n" + "\n".join(f"- {r.get('message', '')[:120]}" for r in op))
        return "\n\n".join(parts)

    async def reply(self, chat_id: int, text: str, reply_to: str | None = None) -> str:
        if not self.is_owner(chat_id):
            return "هالبوت لمشروع علي بس. إذا بدك مساعدك العادي، احكي مع البوت الأساسي."
        if reply_to and self.operator is not None:
            if (ans := self.operator.alert_answer(reply_to, text)) is not None:
                return ans
        if self.operator is not None and (ans := self.operator.latest_alert_answer(text)) is not None:
            return ans
        if self.operator is not None and (inc := self.operator.incident_answer(text)) is not None:
            return inc
        if self.operator is not None and (cmd := self.operator.command(text)) is not None:
            return cmd
        if self.operator is not None and (acmd := await self.operator.acommand(text)) is not None:
            return acmd
        m = NOTE_RE.match(text)
        if m:
            kind = NOTE_KINDS.get(m.group(1).split()[-1], "note")
            self.store.add(chat_id, kind, m.group(2))
            return f"سجلتها ({m.group(1).split()[-1]}). بس تسألني عن المشروع بذكّرك فيها."
        if (red := redirect_line(text)) is not None:
            return red  # out-of-scope capability: one honest line, never an improvised answer
        h = self._hist.setdefault(chat_id, [])
        msgs = [{"role": "system", "content": PERSONA + "\n\nالسياق:\n" + self.context(text, chat_id)}, *h[-HIST_MAX:], {"role": "user", "content": text}]
        res = await self.router.complete(msgs, "fast")
        out = (res.text or "").strip() or "ما وصلني جواب من النموذج هلأ، جرّب كمان مرة بعد شوي."
        h += [{"role": "user", "content": text}, {"role": "assistant", "content": out}]
        del h[:-2 * HIST_MAX]
        return out
