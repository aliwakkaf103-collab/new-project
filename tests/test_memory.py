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
    assert b.added and b.added[0][1]["user_id"] == "tg:1"


async def test_memory_failure_never_blocks_reply():
    a, _ = assistant(LongMemory(FakeBackend(fail=True)))
    assert await a.reply(1, "مرحبا") == "تمام"
    await asyncio.gather(*a._tasks)


async def test_no_backend_is_fine():
    a, seen = assistant(LongMemory(None))
    assert await a.reply(1, "مرحبا") == "تمام" and "معلومات محفوظة" not in seen["system"]


async def test_remember_retries_then_succeeds():
    class Flaky(FakeBackend):
        n = 0

        def add(self, messages, **kw):
            Flaky.n += 1
            if Flaky.n < 3:
                raise RuntimeError("503 high demand")
            super().add(messages, **kw)

    b = Flaky()
    await LongMemory(b, retry_delays=(0, 0)).remember("اسمي سامر وعندي مشروع", "b")
    assert Flaky.n == 3 and len(b.added) == 1


async def test_remember_gives_up_quietly():
    b = FakeBackend(fail=True)
    await LongMemory(b, retry_delays=(0, 0)).remember("اسمي سامر وعندي مشروع", "b")


async def test_model_not_found_is_not_retried():
    class NotFound(FakeBackend):
        n = 0

        def add(self, messages, **kw):
            NotFound.n += 1
            raise RuntimeError("LLM extraction failed: 404 NOT_FOUND models/x is not found")

    await LongMemory(NotFound(), retry_delays=(0, 0)).remember("اسمي سامر وعندي مشروع", "b")
    assert NotFound.n == 1


def test_mem0_defaults_are_concrete_ids():
    from app.config import Settings
    assert "latest" not in Settings(_env_file=None).mem0_llm_model


class SpaceBackend:
    """Fake mem0 that honours user_id like the real one."""
    def __init__(self):
        self.rows = []  # (id, user_id, memory)
        self.n = 0

    def add(self, messages, user_id=None, **kw):
        self.n += 1
        self.rows.append((f"m{self.n}", user_id, messages[0]["content"]))

    def _mine(self, uid):
        return [{"id": i, "memory": m, "created_at": "2026-01-01"} for i, u, m in self.rows if u == uid]

    def search(self, query, filters=None, top_k=5, **kw):
        return {"results": self._mine(filters["user_id"])[:top_k]}

    def get_all(self, filters=None, **kw):
        return {"results": self._mine(filters["user_id"])}

    def delete(self, mid):
        self.rows = [r for r in self.rows if r[0] != mid]


async def test_two_users_memories_never_leak_and_owner_keeps_old_space():
    b = SpaceBackend()
    b.rows.append(("old", "ali", "عندي قطة اسمها لولو"))  # an entry saved before per-user spaces existed
    m = LongMemory(b, retry_delays=(0,), legacy={7699273772: "ali"})
    await m.remember("اسمي سامر", "اهلا", chat_id=222)
    await m.remember("اسمي ليلى", "اهلا", chat_id=333)
    assert await m.recall("قطة", chat_id=7699273772) == ["عندي قطة اسمها لولو"]  # owner's old data still found
    assert await m.recall("اسم", chat_id=222) == ["اسمي سامر"] and await m.recall("اسم", chat_id=333) == ["اسمي ليلى"]
    assert [x["memory"] for x in await m.list_all(chat_id=222)] == ["اسمي سامر"]
    assert await m.forget("x", chat_id=222) == ["اسمي سامر"] and await m.list_all(chat_id=333)  # forget only touches own space
    await m.remember("اسمي ليلى", "اهلا", chat_id=333)  # exact repeat in 333 is deduped without touching others
    assert len(await m.list_all(chat_id=333)) == 1 and len(await m.list_all(chat_id=7699273772)) == 1
    assert await m.forget_all(chat_id=222) == 0 and len(await m.list_all(chat_id=333)) == 1
    assert await m.forget_all(chat_id=333) == 1 and len(await m.list_all(chat_id=7699273772)) == 1
    assert m.uid(9_000_000_001) not in (m.uid(7699273772), m.uid(222))  # admin API chats get their own space


async def test_only_the_users_words_are_saved_never_the_assistants():
    from app.memory import worth_saving
    seen = []

    class B:
        def add(self, messages, **kw):
            seen.append(messages)

        def get_all(self, **kw):
            return []
    m = LongMemory(B(), retry_delays=(0, 0))
    await m.remember("أنا ساكن بحلب وبشتغل مهندس", "تشرفنا يا أبو العُلا، هاد من 2019")
    assert seen == [[{"role": "user", "content": "أنا ساكن بحلب وبشتغل مهندس"}]]  # no assistant text, so no invented honorific or date
    for t in ["ممكن أسافر الشهر الجاي", "شو أحسن لابتوب؟", "اه", "لو كنت غني بشتري بيت"]:
        assert not worth_saving(t)
    assert worth_saving("بحب القهوة بدون سكر") and worth_saving("اسمي سامر؟ لا، اسمي علي؟")
    await m.remember("ممكن أسافر الشهر الجاي", "تمام")
    assert len(seen) == 1  # the hedged statement was not stored
