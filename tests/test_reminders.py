import asyncio
from datetime import datetime

import pytest

from app.reminders import TZ, ParsedReminder, Reminders, ReminderStore


class FakeRouter:
    def __init__(self, parsed):
        self.parsed = parsed

    async def complete_structured(self, messages, response_model, kind="fast", **kw):
        self.sys = messages[0]["content"]
        return self.parsed


NOW = datetime(2026, 12, 7, 18, 0, tzinfo=TZ).timestamp()


def make(parsed):
    clock = [NOW]
    r = Reminders(ReminderStore(), FakeRouter(parsed), clock=lambda: clock[0])
    return r, clock


async def test_not_a_reminder_skips_llm():
    r, _ = make(ParsedReminder(is_reminder=True, task="x", due_iso="2026-12-08T09:00:00+03:00"))
    assert await r.try_handle(1, "كيف الطقس؟") is None
    assert not hasattr(r.router, "sys")


async def test_reminder_saved_and_delivered_once():
    r, clock = make(ParsedReminder(is_reminder=True, task="دفع فاتورة الكهربا", due_iso="2026-12-08T09:00:00+03:00"))
    out = await r.try_handle(7, "ذكرني بكرا ٩ الصبح أدفع فاتورة الكهربا")
    assert "2026-12-08 09:00" in out and "دفع فاتورة الكهربا" in out
    sent = []

    async def send(chat, text):
        sent.append((chat, text))

    assert await r.deliver_due(send) == 0  # not yet
    clock[0] = datetime(2026, 12, 8, 9, 0, 5, tzinfo=TZ).timestamp()
    assert await r.deliver_due(send) == 1 and sent == [(7, "⏰ تذكير: دفع فاتورة الكهربا")]
    assert await r.deliver_due(send) == 0  # never twice


async def test_past_time_rejected_and_not_stored():
    r, _ = make(ParsedReminder(is_reminder=True, task="x", due_iso="2026-12-07T10:00:00+03:00"))
    assert "فات" in await r.try_handle(1, "ذكرني أمس")
    assert r.store.pending() == []


async def test_empty_task_asks_instead_of_saving():
    """Live bug (3:56): «ذكّرني بكرا» with no task saved an empty reminder. It must ask what to remind."""
    r, _ = make(ParsedReminder(is_reminder=True, task="", due_iso="2026-12-08T09:00:00+03:00"))
    out = await r.try_handle(1, "ذكّرني بكرا")
    assert "بشو" in out and r.store.pending() == []


async def test_bare_reminder_asks_without_calling_the_model():
    """Live bug (4:06): a bare «ذكّرني بكرا» fell through to the model, which invented a task («الساعة ٩
    أتصل بماما») and the fuzzy suggester echoed it. Bare requests must short-circuit deterministically."""
    class NoCall:
        async def complete_structured(self, *a, **k):
            raise AssertionError("the model must not be called for a bare reminder")

    r = Reminders(ReminderStore(), NoCall(), clock=lambda: NOW)
    for phrase in ("ذكّرني بكرا", "ذكرني الساعة ٩", "فكرني الصبح", "ذكّرني بكرا الساعة ٩ الصبح", "ذكّرني الجمعة"):
        out = await r.try_handle(1, phrase)
        assert out and "بشو" in out, phrase
    assert r.store.pending() == []


async def test_reminder_with_task_still_reaches_the_model():
    """The bare short-circuit must not swallow real tasks, even ones next to time words and weekdays."""
    r, _ = make(ParsedReminder(is_reminder=True, task="اتصل بالدكتور", due_iso="2026-12-11T09:00:00+03:00"))
    out = await r.try_handle(1, "ذكّرني الجمعة الساعة ٩ اتصل بالدكتور")
    assert "اتصل بالدكتور" in out and len(r.store.pending()) == 1


async def test_echoed_trigger_task_asks_instead_of_saving():
    """The model echoing «ذكّرني بكرا» as the task is not a task either."""
    r, _ = make(ParsedReminder(is_reminder=True, task="ذكّرني بكرا", due_iso="2026-12-08T09:00:00+03:00"))
    out = await r.try_handle(1, "ذكّرني بكرا")
    assert "بشو" in out and r.store.pending() == []


async def test_task_with_content_still_saves():
    r, _ = make(ParsedReminder(is_reminder=True, task="اتصل بالدكتور", due_iso="2026-12-08T09:00:00+03:00"))
    out = await r.try_handle(1, "ذكّرني بكرا اتصل بالدكتور")
    assert "اتصل بالدكتور" in out and len(r.store.pending()) == 1


