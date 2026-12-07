import io

import httpx
from PIL import Image

from app.images import Images, apply_edit, parse_edit


def img(w=400, h=200, color=(200, 30, 30), fmt="PNG"):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, fmt)
    return b.getvalue()


def test_parse_edit():
    assert parse_edit("حولها أبيض وأسود") == {"gray": True}
    assert parse_edit("دوّرها 180")["rotate"] == 180 and parse_edit("لف الصورة")["rotate"] == 90
    assert parse_edit("صغّرها 50%") == {"scale_pct": 50}
    assert parse_edit("صغّر لـ 300 بكسل") == {"max_side": 300}
    assert parse_edit("اضغطها") == {"compress": True}
    assert parse_edit("حوّلها إلى webp")["format"] == "WEBP"
    assert parse_edit("اقصها مربع")["square"]


def test_apply_edit_real_pixels():
    out, name, desc = apply_edit(img(), {"square": True})
    assert Image.open(io.BytesIO(out)).size == (200, 200) and "مربعة" in desc
    out, _, _ = apply_edit(img(), {"rotate": 90})
    assert Image.open(io.BytesIO(out)).size == (200, 400)
    out, _, _ = apply_edit(img(), {"scale_pct": 50})
    assert Image.open(io.BytesIO(out)).size == (200, 100)
    out, _, _ = apply_edit(img(), {"max_side": 100})
    assert Image.open(io.BytesIO(out)).size == (100, 50)
    out, _, _ = apply_edit(img(), {"gray": True})
    assert Image.open(io.BytesIO(out)).mode == "L"
    out, name, _ = apply_edit(img(), {"format": "WEBP"})
    assert name.endswith(".webp") and Image.open(io.BytesIO(out)).format == "WEBP"


def test_compress_makes_smaller_jpeg():
    import random
    px = bytes(random.randrange(256) for _ in range(300 * 300 * 3))
    b = io.BytesIO()
    Image.frombytes("RGB", (300, 300), px).save(b, "PNG")
    out, name, desc = apply_edit(b.getvalue(), {"compress": True})
    assert len(out) < len(b.getvalue()) and name.endswith(".jpg") and "ضغطتها" in desc


async def test_edit_wrapper_handles_garbage():
    out, _, desc = await Images(None).edit(b"not an image", "اضغطها")
    assert out is None and "ما قدرت" in desc


class R:
    async def complete(self, msgs, kind="fast", **k):
        return type("X", (), {"text": "a cozy courtyard"})()


def client(status=200, ctype="image/jpeg", size=9000):
    return httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(status, content=b"x" * size, headers={"content-type": ctype})))


async def test_generate_uses_english_prompt_in_url():
    seen = []

    def h(r):
        seen.append(str(r.url))
        return httpx.Response(200, content=b"x" * 9000, headers={"content-type": "image/jpeg"})
    im = Images(R(), httpx.AsyncClient(transport=httpx.MockTransport(h)))
    data, note = await im.generate("ارسملي ساحة دمشقية")
    assert data and "cozy%20courtyard" in seen[0] and "علامة" in note


async def test_generate_failure_is_warm(monkeypatch):
    import app.images as m

    async def nosleep(_): return None
    monkeypatch.setattr(m.asyncio, "sleep", nosleep)
    data, note = await Images(R(), client(500)).generate("ارسم قطة")
    assert data is None and "جرب بعد شوي" in note


def test_intent_detection():
    im = Images(None)
    assert im.wants_generation("ارسملي قطة بالفضاء") and im.wants_generation("ولّدلي صورة لدمشق")
    assert not im.wants_generation("شو سعر الذهب") and not im.wants_generation("ارسل الايميل")
    assert im.wants_edit("صغرها") and not im.wants_edit("لخص هالملف") and not im.wants_edit(None)


async def test_bot_generation_and_edit_flow():
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    sent = []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(("text", t))
        async def answer_photo(self, p, caption=None, **k): sent.append(("photo", caption))
        async def answer_document(self, d, caption=None, **k): sent.append(("doc", d.filename, caption))

    class Bot:
        async def download(self, f): return io.BytesIO(img())

        async def send_chat_action(self, *a, **k): return None

    class Asst:
        async def reply(self, cid, t): return "نص عادي"
    im = Images(R(), client())
    r = build_router(Asst(), [1], None, None, object(), None, im)
    th = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    fh = next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback
    await th(Msg(bot=Bot(), chat=SimpleNamespace(id=1), text="ارسملي قطة"))
    await th(Msg(bot=Bot(), chat=SimpleNamespace(id=1), text="كيفك"))
    await fh(Msg(bot=Bot(), chat=SimpleNamespace(id=1), caption="صغرها 50%", document=None,
                 photo=[SimpleNamespace(file_size=5)]))
    assert [s[0] for s in sent] == ["photo", "text", "doc"] and sent[2][1] == "edited.png" and "50%" in sent[2][2]


def test_edit_keeps_original_format_after_resize():
    out, name, _ = apply_edit(img(fmt="JPEG"), {"scale_pct": 50})
    assert name == "edited.jpg" and Image.open(io.BytesIO(out)).format == "JPEG"


async def test_rate_limit_waits_the_advised_time_then_succeeds(monkeypatch):
    import app.images as m
    waits, calls = [], []

    async def fake_sleep(t): waits.append(t)
    monkeypatch.setattr(m.asyncio, "sleep", fake_sleep)

    def h(r):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(402, text='{"error":{"message":"Free limit reached: 1 image every 45 seconds per IP. Retry after 35s"}}')
        return httpx.Response(200, content=b"x" * 9000, headers={"content-type": "image/jpeg"})
    data, _ = await Images(R(), httpx.AsyncClient(transport=httpx.MockTransport(h))).generate("ارسم قطة")
    assert data and waits == [36.0]
