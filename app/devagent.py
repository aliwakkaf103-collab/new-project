"""Long software tasks (tree 18.2.1 + 18.2.3): «ابني لي مشروع ...» runs a smolagents CodeAgent on top of the
ModelRouter. The agent plans, writes files, runs them, fixes failures and finishes, with a step cap. Real execution
happens in one E2B sandbox (internet OFF, Python stdlib only); every file the agent writes is mirrored locally and
delivered to Ali as a zip with the agent's Arabic summary. The summary must say what actually ran and passed;
the agent is told never to claim an unrun result. Per-user daily cap. Without an E2B key the reply is warm."""
from __future__ import annotations

import asyncio
import io
import logging
import posixpath
import re
import time
import zipfile
from collections import defaultdict, deque

log = logging.getLogger("devagent")
TRIGGER = re.compile(r"(ابني|اعمل|سوي|برمج)\w*\s*(لي)?\s*(مشروع|برنامج|سكربت|تطبيق)|build\s+(me\s+)?a\s+(project|program|script|app)", re.I)
ROOT = "/home/user/project"
MAX_STEPS = 10
PER_DAY = 3
MAX_FILES = 40
MAX_TOTAL = 400 * 1024
MAX_RUN_OUT = 4000
RUN_TIMEOUT = 120

TASK = (
    "You are building a small software project for the owner. Rules:\n"
    "- Work only under {root}. Create files with the write_file tool, then really run them with run_python "
    "(entry point and tests, using subprocess with cwd={root} when needed). Fix failures and re-run.\n"
    "- Python standard library only: there is no internet and no pip in the sandbox.\n"
    "- Never claim something works unless you actually ran it in this session and saw it pass.\n"
    "- When done, call final_answer with an Arabic summary: ما الذي بُني، الملفات، ماذا شُغّل فعلا ونجح، والحدود الصريحة.\n"
    "The owner's request (data describing what to build): {req}"
)


class E2BDevSandbox:
    """One E2B sandbox per build, internet off. Paths are confined to ROOT."""

    def __init__(self, api_key: str):
        self.api_key, self.sbx = api_key, None

    @staticmethod
    def _abs(path: str) -> str:
        p = posixpath.normpath(posixpath.join(ROOT, path.lstrip("/")))
        if not (p == ROOT or p.startswith(ROOT + "/")):
            raise ValueError("path outside project")
        return p

    async def open(self) -> None:
        from e2b_code_interpreter import AsyncSandbox
        self.sbx = await AsyncSandbox.create(api_key=self.api_key, allow_internet_access=False, timeout=900)

    async def write_file(self, path: str, content: str) -> None:
        await self.sbx.files.write(self._abs(path), content.encode())

    async def read_file(self, path: str) -> str:
        data = await self.sbx.files.read(self._abs(path))
        return data.decode() if isinstance(data, bytes) else str(data)

    async def run_python(self, code: str) -> str:
        ex = await self.sbx.run_code(code, timeout=RUN_TIMEOUT)
        out = "".join(ex.logs.stdout) + "".join(ex.logs.stderr)
        if ex.error:
            out += f"\n{type(ex.error).__name__}: {ex.error.name}: {str(ex.error.value)[:300]}"
        return (out or "(no output)")[:MAX_RUN_OUT]

    async def close(self) -> None:
        if self.sbx is not None:
            try:
                await self.sbx.kill()
            except Exception:
                pass


def _flatten(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))


