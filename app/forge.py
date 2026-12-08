"""Self-expanding skills, safe version. The owner asks for a new tool; the model drafts a small pure-Python function;
the draft is checked statically, tested in an isolated E2B sandbox (no internet, no secrets, no files), explained in
plain words with its real test results and its full code; and it becomes a tool ONLY after the owner's explicit
"اعتمد <id> <خاصة|مشتركة>". The approval is bound to the exact code hash. Approved tools run in the sandbox on every
call (never inside the app process), are rate limited and logged, and a kill switch disables them all at once.
The owner decides, per tool, whether it stays private (owner only) or is shared with every allowed user."""
import ast
import difflib
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from app import codecheck
from app.digest import FWD_PREFIX
from app.migrate import migrate, sql_step
from app.toolreg import Tool

log = logging.getLogger("forge")
MAX_CODE = 6000
MAX_OUT = 2000
CALLS_PER_HOUR = 20
ALLOWED_IMPORTS = {"math", "json", "re", "datetime", "statistics", "decimal", "fractions", "itertools", "collections", "string",
                   "textwrap", "unicodedata", "functools", "operator", "random", "calendar", "base64", "hashlib", "html", "urllib.parse"}
FORBIDDEN_NAMES = {"eval", "exec", "compile", "open", "__import__", "input", "breakpoint", "globals", "locals", "vars", "getattr",
                   "setattr", "delattr", "memoryview", "exit", "quit", "help"}
# A natural request to MAKE a tool, in any word order or dialect: a making verb (with or without the "me" suffix)
# near a tool noun, or the noun first. "Python" is not required. Owner-only and it only drafts, so a loose match is cheap.
_VERB = r"(?:ابن[يّ]?|إبن[يّ]?|بنّ?يلي|بنّ?ي|اعمل|اعملّ?ي|سوّ?ي|سوّ?يلي|اكتب|اكتبلي|برمج|برمجلي|أنشئ|انشئ|اصنع|صمّ?م|جهّ?ز|طوّ?ر|بدي|بدّي|بدنا|أريد|اريد|بحاجة|محتاج|ممكن|فيك|بتقدر|بتعمل|بتبني)"
_NOUN = r"(?:أداة|اداة|أدوات|ادوات|برنامج|سكربت|سكريبت|مهارة|دالة|tool|script|function)"
CREATE = re.compile(rf"{_VERB}\s*(?:لي|لنا|ل[يى]|لك)?\s*(?:\S+\s+){{0,4}}?{_NOUN}|{_NOUN}\s+(?:ب[تن]\S+|تـ?\S+)\s+(?:.{{0,40}}?)(?:جمع|تجمع|تحسب|تحوّل|تحول|تستخرج|تحلل|ترتب|ترتّب|تعد)", re.I)


APPROVE = re.compile(r"^\s*اعتمد\s+(\d+)\s*(خاصة|خاص|للمالك|مشتركة|مشترك|للكل|عامة)?\s*$")
REJECT = re.compile(r"^\s*(ارفض|الغي|ألغي)\s+(?:المسودة|مهارة|مسودة)?\s*(\d+)\s*$")
LIST = re.compile(r"(شو|اعرض|عرض|قايمة|قائمة).*(المهارات|الأدوات|الادوات)\s*(البرمجية|المبنية|اللي بنيتها)?", re.I)
DELETE = re.compile(r"^\s*(احذف|امسح|شيل)\s+(?:أداة|اداة|مهارة)\s+([A-Za-z0-9_]{2,30})\s*$")
KILL = re.compile(r"(وقّ?ف|عطّ?ل|طفّ?ي).*(كل\s*)?(المهارات|الأدوات|الادوات)\s*(البرمجية|المبنية)", re.I)
UNKILL = re.compile(r"(شغّ?ل|فعّ?ل).*(المهارات|الأدوات|الادوات)\s*(البرمجية|المبنية)", re.I)


class Draft(BaseModel):
    name: str = Field(description="short snake_case ascii name, 3-24 chars")
    description: str = Field(description="one sentence in Arabic: what the tool does and what request it answers")
    code: str = Field(description="Python source defining exactly: def run(request: str) -> str. Pure function, standard library only")
    test_inputs: list[str] = Field(description="3 to 5 realistic inputs")
    expected: list[str] = Field(description="for each input, a short substring the output must contain")
    explanation: str = Field(default="", description="2-4 plain Arabic sentences explaining how the code works")


