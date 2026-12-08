"""Audit probes (Ali 5:15): the phrases the self-test runs on the REAL chain must each hit their skill
and answer honestly when the service is not set up — never a model improvisation."""
from app.connections import ConnectionsSkill, ServiceEntry
from app.gcal import CalendarSkill
from app.gdrive import DriveSkill
from app.gmail import GmailSkill


async def test_audit_probes_hit_their_skills_with_honest_lines():
    gmail = GmailSkill(None)
    cal = CalendarSkill(None)
    drive = DriveSkill(None)
    conns = ConnectionsSkill(None, [ServiceEntry("calendar", ("التقويم",), "تقويم Google", None)])

    out = await gmail.try_handle(7, "آخر الإيميلات")
    assert out and "لسا ما اشتغلت" in out
    out = await cal.try_handle(7, "شو عندي اليوم؟")
    assert out and "لسا ما اشتغل" in out
    out = await drive.try_handle(7, "ملفاتي بدرايف")
    assert out and "لسا ما اشتغل" in out
    out = await conns.try_handle(7, "الحسابات")
    assert out and "حساباتك المربوطة" in out and "غير متاحة" in out
    # a plain chat message matches none of them
    for sk in (gmail, cal, drive, conns):
        assert await sk.try_handle(7, "كيفك اليوم") is None


async def test_connections_with_no_services_registered_never_crashes():
    """Latent bug found by the audit probe: «الحسابات» with an empty registry raised IndexError."""
    out = await ConnectionsSkill(None, []).try_handle(7, "الحسابات")
    assert out == "ما في خدمات قابلة للربط مسجلة هالمرحلة."
