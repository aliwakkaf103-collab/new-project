"""Pin per-chat-id isolation: one user's tokens, links and memory are never reachable by another.
The env-level Google client id/secret is app identity only — shared across users, tokens never shared."""
import time

from app.connections import ConnectionsSkill, ServiceEntry
from app.gcal import GoogleCalendar, TokenStore
from app.gdrive import GoogleDrive
from app.gmail import GoogleMail
from app.memory import LongMemory


class F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk():
    store = TokenStore(":memory:", F())
    return store, [cls(store, "cid", "sec", "https://x/cb") for cls in (GoogleCalendar, GoogleMail, GoogleDrive)]


async def test_tokens_isolated_per_chat_across_services():
    store, (cal, mail, drive) = mk()
    for svc in (cal, mail, drive):
        svc.store.put(7, svc.SERVICE, "user7-token", "r", time.time() + 600)
        assert await svc._fresh_access(8) is None  # other user has nothing
        assert await svc._fresh_access(7) == "user7-token"
        svc.store.put(8, svc.SERVICE, "user8-token", "r", time.time() + 600)
        assert await svc._fresh_access(7) == "user7-token" and await svc._fresh_access(8) == "user8-token"


async def test_status_never_shows_another_users_link():
    store, (cal, mail, drive) = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    s = ConnectionsSkill(store, [ServiceEntry("calendar", ("التقويم",), "تقويم Google", cal)])
    assert "✅" in await s.try_handle(7, "الحسابات")
    assert "❌" in await s.try_handle(8, "الحسابات")


def test_oauth_states_bind_one_chat_and_app_identity_is_shared():
    store, (cal, _, drive) = mk()
    url7, url8 = cal.auth_url(7), cal.auth_url(8)
    assert "client_id=cid" in url7 and "client_id=cid" in url8  # same app identity for everyone
    st7 = url7.split("state=")[1]
    assert store.pop_state(st7)[0] == 7  # binds exactly the requesting chat
    assert drive.store.pop_state(st7) is None  # one-time, even cross-service


def test_memory_uid_isolated_per_chat():
    m = LongMemory(None)
    assert m.uid(7) != m.uid(8) and "7" in m.uid(7) and "8" in m.uid(8)
