"""Item 7 residual: atomic reminder claim — a redeploy overlap (old + new worker) sends once."""
import asyncio

from app.reminders import CLAIM_HOLD_S, Reminders, ReminderStore


def test_claim_one_winner(tmp_path):
    p = tmp_path / "r.db"
    a, b = ReminderStore(p), ReminderStore(p)  # two connections, as in overlapping deploys
    rid = a.add(1, "مهمة", 100.0)
    now = [200.0]
    assert a.claim(rid, now[0]) is True
    assert b.claim(rid, now[0]) is False  # loser sees the fresh claim
    assert a.due(now[0]) == [] and b.due(now[0]) == []  # claimed rows leave the due list
    now[0] += CLAIM_HOLD_S + 1
    assert b.claim(rid, now[0]) is True  # stale claim expires: retry possible


def test_failed_send_retries_after_hold_not_tight_loop(tmp_path):
    p = tmp_path / "r.db"
    store = ReminderStore(p)
    store.add(1, "مهمة", 100.0)
    now = [200.0]
    rem = Reminders(store, None, clock=lambda: now[0])
    calls = []

    async def bad_send(chat_id, text):
        calls.append(text)
        raise RuntimeError("telegram down")

    assert asyncio.run(rem.deliver_due(bad_send)) == 0
    assert len(calls) == 1
    now[0] += 15  # next tick: the claim still holds, no tight-loop retry
    assert asyncio.run(rem.deliver_due(bad_send)) == 0
    assert len(calls) == 1
    now[0] += CLAIM_HOLD_S + 1
    assert asyncio.run(rem.deliver_due(bad_send)) == 0
    assert len(calls) == 2  # retried after the hold


def test_success_clears_claim(tmp_path):
    p = tmp_path / "r.db"
    store = ReminderStore(p)
    store.add(1, "مرة وحدة", 100.0)
    now = [200.0]
    rem = Reminders(store, None, clock=lambda: now[0])
    sent = []

    async def ok_send(chat_id, text):
        sent.append(text)

    assert asyncio.run(rem.deliver_due(ok_send)) == 1
    assert store.due(now[0] + CLAIM_HOLD_S + 1) == []  # sent, never again


def test_recurring_catchup_still_skips_missed_slots(tmp_path):
    p = tmp_path / "r.db"
    store = ReminderStore(p)
    rid = store.add(1, "يومي", 100.0, repeat="daily")
    now = [100.0 + 3 * 86400 + 10]  # bot was down 3 days
    rem = Reminders(store, None, clock=lambda: now[0])
    sent = []

    async def ok_send(chat_id, text):
        sent.append(text)

    assert asyncio.run(rem.deliver_due(ok_send)) == 1
    assert len(sent) == 1  # one catch-up ping, not three
    _repeat, _ask, due = store.info(rid)
    assert due > now[0]  # next future slot
