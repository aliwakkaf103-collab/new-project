import pytest

from app import safefetch
from app.linkcheck import ASK, LinkCheckSkill, verify


def probe_returning(status, final=None):
    def p(url): return status, final or url
    return p


async def test_ok_redirect_and_honest_wording():
    ok, msg = await verify("https://a.com/x", probe_returning(200, "https://a.com/x"))
    assert ok and "200" in msg and "مو بالضرورة" in msg
    ok, msg = await verify("https://a.com", probe_returning(200, "https://www.a.com/home"))
    assert ok and "انتهى عند https://www.a.com/home" in msg


async def test_errors_blocks_and_unsafe_targets():
    ok, msg = await verify("https://a.com", probe_returning(404))
    assert not ok and "404" in msg
    ok, msg = await verify("https://a.com", probe_returning(403))
    assert not ok and "ما قدرت أتأكد" in msg
    def unsafe(url): raise safefetch.UnsafeUrl("address")
    ok, msg = await verify("http://169.254.169.254/", unsafe)
    assert not ok and "أمان" in msg
    def down(url): raise TimeoutError()
    ok, msg = await verify("https://nope.example", down)
    assert not ok and "ما فتح" in msg and "ما بقدر" not in msg


async def test_local_phishing_flags_are_appended():
    ok, msg = await verify("https://user:pw@a.com/", probe_returning(200))
    assert ok and "تنبيه" in msg and "اسم مستخدم" in msg


@pytest.mark.parametrize("t", ["تأكد إن الرابط يفتح https://a.com", "هل هالرابط شغال https://a.com/p?q=1؟",
                               "افحص الرابط: https://a.com", "شوف هالرابط https://a.com"])
def test_asks_that_match(t):
    assert ASK.match(t)


@pytest.mark.parametrize("t", ["شو رأيك بهالرابط https://a.com", "الرابط https://a.com", "تأكد من الفاتورة", "https://a.com"])
async def test_other_text_is_not_hijacked(t):
    assert await LinkCheckSkill().try_handle(1, t) is None


def _mock_client(monkeypatch, handler):
    import httpx
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **k: real(transport=httpx.MockTransport(handler), **k))


def test_probe_head_refused_falls_back_to_get_and_follows_redirects(monkeypatch):
    import httpx
    checked = []
    monkeypatch.setattr(safefetch, "check_url", lambda u: checked.append(u) or u)
    calls = []

    def handler(req):
        calls.append((req.method, str(req.url)))
        if str(req.url) == "https://a.com/":
            return httpx.Response(301, headers={"location": "/home"})
        return httpx.Response(405) if req.method == "HEAD" else httpx.Response(200)
    _mock_client(monkeypatch, handler)
    assert safefetch.guarded_probe("https://a.com/") == (200, "https://a.com/home")
    assert ("GET", "https://a.com/home") in calls and len(checked) == 2  # every hop re-checked


def test_probe_redirect_into_internal_address_is_refused(monkeypatch):
    import httpx
    real_check = safefetch.check_url

    def check(u):
        if "169.254" in u:
            raise safefetch.UnsafeUrl("address")
        return u
    monkeypatch.setattr(safefetch, "check_url", check)
    _mock_client(monkeypatch, lambda req: httpx.Response(302, headers={"location": "http://169.254.169.254/"}))
    with pytest.raises(safefetch.UnsafeUrl):
        safefetch.guarded_probe("https://a.com/")
    assert real_check  # keep the reference: the real guard is covered by test_safefetch
