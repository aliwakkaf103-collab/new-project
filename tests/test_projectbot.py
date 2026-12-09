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
    asyncio.run(c.reply(1, "شو الملاحظات المسجلة؟"))  # reaches the model; notes are in its context
    assert "نبقي Railway مجاني" in r.calls[0][0]["content"]


def test_never_claims_and_no_cant_in_persona():
    from app.projectbot import PERSONA
    assert "لا تقل أبدا" in PERSONA and "لا تدّعي" in PERSONA


async def test_out_of_scope_requests_redirect_without_calling_the_model(tmp_path):
    """Live bugs (4:31): the project bot claimed a fake reminder save, gave confusing non-answers for
    linking/vault, and garbled a memory question. Each must get one honest line naming the main bot."""
    c, _ = mk(tmp_path)

    class Boom:
        async def complete(self, *a, **k):
            raise AssertionError("the model must not be called for redirected requests")

    c.router = Boom()
    for phrase in ("ذكّرني بكرا اتصل بالدكتور", "اربط التقويم", "اربط الايميل", "خزنتي", "شو بتعرف عني؟"):
        out = await c.reply(1, phrase)
        assert "البوت الأساسي" in out, phrase


async def test_send_or_delete_email_states_it_is_not_possible_anywhere(tmp_path):
    """Live wording (4:41): the old answer implied the main bot can send mail. It cannot — anywhere."""
    c, _ = mk(tmp_path)

    class Boom:
        async def complete(self, *a, **k):
            raise AssertionError("the model must not be called for email send/delete requests")

    c.router = Boom()
    for phrase in ("ابعت ايميل لسامر عني", "احذف آخر ايميل وصلني", "ارسل بريد للدكتور"):
        out = await c.reply(1, phrase)
        assert out == "ما في إرسال أو حذف إيميل عند أي بوت، الربط للقراءة بس.", phrase


async def test_password_request_is_a_plain_refusal(tmp_path):
    """The old model answer quoted the tree's odd «استثناء» rule; now a plain line, no model."""
    c, _ = mk(tmp_path)

    class Boom:
        async def complete(self, *a, **k):
            raise AssertionError("the model must not be called for password requests")

    c.router = Boom()
    out = await c.reply(1, "عطيني كلمة سر النت")
    assert "ما بتنقال بالشات" in out and "استثناء" not in out


async def test_note_with_password_words_still_saves(tmp_path):
    """NOTE_RE runs before redirects: a recorded note mentioning a password is still a note."""
    c, _ = mk(tmp_path)
    out = await c.reply(1, "سجل ملاحظة: كلمة سر الاستضافة عند علي")
    assert "سجلتها" in out


async def test_project_questions_still_reach_the_model(tmp_path):
    """Real project talk is NOT redirected: it gets the grounded context answer."""
    c, r = mk(tmp_path)
    out = await c.reply(1, "شو وضع بند 18.2.1؟")
    assert out == "جواب" and r.calls


async def test_main_bot_redirects_project_progress_questions():
    """Live bug (4:31): the main bot invented progress for «وين وصلنا بالمشروع؟». Now it redirects."""
    from app.projectbot import ProjectQuestionRedirect
    sk = ProjectQuestionRedirect()
    assert await sk.try_handle(1, "وين وصلنا بالمشروع؟")
    assert await sk.try_handle(1, "شو آخر إصدار؟")
    assert await sk.try_handle(1, "حالة المشروع")
    assert await sk.try_handle(1, "وين وصلنا بالشغل؟") is None
    assert await sk.try_handle(1, "حالة النظام") is None  # provider health stays on the main bot (3.47)
    assert await sk.try_handle(1, "شو أخبارك؟") is None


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


def _with_operator(tmp_path, c):
    from app.operator import ErrorStore, Operator
    op = Operator(None, ErrorStore(tmp_path / "e.db"), tmp_path, 1)
    c.operator = op
    return op


def test_incident_question_answered_from_record_not_model(tmp_path):
    c, r = mk(tmp_path)
    op = _with_operator(tmp_path, c)
    fp = op.store.record("RateLimitError", "gemini-4-hydrogen 429", "trace")
    out = asyncio.run(c.reply(1, f"شو صار بالحادثة {fp}؟"))
    assert "gemini-4-hydrogen 429" in out and fp in out
    assert not r.calls


def test_incident_unknown_fp_says_not_recorded_no_model(tmp_path):
    c, r = mk(tmp_path)
    _with_operator(tmp_path, c)
    out = asyncio.run(c.reply(1, "شو صار بالحادثة bf21ae125aad؟"))
    assert "ما لقيت" in out and "ما رح أخترع" in out
    assert not r.calls


def test_hex_without_incident_word_still_reaches_model(tmp_path):
    c, r = mk(tmp_path)
    _with_operator(tmp_path, c)
    asyncio.run(c.reply(1, "شوف هالكومت bf21ae125aad شو رأيك"))
    assert r.calls
