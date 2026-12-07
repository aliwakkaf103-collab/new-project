import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.access import AllowList, ConversationLog, WhitelistSkill
from app.brain.router import Candidate, ModelRouter
from app.config import Settings
from app.main import create_app
from tests.test_telegram import FakeBot

ADMIN = 111111111
TOKEN = "Adm1n" + "k3y9" * 15


def run(c):
    return asyncio.run(c)


def test_seed_then_stored_list_wins(tmp_path):
    db = tmp_path / "a.db"
    a = AllowList(db, [ADMIN, 222222222], [ADMIN])
    assert a.ids == {ADMIN, 222222222}
    a.remove(222222222)
    a2 = AllowList(db, [ADMIN, 222222222, 333333333], [ADMIN])  # env seed ignored after first run
    assert a2.ids == {ADMIN}


def test_admin_add_remove_list_and_persist(tmp_path):
    db = tmp_path / "a.db"
    a = AllowList(db, [ADMIN], [ADMIN])
    sk = WhitelistSkill(a)
    assert "ضفت 444444444" in run(sk.try_handle(ADMIN, "ضيف 444444444"))
    assert "موجود" in run(sk.try_handle(ADMIN, "ضيف 444444444"))
    assert "444444444" in run(sk.try_handle(ADMIN, "اعرض القائمة")) and "(المالك)" in run(sk.try_handle(ADMIN, "اعرض القائمة"))
    assert 444444444 in AllowList(db, [], [ADMIN]).ids  # persisted across restarts
    assert "شلت 444444444" in run(sk.try_handle(ADMIN, "شيل 444444444"))
    assert 444444444 not in a.ids
    assert "ما بينشال" in run(sk.try_handle(ADMIN, f"شيل {ADMIN}")) and ADMIN in a.ids


def test_non_admin_is_refused_and_nothing_changes(tmp_path):
    a = AllowList(tmp_path / "a.db", [ADMIN, 222222222], [ADMIN])
    sk = WhitelistSkill(a)
    r = run(sk.try_handle(222222222, "ضيف 555555555"))
    assert "للمالك" in r and 555555555 not in a.ids
    assert "للمالك" in run(sk.try_handle(222222222, f"شيل {ADMIN}")) and ADMIN in a.ids
    assert run(sk.try_handle(ADMIN, "كيفك اليوم")) is None and run(sk.try_handle(ADMIN, "احذف مفتاح groq")) is None


def test_live_filter_follows_whitelist_without_restart(tmp_path):
    from bots.telegram_bot import build_router
    a = AllowList(tmp_path / "a.db", [ADMIN], [ADMIN])
    r = build_router(SimpleNamespace(prefs=None), a)
    f = r.message._handler.filters[0] if hasattr(r.message, "_handler") else None
    flt = (f.callback if f else None)
    m = SimpleNamespace(from_user=SimpleNamespace(id=777777777))
    assert flt is not None and flt(m) is False
    a.add(777777777)
    assert flt(m) is True
    a.remove(777777777)
    assert flt(m) is False


def test_conversation_log_redacts_and_orders(tmp_path):
    cl = ConversationLog(tmp_path / "c.db")
    k = "gsk_" + "Qw8" * 14
    cl.add(1, "اول", "رد1")
    cl.add(2, f"مفتاحي {k}", "رد2")
    cl.add(1, "ثالث", "رد3")
    rows = cl.recent(10)
    assert [r["user"] for r in rows][0] == "ثالث" and all(k not in r["user"] for r in rows)
    assert len(cl.recent(2)) == 2 and len(cl.recent(10, chat_id=2)) == 1 and len(cl.recent(10, exclude_chat=1)) == 1


def build_app(tmp_path):
    async def comp(model, messages, **kw):
        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "رد البوت"})()})()]
            usage = None
        return R()
    s = Settings(telegram_webhook_secret="sec", admin_api_token=TOKEN, data_dir=str(tmp_path), telegram_allowed_user_ids=[ADMIN],
                 _env_file=None)
    return TestClient(create_app(s, ModelRouter({"fast": [Candidate("p", "m")], "deep": [Candidate("p", "m")]}, completion=comp), FakeBot()))


def test_admin_conversations_endpoint(tmp_path):
    c = build_app(tmp_path)
    H = {"Authorization": f"Bearer {TOKEN}"}
    assert c.get("/admin/conversations").status_code == 401
    assert c.get("/admin/conversations", headers={"Authorization": "Bearer nope"}).status_code == 401
    c.post("/admin/ask", json={"message": "سؤال من الادارة"}, headers=H)
    assert c.get("/admin/conversations", headers=H).json()["count"] == 0  # admin chats hidden by default
    j = c.get("/admin/conversations?include_admin=true&limit=5", headers=H).json()
    assert j["count"] == 1 and j["conversations"][0]["user"] == "سؤال من الادارة" and j["conversations"][0]["bot"] == "رد البوت"
    assert TOKEN not in str(j)
