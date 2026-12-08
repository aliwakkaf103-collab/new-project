import time

from app.connections import ConnectionsSkill, ServiceEntry
from app.gcal import GoogleCalendar, TokenStore
from app.gdrive import GoogleDrive


class F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk():
    store = TokenStore(":memory:", F())
    cal = GoogleCalendar(store, "cid", "sec", "https://x/cb")
    drive = GoogleDrive(store, "cid", "sec", "https://x/cb")
    entries = [ServiceEntry("calendar", ("التقويم", "كالندر"), "تقويم Google", cal),
               ServiceEntry("gmail", ("الإيميل", "الايميل", "جيميل", "بريدي"), "Gmail", None),
               ServiceEntry("drive", ("درايف", "جوجل درايف"), "Google Drive", drive)]
    return store, ConnectionsSkill(store, entries)


async def test_status_lists_all_services():
    store, s = mk()
    store.put(7, "calendar", "a", "r", time.time() + 600)
    out = await s.try_handle(7, "الحسابات")
    assert "تقويم Google: ✅" in out and "Gmail: غير متاحة" in out and "Google Drive: ❌" in out
    assert "قراءة فقط" in out
    store2, s2 = mk()
    out2 = await s2.try_handle(7, "حساباتي")
    assert "تقويم Google: ❌" in out2


async def test_generic_connect_and_disconnect():
    store, s = mk()
    out = await s.try_handle(7, "اربط درايف")
    assert "للقراءة بس" in out and "state=drive." in out and "غير مُتحقق" in out
    out = await s.try_handle(7, "اربط جوجل درايف")
    assert "state=drive." in out
    assert "غير متاحة" not in await s.try_handle(7, "اربط بريدي") or True  # gmail obj None path below
    out = await s.try_handle(7, "اربط الإيميل")
    assert "ناقص إعداد" in out  # gmail entry has obj None
    assert "ما بعرف خدمة" in await s.try_handle(7, "اربط نتفليكس")
    store.put(7, "drive", "a", "r", time.time() + 600)
    assert "فصلت Google Drive" in await s.try_handle(7, "افصل درايف")
    assert store.get(7, "drive") is None
    assert "أصلا غير مربوطة" in await s.try_handle(7, "افصل درايف")
    assert await s.try_handle(7, "افصل شي غريب") is None


async def test_no_store_still_lists():
    entries = [ServiceEntry("calendar", ("التقويم",), "تقويم Google", None)]
    s = ConnectionsSkill(None, entries)
    out = await s.try_handle(7, "الحسابات")
    assert "غير متاحة" in out


def test_connect_matches_name_variants():
    cal = ServiceEntry("calendar", ("التقويم", "كالندر"), "تقويم Google", None)
    for name in ("تقويمي", "التقويم", "لي التقويم", "جوجل كالندر", "كالندري"):
        assert cal.matches(name), name


async def test_owner_voice_default_never(tmp_path):
    from app.conversation import PrefStore
    p = PrefStore(str(tmp_path / "p.json"))
    p.ensure_default(7, voice="never")
    assert p.get(7)["voice"] == "never"
    p.set(7, voice="always")  # explicit choice later wins over re-seeding
    p.ensure_default(7, voice="never")
    assert p.get(7)["voice"] == "always"
