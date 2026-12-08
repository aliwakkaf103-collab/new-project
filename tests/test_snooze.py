"""9.1.3: snooze the reminder that just fired («ذكرني بعد 10 دقايق»)."""
from datetime import datetime

from app.reminders import TZ, ParsedReminder, Reminders, ReminderStore


class FakeRouter:
    async def complete_structured(self, messages, response_model, kind="fast", **kw):
        return ParsedReminder(is_reminder=False)


NOW = datetime(2026, 12, 8, 9, 0, 0, tzinfo=TZ).timestamp()


def make():
    clock = [NOW]
    return Reminders(ReminderStore(), FakeRouter(), clock=lambda: clock[0]), clock


async def fire_one(r, clock, chat=7, task="دفع فاتورة الكهربا"):
    r.store.add(chat, task, clock[0] - 10)
    sent = []

    async def send(c, t):
        sent.append((c, t))

    assert await r.deliver_due(send) == 1
    return sent


async def test_snooze_after_fire_reschedules_same_task():
    r, clock = make()
    await fire_one(r, clock)
    out = await r.try_handle(7, "ذكرني بعد 10 دقايق")
    assert "دفع فاتورة الكهربا" in out and "10 دقايق" in out
    rows = r.store.pending()
    assert len(rows) == 1 and rows[0][2] == "دفع فاتورة الكهربا"
    assert rows[0][3] == clock[0] + 600


async def test_snooze_word_durations():
    r, clock = make()
    await fire_one(r, clock)
    out = await r.try_handle(7, "رجع ذكرني بعد نص ساعة")
    assert "30 دقايق" in out
    assert r.store.pending()[0][3] == clock[0] + 1800
    out = await r.try_handle(7, "ذكرني بعد ربع ساعة")
    dues = sorted(row[3] for row in r.store.pending())  # pending() orders by due
    assert dues == sorted([clock[0] + 1800, clock[0] + 900])  # each snooze stacks one one-shot


async def test_snooze_without_recent_fire_asks_what_to_remind():
    r, _ = make()
    out = await r.try_handle(7, "ذكرني بعد 10 دقايق")
    assert "بشو" in out and r.store.pending() == []


async def test_snooze_stale_fire_asks_what_to_remind():
    r, clock = make()
    await fire_one(r, clock)
    clock[0] += 3 * 3600  # fired 3 hours ago: outside the 2-hour snooze window
    out = await r.try_handle(7, "ذكرني بعد 10 دقايق")
    assert "بشو" in out and r.store.pending() == []


async def test_snooze_is_per_chat():
    r, clock = make()
    await fire_one(r, clock, chat=7)
    out = await r.try_handle(8, "ذكرني بعد 10 دقايق")  # other chat never got a reminder
    assert "بشو" in out and r.store.pending() == []


async def test_snooze_recurring_creates_one_shot_and_keeps_series():
    r, clock = make()
    rid = r.store.add(7, "اشرب مي", clock[0] - 10, "every:120")
    sent = []

    async def send(c, t):
        sent.append((c, t))

    assert await r.deliver_due(send) == 1
    out = await r.try_handle(7, "ذكرني بعد 10 دقايق")
    assert "اشرب مي" in out
    pend = r.store.pending()
    assert len(pend) == 2  # the series' next occurrence + the one-shot snooze
    rec = r.store.recurring(7)
    assert len(rec) == 1 and rec[0][0] == rid  # series untouched


async def test_snooze_arabic_digits():
    r, clock = make()
    await fire_one(r, clock)
    out = await r.try_handle(7, "ذكرني بعد ٢٠ دقيقة")
    assert "20 دقايق" in out
    assert r.store.pending()[0][3] == clock[0] + 1200
