import pytest

from app.smalltalk import CAPABILITY_ANSWER, SmalltalkSkill


@pytest.mark.parametrize("t", ["شو فيك تساعدني", "شو بتعرف تعمل", "قلي قدراتك", "شو ممكن تساعدني فيه", "what can you do", "شو قدراتك"])
async def test_capability_questions_get_the_direct_answer(t):
    out = await SmalltalkSkill().try_handle(1, t)
    assert out == CAPABILITY_ANSWER and "مشاريعك" in out and "قصصك" not in out and "أنا مساعدك" in out


@pytest.mark.parametrize("t", ["شو اخبارك", "شو أخبارك", "شو اخبارك اليوم", "شو اخبارك هالأيام", "كيفك", "شلونك", "مرحبا", "هلا والله كيفك"])
async def test_smalltalk_gets_a_fixed_reply(t):
    out = await SmalltalkSkill().try_handle(1, t)
    assert out and "مصادر" not in out and "الطابق" not in out and "إنترنت" not in out


async def test_greeting_replies_rotate_per_chat():
    sk = SmalltalkSkill()
    a, b = await sk.try_handle(7, "كيفك"), await sk.try_handle(7, "كيفك")
    assert a != b and a == await sk.try_handle(8, "كيفك")


async def test_special_replies():
    sk = SmalltalkSkill()
    assert "صباح" in await sk.try_handle(1, "صباح الخير") and "مساء" in await sk.try_handle(1, "مساء الخير")
    assert await sk.try_handle(1, "شكرا الك") == "العفو، أي وقت." and await sk.try_handle(1, "مع السلامة") == "مع السلامة، بتمنالك يوم حلو."


@pytest.mark.parametrize("t", ["شو أخبار المباراة", "شو اخبار سوريا اليوم", "كيفك بس بدي اسألك عن التقويم", "شو فيك تساعدني بموضوع المشروع بكرة",
                               "كيف بقدر ساعدك", "بدي صورة", "شو سعر الذهب اليوم", "عطيني صوره الشمس"])
async def test_real_questions_pass_through(t):
    assert await SmalltalkSkill().try_handle(1, t) is None


async def test_bot_webhook_answers_capability_directly():
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    sent = []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)

    class Bot:
        async def send_chat_action(self, *a, **k): return None

    class Asst:
        pre_skills = [SmalltalkSkill()]

        async def reply(self, cid, t):
            for sk in self.pre_skills:
                r = await sk.try_handle(cid, t)
                if r is not None:
                    return r
            return "نص عادي"
    r = build_router(Asst(), [1], None, None, object(), None, None)
    th = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    await th(Msg(bot=Bot(), chat=SimpleNamespace(id=1), text="شو فيك تساعدني"))
    assert sent and "مشاريعك" in sent[0]


def test_latency_recorder_stats():
    import time

    from app.latency import Latency
    lat = Latency()
    assert lat.stats() == {"count": 0}
    for _ in range(5):
        t0 = lat.start()
        time.sleep(0.001)
        lat.record(t0)
    s = lat.stats()
    assert s["count"] == 5 and s["median_ms"] >= 1 and s["p90_ms"] >= s["median_ms"] and s["last_ms"] >= 1


async def test_bot_records_reply_duration():
    from types import SimpleNamespace

    from app.latency import Latency
    from bots.telegram_bot import build_router
    sent = []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)

    class Bot:
        async def send_chat_action(self, *a, **k): return None

    class Asst:
        async def reply(self, cid, t): return "نص عادي"
    lat = Latency()
    r = build_router(Asst(), [1], None, None, object(), None, None, latency=lat)
    th = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    await th(Msg(bot=Bot(), chat=SimpleNamespace(id=1), text="كيفك"))
    assert lat.stats()["count"] == 1
