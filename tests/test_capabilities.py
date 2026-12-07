import httpx
import pytest

from app.brain.assistant import Assistant
from app.brain.router import Candidate, ModelRouter
from app.capabilities import REFUSAL, WARM_REPLY, CapabilityStore, Escalator, resend_notifier


def make(reply):
    async def comp(model, messages, **kw):
        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": reply})()})()]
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
    out = await a.reply(7, "شي غريب")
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
