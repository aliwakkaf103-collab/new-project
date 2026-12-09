import pytest

from app.quiet import QuietHours, QuietStore, build_digest, in_window

# 2026-12-09 is a Wednesday; Damascus is UTC+3. 00:00 UTC = 03:00 local.
BASE = 1796774400.0  # 2026-12-09T00:00:00Z


class Clock:
    def __init__(self, local_hour):
        self.t = BASE + (local_hour - 3) * 3600

    def __call__(self):
        return self.t


def mk(hour):
    c = Clock(hour)
    return QuietHours(QuietStore(":memory:"), clock=c), c


def sink():
    out = []

    async def send(chat_id, text):
        out.append((chat_id, text))
        return True
    return send, out


@pytest.mark.parametrize("h,exp", [(23, True), (0, True), (6, True), (7, False), (12, False), (22, False)])
def test_window_wraps_midnight(h, exp):
    assert in_window(h, 23, 7) is exp


def test_clock_hour_is_damascus_time():
    q, _ = mk(2)
    assert q.hour() == 2


async def test_holds_proactive_at_night_and_sends_one_digest_in_the_morning():
    q, c = mk(2)
    send, out = sink()
    alerts, brief = q.gate(send, "alerts"), q.gate(send, "brief")
    assert await alerts(1, "الذهب ارتفع") is False
    assert await brief(1, "ملخص اليوم") is False
    assert out == [] and await q.tick(send) == 0
    c.t = BASE + 5 * 3600  # 08:00 local
    assert await q.tick(send) == 1
    assert len(out) == 1 and "2 إشعار" in out[0][1] and "الذهب" in out[0][1]
    assert await q.tick(send) == 0  # nothing left


async def test_reminders_health_and_urgent_pass_through_at_night():
    q, _ = mk(2)
    send, out = sink()
    await q.gate(send, "reminders")(1, "تذكير: دواء")
    await q.gate(send, "health")(1, "صحة")
    await q.gate(send, "alerts")(1, "عاجل: السعر تجاوز الحد")
    assert [t for _, t in out] == ["تذكير: دواء", "صحة", "عاجل: السعر تجاوز الحد"]


async def test_daytime_passes_and_users_are_independent():
    q, _ = mk(14)
    send, out = sink()
    await q.gate(send, "alerts")(1, "x")
    assert out == [(1, "x")]
    q2, _ = mk(2)
    send2, out2 = sink()
    assert await q2.try_handle(2, "طفي وقت الهدوء")
    await q2.gate(send2, "alerts")(2, "y")  # user 2 turned it off
    await q2.gate(send2, "alerts")(1, "z")  # user 1 still quiet
    assert out2 == [(2, "y")]


async def test_failed_digest_send_is_retried():
    q, c = mk(2)
    q.store.hold(1, "alerts", "a", c())
    c.t = BASE + 5 * 3600

    async def bad(chat_id, text):
        raise RuntimeError("net")
    assert await q.tick(bad) == 0 and len(q.store.held(1)) == 1
    send, out = sink()
    assert await q.tick(send) == 1 and q.store.held(1) == []


async def test_commands():
    q, _ = mk(14)
    s = await q.try_handle(1, "وقت الهدوء")
    assert "23:00 لـ 7:00" in s and "تذكيراتك" in s
    assert "تمام" in await q.try_handle(1, "وقت الهدوء من 0 لـ 8")
    assert q.store.prefs(1) == (True, 0, 8)
    assert "مطفي" in (await q.try_handle(1, "طفّي وقت الهدوء") and await q.try_handle(1, "وقت الهدوء"))
    assert "شغّلت" in await q.try_handle(1, "شغّل وقت الهدوء")
    assert "لازم" in await q.try_handle(1, "وقت الهدوء من 5 لـ 5")
    assert await q.try_handle(1, "كيف حالك") is None
    assert await q.try_handle(1, "شو رأيك بوقت الهدوء بالمدينة بعد الحرب والتغيرات الكبيرة اللي صارت") is None


def test_digest_truncates():
    d = build_digest([("alerts", f"n{i}") for i in range(30)])
    assert "30 إشعار" in d and "و5 غيرهم" in d
