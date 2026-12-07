from datetime import datetime

from app.alerts import Alerts, AlertStore, ParsedAlert, describe

T0 = datetime(2026, 12, 7, 9, 30, tzinfo=__import__("zoneinfo").ZoneInfo("Asia/Damascus")).timestamp()


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t


class Router:
    def __init__(self, p): self.p = p
    async def complete_structured(self, msgs, model, kind="fast", **k): return self.p


def mk(price, parsed=None, clock=None, report=None):
    box = {"p": price}

    async def pf(unit): return box["p"], "src"
    a = Alerts(AlertStore(), Router(parsed), pf, report, clock or Clock(T0))
    return a, box


async def collect():
    out = []

    async def send(cid, t): out.append((cid, t))
    return out, send


async def test_create_above_alert_and_fire_once_then_rearm():
    a, box = mk(3700, ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=3800))
    assert "تمام" in await a.try_handle(1, "نبهني لما الذهب يوصل 3800")
    out, send = await collect()
    assert await a.check_once(send) == 0
    box["p"] = 3810
    assert await a.check_once(send) == 1 and "3,810.00" in out[0][1] and "المصدر" in out[0][1]
    assert await a.check_once(send) == 0  # no spam while still above
    box["p"] = 3700
    await a.check_once(send)
    box["p"] = 3820
    assert await a.check_once(send) == 1  # re-armed after moving back


async def test_below_alert():
    a, box = mk(3000, ParsedAlert(is_alert=True, kind="below", unit="g21", threshold=100))
    await a.try_handle(1, "بلغني لما غرام 21 ينزل تحت 100")
    box["p"] = 99
    out, send = await collect()
    assert await a.check_once(send) == 1 and "تحت" in out[0][1]


async def test_percent_change_over_window():
    clock = Clock(T0)
    a, box = mk(3700, ParsedAlert(is_alert=True, kind="change_pct", unit="oz", threshold=2, window_hours=24), clock)
    await a.try_handle(1, "نبهني إذا الذهب تغير 2% باليوم")
    out, send = await collect()
    await a.check_once(send)  # samples 3700 at T0
    clock.t = T0 + 25 * 3600
    box["p"] = 3790  # +2.4%
    assert await a.check_once(send) == 1 and "ارتفع" in out[0][1]
    assert await a.check_once(send) == 0  # cooldown for the window


async def test_daily_report_once_per_day_after_time():
    clock = Clock(T0)

    async def rep(): return "الذهب 3,700"
    a, _ = mk(3700, ParsedAlert(is_alert=True, kind="daily_report", time_hhmm="09:00"), clock, rep)
    await a.try_handle(1, "بدي تقرير يومي عن الذهب الساعة 9")
    out, send = await collect()
    assert await a.check_once(send) == 1 and "تقريرك اليومي" in out[0][1]
    assert await a.check_once(send) == 0
    clock.t += 86400
    assert await a.check_once(send) == 1


async def test_failed_price_source_does_not_crash_or_fire():
    a, _ = mk(0, ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=1))
    await a.try_handle(1, "نبهني لما الذهب يوصل 1")

    async def bad(unit): raise RuntimeError
    a.price_fn = bad
    out, send = await collect()
    assert await a.check_once(send) == 0 and out == []


async def test_list_cancel_and_ignore():
    a, _ = mk(1, ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=5))
    await a.try_handle(1, "نبهني لما الذهب يوصل 5")
    assert "لما الأونصة توصل 5.00" in await a.try_handle(1, "شو التنبيهات الشغالة؟")
    assert "ألغيت 1" in await a.try_handle(1, "الغي كل التنبيهات")
    assert await a.try_handle(1, "كيفك") is None


async def test_non_alert_parse_falls_through():
    a, _ = mk(1, ParsedAlert(is_alert=False))
    assert await a.try_handle(1, "نبهني على الذهب") is None


def test_describe():
    assert "09:00" in describe("daily_report", "oz", 0, 24, "09:00")


async def test_assistant_runs_alerts_before_reminders():
    from app.brain.assistant import Assistant

    class Boom:
        async def try_handle(self, *a): raise AssertionError("reminders must not see it")
    al, _ = mk(1, ParsedAlert(is_alert=True, kind="daily_report", time_hhmm="09:00"))
    asst = Assistant(Router(None), "s", reminders=Boom(), pre_skills=[al])
    assert "تقرير يومي" in await asst.reply(1, "نبهني بتقرير يومي عن الذهب الساعة 9")


def test_parse_daily_times():
    from app.alerts import parse_daily
    assert parse_daily("تقرير يومي الساعة 8 الصبح") == "08:00"
    assert parse_daily("تقرير يومي الساعة 8 مساء") == "20:00"
    assert parse_daily("تقرير يومي الساعة 7:30") == "07:30"
    assert parse_daily("تقرير يومي عن الذهب") == "09:00"


async def test_daily_report_needs_no_model():
    a, _ = mk(1, None)  # router would crash if called
    out = await a.try_handle(1, "ابعتلي تقرير يومي عن الذهب الساعة 8 الصبح")
    assert "08:00" in out and a.store.active(1)[0][2] == "daily_report"
