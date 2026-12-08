import time

import app.gdrive as gdrive
from app.gcal import TokenStore
from app.gdrive import DriveSkill, GoogleDrive


class F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk():
    return GoogleDrive(TokenStore(":memory:", F()), "cid", "sec", "https://x/cb")


async def test_files_listing_and_search(monkeypatch):
    captured = {}

    async def fake_get(url, token, params):
        captured.update(params)
        return 200, {"files": [{"name": "تقرير $ rm -rf", "mimeType": "application/pdf", "modifiedTime": "2026-12-01T10:00:00Z"}]}
    monkeypatch.setattr(gdrive, "_get", fake_get)
    d = mk()
    d.store.put(7, "drive", "a", "r", time.time() + 600)
    out = await d.files(7, "تقرير")
    assert "name contains" in captured["q"] and "trashed = false" in captured["q"]
    assert "«تقرير $ rm -rf»" in out and "2026-12-01" in out
    out = await d.files(7)
    assert "آخر ملفاتك" in out


async def test_401_and_empty_and_skill(monkeypatch):
    d = mk()
    assert "اربط درايف" in await d.files(7)
    s = DriveSkill(None)
    assert "لسا ما اشتغلت" in await s.try_handle(7, "ملفاتي بدرايف")
    assert await s.try_handle(7, "كيفك") is None

    async def fake_get(url, token, params): return 401, {}
    monkeypatch.setattr(gdrive, "_get", fake_get)
    d.store.put(7, "drive", "a", "r", time.time() + 600)
    assert "اربط درايف" in await d.files(7)
    assert d.store.get(7, "drive") is None
