from app.memory import LongMemory
from app.memory_cmds import MemoryCommands


class Backend:
    def __init__(self, dated=True, boom=False):
        self.dated, self.boom = dated, boom
        self.items = {"1": "علي بحب القهوة بدون سكر", "2": "جواز علي بينتهي 2029"}
        self.deleted = []

    def search(self, q, **kw):
        if self.boom:
            raise RuntimeError("down")
        hits = [{"id": k, "memory": v, **({"created_at": "2026-12-01T10:00:00"} if self.dated else {})}
                for k, v in self.items.items() if any(w in v for w in q.split())]
        return {"results": hits[: kw.get("top_k", 5)]}

    def delete(self, mid): self.deleted.append(mid)


def mk(**kw):
    b = Backend(**kw)
    return MemoryCommands(LongMemory(b)), b


async def test_bot_directed_source_questions_are_normal_chat():
    m, _ = mk()
    for t in ("من وين عرفت إنك شاطر؟", "من وين عرفت عنك كل هالحكي؟", "من وين جبت قدراتك؟"):
        assert await m.try_handle(1, t) is None
    assert "ما لقيت شي محفوظ" in await m.try_handle(1, "من وين عرفت إني بدرس هندسة؟")  # user-directed still works


async def test_source_question_returns_fact_date_and_who_said_it():
    m, b = mk()
    out = await m.try_handle(1, "من وين عرفت القهوة؟")
    assert "القهوة" in out and "2026-12-01" in out and "من كلامك أنت" in out
    assert b.deleted == []  # read-only


async def test_alternate_phrasing_and_missing_date_is_stated():
    m, _ = mk(dated=False)
    out = await m.try_handle(1, "شو مصدر معلومتك عن جواز")
    assert "جواز" in out and "بلا تاريخ مسجّل" in out


async def test_no_match_is_honest_about_where_an_earlier_answer_came_from():
    m, _ = mk()
    out = await m.try_handle(1, "من وين عرفت الطيارة")
    assert "ما لقيت شي محفوظ" in out and "معلومات عامة" in out and "ما بقدر" not in out


async def test_backend_failure_degrades_to_the_honest_no_match_answer():
    m, _ = mk(boom=True)
    assert "ما لقيت شي محفوظ" in await m.try_handle(1, "من وين عرفت القهوة")


async def test_forget_and_other_commands_are_unaffected():
    m, b = mk()
    assert "حذفتها فعلا" in await m.try_handle(1, "انسى القهوة") and b.deleted == ["1"]
