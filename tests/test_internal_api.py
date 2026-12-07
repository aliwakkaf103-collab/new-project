import asyncio


def build():
    from fastapi.testclient import TestClient

    from app.brain.router import Candidate, ModelRouter
    from app.capabilities import CapabilityStore, Escalator
    from app.config import Settings
    from app.main import create_app
    from tests.test_telegram import FakeBot

    store = CapabilityStore()
    esc = Escalator(store, None)
    s = Settings(telegram_webhook_secret="sec", internal_api_secret="int", _env_file=None)
    bot = FakeBot()
    c = TestClient(create_app(s, ModelRouter({"fast": [Candidate("p", "m")]}), bot, escalator=esc))
    rid = asyncio.run(esc.file(7699273772, "احجزلي طيارة", "حجز طيران"))
    return c, bot, rid


H = {"X-Internal-Secret": "int"}


def test_requires_secret():
    c, _, _ = build()
    assert c.get("/internal/capability-requests").status_code == 403
    assert c.get("/internal/capability-requests", headers={"X-Internal-Secret": "sec"}).status_code == 403


def test_lists_open_with_fields():
    c, _, rid = build()
    r = c.get("/internal/capability-requests", headers=H).json()["requests"]
    assert len(r) == 1 and r[0]["id"] == rid and r[0]["message"] == "احجزلي طيارة"
    assert r[0]["need"] == "حجز طيران" and r[0]["chat_id"] == 7699273772 and r[0]["status"] == "open"


def test_ack_hides_from_open_and_done_notifies_ali():
    c, bot, rid = build()
    assert c.post(f"/internal/capability-requests/{rid}/ack", headers=H).json()["status"] == "acked"
    assert c.get("/internal/capability-requests", headers=H).json()["requests"] == []
    assert len(c.get("/internal/capability-requests?status=acked", headers=H).json()["requests"]) == 1
    assert c.post(f"/internal/capability-requests/{rid}/done", headers=H).status_code == 200
    assert any("جاهز" in t and "احجزلي طيارة" in t for _, t in bot.sent)
    assert c.get("/internal/capability-requests?status=done", headers=H).json()["requests"][0]["status"] == "done"


def test_unknown_id_and_bad_status():
    c, _, _ = build()
    assert c.post("/internal/capability-requests/nope/ack", headers=H).status_code == 404
    assert c.get("/internal/capability-requests?status=x", headers=H).status_code == 400


def test_disabled_without_any_secret():
    from fastapi.testclient import TestClient

    from app.brain.router import Candidate, ModelRouter
    from app.capabilities import CapabilityStore, Escalator
    from app.config import Settings
    from app.main import create_app
    from tests.test_telegram import FakeBot
    s = Settings(_env_file=None)
    c = TestClient(create_app(s, ModelRouter({"fast": [Candidate("p", "m")]}), FakeBot(),
                              escalator=Escalator(CapabilityStore(), None)))
    assert c.get("/internal/capability-requests", headers=H).status_code == 503
