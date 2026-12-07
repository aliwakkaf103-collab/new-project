from app.memory import LongMemory
from app.memory_cmds import MemoryCommands


class Backend:
    def __init__(self):
        self.items = {"1": "علي بحب القهوة بدون سكر", "2": "جواز علي بينتهي 2029", "3": "علي ساكن بدمشق"}

    def get_all(self, **kw):
        return {"results": [{"id": k, "memory": v, "created_at": "2026-12-01T10:00:00"} for k, v in self.items.items()]}

    def search(self, q, **kw):
        hits = [{"id": k, "memory": v} for k, v in self.items.items() if any(w in v for w in q.split())]
        return {"results": hits[: kw.get("top_k", 5)]}

    def delete(self, mid):
        self.items.pop(mid)

    def add(self, *a, **k): pass


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t


def mk():
    b, c = Backend(), Clock()
    return MemoryCommands(LongMemory(b), c), b, c


async def test_forget_really_deletes_and_lists_what_went():
    m, b, _ = mk()
    out = await m.try_handle(1, "انسى القهوة")
    assert "حذفتها فعلا" in out and "القهوة" in out and "1" not in b.items and len(b.items) == 2


async def test_forget_no_match_is_honest():
    m, b, _ = mk()
    assert "ما لقيت" in await m.try_handle(1, "انسى الطيارة") and len(b.items) == 3


async def test_show_memory_numbered_with_dates():
    m, *_ = mk()
    out = await m.try_handle(1, "شو بتعرف عني؟")
    assert "(3)" in out and "1. علي بحب القهوة" in out and "2026-12-01" in out


async def test_forget_all_needs_confirmation_and_expires():
    m, b, clock = mk()
    assert "أكد المسح" in await m.try_handle(1, "انسى كل شي")
    assert len(b.items) == 3
    assert "ما في طلب" in await m.try_handle(2, "أكد المسح")  # other chat can't confirm
    clock.t = 500
    assert "ما في طلب" in await m.try_handle(1, "أكد المسح")  # expired
    await m.try_handle(1, "امسح كل شي")
    assert "مسحت كل ذاكرتي (3" in (await m.try_handle(1, "أكد المسح")).replace("عنك ", "") and b.items == {}


async def test_unrelated_and_empty_memory():
    m, b, _ = mk()
    assert await m.try_handle(1, "كيفك") is None and await m.try_handle(1, "سعر الذهب") is None
    b.items.clear()
    assert "ما عندي شي" in await m.try_handle(1, "/memory")


async def test_no_backend_is_safe():
    m = MemoryCommands(LongMemory(None))
    assert "ما عندي شي" in await m.try_handle(1, "شو بتعرف عني")
    assert "ما لقيت" in await m.try_handle(1, "انسى هاد")
