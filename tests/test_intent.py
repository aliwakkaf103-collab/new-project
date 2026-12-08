import pytest

from app.format import tidy
from app.intent import QUESTION, Intent, IntentRouter

OWNER, FRIEND = 1, 2


class Router:
    def __init__(self, intent=None, boom=False):
        self.intent, self.boom, self.calls = intent, boom, 0

    async def complete_structured(self, msgs, model, kind="fast", **k):
        self.calls += 1
        if self.boom:
            raise RuntimeError("down")
        return self.intent


class Stub:
    def __init__(self, name): self.name, self.got = name, []

    async def draft(self, chat_id, text):
        self.got.append((chat_id, text))
        return "draft:" + text

    async def try_handle(self, chat_id, text):
        self.got.append((chat_id, text))
        return f"{self.name}:{text}"


def mk(intent=None, boom=False, now=None):
    r, forge, team, note = Router(intent, boom), Stub("forge"), Stub("team"), Stub("note")
    t = now or [1000.0]
    return IntentRouter(r, forge, team, note, lambda c: c == OWNER, clock=lambda: t[0]), r, forge, team, note, t


async def test_plain_chat_costs_no_model_call():
    ir, r, *_ = mk(Intent(intent="build_tool", confidence="high", request="x"))
    for text in ("كيفك اليوم شو أخبارك", "شو الطقس بدمشق بكرا", "ترجملي هالجملة للانجليزي لو سمحت", "ذكرني بكرا الساعة 5 اتصل بأمي"):
        assert await ir.try_handle(OWNER, text) is None
    assert r.calls == 0


async def test_explicit_build_intent_by_owner_runs_a_draft_only():
    ir, r, forge, *_ = mk(Intent(intent="build_tool", confidence="high", request="أداة تجمع الأرقام وتعرضها بجدول"))
    out = await ir.try_handle(OWNER, "بدي شي بيجمعلي الأرقام وبيطلعها بجدول كل ما احتاج، برنامج صغير")
    assert out == "draft:أداة تجمع الأرقام وتعرضها بجدول" and forge.got and r.calls == 1


async def test_friend_can_never_trigger_a_build_even_if_the_model_says_so():
    ir, r, forge, *_ = mk(Intent(intent="build_tool", confidence="high", request="x"))
    assert await ir.try_handle(FRIEND, "بدي برنامج صغير بيجمعلي الأرقام وبيطلعها بجدول") is None
    assert forge.got == [] and r.calls == 0  # the build gate never even fires for a non-owner


async def test_unclear_intent_asks_then_yes_runs_no_cancels_other_text_clears():
    ir, r, forge, *_ = mk(Intent(intent="build_tool", confidence="low", request="أداة لحساب الضريبة"))
    q = await ir.try_handle(OWNER, "كل مرة بحتاج احسب الضريبة بتعب، في شي أداة يسهلها؟")
    assert q == QUESTION["build_tool"] and forge.got == []
    assert await ir.try_handle(OWNER, "ايوه") == "draft:أداة لحساب الضريبة"
    await ir.try_handle(OWNER, "كل مرة بحتاج احسب الضريبة بتعب، في شي أداة يسهلها؟")
    assert "ما عملت شي" in await ir.try_handle(OWNER, "لا")
    await ir.try_handle(OWNER, "كل مرة بحتاج احسب الضريبة بتعب، في شي أداة يسهلها؟")
    assert await ir.try_handle(OWNER, "شو الساعة") is None  # moved on: pending cleared
    assert await ir.try_handle(OWNER, "اي") is None and len(forge.got) == 1  # a stray yes later does nothing


async def test_confirmation_expires_and_yes_alone_does_nothing_without_a_question():
    ir, r, forge, team, note, t = mk(Intent(intent="team_note", confidence="low", request="r"))
    assert await ir.try_handle(FRIEND, "بدي أخبر المطورين إنو الصوت بطيء بالبوت") == QUESTION["team_note"]
    t[0] += 301
    assert await ir.try_handle(FRIEND, "اي") is None and note.got == []
    assert await ir.try_handle(FRIEND, "اي") is None


