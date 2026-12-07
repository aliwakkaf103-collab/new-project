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
    m = c.get("/web/api/me").json()
    assert (m["name"], m["bot"], m["owner"]) == ("علي", "كورونا", False)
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


# ---- v3.18: the full site (settings, sessions, owner user management, status) ----
def mk2(tmp_path):
    from app.access import AllowList
    from app.conversation import PrefStore
    from app.profiles import Profiles
    al = AllowList(tmp_path / "a.db", [5, 6], [5])
    prefs, prof = PrefStore(str(tmp_path / "p.json")), Profiles(tmp_path / "pr.db", al.admins)
    store, sent, t = WebStore(":memory:"), [], [1000.0]

    async def send_code(cid, code): sent.append((cid, code))
    app = FastAPI()
    app.include_router(build_web_router(Assistant(), al.ids, store, send_code, prof, None, "https://x.example", clock=lambda: t[0], prefs=prefs, allowlist=al, version="9.9", started=900.0))
    owner, friend = (TestClient(app, base_url="https://x.example") for _ in range(2))
    for c, cid in ((owner, 5), (friend, 6)):
        c.post("/web/api/code", json={"chat_id": cid})
        assert c.post("/web/api/verify", json={"chat_id": cid, "code": sent[-1][1]}).status_code == 200
    return owner, friend, al, prefs, prof, store, t


def test_settings_are_per_user_and_validated(tmp_path):
    o, f, al, prefs, prof, *_ = mk2(tmp_path)
    assert o.get("/web/api/settings").json() == {"bot": "", "voice": "auto", "length": "normal"}
    assert o.post("/web/api/settings", json={"voice": "only"}).status_code == 403  # custom header needed
    assert o.post("/web/api/settings", json={"voice": "only", "length": "short", "bot": "كورونا"}, headers=H).json()["bot"] == "كورونا"
    assert o.get("/web/api/settings").json() == {"bot": "كورونا", "voice": "only", "length": "short"}
    assert f.get("/web/api/settings").json() == {"bot": "", "voice": "auto", "length": "normal"}  # the friend's own settings
    assert prefs.get(5)["voice"] == "only" and prefs.get(6)["voice"] == "auto"
    assert o.post("/web/api/settings", json={"voice": "loud"}, headers=H).status_code == 400
    assert o.post("/web/api/settings", json={"bot": ""}, headers=H).json()["bot"] == "" and prof.bot_name(5) is None


def test_sessions_list_revoke_and_never_touch_other_users(tmp_path):
    o, f, al, prefs, prof, store, t = mk2(tmp_path)
    assert len(o.get("/web/api/sessions").json()["sessions"]) == 1
    store.add_session(5, t[0], "Mozilla/5.0 (iPhone) Safari")
    s = o.get("/web/api/sessions").json()["sessions"]
    assert len(s) == 2 and sum(x["current"] for x in s) == 1 and any(x["device"] == "Safari على iPhone" for x in s)
    other = next(x for x in f.get("/web/api/sessions").json()["sessions"])
    assert o.post("/web/api/sessions/revoke", json={"id": other["id"]}, headers=H).json()["revoked"] == 0  # not his
    assert f.get("/web/api/me").status_code == 200
    cur = next(x for x in s if x["current"])
    assert o.post("/web/api/sessions/revoke", json={"id": cur["id"]}, headers=H).json()["revoked"] == 0  # current stays (use logout)
    assert o.post("/web/api/sessions/revoke", json={"id": "*"}, headers=H).json()["revoked"] == 1
    assert len(o.get("/web/api/sessions").json()["sessions"]) == 1 and f.get("/web/api/me").status_code == 200


def test_owner_manages_users_friend_cannot(tmp_path):
    o, f, al, *_ = mk2(tmp_path)
    assert f.get("/web/api/admin/users").status_code == 403
    assert f.post("/web/api/admin/users/add", json={"id": 77}, headers=H).status_code == 403
    assert f.post("/web/api/admin/users/remove", json={"id": 5}, headers=H).status_code == 403
    assert o.get("/web/api/me").json()["owner"] is True and f.get("/web/api/me").json()["owner"] is False
    assert [u["id"] for u in o.get("/web/api/admin/users").json()["users"]] == [5, 6]
    assert o.post("/web/api/admin/users/add", json={"id": 77}).status_code == 403  # header needed
    assert o.post("/web/api/admin/users/add", json={"id": 77}, headers=H).json()["new"] is True and 77 in al.ids
    assert o.post("/web/api/admin/users/remove", json={"id": 5}, headers=H).status_code == 400  # the owner stays
    assert o.post("/web/api/admin/users/add", json={"id": -3}, headers=H).status_code == 422
    out = o.post("/web/api/admin/users/remove", json={"id": 6}, headers=H).json()
    assert out["removed"] is True and 6 not in al.ids
    assert f.get("/web/api/me").status_code == 401  # removed = locked out at once


def test_status_page_data_and_nav_is_in_the_page(tmp_path):
    o, f, *_ = mk2(tmp_path)
    assert o.get("/web/api/status").json() == {"version": "9.9", "uptime_s": 100, "users": 2}
    assert f.get("/web/api/status").json()["users"] is None  # the friend does not see the user count
    html = o.get("/chat").text
    for k in ("pane-settings", "pane-sessions", "pane-admin", "pane-status", 'id="nav"'):
        assert k in html
    assert "innerHTML" not in html
    assert WebStore(":memory:").sessions(1, 0) == []


def test_old_session_table_is_upgraded_in_place(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE web_sessions(h TEXT PRIMARY KEY, chat_id INTEGER, exp REAL)")
    db.execute("INSERT INTO web_sessions VALUES('abc',5,9e9)")
    db.commit()
    db.close()
    st = WebStore(p)
    assert st.sessions(5, 0)[0]["ua"] == "" and st.add_session(5, 1.0, "x")


def test_favicon_is_served():
    c, *_ = mk()
    r = c.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content


def test_android_wrapper_is_https_only_and_has_just_the_internet_permission():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent / "android"
    man = (root / "AndroidManifest.xml").read_text()
    assert re.findall(r'uses-permission android:name="([^"]+)"', man) == ["android.permission.INTERNET"]
    assert 'usesCleartextTraffic="false"' in man and 'allowBackup="false"' in man
    assert (root / "res/values/strings.xml").read_text().count("https://") == 1
    java = (root / "src/app/korona/MainActivity.java").read_text()
    assert "addJavascriptInterface" not in java and "setAllowFileAccess(false)" in java  # no bridge from page to device


def test_root_redirects_to_chat():
    c, *_ = mk()
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/chat"
