from app.focus import Focus, FocusStore, ParsedFocus, build_digest
from tests.test_extras import R

A, B = 1, 2


class FR(R):
    def __init__(self, parsed=None):
        super().__init__("x")
        self.parsed = parsed

    async def complete_structured(self, msgs, model, kind="fast", **k):
        return self.parsed


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def mk(parsed=None):
    c = Clock()
    return Focus(FocusStore(":memory:"), FR(parsed), c), c


def sink():
    out = []

    async def send(cid, text):
        out.append((cid, text))
    return out, send


async def test_alerts_held_reminders_ring_and_digest_at_end():
    f, c = mk(ParsedFocus(action="start", minutes=60))
    out, send = sink()
    assert "60 دقيقة" in await f.try_handle(A, "عندي شغل ساعة، لا تزعجني")
    await f.gate(send, "alerts")(A, "الذهب 2500")
    await f.gate(send, "brief")(A, "ملخصك")
    await f.gate(send, "reminders")(A, "⏰ تذكير: دواء")
    await f.gate(send, "health")(A, "ops")
    assert [t for _, t in out] == ["⏰ تذكير: دواء", "ops"]
    await f.gate(send, "alerts")(B, "للمستخدم التاني")  # other user unaffected
    assert out[-1] == (B, "للمستخدم التاني")
    assert await f.tick(send) == 0
    c.t += 3601
    assert await f.tick(send) == 1
    d = out[-1][1]
    assert out[-1][0] == A and "حجزتلك 2" in d and "الذهب 2500" in d and "ملخصك" in d
    await f.gate(send, "alerts")(A, "بعد الانتهاء")
    assert out[-1][1] == "بعد الانتهاء" and f.store.held_count(A) == 0


async def test_critical_terms_and_sources_pass_and_reminders_can_be_held():
    f, c = mk(ParsedFocus(action="start", minutes=30, critical_terms=["سامر", "الذهب"], critical_sources=["expiry"], reminders_ring=False))
    out, send = sink()
    await f.try_handle(A, "ركز نص ساعة بس رسائل سامر والذهب تصل وتواريخ الانتهاء، وحتى التذكيرات احجزها")
    await f.gate(send, "alerts")(A, "نزل الذهب تحت 2000")
    await f.gate(send, "alerts")(A, "تنبيه عادي")
    await f.gate(send, "expiry")(A, "جوازك")
    await f.gate(send, "reminders")(A, "تذكير")
    assert [t for _, t in out] == ["نزل الذهب تحت 2000", "جوازك"] and f.store.held_count(A) == 2


async def test_end_status_default_duration_cap_and_failed_digest_retries():
    f, c = mk(ParsedFocus(action="start", minutes=0))
    assert "ساعة" in await f.try_handle(A, "ركز")
    f.router.parsed = ParsedFocus(action="status")
    assert "باقي" in await f.try_handle(A, "كم باقي تركيز")
    out, send = sink()
    await f.gate(send, "alerts")(A, "x")
    f.router.parsed = ParsedFocus(action="end")
    assert "حجزتلك 1" in await f.try_handle(A, "خلص التركيز")
    assert "ما كان" in await f.try_handle(A, "خلص التركيز")
    f.router.parsed = ParsedFocus(action="start", minutes=99999)
    await f.try_handle(A, "ركز")
    assert f.store.get(A)[0] - c.t <= 12 * 3600
    await f.gate(send, "alerts")(A, "y")
    c.t += 13 * 3600

    async def bad(cid, t):
        raise RuntimeError("tg down")
    assert await f.tick(bad) == 0 and f.store.held_count(A) == 1
    assert await f.tick(send) == 1 and f.store.held_count(A) == 0


async def test_unrelated_text_and_parse_failure_fall_through():
    f, c = mk(ParsedFocus(action="none"))
    assert await f.try_handle(A, "شو الطقس") is None
    assert await f.try_handle(A, "أنا مشغول بس بدي سؤال") is None

    class Boom(FR):
        async def complete_structured(self, *a, **k):
            raise RuntimeError

    f.router = Boom()
    assert await f.try_handle(A, "ركز ساعة") is None


def test_digest_text_caps():
    assert "ما فاتك" in build_digest([])
    assert "و20 غيرهم" in build_digest([("alerts", "x")] * 50)
