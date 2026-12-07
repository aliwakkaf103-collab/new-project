import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.hooks as H
from app.hooks import Hooks, HookStore, build_hooks_router
from app.reminders import Reminders, ReminderStore
from tests.test_extras import R


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Notes:
    def __init__(self):
        self.rows = []

    def add(self, cid, text):
        self.rows.append((cid, text))
        return len(self.rows)


def setup(allowed=None, router=None):
    allowed = {1, 2} if allowed is None else allowed
    clock = Clock()
    store = HookStore(":memory:", clock)
    router = router or R("translated")

    class RR:
        async def try_handle(self, cid, text):
            return f"ok:{cid}:{text}" if "بكرا" in text else None

    h = Hooks(store, router, RR(), Notes(), lambda c: c in allowed, "https://x.app")
    app = FastAPI()
    app.include_router(build_hooks_router(h))
    return h, TestClient(app), clock, router


def issue(h, cid=1):
    msg = h.handle_command(cid, "اعطيني مفتاح للجوال")
    return next(w for w in msg.split() if w.startswith("ph_"))


def call(c, token, action="translate", text="مرحبا", **kw):
    hdr = {"Authorization": f"Bearer {token}"} if token else {}
    return c.post(f"/hook/{action}", json={"text": text}, headers=hdr, **kw)


def test_token_flow_hashed_per_user_header_only():
    h, c, _, router = setup()
    tok = issue(h)
    assert len(tok) > 40
    raw = sqlite3.connect  # token must never be stored in clear
    del raw
    assert tok not in str(h.store.db.execute("SELECT * FROM hook_tokens").fetchall())
    r = call(c, tok)
    assert r.status_code == 200 and r.json() == {"result": "translated"}
    assert "بيانات" in router.systems[-1]
    assert call(c, "").status_code == 401 and call(c, "ph_wrong").status_code == 401
    assert c.post(f"/hook/translate?token={tok}", json={"text": "x"}).status_code == 401  # URL token is not accepted


def test_admin_token_style_secrets_do_not_work_and_unknown_action_404():
    h, c, _, _ = setup()
    tok = issue(h)
    assert call(c, "some-admin-token-value").status_code == 401
    assert call(c, tok, action="memory").status_code == 404 and call(c, tok, action="shell").status_code == 404


def test_actions_are_bound_to_the_token_owner():
    h, c, _, _ = setup()
    t1, t2 = issue(h, 1), issue(h, 2)
    assert call(c, t1, "remind", "بكرا الساعة 9 اتصل").json()["result"].startswith("ok:1:")
    assert call(c, t2, "remind", "بكرا").json()["result"].startswith("ok:2:")
    assert call(c, t1, "note", "فكرة").json()["result"].startswith("سجلت") and h.notes.rows == [(1, "فكرة")]
    assert "ما فهمت" in call(c, t1, "remind", "شي بلا وقت").json()["result"]


def test_revoke_whitelist_removal_and_limits():
    allowed = {1}
    h, c, _, _ = setup(allowed)
    tok = issue(h)
    allowed.discard(1)
    assert call(c, tok).status_code == 401  # removed from the whitelist = token dead
    allowed.add(1)
    assert call(c, tok).status_code == 200
    assert "ألغيت 1" in h.handle_command(1, "الغي مفاتيح الجوال")
    assert call(c, tok).status_code == 401
    for _ in range(3):
        issue(h)
    assert "للحد" in h.handle_command(1, "سوي مفتاح للجوال")
    assert "3 مفتاح" in h.handle_command(1, "شو مفاتيح الجوال")
    assert h.handle_command(1, "شو الطقس") is None


def test_rate_limit_and_failed_auth_lockout_and_audit():
    h, c, clock, _ = setup()
    tok = issue(h)
    codes = [call(c, tok).status_code for _ in range(H.RATE + 2)]
    assert codes[:H.RATE] == [200] * H.RATE and codes[-1] == 429
    clock.t += 61
    assert call(c, tok).status_code == 200
    bad = [call(c, "ph_nope").status_code for _ in range(H.FAIL_RATE + 3)]
    assert bad[-1] == 429
    assert h.store.db.execute("SELECT COUNT(*) FROM hook_log WHERE ok=1").fetchone()[0] >= H.RATE
    assert "text" not in [r[1] for r in h.store.db.execute("PRAGMA table_info(hook_log)")]  # no content is logged


def test_body_limits_and_backend_failure_is_generic():
    class Boom(R):
        async def complete(self, *a, **k):
            raise RuntimeError("secret provider detail")

    h, c, _, _ = setup(router=Boom())
    tok = issue(h)
    assert call(c, tok, text="x" * (H.MAX_TEXT + 1)).status_code == 422
    r = call(c, tok)
    assert r.status_code == 502 and "secret" not in r.text


async def test_telegram_handler_answers_token_directly_not_through_assistant():
    from types import SimpleNamespace as NS

    from bots.telegram_bot import build_router
    h, _, _, _ = setup()
    sent, asked = [], []

    class A:
        async def reply(self, *a, **k):
            asked.append(a)
            return "x"

    class Msg(NS):
        async def answer(self, t, **k):
            sent.append(t)

    r = build_router(A(), [1], hooks=h)
    fn = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    await fn(Msg(chat=NS(id=1), text="اعطيني مفتاح للجوال", from_user=None, bot=None))
    assert "ph_" in sent[0] and asked == []
    assert Reminders and ReminderStore
