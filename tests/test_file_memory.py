import asyncio
import io
from types import SimpleNamespace

from bots.telegram_bot import build_router


class Bot:
    async def download(self, f): return io.BytesIO(b"img")


class Msg(SimpleNamespace):
    def __init__(self, **k):
        super().__init__(**k)
        self.sent = []

    async def answer(self, t, **k): self.sent.append(t)
    async def answer_document(self, *a, **k): self.sent.append("doc")


class Mem:
    def __init__(self): self.calls = []
    async def remember_event(self, text, chat_id=None): self.calls.append((text, chat_id))


class Ast:
    def __init__(self, mem): self.memory = mem


class Docs:
    async def read(self, *a, **k): return "ملخص الملف"


def handler(r):
    return next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback


def doc_msg(mem, caption="لخص"):
    doc = SimpleNamespace(file_name="p.pdf", mime_type="application/pdf", file_size=3)
    return Msg(bot=Bot(), chat=SimpleNamespace(id=7), caption=caption, document=doc, photo=None)


async def drain():
    await asyncio.sleep(0)
    await asyncio.sleep(0)


async def test_read_file_is_remembered():
    mem = Mem()
    r = build_router(Ast(mem), [1], None, None, Docs())
    m = doc_msg(mem)
    await handler(r)(m)
    await drain()
    assert mem.calls and mem.calls[0][1] == 7 and "p.pdf" in mem.calls[0][0]


async def test_no_memory_no_crash():
    r = build_router(object(), [1], None, None, Docs())
    m = doc_msg(None)
    await handler(r)(m)  # assistant without .memory: silent no-op
    assert m.sent[-1] == "ملخص الملف"


async def test_error_path_not_remembered():
    class BadDocs:
        async def read(self, *a, **k): raise RuntimeError("x")
    mem = Mem()
    r = build_router(Ast(mem), [1], None, None, BadDocs())
    await handler(r)(doc_msg(mem))
    await drain()
    assert mem.calls == []
