from datetime import datetime, timedelta

from app.alerts import Alerts, AlertStore, ParsedAlert
from app.reminders import TZ, ParsedReminder, Reminders, ReminderStore
from tests.test_reminders import NOW, FakeRouter

THU6 = datetime(2026, 12, 10, 18, 0, tzinfo=TZ)  # Thursday 18:00 Damascus


def make(parsed):
    clock = [NOW]
    return Reminders(ReminderStore(), FakeRouter(parsed), clock=lambda: clock[0]), clock


async def collect():
    out = []

    async def send(cid, t):
        out.append((cid, t))
    return out, send


def test_thursday_really_is_thursday():
    assert THU6.strftime("%A") == "Thursday"


async def test_weekly_ask_fires_and_reschedules_same_weekday_until_cancelled():
    r, clock = make(ParsedReminder(is_reminder=True, task="شو خطتك للويكند؟", due_iso=THU6.isoformat(), repeat="weekly", ask=True))
    out, send = await collect()
    msg = await r.try_handle(1, "كل خميس الساعة 6 مساء اسألني عن خطة الويكند")
    assert "كل أسبوع" in msg and "بسألك" in msg
    assert await r.deliver_due(send) == 0
    clock[0] = THU6.timestamp() + 60
    assert await r.deliver_due(send) == 1 and out[-1] == (1, "❓ شو خطتك للويكند؟")
    assert await r.deliver_due(send) == 0  # not fired twice
    nxt = datetime.fromtimestamp(r.store.recurring(1)[0][2], TZ)
    assert nxt == THU6 + timedelta(days=7)
    clock[0] = THU6.timestamp() + 20 * 86400  # bot was down for weeks: one message, then back on the weekday
    assert await r.deliver_due(send) == 1
    nxt = datetime.fromtimestamp(r.store.recurring(1)[0][2], TZ)
    assert nxt.weekday() == 3 and nxt.hour == 18 and nxt.timestamp() > clock[0]
    assert "متكررة" in await r.try_handle(1, "شو التذكيرات المتكررة")
    assert "ألغيت 1" in await r.try_handle(1, "الغي التذكيرات المتكررة")
    assert await r.deliver_due(send) == 0 and r.store.recurring(1) == []
    assert "ما في" in await r.try_handle(1, "الغي التذكيرات المتكررة")


async def test_recurring_is_per_user_and_daily_remind_style():
    r, clock = make(ParsedReminder(is_reminder=True, task="دواء", due_iso=(datetime.fromtimestamp(NOW + 3600, TZ)).isoformat(), repeat="daily"))
    await r.try_handle(1, "ذكرني كل يوم بالدواء")
    out, send = await collect()
    clock[0] = NOW + 3700
    await r.deliver_due(send)
    assert out[-1] == (1, "⏰ تذكير: دواء")
    assert r.store.recurring(2) == [] and await r.try_handle(2, "الغي التذكيرات المتكررة") == "ما في تذكيرات متكررة شغالة."
    assert len(r.store.recurring(1)) == 1


async def test_one_off_reminders_unchanged_by_migration():
    r, clock = make(ParsedReminder(is_reminder=True, task="x", due_iso=(datetime.fromtimestamp(NOW + 60, TZ)).isoformat()))
    await r.try_handle(1, "ذكرني بعد دقيقة أشرب مي")
    out, send = await collect()
    clock[0] = NOW + 120
    assert await r.deliver_due(send) == 1 and await r.deliver_due(send) == 0


class Clock:
    t = datetime(2026, 12, 8, 10, 0, tzinfo=TZ).timestamp()

    def __call__(self):
        return self.t


class AR:
    def __init__(self, p):
        self.p = p

    async def complete_structured(self, msgs, model, kind="fast", **k):
        return self.p


async def test_gold_alert_voice_only_when_asked_and_not_when_held():
    box = {"p": 3700}

    async def pf(unit):
        return box["p"], "src"
    a = Alerts(AlertStore(), AR(ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=3800, voice=True)), pf, None, Clock())
    assert "برسالة صوتية" in await a.try_handle(1, "نبهني برسالة صوتية لما الذهب يوصل 3800")
    a.router.p = ParsedAlert(is_alert=True, kind="below", unit="oz", threshold=3000)
    await a.try_handle(1, "نبهني لما الذهب ينزل تحت 3000")
    texts, voices = [], []

    async def send(cid, t):
        texts.append(t)

    async def vsend(cid, t):
        voices.append(t)
    box["p"] = 3900
    assert await a.check_once(send, vsend) == 1
    assert len(texts) == 1 and len(voices) == 1 and "وصل" in voices[0]
    box["p"] = 2900  # text-only alert fires: no voice
    await a.check_once(send, vsend)
    assert len(texts) == 2 and len(voices) == 1

    # held by focus: no voice follow-up
    b = Alerts(AlertStore(), AR(ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=3800, voice=True)), pf, None, Clock())
    await b.try_handle(1, "نبهني صوت لما الذهب يوصل 3800")
    box["p"] = 3900
    voices.clear()

    async def held(cid, t):
        return False
    await b.check_once(held, vsend)
    assert voices == []

    async def boom(cid, t):
        raise RuntimeError("tts down")
    c = Alerts(AlertStore(), AR(ParsedAlert(is_alert=True, kind="above", unit="oz", threshold=3800, voice=True)), pf, None, Clock())
    await c.try_handle(1, "نبهني صوت لما الذهب يوصل 3800")
    assert await c.check_once(send, boom) == 1  # voice failure never loses the text alert