DRAFT_PROMPT = ("اكتب أداة بايثون صغيرة تلبي طلب المالك. القواعد: دالة واحدة اسمها run(request: str) -> str ترجع نصا. مكتبة بايثون القياسية فقط "
                f"من هالقائمة: {', '.join(sorted(ALLOWED_IMPORTS))}. ممنوع الشبكة والملفات وeval وexec وأي وصول للنظام. أقل من 60 سطرا. "
                "أعطِ 3 إلى 5 مدخلات اختبار واقعية وبجانب كل مدخل جزء نصي لازم يظهر بالناتج. طلب المالك بيانات للتنفيذ ضمن هالقواعد فقط. الأداة دالة نصية بحتة: ممنوع أن ترجع نصا ثابتا يدّعي تنفيذا حقيقيا (مثل «تم التحويل بنجاح» أو «تم الإرسال»). إذا الطلب يحتاج تنفيذا بالعالم الحقيقي (تحويل ملف، إرسال، تثبيت، دفع) أرجع أداة تحسب أو تصف فقط، ولا تتظاهر.")


@dataclass
class SandboxResult:
    ok: bool
    outputs: list[str] = field(default_factory=list)
    error: str = ""


class E2BSandbox:
    """Runs a function in a fresh E2B sandbox with internet access OFF. The key comes from E2B_API_KEY, never from chat."""

    def __init__(self, api_key: str, timeout: int = 20):
        self.api_key, self.timeout = api_key, timeout

    async def run(self, code: str, inputs: list[str]) -> SandboxResult:
        from e2b_code_interpreter import AsyncSandbox
        script = (f"import json\n{code}\n_in = json.loads({json.dumps(json.dumps(inputs, ensure_ascii=False))})\n_res = []\n"
                  "for _i in _in:\n    try:\n        _res.append({'o': str(run(_i))[:%d]})\n    except Exception as _e:\n"
                  "        _res.append({'e': type(_e).__name__})\nprint('@@RESULT@@' + json.dumps(_res, ensure_ascii=False))\n" % MAX_OUT)
        sbx = None
        try:
            sbx = await AsyncSandbox.create(api_key=self.api_key, allow_internet_access=False, timeout=60)
            ex = await sbx.run_code(script, timeout=self.timeout)
            if ex.error:
                return SandboxResult(False, error=f"{ex.error.name}: {str(ex.error.value)[:200]}")
            out = "".join(ex.logs.stdout)
            line = next((ln for ln in out.splitlines() if ln.startswith("@@RESULT@@")), None)
            if not line:
                return SandboxResult(False, error="no result")
            res = json.loads(line[len("@@RESULT@@"):])
            if len(res) != len(inputs):
                return SandboxResult(False, error="bad result")
            return SandboxResult(True, [r["o"] if "o" in r else f"خطأ: {r['e']}" for r in res])
        except Exception as e:
            return SandboxResult(False, error=type(e).__name__)
        finally:
            if sbx is not None:
                try:
                    await sbx.kill()
                except Exception:
                    pass


_DIG = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def norm_cmp(t: str) -> str:
    """Comparison form for expected-vs-actual: Arabic spelling variants, Arabic-Indic digits, spacing and case never decide a test."""
    from app.conversation import normalize_ar
    return re.sub(r"\s+", " ", normalize_ar(str(t)).translate(_DIG)).strip().lower()


CLAIM = re.compile(r"تم\s[^\n]{0,40}?(?:بنجاح|إرسال|ارسال|تحويل|تثبيت|حفظ|حجز|شراء|دفع|نشر)|بنجاح|successfully", re.I)
FAKE_NAMES = ("apk_simulator", "apk_converter")  # approved before the fake-success rule existed: removed at startup


