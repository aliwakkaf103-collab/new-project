from datetime import datetime
from zoneinfo import ZoneInfo

from app.alerts import AlertStore
from app.brief import Brief, BriefStore
from app.reminders import ReminderStore

T0 = datetime(2026, 12, 7, 8, 5, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t


class Skill:
    def __init__(self, out): self.out, self.seen = out, []
    async def try_handle(self, cid, text):
        self.seen.append(text)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


class Src:
    def __init__(self, out): self.out, self.seen = out, []
    async def answer(self, text):
        self.seen.append(text)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


class Cal:
    def __init__(self, linked=True, out="مواعيدك اليوم:\n- 10:00: «اجتماع»"):
        self.store, self.out, self.linked = self, out, linked
    def get(self, cid, svc):
        return {"access": "x"} if self.linked else None
    async def events(self, cid, off):
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


def mk(gold="الذهب 3700", mail="ما في جديد", clock=None, weather=None, prayer=None, cal=None):
    rs, al = ReminderStore(), AlertStore()
    rs.add(1, "اتصل بأحمد", T0 + 3600)
    rs.add(1, "بعيد", T0 + 5 * 86400)
    rs.add(2, "لغيره", T0 + 3600)
    al.add(1, "above", "oz", 3800, 24, "09:00")
    return Brief(BriefStore(), Skill(gold), Skill(mail), rs, al, clock or Clock(T0), weather=weather, prayer=prayer, calendar=cal), rs, al


async def test_on_demand_brief_has_all_sections_scoped_to_user():
    b, *_ = mk()
    out = await b.try_handle(1, "ملخص اليوم")
    assert "الذهب 3700" in out and "ما في جديد" in out and "اتصل بأحمد" in out
    assert "بعيد" not in out and "لغيره" not in out and "توصل 3,800.00" in out


async def test_one_failing_section_does_not_kill_the_brief():
    b, *_ = mk(mail=RuntimeError("imap"))
    out = await b.try_handle(1, "ملخص اليوم")
    assert "الذهب 3700" in out and "ما قدرت أجيب هلق: البريد" in out


async def test_weather_and_prayer_sections_when_provided():
    b, *_ = mk(weather=Src("دمشق هلق: 14°، صافي"), prayer=Src("الفجر 5:05 صباحا"))
    out = await b.try_handle(1, "ملخص اليوم")
    assert "الطقس" in out and "14°" in out and "مواقيت الصلاة" in out and "الفجر 5:05 صباحا" in out


async def test_failing_weather_lists_it_missing_and_keeps_the_rest():
    b, *_ = mk(weather=Src(RuntimeError("net")), prayer=Src("الفجر 5:05 صباحا"))
    out = await b.try_handle(1, "ملخص اليوم")
    assert "الفجر 5:05 صباحا" in out and "الذهب 3700" in out and "ما قدرت أجيب هلق: الطقس" in out


async def test_calendar_section_for_linked_users_only():
    linked = Cal(linked=True)
    b, *_ = mk(cal=linked)
    out = await b.try_handle(1, "ملخص اليوم")
    assert "مواعيد اليوم" in out and "اجتماع" in out
    unlinked = Cal(linked=False)
    b2, *_ = mk(cal=unlinked)
    out2 = await b2.try_handle(1, "ملخص اليوم")
    assert "مواعيد" not in out2 and "ما قدرت أجيب هلق" not in out2  # unlinked: skipped silently, not "missing"


async def test_failing_calendar_lists_it_missing_and_keeps_the_rest():
    c = Cal(linked=True, out=RuntimeError("net"))
    b, *_ = mk(cal=c)
    out = await b.try_handle(1, "ملخص اليوم")
    assert "الذهب 3700" in out and "ما قدرت أجيب هلق: مواعيد اليوم" in out


async def test_schedule_deliver_once_a_day_and_cancel():
    clock = Clock(T0)
    b, *_ = mk(clock=clock)
    assert "08:00" in await b.try_handle(1, "ابعتلي ملخص يومي كل يوم الساعة 8 الصبح")
    sent = []

    async def send(cid, t): sent.append((cid, t))
    assert await b.deliver_due(send) == 1 and sent[0][0] == 1 and "ملخصك" in sent[0][1]
    assert await b.deliver_due(send) == 0
    clock.t += 86400
    assert await b.deliver_due(send) == 1
    assert "ألغيت" in await b.try_handle(1, "الغي الملخص اليومي")
    clock.t += 86400
    assert await b.deliver_due(send) == 0


async def test_not_yet_time_and_send_failure_retries():
    clock = Clock(T0 - 3600)
    b, *_ = mk(clock=clock)
    b.store.set(1, "08:00")

    async def bad(cid, t): raise RuntimeError
    assert await b.deliver_due(bad) == 0
    clock.t = T0
    assert await b.deliver_due(bad) == 0 and b.store.all()[0][2] == ""  # not marked, retried


async def test_ignores_other_text():
    b, *_ = mk()
    assert await b.try_handle(1, "كيفك") is None