async def test_team_note_forwards_the_users_own_words_not_the_models_rewrite():
    ir, r, forge, team, note, _ = mk(Intent(intent="team_note", confidence="high", request="الموديل أعاد صياغة"))
    out = await ir.try_handle(FRIEND, "قولوا للمطورين إنو الرد الصوتي بطيء كتير")
    assert out == "note:للفريق: قولوا للمطورين إنو الرد الصوتي بطيء كتير"


async def test_team_job_for_any_user_goes_through_the_capped_team_runner():
    ir, r, forge, team, note, _ = mk(Intent(intent="team_job", confidence="high", request="قارن أ وب مع مصادر"))
    out = await ir.try_handle(FRIEND, "بدي دراسة مفصلة تقارن بين خيارين مع مصادر وتحليل لكل واحد منهم")
    assert out == "team:فريق: قارن أ وب مع مصادر"


async def test_classifier_failure_or_chat_verdict_falls_through_and_rate_cap():
    ir, r, *_ = mk(boom=True)
    assert await ir.try_handle(OWNER, "بدي أداة صغيرة بتجمعلي الأرقام وبتطلعها بجدول") is None
    ir2, r2, *_ = mk(Intent(intent="chat", confidence="high", request=""))
    assert await ir2.try_handle(OWNER, "شو أحسن أداة للتصميم برأيك يا صاحبي؟") is None
    ir3, r3, *_ = mk(Intent(intent="chat"))
    for _ in range(60):
        await ir3.try_handle(OWNER, "شو أحسن أداة للتصميم برأيك يا صاحبي؟")
    assert r3.calls == 40


@pytest.mark.parametrize("src,expected", [
    ("### عنوان\n**غامق** و*مائل*", "عنوان:\nغامق ومائل"),
    ("* أ\n- ب\n  * ج", "• أ\n• ب\n  • ج"),
    ("[هنا](https://a.b/c) و[1]", "هنا: https://a.b/c و[1]"),
    ("| ا | س | ك |\n|---|---|---|\n| ب | ع | ذ |", "• ب: س: ع، ك: ذ"),
    ("```\n**x** * y\n```", "```\n**x** * y\n```"),
    ("سطر\n\n\n\nتاني", "سطر\n\nتاني"),
])
def test_tidy(src, expected):
    assert tidy(src) == expected


async def test_followup_uses_recent_context_states_the_request_and_asks_when_ambiguous():
    seen = []

    class Rt:
        def __init__(self, out):
            self.out = out

        async def complete_structured(self, msgs, model, kind="fast", **k):
            seen.append(msgs[-1]["content"])
            return self.out

    class F:
        async def draft(self, chat_id, request):
            return "جهزت مسودة رقم 3: x"
    r = IntentRouter(Rt(Intent(intent="build_tool", confidence="high", request="أداة تحسب الضريبة 5%")), F(), None, None, lambda c: True)
    r.history = lambda cid: ["كم الضريبة على 200؟", "اعمل لي أداة تحسب الضريبة 5%"]
    out = await r.try_handle(1, "ابنيها")
    assert out.startswith("بنيت المسودة على هالطلب: «أداة تحسب الضريبة 5%»") and "اعمل لي أداة تحسب الضريبة" in seen[0]
    amb = IntentRouter(Rt(Intent(intent="build_tool", confidence="high", request="", clarify="أي وحدة بدك: أداة الضريبة ولا أداة التحويل؟")), F(), None, None, lambda c: True)
    amb.history = lambda cid: ["أداة الضريبة", "أداة التحويل"]
    assert (await amb.try_handle(1, "ابنيها")) == "أي وحدة بدك: أداة الضريبة ولا أداة التحويل؟"
