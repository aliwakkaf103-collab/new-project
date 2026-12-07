import asyncio

from app.brain.assistant import Assistant
from app.brain.router import Candidate, ModelRouter
from app.memory import LongMemory


class FakeBackend:
    def __init__(self, fail=False):
        self.added, self.fail = [], fail

    def search(self, query, **kw):
        if self.fail:
            raise RuntimeError("boom")
        return {"results": [{"memory": "علي بيحب القهوة بدون سكر"}]}

    def add(self, messages, **kw):
        if self.fail:
            raise RuntimeError("boom")
        self.added.append((messages, kw))


def assistant(mem):
    seen = {}

    async def comp(model, messages, **kw):
        seen["system"] = messages[0]["content"]

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "تمام"})()})()]
            usage = None
        return R()

    return Assistant(ModelRouter({"fast": [Candidate("p", "m")]}, completion=comp), "sys", memory=mem), seen


async def test_recall_injected_and_remember_runs_in_background():
    b = FakeBackend()
    a, seen = assistant(LongMemory(b))
    assert await a.reply(1, "شو بحب أشرب؟") == "تمام"
    assert "القهوة بدون سكر" in seen["system"]
    await asyncio.gather(*a._tasks)
    assert b.added and b.added[0][1]["user_id"] == "ali"


async def test_memory_failure_never_blocks_reply():
    a, _ = assistant(LongMemory(FakeBackend(fail=True)))
    assert await a.reply(1, "مرحبا") == "تمام"
    await asyncio.gather(*a._tasks)


async def test_no_backend_is_fine():
    a, seen = assistant(LongMemory(None))
    assert await a.reply(1, "مرحبا") == "تمام" and "معلومات محفوظة" not in seen["system"]
