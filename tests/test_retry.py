"""6.1.3: retry with exponential backoff (app/retry.py + reminder delivery + nightly backup)."""
from datetime import datetime

from app.reminders import TZ, ParsedReminder, Reminders, ReminderStore
from app.retry import backoff_seconds, with_backoff


def test_backoff_seconds_grows_and_caps():
    assert backoff_seconds(1) == 60 and backoff_seconds(2) == 120 and backoff_seconds(3) == 240
    assert backoff_seconds(20) == 3600  # capped at 1h


async def test_with_backoff_succeeds_after_failures():
    calls, sleeps = [], []

    async def fn():
        calls.append(1)
        if len(calls) < 3:
            raise OSError("flaky")
        return "ok"

    async def fake_sleep(s): sleeps.append(s)
    out = await with_backoff(fn, tries=3, base_s=5, factor=5, sleep=fake_sleep)
    assert out == "ok" and len(calls) == 3 and sleeps == [5, 25]


async def _no_sleep(s):
    pass


async def test_with_backoff_reraises_last_and_respects_transient():
    async def always(): raise ValueError("nope")
    try:
        await with_backoff(always, tries=3, sleep=_no_sleep)
        assert False
    except ValueError:
        pass

    calls = []
    async def permanent(): calls.append(1); raise KeyError("permanent")
    try:
        await with_backoff(permanent, tries=3, sleep=_no_sleep,
                           is_transient=lambda e: not isinstance(e, KeyError))
        assert False
    except KeyError:
        pass
    assert len(calls) == 1  # permanent error: no pointless retries


class FakeRouter:
    async def complete_structured(self, messages, response_model, kind="fast", **kw):
        return ParsedReminder(is_reminder=False)


NOW = datetime(2026, 12, 8, 9, 0, 0, tzinfo=TZ).timestamp()


async def test_failed_send_backs_off_then_recovers():
    clock = [NOW]
    r = Reminders(ReminderStore(), FakeRouter(), clock=lambda: clock[0])
    r.store.add(7, "ادفع الفاتورة", NOW - 10)
    attempts = []

    async def failing(chat, text):
        attempts.append(1)
        raise OSError("telegram down")

    assert await r.deliver_due(failing) == 0 and len(attempts) == 1
    assert await r.deliver_due(failing) == 0 and len(attempts) == 1  # held by backoff, not retried every tick
    clock[0] += 61  # first hold is 60s
    assert await r.deliver_due(failing) == 0 and len(attempts) == 2
    clock[0] += 119  # second hold is 120s: not yet
    assert await r.deliver_due(failing) == 0 and len(attempts) == 2
    clock[0] += 2
    sent = []

    async def ok(chat, text): sent.append((chat, text))
    assert await r.deliver_due(ok) == 1 and sent == [(7, "⏰ تذكير: ادفع الفاتورة")]
    row = r.store.db.execute("SELECT fails, next_retry FROM reminders").fetchone()
    assert row == (0, 0)  # counters reset after the successful send


async def test_backup_retries_with_backoff_before_alerting(tmp_path):
    from app.ops import Health
    from tests.test_ops import FakeRouter, mkdata
    d = mkdata(tmp_path)
    now = [datetime(2026, 12, 8, 3, 10, tzinfo=TZ)]
    calls = []

    def flaky_backup(dd, **k):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("disk busy")
        from app.ops import backup_data
        return backup_data(dd, **k)

    import app.retry as retry_mod
    orig_sleep = None
    async def no_sleep(s): pass
    # patch the module-level default sleep by passing through: Health calls with_backoff with default sleep;
    # instead make delays harmless by monkeypatching asyncio.sleep used inside retry
    import asyncio
    real = asyncio.sleep
    asyncio.sleep = no_sleep
    try:
        h = Health(FakeRouter(), str(d), [1], clock=lambda: now[0], disk_fn=lambda p: 50, backup_fn=flaky_backup)
        ld = [""]
        await h.run_backup_if_due(None, ld)
    finally:
        asyncio.sleep = real
    assert len(calls) == 3 and h.last_backup_error == ""

    calls.clear()
    def always_fail(dd, **k): calls.append(1); raise OSError("dead")
    asyncio.sleep = no_sleep
    try:
        h2 = Health(FakeRouter(), str(d), [1], clock=lambda: now[0], disk_fn=lambda p: 50, backup_fn=always_fail)
        await h2.run_backup_if_due(None, [""])
    finally:
        asyncio.sleep = real
    assert len(calls) == 3 and h2.last_backup_error == "OSError"