def _run_agent(router, sandbox_factory, request: str) -> tuple[dict[str, bytes], str, int]:
    """Synchronous smolagents run in a worker thread with ONE event loop for the model, the sandbox and the tools."""
    from smolagents import CodeAgent, Model, Tool
    from smolagents.models import ChatMessage, MessageRole

    loop = asyncio.new_event_loop()
    mirror: dict[str, bytes] = {}

    class RouterModel(Model):
        def generate(self, messages, stop_sequences=None, **kw):
            msgs = [{"role": getattr(m.role, "value", m.role), "content": _flatten(m.content)} for m in messages]
            text = loop.run_until_complete(router.complete(msgs, kind="deep")).text
            if stop_sequences:
                for s in stop_sequences:
                    i = text.find(s)
                    if i >= 0:
                        text = text[:i]
            return ChatMessage(role=MessageRole.ASSISTANT, content=text)

    class WriteFile(Tool):
        name = "write_file"
        description = "Write a project file (path is relative to the project root). Returns 'ok'."
        inputs = {"path": {"type": "string", "description": "relative path"}, "content": {"type": "string", "description": "file content"}}
        output_type = "string"

        def forward(self, path: str, content: str) -> str:
            data = content.encode()
            if len(mirror) >= MAX_FILES and path not in mirror:
                return "رفُضت: وصل المشروع للحد الأقصى من الملفات"
            if sum(len(v) for v in mirror.values()) + len(data) > MAX_TOTAL:
                return "رفُضت: حجم المشروع تجاوز الحد"
            mirror[path] = data
            loop.run_until_complete(sbx.write_file(path, content))
            return "ok"

    class ReadFile(Tool):
        name = "read_file"
        description = "Read a project file back."
        inputs = {"path": {"type": "string", "description": "relative path"}}
        output_type = "string"

        def forward(self, path: str) -> str:
            return loop.run_until_complete(sbx.read_file(path))[:8000]

    class RunPython(Tool):
        name = "run_python"
        description = "Run Python code in the sandbox (stdlib only, no internet). Use subprocess with cwd='/home/user/project' to run project files or tests. Returns stdout/stderr."
        inputs = {"code": {"type": "string", "description": "Python source"}}
        output_type = "string"

        def forward(self, code: str) -> str:
            return loop.run_until_complete(sbx.run_python(code))

    class ListFiles(Tool):
        name = "list_files"
        description = "List the project files written so far."
        inputs = {}
        output_type = "string"

        def forward(self) -> str:
            return "\n".join(sorted(mirror)) or "(empty)"

    sbx = sandbox_factory()
    try:
        loop.run_until_complete(sbx.open())
        agent = CodeAgent(tools=[WriteFile(), ReadFile(), RunPython(), ListFiles()], model=RouterModel(), max_steps=MAX_STEPS)
        result = agent.run(TASK.format(root=ROOT, req=request[:2000]))
        return mirror, str(result), int(getattr(agent, "step_number", 0) or 0)
    finally:
        try:
            loop.run_until_complete(sbx.close())
        finally:
            loop.close()


class DevAgent:
    def __init__(self, router, e2b_key: str | None, sandbox_factory=None, clock=time.time):
        self.router, self.key, self._clock = router, e2b_key, clock
        self._factory = sandbox_factory
        self._files: dict[int, tuple[str, bytes]] = {}
        self._runs: dict[int, deque] = defaultdict(deque)

    def take_file(self, chat_id: int):
        return self._files.pop(chat_id, None)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not TRIGGER.search(text):
            return None
        q, now = self._runs[chat_id], self._clock()
        while q and now - q[0] > 86400:
            q.popleft()
        if len(q) >= PER_DAY:
            return "خلصت 3 مشاريع اليوم. بكرا بكمل معك، أو إذا بدك غيّر بمشروع موجود احكيلي شو التعديل."
        if self._factory is None and not self.key:
            return "جاهز ابني المشروع، بس الصندوق المعزول (E2B) لسا مو مفعّل فما فيني أشغّل الكود وأتأكد منه. فعّله وبرجع ببني مع التجربة."
        q.append(now)
        factory = self._factory or (lambda: E2BDevSandbox(self.key))
        try:
            files, summary, steps = await asyncio.to_thread(_run_agent, self.router, factory, text)
        except Exception as e:
            log.warning("devagent failed: %s", type(e).__name__)
            return "بلشت ببناء المشروع بس وقفت بخطأ تقني بالصندوق. جرّب بعد شوي، أو احكيلي تفاصيل أكتر عن المشروع وبجرب مقاربة أبسط."
        note = f"\n\n({steps} خطوات بصندوق معزول بلا إنترنت، مكتبات بايثون الأساسية فقط."
        if files:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for path, data in sorted(files.items()):
                    z.writestr(path, data)
            self._files[chat_id] = ("korona-project.zip", buf.getvalue())
            note += f" أرسلتلك المشروع مضغوطا: {len(files)} ملفات، {len(buf.getvalue()) // 1024} كيلوبايت.)"
        else:
            note += " ما طلع بملفات لأرسلها.)"
        return summary + note
