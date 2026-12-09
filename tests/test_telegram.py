import itertools
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.brain.router import Candidate, ModelRouter
from app.config import Settings
from app.main import create_app
from bots.telegram_bot import split_message


def test_split_short_and_empty():
    assert split_message("hello") == ["hello"]
    assert split_message("   ") == []


def test_split_long_respects_limit_and_keeps_content():
    text = " ".join(["كلمة"] * 3000)
    parts = split_message(text, 4096)
    assert all(len(p) <= 4096 for p in parts) and len(parts) > 1
    assert " ".join(parts).split() == text.split()


def test_split_no_spaces():
    parts = split_message("x" * 9000, 4096)
    assert [len(p) for p in parts] == [4096, 4096, 808]


class FakeBot:
    def __init__(self):
        self.sent = []
        self.actions = []
        self.id = 1
        self.session = SimpleNamespace(close=self._close)

    async def _close(self):
        pass

    async def send_chat_action(self, chat_id, action, **kw):
        self.actions.append(chat_id)

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=1)

    async def __call__(self, method, *a, **kw):
        # aiogram dispatches Bot methods through bot(method); capture sendMessage / chat action
        name = type(method).__name__
        if name == "SendMessage":
            self.sent.append((method.chat_id, method.text))
        elif name == "SendChatAction":
            self.actions.append(method.chat_id)
        return SimpleNamespace(message_id=1)


_ids = itertools.count(1000)  # real Telegram update_ids are unique and increasing; dedup stores them


def make_client(allowed=(7,), reply="مرحبا", tmp_path=None):
    import tempfile
    async def comp(model, messages, **kw):
        class R:
            choices = [SimpleNamespace(message=SimpleNamespace(content=reply))]
            usage = SimpleNamespace(total_tokens=3)
        return R()

    router = ModelRouter({"fast": [Candidate("p", "m")]}, completion=comp)
    s = Settings(telegram_allowed_user_ids=list(allowed), telegram_webhook_secret="sec", data_dir=tempfile.mkdtemp(), _env_file=None)
    bot = FakeBot()
    return TestClient(create_app(s, router, bot)), bot


def upd(uid, text, uid_chat=None):
    return {"update_id": next(_ids), "message": {"message_id": 5, "date": 1700000000,
            "chat": {"id": uid_chat or uid, "type": "private"},
            "from": {"id": uid, "is_bot": False, "first_name": "t"}, "text": text}}


H = {"X-Telegram-Bot-Api-Secret-Token": "sec"}


def test_health():
    c, _ = make_client()
    r = c.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_webhook_rejects_bad_secret():
    c, _ = make_client()
    assert c.post("/telegram/webhook", json=upd(7, "hi")).status_code == 403
    assert c.post("/telegram/webhook", json=upd(7, "hi"), headers={"X-Telegram-Bot-Api-Secret-Token": "no"}).status_code == 403


def test_allowed_user_gets_reply():
    c, bot = make_client()
    assert c.post("/telegram/webhook", json=upd(7, "اشرحلي شو يعني احتكاك"), headers=H).status_code == 200
    assert (7, "مرحبا") in bot.sent


def test_stranger_is_ignored():
    c, bot = make_client()
    assert c.post("/telegram/webhook", json=upd(99, "hi"), headers=H).status_code == 200
    assert bot.sent == []


def test_empty_allowlist_blocks_everyone():
    c, bot = make_client(allowed=())
    c.post("/telegram/webhook", json=upd(7, "hi"), headers=H)
    assert bot.sent == []


def test_reset_command():
    c, bot = make_client()
    c.post("/telegram/webhook", json=upd(7, "/reset"), headers=H)
    assert any("جديدة" in t for _, t in bot.sent)


def test_app_starts_with_lifespan_and_background_loops(tmp_path):
    """Regression: startup (lifespan) must create every background loop. A route named like a local object once broke this."""
    import asyncio

    async def comp(model, messages, **kw):
        raise RuntimeError("no model needed")

    router = ModelRouter({"fast": [Candidate("p", "m")]}, completion=comp)
    s = Settings(telegram_allowed_user_ids=[7], telegram_webhook_secret="sec", data_dir=str(tmp_path), _env_file=None)
    bot = FakeBot()
    created = []
    real = asyncio.create_task

    def spy(coro, *a, **k):
        t = real(coro, *a, **k)
        created.append(t)
        return t

    asyncio.create_task = spy
    try:
        with TestClient(create_app(s, router, bot)) as c:
            assert c.get("/health").json()["status"] == "ok"
            assert len(created) >= 5  # reminders, alerts, brief, expiry, health
            assert not any(t.done() and t.exception() for t in created if t.done() and not t.cancelled())
    finally:
        asyncio.create_task = real


def test_split_never_cuts_a_url():
    url = "https://accounts.google.com/o/oauth2/auth?client_id=x&state=" + "s" * 200
    text = "شرح طويل " + "كلمة " * 900 + "\n\n" + url + "\n\nملاحظة أخيرة " + "نص " * 300
    for chunk in split_message(text):
        assert "http" not in chunk or url in chunk, f"URL cut: ...{chunk[-80:]}"
    assert any(url in c for c in split_message(text))  # the URL arrives whole


def test_url_longer_than_the_limit_stands_alone():
    url = "https://example.com/" + "x" * 5000
    parts = split_message("مقدمة قصيرة " + url + " خاتمة قصيرة")
    assert any(url in p for p in parts)


def test_oauth_link_is_its_own_paragraph():
    import asyncio
    from types import SimpleNamespace

    from app.gcal import CalendarSkill
    cal = SimpleNamespace(enabled=True, auth_url=lambda cid: "https://accounts.google.com/o/oauth2/auth?state=" + "s" * 40)
    out = asyncio.run(CalendarSkill(cal).try_handle(7, "اربط التقويم"))
    assert "\n\nhttps://accounts.google.com" in out


def test_invite_flow_end_to_end_through_the_webhook():
    import re
    c, bot = make_client()
    c.post("/telegram/webhook", json=upd(7, "سوي دعوة"), headers=H)
    code = re.search(r"KR-[A-Z2-9]{10}", " ".join(t for _, t in bot.sent)).group(0)
    bot.sent.clear()
    c.post("/telegram/webhook", json=upd(99, "مرحبا"), headers=H)
    assert bot.sent == []  # stranger without a code: silent
    c.post("/telegram/webhook", json=upd(99, code), headers=H)
    assert any(cid == 99 and "I agree" in t for cid, t in bot.sent)
    c.post("/telegram/webhook", json=upd(99, "موافق"), headers=H)
    assert any(cid == 99 and "Welcome" in t for cid, t in bot.sent)
    bot.sent.clear()
    c.post("/telegram/webhook", json=upd(99, "اشرحلي شو يعني احتكاك"), headers=H)
    assert (99, "مرحبا") in bot.sent  # now a normal user: the model answer arrives
    c.post("/telegram/webhook", json=upd(98, code), headers=H)
    assert not any(cid == 98 and "I agree" in t for cid, t in bot.sent)  # the code is single-use
