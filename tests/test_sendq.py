import asyncio

from app.sendq import SendQueue


class FloodError(Exception):
    def __init__(self, retry_after):
        super().__init__("flood")
        self.retry_after = retry_after


class Sender:
    def __init__(self, fail_times=0, flood_wait=5.0):
        self.got, self.fail_times, self.flood_wait = [], fail_times, flood_wait

    async def __call__(self, chat_id, text):
        self.got.append((chat_id, text))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise FloodError(self.flood_wait) if self.flood_wait else RuntimeError("boom")


async def test_order_is_preserved():
    s, q = Sender(), None
    q = SendQueue(s)
    for i in range(5):
        await q(1, f"رسالة {i}")
    await q.flush()
    assert [t for _c, t in s.got] == [f"رسالة {i}" for i in range(5)]


async def test_flood_control_pauses_and_retries_the_same_message():
    s = Sender(fail_times=2, flood_wait=3.0)
    slept = []

    async def fake_sleep(t): slept.append(t)

    q = SendQueue(s, sleep=fake_sleep)
    await q(1, "مهمة خلصت")
    await q.flush()
    assert ("1", "مهمة خلصت") in [(str(c), t) for c, t in s.got] and q.dropped == 0
    assert slept == [3.5, 3.5]  # retry_after + safety margin, once per flood answer


async def test_flood_limited_beyond_max_attempts_is_dropped_and_counted():
    s = Sender(fail_times=10, flood_wait=1.0)
    q = SendQueue(s, sleep=lambda t: asyncio.sleep(0))
    await q(1, "x")
    await q.flush()
    assert q.dropped == 1 and len(s.got) == 3  # three attempts, then drop


async def test_a_permanent_failure_does_not_kill_the_queue():
    s = Sender(fail_times=1, flood_wait=0)  # RuntimeError, no retry_after
    q = SendQueue(s)
    await q(1, "بتفشل")
    await q(1, "بتوصل")
    await q.flush()
    assert s.got[-1] == (1, "بتوصل") and q.dropped == 1


async def test_full_queue_drops_new_messages_and_counts_them():
    gate = asyncio.Event()

    async def slow(chat_id, text):
        await gate.wait()

    q = SendQueue(slow, maxlen=3)
    await q(1, "أولى")  # picked up by the worker, stuck on the gate (still occupying its slot)
    await asyncio.sleep(0)
    for i in range(2):
        await q(1, f"محشورة {i}")
    await q(1, "زيادة")
    await q(1, "زيادة تانية")
    assert q.dropped == 2 and len(q.q) == 3
    gate.set()
    await q.flush()
