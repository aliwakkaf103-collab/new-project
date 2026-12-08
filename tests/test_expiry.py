from datetime import datetime
from zoneinfo import ZoneInfo

from app.expiry import Expiry, ExpiryStore, ParsedExpiry, human, stage_for

TZ = ZoneInfo("Asia/Damascus")
T0 = datetime(2026, 12, 7, 9, 30, tzinfo=TZ).timestamp()


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t


class Router:
    def __init__(self, p): self.p = p
    async def complete_structured(self, *a, **k): return self.p


def mk(parsed=None, native=None, clock=None):
    return Expiry(ExpiryStore(), Router(parsed), native, clock=clock or Clock(T0))


def test_stage_logic():
    assert stage_for(40, []) is None
    assert stage_for(30, []) == 30 and stage_for(20, [30]) is None
    assert stage_for(7, [30]) == 7 and stage_for(5, [30]) == 7
    assert stage_for(1, [30, 7]) == 1 and stage_for(0, [30, 7, 1]) == 0 and stage_for(-3, [30, 7, 1, 0]) is None
    assert stage_for(3, []) == 7  # registered late: one warning, not a flood


def test_human():
    assert human(0) == "تنتهي اليوم" and human(1) == "تنتهي بكرا" and human(12) == "باقي 12 يوم" and "انتهت" in human(-2)


async def test_register_list_delete():
    e = mk(ParsedExpiry(is_expiry=True, label="جواز السفر", date_iso="2027-03-01"))
    assert "تمام" in await e.try_handle(1, "جوازي ينتهي بأول آذار 2027")
    assert "جواز السفر: 2027-03-01" in await e.try_handle(1, "شو التواريخ")
    assert "شلت" in await e.try_handle(1, "امسح تتبع جواز السفر")
    assert "ما سجلت" in await e.try_handle(1, "شو الانتهاءات")


async def test_same_label_replaces_date():
    e = mk(ParsedExpiry(is_expiry=True, label="الإقامة", date_iso="2027-01-01"))
    await e.try_handle(1, "إقامتي تنتهي 2027-01-01")
    e.router.p = ParsedExpiry(is_expiry=True, label="الإقامة", date_iso="2028-01-01")
    await e.try_handle(1, "جددت الإقامة وتنتهي 2028-01-01")
    assert [r[3] for r in e.store.list(1)] == ["2028-01-01"]


async def test_past_date_is_flagged_and_bad_parse_falls_through():
    assert "فات" in await mk(ParsedExpiry(is_expiry=True, label="x", date_iso="2026-01-01")).try_handle(1, "ينتهي 2026-01-01")
    assert await mk(ParsedExpiry(is_expiry=True, label="x", date_iso="غلط")).try_handle(1, "ينتهي قريبا") is None
    assert await mk(ParsedExpiry(is_expiry=False)).try_handle(1, "الجو ينتهي") is None
    assert await mk(None).try_handle(1, "كيفك") is None


async def test_staged_warnings_once_each():
    clock = Clock(T0)
    e = mk(ParsedExpiry(is_expiry=True, label="الضمان", date_iso="2027-01-06"), clock=clock)  # 30 days out
    await e.try_handle(1, "الضمان ينتهي 2027-01-06")
    out = []

    async def send(c, t): out.append(t)
    assert await e.check_once(send) == 1 and "باقي 30 يوم" in out[0]
    assert await e.check_once(send) == 0  # same day, no repeat
    clock.t = datetime(2026, 12, 30, 9, 30, tzinfo=TZ).timestamp()  # 7 days
    assert await e.check_once(send) == 1 and "باقي 7 يوم" in out[1]
    clock.t = datetime(2027, 1, 5, 9, 30, tzinfo=TZ).timestamp()  # 1 day
    assert await e.check_once(send) == 1 and "بكرا" in out[2]
    clock.t = datetime(2027, 1, 6, 9, 30, tzinfo=TZ).timestamp()
    assert await e.check_once(send) == 1 and "اليوم" in out[3]
    clock.t = datetime(2027, 1, 7, 9, 30, tzinfo=TZ).timestamp()
    assert await e.check_once(send) == 0


async def test_not_before_nine_and_failed_send_retries():
    clock = Clock(datetime(2026, 12, 7, 8, 0, tzinfo=TZ).timestamp())
    e = mk(ParsedExpiry(is_expiry=True, label="x", date_iso="2026-12-08"), clock=clock)
    await e.try_handle(1, "ينتهي 2026-12-08")

    async def bad(c, t): raise RuntimeError
    assert await e.check_once(bad) == 0 and e.store.last_day() == ""
    clock.t = T0
    assert await e.check_once(bad) == 0 and e.store.last_day() == ""  # failed: will retry
    out = []

    async def ok(c, t): out.append(t)
    assert await e.check_once(ok) == 1


async def test_from_document_reads_echoes_and_fails_softly():
    async def native(data, mime, prompt, key, model): return 'هاك: {"label": "جواز السفر", "date": "2029-05-01"}'
    e = mk(native=native)
    assert e.wants_document("سجل تاريخ انتهاء هالجواز") and not e.wants_document("لخص")
    out = await e.from_document(1, b"x", "image/jpeg")
    assert "2029-05-01" in out and "تأكد" in out
    async def junk(*a): return "ما في شي"
    assert "ما قدرت" in await mk(native=junk).from_document(1, b"x", "image/jpeg")


async def test_bot_routes_expiry_caption_to_expiry_not_summary():
    import io
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    sent = []

    class Bot:
        async def download(self, f): return io.BytesIO(b"img")

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)

    class Docs:
        async def read(self, *a, **k): return "ملخص عادي"

    class Exp:
        def wants_document(self, c): return "سجل" in (c or "")
        async def from_document(self, cid, data, mime): return f"سجلت {mime}"
    r = build_router(object(), [1], None, None, Docs(), Exp())
    h = next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback
    doc = SimpleNamespace(file_name="p.jpg", mime_type="image/jpeg", file_size=3)
    await h(Msg(bot=Bot(), chat=SimpleNamespace(id=1), caption="سجل تاريخ الانتهاء", document=doc, photo=None))
    await h(Msg(bot=Bot(), chat=SimpleNamespace(id=1), caption="لخص", document=doc, photo=None))
    assert sent == ["سجلت image/jpeg", "ملخص عادي"]
