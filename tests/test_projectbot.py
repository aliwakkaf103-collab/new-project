import asyncio
from types import SimpleNamespace

from app.config import Settings
from app.projectbot import ProjectCompanion, ProjectStore


class FakeRouter:
    def __init__(self):
        self.calls = []

    async def complete(self, messages, kind="fast", **kw):
        self.calls.append(messages)
        return SimpleNamespace(text="جواب")


def mk(tmp_path, owners=(1,)):
    (tmp_path / "progress.json").write_text('{"version":"9.9","date":"d","done":["1.1.1","1.1.2"],"partial":[]}', encoding="utf-8")
    (tmp_path / "PROJECT_TREE.md").write_text("- ✓ 18.1.4 Auto-PR للمهارات\n- ○ 18.2.1 محرك smolagents\n**سجل التغييرات (a):** تغيير تجريبي", encoding="utf-8")
    r = FakeRouter()
    return ProjectCompanion(r, ProjectStore(), set(owners), assets=tmp_path), r


def test_owner_only(tmp_path):
    c, r = mk(tmp_path)
    out = asyncio.run(c.reply(2, "وين وصلنا؟"))
    assert "لمشروع علي" in out and not r.calls


def test_grounded_context_sent(tmp_path):
    c, r = mk(tmp_path)
    assert asyncio.run(c.reply(1, "شو صار ببند smolagents؟")) == "جواب"
    sys = r.calls[0][0]["content"]
    assert "9.9" in sys and "smolagents" in sys and "تغيير تجريبي" in sys


def test_notes_saved_and_recalled_per_store(tmp_path):
    c, r = mk(tmp_path)
    assert "سجلتها" in asyncio.run(c.reply(1, "قرار: نبقي Railway مجاني")) and not r.calls
    asyncio.run(c.reply(1, "ذكرني"))
    assert "نبقي Railway مجاني" in r.calls[0][0]["content"]


def test_never_claims_and_no_cant_in_persona():
    from app.projectbot import PERSONA
    assert "لا تقل أبدا" in PERSONA and "لا تدّعي" in PERSONA


def test_feature_off_when_unset():
    assert Settings().project_bot_token == ""
    from fastapi.testclient import TestClient

    from app.main import create_app
    c = TestClient(create_app(Settings(app_env="test", data_dir="/tmp/pb_off")))
    assert c.post("/telegram/project-webhook", json={}).status_code == 503



def test_reply_to_operator_alert_gets_alert_context(tmp_path):
    c, r = mk(tmp_path)

    class FakeOp:
        def command(self, t): return None
        async def acommand(self, t): return None
        def alert_answer(self, quoted, question):
            return "شرح التنبيه" if "abc123def456" in quoted else None
    c.operator = FakeOp()
    out = asyncio.run(c.reply(1, "فيك تصلحو", reply_to="رقم المشكلة: abc123def456"))
    assert out == "شرح التنبيه" and not r.calls


def test_fix_question_after_alert_uses_latest_alert_not_llm(tmp_path):
    c, r = mk(tmp_path)

    class FakeOp:
        def command(self, t): return None
        async def acommand(self, t): return None
        def alert_answer(self, quoted, question): return None
        def latest_alert_answer(self, question):
            return "جواب عن آخر تنبيه" if "شو الحل" in question else None
    c.operator = FakeOp()
    out = asyncio.run(c.reply(1, "شو الحل"))
    assert out == "جواب عن آخر تنبيه" and not r.calls  # never the changelog/LLM path