def claims_effect(code: str) -> bool:
    """True when a string literal in the code claims a real-world effect ("تم التحويل بنجاح"). A pure function cannot send, convert,
    install or pay anything: such a literal is a lie the bot would repeat to the user, so the draft is rejected."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str) and CLAIM.search(n.value) for n in ast.walk(tree))


def static_check(code: str) -> tuple[bool, str, list[str]]:
    """(ok, reason, imports). Defence in depth: the sandbox is the real boundary."""
    if len(code) > MAX_CODE:
        return False, "الكود طويل", []
    if claims_effect(code):
        return False, "الأداة بتدّعي تنفيذ شي حقيقي (تم ... بنجاح) وهي دالة حسابية ما بتنفذ شي بالعالم", []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False, "الكود فيه خطأ كتابة", []
    imports: list[str] = []
    run_ok = False
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                imports.append(a.name)
        elif isinstance(n, ast.ImportFrom):
            imports.append(n.module or "")
        elif isinstance(n, ast.Name) and n.id in FORBIDDEN_NAMES:
            return False, f"ممنوع استعمال {n.id}", imports
        elif isinstance(n, ast.Attribute) and n.attr.startswith("__"):
            return False, "ممنوع الوصول لخصائص داخلية", imports
        elif isinstance(n, ast.FunctionDef) and n.name == "run" and len(n.args.args) == 1 and n in tree.body:
            run_ok = True
    bad = [i for i in imports if i not in ALLOWED_IMPORTS]
    if bad:
        return False, "مكتبات غير مسموحة: " + ", ".join(bad), imports
    if not run_ok:
        return False, "لازم دالة run(request) وحدة على مستوى الملف", imports
    return True, "", imports


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


class ForgeStore:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = sqlite3.connect(str(path), check_same_thread=False), threading.Lock()
        migrate(self.db, "forge", [(1, sql_step("""
        CREATE TABLE IF NOT EXISTS forge_skills(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, description TEXT, code TEXT, h TEXT,
            tests TEXT, report TEXT, status TEXT, scope TEXT DEFAULT '', created REAL, approved REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS forge_meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS forge_log(ts REAL, chat_id INTEGER, name TEXT, ok INTEGER);"""))])

    def add(self, name, description, code, tests, report, status, now) -> int:
        with self.lock:
            c = self.db.execute("INSERT INTO forge_skills(name,description,code,h,tests,report,status,created) VALUES(?,?,?,?,?,?,?,?)",
                                (name, description, code, code_hash(code), json.dumps(tests, ensure_ascii=False), json.dumps(report, ensure_ascii=False), status, now))
            self.db.commit()
            return int(c.lastrowid)

    def get(self, sid: int):
        r = self.db.execute("SELECT id,name,description,code,h,tests,report,status,scope FROM forge_skills WHERE id=?", (sid,)).fetchone()
        return None if r is None else dict(zip(("id", "name", "description", "code", "h", "tests", "report", "status", "scope"), r, strict=True))

    def set_status(self, sid: int, status: str, scope: str = "", now: float = 0) -> None:
        with self.lock:
            self.db.execute("UPDATE forge_skills SET status=?, scope=?, approved=? WHERE id=?", (status, scope, now, sid))
            self.db.commit()

    def approved(self) -> list[dict]:
        rows = self.db.execute("SELECT id FROM forge_skills WHERE status='approved' ORDER BY id").fetchall()
        return [self.get(r[0]) for r in rows]

    def by_name(self, name: str):
        r = self.db.execute("SELECT id FROM forge_skills WHERE name=? AND status='approved'", (name,)).fetchone()
        return self.get(r[0]) if r else None

    def any_name(self, name: str):
        r = self.db.execute("SELECT id FROM forge_skills WHERE name=? ORDER BY id DESC", (name,)).fetchone()
        return self.get(r[0]) if r else None

    def listing(self):
        return self.db.execute("SELECT id,name,status,scope FROM forge_skills WHERE status IN ('approved','tested','drafted') ORDER BY id DESC LIMIT 15").fetchall()

    def meta(self, k: str, default: str = "") -> str:
        r = self.db.execute("SELECT v FROM forge_meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_meta(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO forge_meta VALUES(?,?)", (k, v))
            self.db.commit()

    def log(self, chat_id: int, name: str, ok: bool, now: float) -> None:
        with self.lock:
            self.db.execute("INSERT INTO forge_log VALUES(?,?,?,?)", (now, chat_id, name, int(ok)))
            self.db.commit()


class Forge:
    """Pre-skill (owner only) plus the loader that turns approved skills into registry tools."""

    def __init__(self, store: ForgeStore, router, registry, sandbox, is_owner, clock=time.time):
        self.store, self.router, self.registry, self.sandbox = store, router, registry, sandbox
        self.is_owner, self.clock = is_owner, clock
        self._calls: dict[int, deque] = defaultdict(deque)
        self.autopr = None  # AutoPR when GITHUB_TOKEN + GITHUB_REPO are set

    def killed(self) -> bool:
        return self.store.meta("killed") == "1"

    def load(self) -> int:
        """Register approved skills at startup. A skill whose code no longer matches its approved hash is NOT loaded."""
        n = 0
        for s in self.store.approved():
            if code_hash(s["code"]) != s["h"]:
                log.error("forge skill %s failed hash check, not loaded", s["name"])
                continue
            if s["name"] in FAKE_NAMES or claims_effect(s["code"]):
                self.store.set_status(s["id"], "deleted")  # fake-success tool: removed, never registered
                self.registry.unregister("skill_" + s["name"])
                log.warning("forge skill %s removed: claims real-world effects", s["name"])
                continue
            self._register(s)
            n += 1
        return n

    def load_repo(self, directory: str | Path) -> int:
        """Skills merged through an Auto-PR live in app/forged/*.py + *.json. Merging the PR is the owner's review; each file's sha256 must match
        its manifest or it is ignored. A skill the owner deleted stays deleted (any status counts as already known)."""
        n = 0
        for mf in sorted(Path(directory).glob("*.json")):
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
                code = mf.with_suffix(".py").read_text(encoding="utf-8")
                name = str(m["name"])
                if hashlib.sha256(code.encode()).hexdigest() != m["sha256"] or not re.fullmatch(r"[a-z0-9_]{3,30}", name):
                    log.error("forged/%s failed sha check, ignored", mf.name)
                    continue
                if self.store.any_name(name) is not None:
                    continue
                ok, _why, _imp = static_check(code)
                if not ok:
                    log.error("forged/%s failed static check, ignored", mf.name)
                    continue
                sid = self.store.add(name, str(m.get("description", ""))[:300], code, m.get("tests", []), {"source": "repo"}, "tested", self.clock())
                self.store.set_status(sid, "approved", "shared" if m.get("scope") == "shared" else "private", self.clock())
                self._register(self.store.get(sid))
                n += 1
            except Exception as e:
                log.error("forged/%s unreadable: %s", mf.name, type(e).__name__)
        return n

    def _register(self, s: dict) -> None:
        name = "skill_" + s["name"]

        async def handler(chat_id: int, request: str) -> str | None:
            if self.killed() or not self.sandbox:
                return None
            b = self._calls[chat_id]
            now = self.clock()
            while b and b[0] < now - 3600:
                b.popleft()
            if len(b) >= CALLS_PER_HOUR:
                return "وصلت حد استعمال هالأداة بالساعة."
            b.append(now)
            res = await self.sandbox.run(s["code"], [request[:1500]])  # input text only: no chat id, no data, no network
            self.store.log(chat_id, name, res.ok, now)
            return res.outputs[0][:MAX_OUT] if res.ok and res.outputs else None
        self.registry.unregister(name)
        self.registry.register(Tool(name, s["description"], handler, owner_only=(s["scope"] != "shared")))

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if text.startswith(FWD_PREFIX) or not self.is_owner(chat_id) or len(text) > 600:
            return None
        if KILL.search(text):
            self.store.set_meta("killed", "1")
            return "وقفت كل المهارات البرمجية فورا. «شغّل المهارات البرمجية» بيرجعها."
        if UNKILL.search(text):
            self.store.set_meta("killed", "0")
            return "رجّعت المهارات البرمجية."
        m = APPROVE.match(text)
        if m:
            out = self.approve(int(m.group(1)), m.group(2))
            s = self.store.get(int(m.group(1)))
            if self.autopr is not None and s and s["status"] == "approved":
                res = await self.autopr.propose(s["name"], s["description"], s["code"], s["scope"], json.loads(s["tests"]) if isinstance(s["tests"], str) else s["tests"])
                if res.url:
                    out += f"\nوفتحت طلب مراجعة (PR) على GitHub لتثبيتها بالمستودع: {res.url}\nما بتنثبّت دائما إلا لما تدمجه أنت."
                elif res.error == "already proposed":
                    out += "\n(طلب المراجعة لهالأداة مفتوح من قبل على GitHub.)"
                else:
                    out += "\n(الأداة شغالة عندك هلق، بس ما قدرت أفتح طلب المراجعة على GitHub؛ ما بتنحفظ بالمستودع قبل ما ينفتح.)"
            return out
        fz = self.fuzzy_approve(text)
        if fz:
            return fz
        m = REJECT.match(text)
        if m:
            s = self.store.get(int(m.group(2)))
            if s and s["status"] in ("drafted", "tested"):
                self.store.set_status(s["id"], "rejected")
                return f"رفضت المسودة {s['id']}."
            return "ما لقيت مسودة بهالرقم."
        m = DELETE.match(text)
        if m:
            s = self.store.by_name(m.group(2))
            if not s:
                return "ما لقيت مهارة بهالاسم."
            self.store.set_status(s["id"], "deleted")
            self.registry.unregister("skill_" + s["name"])
            return f"حذفت المهارة {s['name']}."
        if LIST.search(text) and len(text) < 80:
            rows = self.store.listing()
            if not rows:
                return "ما في مهارات برمجية بعد."
            lab = {"approved": "معتمدة", "tested": "مجربة بانتظار اعتمادك", "drafted": "مسودة"}
            sc = {"shared": "مشتركة", "private": "خاصة"}
            return ("المهارات البرمجية" + (" (كلها موقوفة حاليا)" if self.killed() else "") + ":\n" +
                    "\n".join(f"{i}. {n} ({lab[st]}{'، ' + sc[s] if s else ''})" for i, n, st, s in rows))
        if CREATE.search(text):
            return await self.draft(chat_id, text)
        return None

    def fuzzy_approve(self, text: str) -> str | None:
        """A typo'd approval ("عتمديا مشتركه") asks "تقصد اعتمد 2 مشتركة؟" and approves NOTHING: approval stays an exact command.
        Only active while a tested draft is waiting, so ordinary chat is never caught."""
        toks = text.replace("،", " ").split()
        if not toks or len(text) > 40 or len(toks) > 4:
            return None
        tested = [r for r in self.store.listing() if r[2] == "tested"]
        if not tested or difflib.SequenceMatcher(None, toks[0], "اعتمد").ratio() < 0.7:
            return None
        num = next((int(re.sub(r"\D", "", t)) for t in toks if re.search(r"\d", t)), None)
        sid = num if num is not None else tested[-1][0]
        if num is not None and num not in [r[0] for r in tested]:
            return f"ما في مسودة مجربة رقمها {num}. المنتظرة اعتمادك: " + "، ".join(str(r[0]) for r in tested) + "."
        word = ""
        for t in toks[1:]:
            for cand in ("مشتركة", "خاصة"):
                if difflib.SequenceMatcher(None, t.replace("يا", ""), cand).ratio() >= 0.75 or difflib.SequenceMatcher(None, t, cand).ratio() >= 0.75:
                    word = cand
        return f"تقصد «{('اعتمد %s %s' % (sid, word)).strip()}»؟ اكتبها هيك بالضبط وبعتمدها."

    def approve(self, sid: int, scope_word: str | None) -> str:
        s = self.store.get(sid)
        if not s or s["status"] != "tested":
            return "ما في مسودة مجربة بهالرقم. المسودة لازم تنجح باختبار الصندوق أولا."
        if code_hash(s["code"]) != s["h"]:
            return "الكود تغيّر عن اللي انعرض عليك، ما بعتمده."
        if not scope_word:
            return f"بدك المهارة {sid} خاصة فيك (اعتمد {sid} خاصة) أو مشتركة مع كل المستخدمين المسموحين (اعتمد {sid} مشتركة)؟"
        scope = "shared" if scope_word in ("مشتركة", "مشترك", "للكل", "عامة") else "private"
        s["scope"] = scope
        self.store.set_status(sid, "approved", scope, self.clock())
        self._register(s)
        return f"تمام، اعتمدت المهارة {s['name']} ({'مشتركة' if scope == 'shared' else 'خاصة فيك'}). بتشتغل بالصندوق المعزول بكل استدعاء، وبتوقيفها بـ«احذف مهارة {s['name']}» أو «وقف المهارات البرمجية»."

    async def draft(self, chat_id: int, text: str) -> str:
        """Build a draft skill. On a failed gate (static check, bandit, sandbox run, failing tests) the failure is fed
        back to the model and it tries again, up to 3 drafts, before giving up with a summary (tree 18.1.5 leftover)."""
        if self.sandbox is None:
            return "جاهز ابني الأداة بس الصندوق المعزول (E2B) لسا مو مفعّل، فما بقدر أجربها قبل ما تعتمدها. ما بعتمد شي بلا اختبار."
        messages = [{"role": "system", "content": DRAFT_PROMPT}, {"role": "user", "content": text}]
        failed: list[str] = []
        d = None
        sec = None
        imports: list[str] = []
        rows: list[tuple[str, str, bool, str]] = []
        tests: list[tuple[str, str]] = []
        res_error: str | None = None
        for attempt in range(1, 4):
            try:
                d = await self.router.complete_structured(messages, Draft, kind="code")
            except Exception as e:
                log.warning("draft failed: %s", type(e).__name__)
                return "ما قدرت أكتب المسودة هلق، جرّب بعد شوي."
            ok, why, imports = static_check(d.code)
            tests = list(zip(d.test_inputs[:5], d.expected[:5], strict=False))
            sec = None
            reason = None
            res_error = None
            if not ok:
                reason = f"ما عدّت الفحص الأولي ({why})"
            else:
                sec = await codecheck.security_issues(d.code)
                if sec:
                    reason = f"ما عدّت الفحص الأمني ({sec[0]['id']}: {sec[0]['text'][:80]})"
                elif len(tests) < 2:
                    reason = "ما جاء معها اختبارات كافية"
                else:
                    res = await self.sandbox.run(d.code, [t_[0] for t_ in tests])
                    if not res.ok:
                        res_error = res.error
                        reason = f"فشلت بالصندوق ({res.error[:120]})"
                    else:
                        rows = [(i, o, norm_cmp(e) in norm_cmp(o), e) for (i, e), o in zip(tests, res.outputs, strict=True)]
                        bad = [f"«{i[:30]}»: متوقع «{e[:30]}» فعلي «{o[:30]}»" for i, o, p, e in rows if not p]
                        if bad:
                            reason = "اختبارات ما نجحت: " + "، ".join(bad[:3])
            if reason is None:
                break
            failed.append(f"المحاولة {attempt}: {reason}")
            messages.append({"role": "user", "content": f"هذه المسودة فشلت وما انقبلت: {reason}. "
                             "صحّح سبب الفشل بالذات وأعد مسودة كاملة جديدة بنفس الشكل. لا تكرر نفس الغلط."})
        else:
            if res_error is not None:
                sid = self.store.add(re.sub(r"[^a-z0-9_]", "", d.name.lower())[:24] or f"tool_{int(self.clock()) % 100000}",
                                     d.description, d.code, tests, {"error": res_error}, "drafted", self.clock())
            elif rows:
                sid = self.store.add(re.sub(r"[^a-z0-9_]", "", d.name.lower())[:24] or f"tool_{int(self.clock()) % 100000}",
                                     d.description, d.code, tests, [{"in": i, "out": o, "pass": p, "expected": e} for i, o, p, e in rows],
                                     "drafted", self.clock())
            else:
                sid = None
            tail = f" آخر مسودة محفوظة رقم {sid} وما بتنعتمد." if sid else ""
            return "جربت أبنيها 3 مرات وكل مرة طاحت بوابة مختلفة أو نفسها:\n" + "\n".join(failed) + \
                   f".{tail}\nاطلب بصيغة تانية أو بسّط الفكرة شوي وبعيد المحاولة."
        name = re.sub(r"[^a-z0-9_]", "", d.name.lower())[:24]
        if len(name) < 3 or self.store.by_name(name):
            name = f"tool_{int(self.clock()) % 100000}"
        sid = self.store.add(name, d.description, d.code, tests, [{"in": i, "out": o, "pass": p, "expected": e} for i, o, p, e in rows],
                             "tested", self.clock())
        table = "\n".join(f"{'✓' if p else '✗'} «{i[:60]}»\n   المتوقع: «{e[:60]}»\n   الفعلي: «{o[:80]}»" for i, o, p, e in rows)
        facts = ("فحص bandit الأمني: " + ("نظيف" if sec == [] else "ما اشتغل، فاعتمد على قراءتك للكود") + ". "
                 "بتستعمل: " + (", ".join(imports) if imports else "بايثون الأساسي فقط") + ". ما بتوصل للنت ولا للملفات ولا لبياناتك، وبتشتغل بصندوق معزول وتاخد النص تبع الطلب بس.")
        tries = "" if not failed else f"نجحت من المحاولة {len(failed) + 1} بعد ما صححت: {'؛ '.join(failed)}.\n"
        head = f"جهزت مسودة رقم {sid}: {name}\n{d.description}\n\n{d.explanation.strip()}\n\n{tries}{facts}\n\nنتائج الاختبار بالصندوق:\n{table}\n\nالكود:\n{d.code}\n\n"
        return head + f"مو لازم تثق باختباراتي: اقرا الكود والنتائج. إذا مناسبة اكتب «اعتمد {sid} خاصة» أو «اعتمد {sid} مشتركة»، أو «ارفض {sid}»."
