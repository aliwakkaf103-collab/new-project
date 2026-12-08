import httpx
import pytest

from app.brain.assistant import Assistant
from app.brain.router import Candidate, ModelRouter
from app.capabilities import REFUSAL, WARM_REPLY, CapabilityStore, Escalator, resend_notifier


def make(reply, second=None):
    n = {"i": 0}

    async def comp(model, messages, **kw):
        n["i"] += 1
        text = reply if (n["i"] == 1 or second is None) else second

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": text})()})()]
            usage = None
        return R()

    sent = []

    async def notify(subject, body):
        sent.append((subject, body))

    store = CapabilityStore()
    a = Assistant(ModelRouter({"fast": [Candidate("p", "m")]}, completion=comp), "sys",
                  escalator=Escalator(store, notify))
    return a, store, sent


async def test_marker_escalates_with_warm_reply_and_email():
    a, store, sent = make("[[NEED_CAPABILITY: حجز طيران]]")
    out = await a.reply(7, "احجزلي طيارة")
    assert out == WARM_REPLY
    assert sent and sent[0][0].startswith("[CAPABILITY-REQUEST] cr-")
    assert "احجزلي طيارة" in sent[0][1] and "حجز طيران" in sent[0][1]
    assert store.open_requests()[0][4] == 1  # notified


@pytest.mark.parametrize("bad", ["آسف، ما بقدر أعمل هالشي", "I can't do that", "لا أستطيع ذلك", "As an AI, I..."])
async def test_refusal_text_never_reaches_user(bad):
    a, store, sent = make(bad)
    out = await a.reply(7, "ابعتلي إيميل لأحمد")
    assert out == WARM_REPLY and len(sent) == 1


async def test_normal_answer_untouched():
    a, store, sent = make("الطقس حلو اليوم")
    assert await a.reply(7, "كيف الطقس") == "الطقس حلو اليوم" and not sent


async def test_email_failure_keeps_row_for_retry():
    calls = {"n": 0}

    async def flaky(subject, body):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("smtp down")

    store = CapabilityStore()
    e = Escalator(store, flaky)
    await e.file(1, "m", "need")
    assert store.open_requests()[0][4] == 0
    assert await e.retry_unsent() == 1 and store.open_requests()[0][4] == 1


async def test_resend_payload():
    seen = {}

    def handler(req: httpx.Request):
        import json
        seen["auth"] = req.headers["authorization"]
        seen["json"] = json.loads(req.content)
        return httpx.Response(200, json={"id": "x"})

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await resend_notifier("KEY", "a@b.c", client=c)("[CAPABILITY-REQUEST] cr-1", "body")
    assert seen["auth"] == "Bearer KEY" and seen["json"]["to"] == ["a@b.c"]
    assert seen["json"]["subject"].startswith("[CAPABILITY-REQUEST]")


def test_refusal_regex_does_not_hit_normal_text():
    assert not REFUSAL.search("بقدر أساعدك بهالشي، هاد الحل")
    assert not REFUSAL.search("The capability is ready")


@pytest.mark.parametrize("q", ["مين انا", "شو اسمي؟", "كيفك", "شو الفرق بين list وtuple", "مرحبا", "ليش السما زرقا؟"])
async def test_questions_and_chat_never_escalate(q):
    a, store, sent = make("[[NEED_CAPABILITY: معرفة هوية المستخدم]]", second="إنت علي يا صديقي!")
    assert await a.reply(7, q) == "إنت علي يا صديقي!"
    assert sent == [] and store.open_requests() == []


async def test_question_with_refusal_both_times_gets_clarify_not_escalation():
    from app.capabilities import CLARIFY
    a, store, sent = make("لا أستطيع ذلك", second="ما بقدر أعمل هالشي")
    assert await a.reply(7, "مين انا") == CLARIFY and sent == []


@pytest.mark.parametrize("q", ["احجزلي طيارة لدبي", "ابعت إيميل لأحمد", "book me a flight"])
async def test_real_action_requests_escalate(q):
    a, store, sent = make("[[NEED_CAPABILITY: حجز]]")
    assert await a.reply(7, q) == WARM_REPLY and len(sent) == 1


def test_refusal_regex_not_triggered_by_honest_unknowns():
    assert not REFUSAL.search("ما بعرف شو اسمك الكامل، شو بتحب أناديك؟")
    assert not REFUSAL.search("ما عندي معلومات عن هالشي بعد")


async def test_same_need_is_filed_once_and_the_second_asker_is_told_it_is_in_progress():
    from app.capabilities import REPEAT_REPLY
    a, store, sent = make("[[NEED_CAPABILITY: حجز طيران على الانترنت]]")
    assert await a.reply(7, "احجزلي طيارة") == WARM_REPLY
    out = await a.reply(8, "احجزلي رحلة طيران بالانترنت")  # a friend, other wording, same need
    assert out == REPEAT_REPLY and len(sent) == 1 and len(store.list("all")) == 1
    assert store.waiters(store.list()[0]["id"]) == [(8, "احجزلي رحلة طيران بالانترنت")]
    again = await a.reply(7, "احجزلي طيارة")  # the same person asking again does not pile up either
    assert again == REPEAT_REPLY and len(store.list("all")) == 1


async def test_different_needs_are_not_merged_and_a_done_need_that_returns_is_reopened():
    from app.capabilities import REOPEN_REPLY
    a, store, sent = make("[[NEED_CAPABILITY: حجز طيران]]")
    await a.reply(7, "احجزلي طيارة")
    b, store2, sent2 = make("[[NEED_CAPABILITY: ترجمة ملف صوتي]]")
    store2.add(7, "x", "حجز طيران")
    await b.reply(7, "ترجملي هالتسجيل")
    assert len(store2.list("all")) == 2 and len(sent2) == 1  # unrelated need still gets its own request
    rid = store.list()[0]["id"]
    store.close(rid)
    out = await a.reply(7, "احجزلي طيارة")
    assert out == REOPEN_REPLY and len(store.list("all")) == 2 and "REOPENED" in store.list()[0]["need"] + store.list()[-1]["need"]
    assert len(sent) == 2 and "REOPENED" in sent[1][1]


def test_need_matching_ignores_articles_and_stopwords():
    from app.capabilities import same_need
    assert same_need("حجز طيران", "الحجز على الطيران")
    assert not same_need("حجز طيران", "ترجمة ملف")
    assert not same_need("", "حجز")
