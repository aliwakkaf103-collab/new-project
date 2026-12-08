from pydantic import BaseModel

from app.longwrite import LongWriter, Outline
from tests.test_extras import R


class LR(R):
    def __init__(self, parts=("مقدمة", "الصلب", "الخاتمة")):
        super().__init__()
        self.parts, self.briefs = list(parts), []

    async def complete_structured(self, msgs, model, kind="fast", **k):
        assert issubclass(model, BaseModel)
        return Outline(title="عن الصبر", parts=self.parts)

    async def complete(self, msgs, kind="fast", **k):
        self.briefs.append(msgs[-1]["content"])
        return type("T", (), {"text": f"نص {len(self.briefs)}", "provider": "p"})()


def lw(r, hist):
    w = LongWriter(r, clock=lambda: 1000.0)
    w.history = lambda cid: hist
    return w


HIST = [{"role": "user", "content": "اكتب لي مقالة طويلة عن الصبر"}, {"role": "assistant", "content": "خطة: 1 مقدمة 2 الصلب 3 الخاتمة. بدك أكتبها؟"}]


async def test_write_all_produces_every_part_in_order_with_context():
    r = LR()
    out = await lw(r, HIST).try_handle(1, "اكتب الكل")
    assert out.startswith("عن الصبر") and "الجزء 1 من 3\nنص 1" in out and "الجزء 3 من 3\nنص 3" in out
    assert len(r.briefs) == 3 and "آخر ما كُتب بالجزء السابق:\nنص 1" in r.briefs[1]


async def test_triggers_without_context_budget_and_ordinary_text():
    r = LR()
    w = lw(r, [])
    assert "شو بدي أكتب" in await w.try_handle(1, "نفذ")
    assert await w.try_handle(1, "اكتب لي رسالة قصيرة") is None and await w.try_handle(1, "كيفك") is None
    w = lw(r, HIST)
    for t in ("نفذها", "اكتبها كاملة", "اكتب الكل"):
        out = await w.try_handle(1, t)
        assert out is None or "الجزء" in out or "بعد شوي" in out
    assert "بعد شوي" in await w.try_handle(1, "اكتب الكل")
    assert "الجزء 1 من 3" in await w.try_handle(2, "اكتب الكل")  # per-user budget
