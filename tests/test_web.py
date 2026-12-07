import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web import MAX_TRIES, WebAuth, WebStore, build_web_router

H = {"X-Requested-With": "web-chat"}


class Assistant:
    def __init__(self): self._hist, self.calls = {5: [{"role": "user", "content": "قديم"}, {"role": "assistant", "content": "**رد** قديم"}]}, []

    async def reply(self, cid, text):
        self.calls.append((cid, text))
        return "### جواب\n* نقطة"


class Prof:
    def name(self, c): return "علي"
    def bot_name(self, c): return "كورونا"


def mk(allowed=None, now=None):
    sent, store, t = [], WebStore(":memory:"), now or [1000.0]
    allowed = {5} if allowed is None else allowed
    a = Assistant()

    async def send_code(cid, code): sent.append((cid, code))
    app = FastAPI()
    app.include_router(build_web_router(a, allowed, store, send_code, Prof(), lambda s: s.startswith("sk-"), "https://x.example", clock=lambda: t[0]))
    return TestClient(app, base_url="https://x.example"), a, sent, store, allowed, t, app


def login(c, sent):
    assert c.post("/web/api/code", json={"chat_id": 5}).status_code == 200
    r = c.post("/web/api/verify", json={"chat_id": 5, "code": sent[-1][1]})
    assert r.status_code == 200
    return r


def test_page_served_with_security_headers_and_no_external_assets():
    c, *_ = mk()
    for path in ("/chat", "/web/login"):
        r = c.get(path)
        assert r.status_code == 200 and 'dir="rtl"' in r.text and "no-store" in r.headers["cache-control"]
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert "http://" not in r.text.replace("http://www.w3.org", "") and "src=\"http" not in r.text
        assert "innerHTML" not in r.text  # messages are inserted as text nodes only


def test_code_login_flow_cookie_flags_and_chat_shares_history_with_telegram():
    c, a, sent, *_ = mk()
    assert c.get("/web/api/me").status_code == 401
    r = login(c, sent)
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "secure" in ck and "samesite=lax" in ck
    assert c.get("/web/api/me").json() == {"name": "علي", "bot": "كورونا"}
    h = c.get("/web/api/history").json()["messages"]
    assert h == [{"role": "user", "text": "قديم"}, {"role": "assistant", "text": "رد قديم"}]  # the same history Telegram uses
    out = c.post("/web/api/send", json={"text": "كيفك"}, headers=H).json()
    assert out["reply"] == "جواب:\n• نقطة" and a.calls == [(5, "كيفك")]  # same chat id, tidy markdown


def test_unknown_id_gets_the_same_answer_and_no_code_is_sent():
    c, a, sent, *_ = mk()
    assert c.post("/web/api/code", json={"chat_id": 999}).json() == {"ok": True} and sent == []
    assert c.post("/web/api/verify", json={"chat_id": 999, "code": "123456"}).status_code == 401


def test_code_is_single_use_expires_and_locks_after_wrong_tries():
    c, a, sent, store, allowed, t, _ = mk()
    c.post("/web/api/code", json={"chat_id": 5})
    good = sent[-1][1]
    for _ in range(MAX_TRIES):
        assert c.post("/web/api/verify", json={"chat_id": 5, "code": "000000" if good != "000000" else "111111"}).status_code == 401
    assert c.post("/web/api/verify", json={"chat_id": 5, "code": good}).status_code == 401  # locked even with the right one
    c.post("/web/api/code", json={"chat_id": 5})
    good = sent[-1][1]
    assert c.post("/web/api/verify", json={"chat_id": 5, "code": good}).status_code == 200
    assert c.post("/web/api/verify", json={"chat_id": 5, "code": good}).status_code == 401  # single use
    c2, _, sent2, _, _, t2, _ = mk()
    c2.post("/web/api/code", json={"chat_id": 5})
    t2[0] += 301
    assert c2.post("/web/api/verify", json={"chat_id": 5, "code": sent2[-1][1]}).status_code == 401


def test_code_requests_are_rate_limited():
    c, a, sent, *_ = mk()
    codes = [c.post("/web/api/code", json={"chat_id": 5}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_one_time_link_from_telegram_signs_in_once_and_expires():
    c, a, sent, store, allowed, t, _ = mk()
    auth = WebAuth(store, "https://x.example", clock=lambda: t[0])
    link = auth.login_link(5)
    assert link.startswith("https://x.example/web/login#t=")  # token in the fragment: never sent to servers or logs
    tok = link.split("#t=")[1]
    assert c.post("/web/api/link", json={"t": tok}).status_code == 200 and c.get("/web/api/me").status_code == 200
    c3 = mk()[0]
    assert c3.post("/web/api/link", json={"t": tok}).status_code == 401  # used
    tok2 = auth.login_link(5).split("#t=")[1]
    t[0] += 601
    assert mk()[0].post("/web/api/link", json={"t": tok2}).status_code == 401
    assert WebAuth(store, "").login_link(5) is None


def test_whitelist_removal_locks_the_session_out_and_logout_works():
    c, a, sent, store, allowed, *_ = mk()
    login(c, sent)
    allowed.discard(5)
    assert c.get("/web/api/me").status_code == 401 and c.post("/web/api/send", json={"text": "x"}, headers=H).status_code == 401
    allowed.add(5)
    assert c.get("/web/api/me").status_code == 200
    c.post("/web/api/logout")
    assert c.get("/web/api/me").status_code == 401


def test_send_needs_the_custom_header_blocks_secrets_and_is_rate_limited():
    c, a, sent, *_ = mk()
    login(c, sent)
    assert c.post("/web/api/send", json={"text": "x"}).status_code == 403  # cross-site form posts can't set it
    r = c.post("/web/api/send", json={"text": "sk-abc"}, headers=H).json()
    assert "تيليغرام" in r["reply"] and a.calls == []  # a secret never reaches the assistant
    assert c.post("/web/api/send", json={"text": "  "}, headers=H).status_code == 400
    codes = [c.post("/web/api/send", json={"text": "hi"}, headers=H).status_code for _ in range(22)]
    assert codes.count(429) == 3  # 1 secret check + 22 sends against a limit of 20 per minute


def test_sessions_are_stored_hashed():
    c, a, sent, store, *_ = mk()
    r = login(c, sent)
    tok = r.headers["set-cookie"].split("wsid=")[1].split(";")[0]
    rows = store.db.execute("SELECT h FROM web_sessions").fetchall()
    assert rows and tok not in rows[0][0] and len(rows[0][0]) == 64


@pytest.mark.parametrize("cid", [-1, 0])
def test_bad_ids_are_just_unknown(cid):
    c, a, sent, *_ = mk()
    assert c.post("/web/api/code", json={"chat_id": cid}).status_code == 200 and sent == []
