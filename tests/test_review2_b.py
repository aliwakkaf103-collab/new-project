"""Reviewer #2 regression tests: N4 digest guard, N5 sources/greetings/drive phrasing, N9 profanity, N11 تم."""
import asyncio

from app.calm import REPLY, CalmSkill
from app.connect import DONE_REPLY, ConnectSkill
from app.digest import _CI, _SEC, _SEC_NOTE, Digest
from app.gdrive import LIST_RE


def run(coro):
    return asyncio.run(coro)


# N9: profanity -> one calm reply, no clarification
def test_profanity_calm_reply():
    sk = CalmSkill()
    assert run(sk.try_handle(1, "يا حيوان شو هاد")) == REPLY
    assert run(sk.try_handle(1, "fuck this")) == REPLY
    assert run(sk.try_handle(1, "شو أسعار الذهب اليوم")) is None


def test_profanity_inside_real_request_passes():
    sk = CalmSkill()
    long_msg = "يا غبي بدي اسألك عن أسعار الذهب اليوم وشو صار بالسوق لأنو عم فكر اشتري"
    assert run(sk.try_handle(1, long_msg)) is None  # real request: normal path answers


# N11: تم after a link -> short ack
class FakeLinkSkill:
    async def try_handle(self, cid, text):
        return "رابط الربط:\n\nhttps://accounts.google.com/o/oauth2/auth?state=abc123456789012345678901234567890abcd"


def test_done_after_link_is_short_ack():
    cs = ConnectSkill(FakeLinkSkill(), None, None)
    out = run(cs.try_handle(5, "اربط التقويم"))
    assert "https://" in out
    assert run(cs.try_handle(5, "تم")) == DONE_REPLY
    assert run(cs.try_handle(5, "تم")) is None  # consumed: second تم goes the normal path


def test_done_without_link_passes():
    cs = ConnectSkill(FakeLinkSkill(), None, None)
    assert run(cs.try_handle(9, "تم")) is None


# N4: security scan patterns
def test_security_patterns():
    assert _SEC.search("[Google]: تنبيه أمان: تم تسجيل الدخول إلى حسابك")
    assert _SEC.search("Security alert: new sign-in to your Google Account")
    assert _CI.search("[GitHub]: workflow run failed: CI")
    assert not (_SEC.search("[GitHub]: CI build failed on main") and not _CI.search("[GitHub]: CI build failed on main"))


def test_digest_appends_security_note_when_model_silent():
    d = Digest(router=None)

    class R:
        text = "القرارات: ما في.\nمطلوب منك: ما في.\nالخلاصة: رسائل عادية."

    class FakeRouter:
        async def complete(self, msgs, kind=None):
            return R()

    d.router = FakeRouter()
    lines = ["[Google]: تنبيه أمان: تم تسجيل الدخول إلى حسابك من جهاز جديد", "[فادي]: شلونك"]
    out = run(d.run(1, lines))
    assert "تنبيه أمان" in out  # surfaced even though the model summary ignored it


def test_digest_no_note_when_model_mentions_it():
    d = Digest(router=None)

    class R:
        text = "مهم: في تنبيه أمان من جوجل عن تسجيل دخول — افتحه وتأكد."

    class FakeRouter:
        async def complete(self, msgs, kind=None):
            return R()

    d.router = FakeRouter()
    out = run(d.run(1, ["[Google]: تنبيه أمان: تسجيل دخول جديد"]))
    assert _SEC_NOTE not in out


def test_digest_ci_not_security():
    d = Digest(router=None)

    class R:
        text = "الخلاصة: في build فاشل بالمشروع."

    class FakeRouter:
        async def complete(self, msgs, kind=None):
            return R()

    d.router = FakeRouter()
    out = run(d.run(1, ["[GitHub]: workflow run failed: CI / build (push)"]))
    assert _SEC_NOTE not in out  # CI is not a security alert


# N5: drive phrasings map to the listing
def test_drive_list_phrasings():
    for phrase in ("شو موجود ع درايف", "اقرا درايف", "اقرأ درايف", "رسائل درايف", "شو في بدرايف"):
        assert LIST_RE.match(phrase), phrase


# N8: the connect reply no longer claims Testing mode (consent screen is In production since Dec 9);
# it still warns about Google's "unverified app" screen, which is separate from Testing status
def test_link_reply_has_no_testing_claims():
    import asyncio
    from types import SimpleNamespace

    from app.gcal import CalendarSkill
    from app.gdrive import DriveSkill
    from app.gmail import GmailSkill
    link = "https://accounts.google.com/o/oauth2/auth?state=" + "s" * 40
    for cls, trig in ((CalendarSkill, "اربط التقويم"), (GmailSkill, "اربط الإيميل"), (DriveSkill, "اربط درايف")):
        svc = SimpleNamespace(enabled=True, auth_url=lambda cid: link)
        out = asyncio.run(cls(svc).try_handle(7, trig))
        assert out and "Test users" not in out and "7 أيام" not in out and "وضع التجربة" not in out, trig
        assert "غير مُتحقق منه" in out, trig