async def test_failed_send_retries():
    r, clock = make(ParsedReminder(is_reminder=True, task="t", due_iso="2026-12-07T19:00:00+03:00"))
    await r.try_handle(1, "remind me at 7pm")
    clock[0] = NOW + 3700
    n = {"c": 0}

    async def flaky(chat, text):
        n["c"] += 1
        if n["c"] == 1:
            raise RuntimeError("net")

    assert await r.deliver_due(flaky) == 0
    assert await r.deliver_due(flaky) == 0  # the claim hold (5 min) blocks a tight-loop retry (item 7)
    clock[0] += 301
    assert await r.deliver_due(flaky) == 1  # retried after the hold


async def test_parse_failure_falls_back_to_chat():
    class Boom:
        async def complete_structured(self, *a, **k):
            raise RuntimeError("x")

    r = Reminders(ReminderStore(), Boom(), clock=lambda: NOW)
    assert await r.try_handle(1, "ذكرني بكرا اتصل بالدكتور") is None  # with-task: parse failure falls back


def test_fmt_local_shows_the_weekday():

    from app.reminders import fmt_local
    ts = datetime(2026, 12, 9, 14, 0, tzinfo=TZ).timestamp()  # a Wednesday
    out = fmt_local(ts)
    assert out.startswith("الأربعاء") and "2026-12-09 14:00" in out


def test_weekday_mismatch_is_caught_by_computation():
    import asyncio

    from app.reminders import ParsedReminder, Reminders

    class R:
        async def complete_structured(self, msgs, model, kind="fast", **kw):
            return ParsedReminder(is_reminder=True, task="أدفع الفاتورة", due_iso="2026-12-10T09:00:00+03:00", repeat="", ask=False)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=TZ).timestamp()
    r = Reminders(ReminderStore(":memory:"), R(), clock=lambda: now)
    # «الجمعة» named, parser said Thursday 2026-12-10: refused, correct Friday offered, nothing saved
    out = asyncio.run(r.try_handle(7, "ذكرني أدفع الفاتورة يوم الجمعة الساعة 9"))
    assert "الجمعة" in out and "تقصد" in out and "2026-12-11" in out
    assert r.store.pending() == []


def test_weekday_match_saves_normally():
    import asyncio

    from app.reminders import ParsedReminder, Reminders

    class R:
        async def complete_structured(self, msgs, model, kind="fast", **kw):
            return ParsedReminder(is_reminder=True, task="أدفع الفاتورة", due_iso="2026-12-11T09:00:00+03:00", repeat="", ask=False)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=TZ).timestamp()
    store = ReminderStore(":memory:")
    r = Reminders(store, R(), clock=lambda: now)
    out = asyncio.run(r.try_handle(7, "ذكرني أدفع الفاتورة يوم الجمعة الساعة 9"))
    assert "رح ذكّرك" in out and "الجمعة" in out and store.pending()


def test_bare_aHad_is_not_a_weekday():
    from app.reminders import mentioned_weekday
    assert mentioned_weekday("ذكرني اسأل احد الشباب بكرا") is None
    assert mentioned_weekday("ذكرني يوم الاحد") == 6


async def test_date_without_time_defaults_to_9am_never_midnight():
    """Live 5:28: «ذكّرني بكرا اتصل بالدكتور» was saved for 00:00. No clock time in the text means
    09:00 Damascus, and the confirmation says so."""
    r, _ = make(ParsedReminder(is_reminder=True, task="اتصل بالدكتور", due_iso="2026-12-08T00:00:00+03:00"))
    out = await r.try_handle(7, "ذكّرني بكرا اتصل بالدكتور")
    assert "2026-12-08 09:00" in out and "الساعة ٩ الصبح" in out and "00:00" not in out
    _, _, due = r.store.info(1)
    assert datetime.fromtimestamp(due, TZ).hour == 9


async def test_explicit_midnight_is_kept():
    """«الساعة ١٢ بالليل» is a real midnight request: the explicit time wins, no defaulting."""
    r, _ = make(ParsedReminder(is_reminder=True, task="سحب المي", due_iso="2026-12-08T00:00:00+03:00"))
    out = await r.try_handle(7, "ذكّرني بكرا الساعة ١٢ بالليل أسحب المي")
    assert "2026-12-08 00:00" in out and "الساعة ٩ الصبح" not in out


async def test_daypart_not_confused_with_default():
    """«بكرا الصبح» carries a daypart; a 09:00 parse passes through without the default note."""
    r, _ = make(ParsedReminder(is_reminder=True, task="اتصل بالدكتور", due_iso="2026-12-08T09:00:00+03:00"))
    out = await r.try_handle(7, "ذكّرني بكرا الصبح اتصل بالدكتور")
    assert "الساعة ٩ الصبح" not in out


