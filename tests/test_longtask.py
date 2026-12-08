import asyncio

from app.intent import Intent, IntentRouter
from app.longtask import LongTaskRunner


class Team:
    def __init__(self, result="نتيجة الفريق", boom=False):
        self.result, self.boom, self.got = result, boom, []
        self.started = asyncio.Event()

    async def try_handle(self, chat_id, text):
        self.got.append((chat_id, text))
        if self.boom:
            raise RuntimeError("team down")
        await asyncio.sleep(0.01)
        return self.result


class Send:
    def __init__(self): self.got = []

    async def __call__(self, chat_id, text): self.got.append((chat_id, text))


async def test_start_acks_at_once_and_notifies_when_done():
    team, send = Team(), Send()
    lt = LongTaskRunner(team, send=send)
    ack = lt.start(1, "ابحث عن أسعار السكن بدمشق وحلللّي ياهن وخبرني لما تخلص")
    assert "اشتغلت عليها" in ack and team.got == []  # the reply is not blocked on the job
    await asyncio.wait_for(asyncio.gather(*[e["task"] for e in lt._tasks[1]]), 2)
    assert team.got == [(1, "فريق: " + "ابحث عن أسعار السكن بدمشق وحلللّي ياهن وخبرني لما تخلص")]
    assert send.got and "خلصت المهمة" in send.got[0][1] and "نتيجة الفريق" in send.got[0][1]


async def test_team_failure_reports_plainly_without_i_cant():
    team, send = Team(boom=True), Send()
    lt = LongTaskRunner(team, send=send)
    lt.start(1, "شغلة كبيرة وخبرني لما تخلص")
    await asyncio.wait_for(asyncio.gather(*[e["task"] for e in lt._tasks[1]]), 2)
    assert send.got and "وقفت بمشكلة" in send.got[0][1] and "ما بقدر" not in send.got[0][1]


async def test_list_and_cancel_and_per_chat_isolation():
    team, send = Team(), Send()
    lt = LongTaskRunner(team, send=send)
    assert "ما في مهام" in await lt.try_handle(1, "شو المهام")
    lt.start(1, "مهمة أولى طويلة وخبرني لما تخلص")
    lt.start(2, "مهمة تانية لشخص تاني وخبرني لما تخلص")
    out = await lt.try_handle(1, "شو المهام")
    assert "مهمة أولى" in out and "مهمة تانية" not in out  # per chat id, like everything else
    cancelled = await lt.try_handle(1, "وقف المهمة 1")
    assert "وقفت المهمة" in cancelled
    assert "موقوفة" in await lt.try_handle(1, "شو المهام")
    await asyncio.wait_for(asyncio.gather(*[e["task"] for e in lt._tasks[2]]), 2)
    assert send.got and send.got[0][0] == 2  # the other chat's task still finished and notified


async def test_two_running_cap_is_stated_plainly():
    lt = LongTaskRunner(Team(), send=Send())
    lt.start(1, "وحدة وخبرني لما تخلص")
    lt.start(1, "تنتين وخبرني لما تخلص")
    third = lt.start(1, "تالتة وخبرني لما تخلص")
    assert "2 مهام شغالة" in third and len(lt.running(1)) == 2
    await asyncio.wait_for(asyncio.gather(*[e["task"] for e in lt._tasks[1]]), 2)


class Router:
    def __init__(self, intent): self.intent = intent

    async def complete_structured(self, msgs, model, kind="fast", **k): return self.intent


class Stub:
    async def draft(self, chat_id, text): return "draft"

    async def try_handle(self, chat_id, text): return "handled"


async def test_long_task_intent_routes_to_the_background_runner():
    team, send = Team(), Send()
    lt = LongTaskRunner(team, send=send)
    ir = IntentRouter(Router(Intent(intent="long_task", confidence="high", request="ابحث وحلل أسعار السكن")),
                      Stub(), Stub(), Stub(), lambda c: True, longtask=lt)
    out = await ir.try_handle(1, "ابحثلي عن أسعار السكن بدمشق وحللها، اشتغل عليها بالخلفية وخبرني لما تخلص")
    assert "اشتغلت عليها" in out
    await asyncio.wait_for(asyncio.gather(*[e["task"] for e in lt._tasks[1]]), 2)
    assert team.got and send.got


async def test_long_task_intent_without_a_runner_falls_through_to_chat():
    ir = IntentRouter(Router(Intent(intent="long_task", confidence="high", request="x")),
                      Stub(), Stub(), Stub(), lambda c: True)
    assert await ir.try_handle(1, "اشتغل عليها بالخلفية وخبرني لما تخلص، مهمة كبيرة") is None
