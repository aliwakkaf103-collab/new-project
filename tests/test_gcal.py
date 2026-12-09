import time

import app.gcal as gcal
from app.gcal import CalendarSkill, GoogleCalendar, TokenStore


class F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk():
    return TokenStore(":memory:", F())


def test_token_store_roundtrip_and_isolation():
    s = mk()
    s.put(7, "calendar", "acc", "ref", 123.0)
    assert s.get(7, "calendar") == {"access": "acc", "refresh": "ref", "expiry": 123.0}
    assert s.get(8, "calendar") is None
    assert s.drop(7, "calendar") and s.get(7, "calendar") is None and not s.drop(7, "calendar")


def test_state_one_time_and_expiry():
    s = mk()
    st = s.new_state(7)
    assert s.pop_state(st) == (7, 'calendar') and s.pop_state(st) is None  # one-time
    st2 = s.new_state(7)
    s.db.execute("UPDATE oauth_states SET ts=?", (time.time() - 9999,))
    s.db.commit()
    assert s.pop_state(st2) is None


def test_auth_url_scoped_readonly():
    cal = GoogleCalendar(mk(), "cid", "sec", "https://x/cb")
    url = cal.auth_url(7)
    assert "calendar.readonly" in url and "state=" in url and "access_type=offline" in url


async def test_callback_exchanges_and_stores(monkeypatch):
    async def fake_post(url, data):
        assert data["grant_type"] == "authorization_code"
        return 200, {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600}
    monkeypatch.setattr(gcal, "_post", fake_post)
    store = mk()
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    st = store.new_state(7)
    msg = await cal.handle_callback("code123", st)
    assert "تم ربط" in msg and store.get(7, "calendar")["access"] == "a1"
    assert "منتهي" in await cal.handle_callback("code123", st)  # state reused


async def test_events_listing_and_untrusted_quoting(monkeypatch):
    async def fake_get(url, token, params):
        return 200, {"items": [
            {"summary": "اجتماع $ malicious `code`", "start": {"dateTime": "2026-12-08T14:30:00Z"}},
            {"summary": "تطعيم", "start": {"date": "2026-12-08"}}]}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    out = await cal.events(7)
    assert "14:30" in out and "«اجتماع $ malicious `code`»" in out and "طوال اليوم" in out


async def test_next_event_today_and_tomorrow(monkeypatch):
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    async def fake_get(url, token, params):
        assert params["maxResults"] == "1"
        return 200, {"items": [{"summary": "مراجعة طبيب", "start": {"dateTime": f"{today}T17:00:00Z"}}]}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    out = await cal.next_event(7)
    assert "«مراجعة طبيب»" in out and "اليوم الساعة 17:00" in out
    out2 = await CalendarSkill(cal).try_handle(7, "شو أقرب موعد؟")
    assert "أقرب موعد جاي" in out2


async def test_next_event_none_and_unlinked(monkeypatch):
    async def fake_get(url, token, params):
        return 200, {"items": []}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    assert "ما في أي موعد جاي" in await cal.next_event(7)
    assert "مو مربوط" in await cal.next_event(9)  # another user, no token


async def test_refresh_then_list(monkeypatch):
    calls = []

    async def fake_post(url, data):
        calls.append(data["grant_type"])
        return 200, {"access_token": "a2", "expires_in": 3600}

    async def fake_get(url, token, params):
        assert token == "a2"
        return 200, {"items": []}
    monkeypatch.setattr(gcal, "_post", fake_post)
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "old", "r1", time.time() - 10)  # expired
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    out = await cal.events(7)
    assert "ما في مواعيد" in out and calls == ["refresh_token"]
    assert store.get(7, "calendar")["refresh"] == "r1"  # refresh token kept


async def test_401_drops_tokens(monkeypatch):
    async def fake_get(url, token, params): return 401, {}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    out = await cal.events(7)
    assert "اربط التقويم" in out and store.get(7, "calendar") is None


async def test_skill_off_on_and_disconnect():
    off = CalendarSkill(None)
    assert "لسا ما اشتغل" in await off.try_handle(7, "اربط التقويم")
    assert await off.try_handle(7, "كيفك") is None
    cal = GoogleCalendar(mk(), "", "", "https://x/cb")  # no client id: disabled
    s = CalendarSkill(cal)
    assert "لسا ما اشتغل" in await s.try_handle(7, "اربط التقويم")
    cal2 = GoogleCalendar(mk(), "cid", "sec", "https://x/cb")
    s2 = CalendarSkill(cal2)
    assert "للقراءة بس" in await s2.try_handle(7, "اربط التقويم")
    assert "غير مُتحقق" in await s2.try_handle(7, "اربط التقويم")
    assert "أصلا مو مربوط" in await s2.try_handle(7, "افصل التقويم")


async def test_connect_phrase_variants_route_to_oauth_link():
    from app.gcal import LINK_RE
    for phrase in ("اربط التقويم", "اربط تقويمي", "اربط لي التقويم", "ربط التقويم", "اربط الكالندر", "اربط جوجل كالندر"):
        assert LINK_RE.match(phrase), phrase


async def test_connect_variants_return_link_when_enabled():
    sk = CalendarSkill(GoogleCalendar(mk(), "cid", "sec", "https://x/cb"))
    for phrase in ("اربط التقويم", "اربط تقويمي", "اربط لي التقويم"):
        out = await sk.try_handle(7, phrase)
        assert out and "رابط" in out and "accounts.google.com" in out, phrase


async def test_real_skill_order_desktop_then_calendar(tmp_path):
    """Mirror main.py pre_skills order for these two: desktop runs first and must pass «اربط التقويم» through."""
    from app.desktop import DesktopSkill, DeviceStore
    desktop = DesktopSkill(DeviceStore(str(tmp_path / "d.db")))
    cal = CalendarSkill(GoogleCalendar(mk(), "cid", "sec", "https://x/cb"))
    for sk in (desktop, cal):
        out = await sk.try_handle(7, "اربط التقويم")
        if out is not None:
            break
    assert "accounts.google.com" in out and "desktop_agent" not in out


async def test_week_groups_by_day(monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    d0 = now.strftime("%Y-%m-%d")
    d1 = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    d3 = (now + timedelta(days=3)).strftime("%Y-%m-%d")
    async def fake_get(url, token, params):
        assert params["maxResults"] == "30"
        return 200, {"items": [
            {"summary": "اجتماع أهل", "start": {"dateTime": f"{d0}T16:00:00Z"}},
            {"summary": "صف تحضيري", "start": {"dateTime": f"{d1}T09:00:00Z"}},
            {"summary": "رحلة مدرسية", "start": {"date": d3}},
        ]}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    out = await cal.week(7)
    assert "اليوم:" in out and "16:00: «اجتماع أهل»" in out
    assert "بكرا:" in out and "09:00: «صف تحضيري»" in out
    assert "طوال اليوم: «رحلة مدرسية»" in out
    out2 = await CalendarSkill(cal).try_handle(7, "شو عندي هالأسبوع؟")
    assert "مواعيدك هالأسبوع" in out2


async def test_week_empty_and_unlinked(monkeypatch):
    async def fake_get(url, token, params):
        return 200, {"items": []}
    monkeypatch.setattr(gcal, "_get", fake_get)
    store = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    assert "ما في أي موعد بالأسبوع" in await cal.week(7)
    assert "مو مربوط" in await cal.week(9)
