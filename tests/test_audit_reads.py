from app.activity import ActivityLog, ActivitySkill
from app.brain.assistant import Assistant

OWNER = 1


class Conv:
    def count_since(self, ts): return 0


def mkclass(name, key="نفذ"):
    async def th(self, chat_id, text): return "تمام" if key in text else None
    return type(name, (), {"try_handle": th})()


def mk(tmp_path, pre=(), reminders=None, skills=()):
    tmp_path.mkdir(exist_ok=True)
    a = ActivityLog(str(tmp_path / "a.db"))
    asst = Assistant.__new__(Assistant)
    asst.audit, asst.pre_skills, asst.reminders, asst.skills = a, list(pre), reminders, list(skills)
    asst._loc = lambda cid, t: t
    return a, asst


async def test_reads_and_changes_are_recorded_by_service_never_content(tmp_path):
    a, asst = mk(tmp_path, pre=[mkclass("GmailSkill", "إيميل")], skills=[mkclass("NotesSkill", "ملاحظة")])
    await asst._try_handlers(7, "إيميل سري 998877", False)
    await asst._try_handlers(7, "ملاحظة", False)
    kinds = {(k, d.split(" (")[0]) for _t, k, d in a.since(0)}
    assert ("read", "البريد") in kinds and ("change", "الملاحظات") in kinds
    assert "998877" not in "".join(d for _t, _k, d in a.since(0))


async def test_reminders_and_late_skills_are_audited_too(tmp_path):
    a, asst = mk(tmp_path, reminders=mkclass("Reminders"))
    await asst._try_handlers(7, "نفذ", False)
    assert [(k, d.split(" (")[0]) for _t, k, d in a.since(0)] == [("change", "التذكيرات")]
    a2, asst2 = mk(tmp_path / "late", skills=[mkclass("CouncilSkill")])
    await asst2._try_handlers(7, "نفذ", False)
    assert any(d.startswith("CouncilSkill") for _t, _k, d in a2.since(0))


async def test_what_did_you_read_and_change_owner_only(tmp_path):
    a = ActivityLog(str(tmp_path / "b.db"))
    sk = ActivitySkill(a, Conv(), lambda c: c == OWNER)
    out = await sk.try_handle(OWNER, "شو قريت وشو غيرت؟")
    assert "ولا حساب مربوط" in out and "ولا شي" in out
    a.record("read", "البريد (محادثة 1)")
    a.record("read", "البريد (محادثة 1)")
    a.record("read", "التقويم (محادثة 1)")
    a.record("change", "التذكيرات (محادثة 1)")
    out = await sk.try_handle(OWNER, "شو قريت وشو غيرت اليوم")
    assert "البريد ×2" in out and "التقويم ×1" in out and "التذكيرات ×1" in out and "ما أرسلت ولا حذفت" in out
    assert "للمالك بس" in await sk.try_handle(2, "شو قريت وشو غيّرت")
    assert "7 أيام" in await sk.try_handle(OWNER, "شو قريت وشو غيرت الأسبوع")
