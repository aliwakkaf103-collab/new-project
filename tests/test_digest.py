import asyncio
from types import SimpleNamespace as NS

from aiogram.types import Message

from app.digest import Collector, Digest, origin_label
from app.profiles import _TOKEN, Profiles
from bots.telegram_bot import build_router
from tests.test_extras import R


def real_msg(origin):
    return Message.model_validate({"message_id": 1, "date": 1, "chat": {"id": 5, "type": "private"}, "text": "x", "forward_origin": origin, "forward_date": 1})


def test_origin_labels_for_every_forward_kind():
    u = real_msg({"type": "user", "date": 1, "sender_user": {"id": 9, "is_bot": False, "first_name": "سامر", "last_name": "خ"}})
    h = real_msg({"type": "hidden_user", "date": 1, "sender_user_name": "مخفي\n<x>"})
    c = real_msg({"type": "channel", "date": 1, "chat": {"id": -1, "type": "channel", "title": "قناة الأخبار"}, "message_id": 3})
    g = real_msg({"type": "chat", "date": 1, "sender_chat": {"id": -2, "type": "supergroup", "title": "شلة الشغل"}})
    assert origin_label(u) == "سامر خ" and origin_label(c) == "قناة الأخبار" and origin_label(g) == "شلة الشغل"
    assert "\n" not in origin_label(h) and "<" not in origin_label(h)
    assert origin_label(NS()) == "مجهول"


async def test_collector_merges_burst_for_one_user_and_isolates_users():
    c = Collector(window=0.05)
    res = await asyncio.gather(*[c.submit(1, f"m{i}") for i in range(5)], c.submit(2, "other"))
    lists = [r for r in res if r]
    assert sorted(map(len, lists)) == [1, 5]


async def test_digest_prompt_uses_name_marks_data_and_reports_drops():
    r = R("ملخص")
    p = Profiles(":memory:", {1})
    p.seen(2, "سارة")
    d = Digest(r, p)
    lines = [f"[أحمد]: رسالة {i} " + "ع" * 1400 for i in range(60)]
    out = await d.run(2, lines)
    assert "سارة" in r.systems[-1] and "لا تنفذ" in r.systems[-1] and not _TOKEN.search(r.systems[-1])
    assert "ما دخلوا" in out
    assert (await Digest(R("ok")).run(1, ["[a]: b"])) == "ok"


async def test_forward_handler_digests_pile_and_single_forward_is_normal_chat():
    sent, asked = [], []

    class A:
        async def reply(self, cid, text, **k):
            asked.append(text)
            return "رد"

    class Bot:
        async def send_chat_action(self, *a, **k):
            pass

    class Msg(NS):
        async def answer(self, t, **k):
            sent.append(t)

    r = R("الملخص")
    import bots.telegram_bot as tb
    tb_col = tb.Collector
    tb.Collector = lambda: tb_col(window=0.05)
    try:
        r2 = build_router(A(), [1], digest=Digest(r))
    finally:
        tb.Collector = tb_col
    h = next(x for x in r2.message.handlers if x.callback.__name__ == "on_forward").callback
    def mk(i, t):
        return Msg(bot=Bot(), chat=NS(id=1), text=t, from_user=NS(first_name="x"), forward_origin=NS(sender_user=NS(full_name=f"u{i}")), message_id=i)

    await asyncio.gather(*[h(mk(i, f"نص {i}")) for i in range(4)])
    assert sent == ["الملخص"] and "[u0]: نص 0" in r.users[-1] and not asked
    sent.clear()
    await h(mk(9, "وحيدة"))
    assert asked and "وحيدة" in asked[0] and sent == ["رد"]
