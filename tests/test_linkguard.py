"""7.2.3: link screening before mail is displayed (app/linkguard.py + gmail wiring)."""
import base64
import time

import app.gmail as gmail
from app.gcal import TokenStore
from app.linkguard import (
    BLOCKLIST_MAX_AGE_DAYS,
    _listed,
    extract_urls,
    format_warning,
    load_blocklist,
    local_flags,
    refresh_blocklist,
    screen_text,
)


class _F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk_mail(blocklist_path="data/link_blocklist.txt"):
    from app.gmail import GoogleMail
    return GoogleMail(TokenStore(":memory:", _F()), "cid", "sec", "https://x/cb", blocklist_path=blocklist_path)


def test_extract_urls_dedup_and_punctuation():
    t = "شوف https://a.com/x، ومرة تانية https://a.com/x. وهاد http://b.com/y؟"
    assert extract_urls(t) == ["https://a.com/x", "http://b.com/y"]
    assert extract_urls("بلا روابط") == []


def test_local_flags():
    assert local_flags("https://example.com/path") == []
    assert any("IP" in r for r in local_flags("http://192.168.1.1/login"))
    assert any("مستخدم" in r for r in local_flags("https://user@evil.com/"))
    assert any("punycode" in r for r in local_flags("https://xn--pple-43d.com/"))
    assert any("منفذ" in r for r in local_flags("https://example.com:8443/x"))


def test_listed_suffix_walk():
    bl = frozenset({"bad.example", "evil.co.uk"})
    assert _listed("bad.example", bl) and _listed("www.bad.example", bl)
    assert _listed("a.evil.co.uk", bl) and not _listed("good.example", bl)
    assert not _listed("notbad.example", bl)  # suffix must match on label boundaries


def test_refresh_parses_hosts_and_refuses_junk(tmp_path):
    hosts = [f"https://h{i}.bad.example/x" for i in range(60)]
    feed = "# comment\n" + "\n".join(["https://bad.example/x", "http://sub.evil.co.uk/pay", "not-a-url", "https://bad.example/y"] + hosts) + "\n"
    p = tmp_path / "bl.txt"
    n = refresh_blocklist(p, fetch_fn=lambda url: feed.encode())
    got = load_blocklist(p)
    assert n == 62 and "bad.example" in got and "sub.evil.co.uk" in got

    def junk(url): return b"# empty\n"
    try:
        refresh_blocklist(tmp_path / "j.txt", fetch_fn=junk)
        assert False, "junk feed must raise"
    except RuntimeError:
        pass
    assert load_blocklist(tmp_path / "missing.txt") == frozenset()  # fail-open


def test_screen_text_layers(tmp_path):
    bl = frozenset({"bad.example"})
    out = screen_text("ادخل https://bad.example/login و http://10.0.0.1/x و https://fine.com", bl)
    assert len(out) == 2
    assert any("OpenPhish" in r for r in out[0][1]) and any("IP" in r for r in out[1][1])
    assert screen_text("https://fine.com", bl) == []


def test_format_warning_stale_note():
    w = format_warning([("https://x.com/a", ["سبب"])], blocklist_fresh=False)
    assert "تنبيه روابط" in w and "قديمة" in w and "x.com" in w
    assert format_warning([], True) == ""


def _mail_payload(text: str) -> dict:
    data = base64.urlsafe_b64encode(text.encode()).decode()
    return {"payload": {"mimeType": "text/plain", "body": {"data": data}}}


async def test_read_message_warns_on_listed_link_and_still_shows(monkeypatch, tmp_path):
    bl = tmp_path / "bl.txt"
    bl.write_text("bad.example\n")
    async def fake_get(url, token, params):
        return 200, _mail_payload("اضغط هون https://bad.example/win فورا")
    monkeypatch.setattr(gmail, "_get", fake_get)
    m = mk_mail(str(bl))
    m.store.put(7, "gmail", "a", "r", time.time() + 600)
    m._last[7] = ["m1"]
    out = await m.read_message(7, 1)
    assert "تنبيه روابط" in out and "OpenPhish" in out and "bad.example" in out
    assert "نص الرسالة" in out and "اضغط هون" in out  # content never blocked


async def test_read_message_clean_without_list(monkeypatch, tmp_path):
    async def fake_get(url, token, params):
        return 200, _mail_payload("موعدك بكرا الساعة ٥ مع https://clinic.example")
    monkeypatch.setattr(gmail, "_get", fake_get)
    m = mk_mail(str(tmp_path / "none.txt"))  # no file yet: layer skipped, no crash
    m.store.put(7, "gmail", "a", "r", time.time() + 600)
    m._last[7] = ["m1"]
    out = await m.read_message(7, 1)
    assert "تنبيه روابط" not in out and "موعدك بكرا" in out


async def test_health_blocklist_freshness_check(tmp_path):
    from datetime import datetime

    from app.ops import TZ, Health
    from tests.test_ops import FakeRouter, mkdata
    d = mkdata(tmp_path)
    h = Health(FakeRouter(), str(d), [1], clock=lambda: datetime(2026, 12, 9, 12, tzinfo=TZ), disk_fn=lambda p: 50)
    names = {n for n, ok, _ in h.checks()}
    assert "قائمة التصيّد" in names  # missing file: ok (first run pending)
    (d / "link_blocklist.txt").write_text("x.example\n")
    import os
    # Health uses the injected clock; wall time would make this test date-dependent.
    old = h.clock().timestamp() - (BLOCKLIST_MAX_AGE_DAYS + 2) * 86400
    os.utime(d / "link_blocklist.txt", (old, old))
    bad = {n: ok for n, ok, _ in h.checks()}
    assert bad["قائمة التصيّد"] is False  # stale list is a real check failure
