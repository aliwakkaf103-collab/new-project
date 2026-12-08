import time

from app.activity import ActivityLog, ActivitySkill
from app.brain.assistant import Assistant

OWNER = 1


class Conv:
    def count_since(self, ts): return 0


class Skill:
    async def try_handle(self, chat_id, text): return "تمام" if "نفذ" in text else None


class ActivitySkillStub(Skill):
    pass


def mk(tmp_path):
    a = ActivityLog(str(tmp_path / "a.db"))
    asst = Assistant.__new__(Assistant)
    asst.audit, asst.pre_skills, asst.reminders, asst.skills = a, [Skill()], None, []
    asst._loc = lambda cid, t: t
    return a, asst


async def test_a_handled_action_is_recorded_by_name_and_chat_without_message_text(tmp_path):
    a, asst = mk(tmp_path)
    assert await asst._try_handlers(7, "نفذ هالشي السري رقم 123456", False) == "تمام"
    rows = a.since(0)
    assert len(rows) == 1 and rows[0][1] == "skill" and "Skill" in rows[0][2] and "7" in rows[0][2]
    assert "السري" not in rows[0][2] and "123456" not in rows[0][2]  # never the message text


async def test_unhandled_text_and_forwarded_content_leave_no_trace(tmp_path):
    a, asst = mk(tmp_path)
    assert await asst._try_handlers(7, "كلام عادي", False) is None
    assert await asst._try_handlers(7, "نفذ", True) is None  # forwarded content never triggers skills
    assert a.since(0) == []


async def test_audit_failure_never_breaks_the_reply(tmp_path):
    a, asst = mk(tmp_path)
    a.record = lambda *x, **k: (_ for _ in ()).throw(RuntimeError("db down"))
    assert await asst._try_handlers(7, "نفذ", False) == "تمام"


async def test_owner_reads_the_log_others_are_refused_and_asking_is_not_logged(tmp_path):
    a = ActivityLog(str(tmp_path / "a.db"))
    sk = ActivitySkill(a, Conv(), lambda c: c == OWNER)
    assert "فاضي" in await sk.try_handle(OWNER, "سجل التدقيق")
    for _ in range(3):
        a.record("skill", "LongTaskRunner (محادثة 1)")
    a.record("killswitch", "توقف")
    out = await sk.try_handle(OWNER, "سجل التدقيق")
    assert "4 إجراء" in out and "LongTaskRunner ×3" in out and "ما بسجّل نص" in out
    assert "للمالك بس" in await sk.try_handle(2, "سجل التدقيق")
    assert "الأسبوع" not in out and "7 أيام" in await sk.try_handle(OWNER, "سجل التدقيق الأسبوع")


def test_prune_drops_only_old_rows(tmp_path):
    now = [time.time()]
    a = ActivityLog(str(tmp_path / "a.db"), clock=lambda: now[0])
    a.record("skill", "Old")
    now[0] += 100 * 86400
    a.record("skill", "New")
    assert a.prune(90) == 1 and [r[2] for r in a.since(0)] == ["New"]