async def test_every_two_hours_reschedules_by_interval():
    """6.1.1: «كل ساعتين ذكّرني اشرب مي» — an interval repeat, first slot now+120min, next +120 again."""
    r, clock = make(ParsedReminder(is_reminder=True, task="اشرب مي", due_iso="2026-12-08T10:00:00+03:00", repeat="every:120"))
    out = await r.try_handle(7, "ذكّرني كل ساعتين اشرب مي")
    assert "كل ساعتين" in out and "2026-12-07 20:00" in out  # deterministic: now (18:00) + 2h
    sent = []

    async def send(chat, text):
        sent.append((chat, text))

    clock[0] = datetime(2026, 12, 7, 20, 0, 5, tzinfo=TZ).timestamp()
    assert await r.deliver_due(send) == 1
    _, _, due = r.store.info(1)
    assert datetime.fromtimestamp(due, TZ) == datetime(2026, 12, 7, 22, 0, tzinfo=TZ)  # +2h, not next day


async def test_every_repeat_survives_a_missed_window():
    """If the bot was down past several slots, the next one is still in the future, same interval."""
    r, clock = make(ParsedReminder(is_reminder=True, task="اشرب مي", due_iso="2026-12-08T10:00:00+03:00", repeat="every:30"))
    clock[0] = datetime(2026, 12, 8, 10, 0, tzinfo=TZ).timestamp()
    await r.try_handle(7, "ذكّرني كل نص ساعة اشرب مي")  # first slot 10:30
    sent = []

    async def send(chat, text):
        sent.append((chat, text))

    clock[0] = datetime(2026, 12, 8, 11, 50, tzinfo=TZ).timestamp()  # 80 min later: 10:30,11:00,11:30 missed
    assert await r.deliver_due(send) == 1
    _, _, due = r.store.info(1)
    assert datetime.fromtimestamp(due, TZ) == datetime(2026, 12, 8, 12, 0, tzinfo=TZ)


async def test_bogus_interval_drops_the_repeat():
    """every:2 would spam (loop ticks are seconds); anything under 5 minutes becomes a one-shot."""
    r, _ = make(ParsedReminder(is_reminder=True, task="x", due_iso="2026-12-08T10:00:00+03:00", repeat="every:2"))
    out = await r.try_handle(7, "ذكّرني كل دقيقتين اشرب مي")
    assert "كل يوم" not in out and "كل ساعتين" not in out and "دقيقة" not in out.split("ذكّرك:")[-1]


def test_interval_parse_is_deterministic_at_any_clock_time():
    """Live 5:55: «كل ساعتين» intermittently answered «هالوقت فات» depending on the time of day.
    The interval layer is rule-based now: 240 runs at varied clocks, due is always now+2h, no model."""
    from datetime import timedelta as td
    for i in range(240):
        moment = datetime(2026, 1, 1, tzinfo=TZ) + td(minutes=37 * i)  # every corner of the clock
        r, clock = make(ParsedReminder(is_reminder=False))
        clock[0] = moment.timestamp()
        out = asyncio.run(r.try_handle(7, "ذكّرني كل ساعتين اشرب مي"))
        assert out and "كل ساعتين" in out and "هالوقت فات" not in out, (moment, out)
        _, _, due = r.store.info(1)  # each make() has its own fresh store: one row, id 1
        assert due == moment.timestamp() + 7200, (moment, due)
        assert not hasattr(r.router, "sys")  # the model was never called


def test_every_phrase_variants():
    from app.reminders import every_phrase
    assert every_phrase("كل ساعة")[0] == 60
    assert every_phrase("كل ساعتين")[0] == 120
    assert every_phrase("كل نص ساعة")[0] == 30
    assert every_phrase("كل ربع ساعة")[0] == 15
    assert every_phrase("كل ٤٥ دقيقة")[0] == 45
    assert every_phrase("كل ٣ ساعات")[0] == 180
    assert every_phrase("كل دقيقتين")[0] is None  # under the 5-minute floor: model path
    assert every_phrase("بكرا الصبح")[0] is None


@pytest.mark.parametrize("t", ["ذكرني بكرة الساعة 9", "وذكرني بالدواء", "ذكّرني بعد ساعة", "نبهني الساعة 7", "اسألني كل يوم شو أكلت", "يلا ذكرني"])
def test_reminder_verbs_at_word_start_still_trigger(t):
    from app.reminders import TRIGGER
    assert TRIGGER.search(t)


@pytest.mark.parametrize("t", ["هالأغنية بتذكرني بأيام الطفولة", "ما بدي أحد يذكرني بالموضوع", "تذكرني بجدي"])
def test_verbs_inside_another_word_are_not_reminder_requests(t):
    from app.reminders import TRIGGER
    assert not TRIGGER.search(t)
