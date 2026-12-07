import time
from datetime import datetime, timedelta

from app.brain.assistant import Assistant
from app.brain.research import Plan, Researcher
from app.brain.router import AllProvidersFailed, Candidate, ModelRouter
from app.extras import (
    TZ,
    Actionable,
    CouncilSkill,
    Deadline,
    NotesSkill,
    NotesStore,
    SkillsSkill,
    SkillStore,
)
from app.reminders import ReminderStore
from tests.test_quality import SRC, Searcher

A, B = 111, 222


class R:
    def __init__(self, text="رد", plan=None, deadline=None):
        self.text, self.plan, self.deadline, self.systems, self.users = text, plan, deadline, [], []

    async def complete(self, msgs, kind="fast", **k):
        self.systems.append(msgs[0]["content"])
        self.users.append(msgs[-1]["content"])
        return type("T", (), {"text": self.text, "provider": "p"})()

    async def complete_structured(self, msgs, model, kind="fast", **k):
        return self.deadline if model is Deadline else (self.plan or Plan())


async def test_notes_add_list_edit_delete_and_per_user_isolation():
    n = NotesSkill(NotesStore())
    assert "رقم 1" in await n.try_handle(A, "سجل ملاحظة: اشتري حليب")
    assert "رقم 2" in await n.try_handle(A, "ملاحظة: اتصل بسامر")
    assert "رقم 1" in await n.try_handle(B, "دون ملاحظة اجتماع الخميس")  # B has their own numbering
    la = await n.try_handle(A, "شو ملاحظاتي")
    assert "اشتري حليب" in la and "اتصل بسامر" in la and "اجتماع" not in la
    assert "عدلت ملاحظة 1" in await n.try_handle(A, "عدل ملاحظة 1: اشتري حليب وخبز")
    assert "حليب وخبز" in await n.try_handle(A, "ملاحظاتي")
    assert "حذفت ملاحظة 2" in await n.try_handle(A, "احذف ملاحظة 2")
    assert "ما في" in await n.try_handle(A, "احذف ملاحظة 9") and "ما في" in await n.try_handle(B, "احذف ملاحظة 2")
    assert "اجتماع" in await n.try_handle(B, "ملاحظاتي")  # B untouched
    assert await n.try_handle(A, "كيفك اليوم؟") is None and await n.try_handle(A, "الملاحظة اللي قلتلك") is None


async def test_notes_clear_needs_confirmation():
    t = [1000.0]
    n = NotesSkill(NotesStore(), clock=lambda: t[0])
    await n.try_handle(A, "سجل ملاحظة: x")
    await n.try_handle(B, "سجل ملاحظة: y")
    assert "أكد" in await n.try_handle(A, "امسح كل ملاحظاتي")
    assert n.store.list(A)  # nothing deleted yet
    assert "حذفت كل" in await n.try_handle(A, "أكد حذف ملاحظاتي")
    assert n.store.list(A) == [] and n.store.list(B) != []
    await n.try_handle(A, "سجل ملاحظة: z")
    await n.try_handle(A, "امسح كل ملاحظاتي")
    t[0] += 500
    assert "ما في طلب" in await n.try_handle(A, "أكد حذف ملاحظاتي") and n.store.list(A)


async def test_saved_skills_run_per_user_via_slash_and_words():
    r = R("نص مصحح")
    s = SkillsSkill(SkillStore(), r)
    out = await s.try_handle(A, "احفظ مهارة (تدقيق ايميل): صحّح الأخطاء اللغوية فقط")
    assert "حفظت" in out and "/تدقيق_ايميل" in out
    assert await s.try_handle(A, "/تدقيق_ايميل مرحبا كيفك") == "نص مصحح"
    assert "صحّح الأخطاء" in r.systems[-1] and r.users[-1] == "مرحبا كيفك"
    assert await s.try_handle(A, "شغل مهارة تدقيق ايميل: نص ثاني") == "نص مصحح"
    assert await s.try_handle(B, "/تدقيق_ايميل مرحبا") is None  # B does not have it: falls through to normal chat
    assert "تدقيق_ايميل" in await s.try_handle(A, "مهاراتي") and "ما عندك" in await s.try_handle(B, "احذف مهارة تدقيق ايميل")
    assert "اكتب النص" in await s.try_handle(A, "/تدقيق_ايميل")
    assert await s.try_handle(A, "/status") is None  # unknown slash names are never swallowed
    assert "حذفت" in await s.try_handle(A, "احذف مهارة تدقيق ايميل") and await s.try_handle(A, "/تدقيق_ايميل x") is None


async def test_skill_limits():
    st = SkillStore()
    for i in range(SkillStore.MAX_SKILLS):
        assert st.save(A, f"s{i}", "p") == "saved"
    assert st.save(A, "extra", "p") == "full" and st.save(A, "s1", "new") == "updated" and st.save(B, "extra", "p") == "saved"
    assert len(st.get(A, "s1")) == 3 and st.save(A, "x" * 50, "p") == "bad_name"


def panel_router(fail=()):
    calls = []

    async def comp(model, messages, **kw):
        calls.append(model)
        if model in fail:
            raise RuntimeError("down")
        text = f"جواب {model}" if "ملخص" not in messages[0]["content"] and "عندك إجابات" not in messages[0]["content"] else "المتفق عليه: X"
        return type("Rs", (), {"choices": [type("C", (), {"message": type("M", (), {"content": text})()})()], "usage": None})()
    chains = {"deep": [Candidate("gemini", "g1"), Candidate("gemini", "g2"), Candidate("groq", "q1"), Candidate("github", "h1")],
              "fast": [Candidate("gemini", "g0")]}
    return ModelRouter(chains, completion=comp), calls


async def test_council_asks_different_providers_in_parallel_and_merges():
    r, calls = panel_router()
    out = await CouncilSkill(r).try_handle(A, "اسأل الكل: هل الذهب بيرتفع؟")
    first3 = calls[:3]
    assert sorted(first3) == ["g1", "h1", "q1"]  # one per provider, no repeat of gemini
    assert "المتفق عليه" in out and "الآراء من: gemini, groq, github" in out
    assert await CouncilSkill(r).try_handle(A, "كيفك") is None


async def test_council_survives_failures_and_reports_honestly():
    r, _ = panel_router(fail=("q1", "h1"))
    out = await CouncilSkill(r).try_handle(A, "قارن الآراء: سؤال")
    assert "رد مزود واحد بس" in out
    r2, _ = panel_router(fail=("g1", "q1", "h1"))
    assert "ما حدا" in await CouncilSkill(r2).try_handle(A, "اسأل الكل سؤال")
    assert issubclass(AllProvidersFailed, Exception)


async def test_compare_mode_searches_and_asks_for_table_and_critique_runs_for_hard_questions():
    r = R("جدول", plan=Plan(needs_search=False, compare=True, deep_check=True))
    s = Searcher(SRC)
    a = Assistant(r, "sys", researcher=Researcher(r, s))
    out = await a.reply(A, "أحسن لابتوب للبرمجة بميزانية 800 دولار؟")
    assert s.qs and any("جدول مقارنة" in x for x in r.systems)  # compare forces a search and the table instruction
    assert sum("راجع الجواب" in x for x in r.systems) == 1 and out.startswith("جدول")  # exactly one critique pass
    r2 = R("رد", plan=Plan(needs_search=False))
    await Assistant(r2, "sys", researcher=Researcher(r2, Searcher([]))).reply(A, "كيفك اليوم يا صديقي؟")
    assert not any("راجع الجواب" in x for x in r2.systems)  # no critique for ordinary chat


async def test_critique_never_replaces_with_junk():
    class Short(R):
        async def complete(self, msgs, kind="fast", **k):
            self.systems.append(msgs[0]["content"])
            return type("T", (), {"text": "x" if "راجع الجواب" in msgs[0]["content"] else "جواب طويل ومفصل " * 10, "provider": "p"})()
    r = Short(plan=Plan(deep_check=True))
    out = await Assistant(r, "sys", researcher=Researcher(r, Searcher([]))).reply(A, "حلل لي هالقرار المالي الصعب بالتفصيل")
    assert out.startswith("جواب طويل")


async def test_photo_offer_then_yes_adds_reminder_for_that_user_only():
    t0 = datetime(2026, 12, 7, 12, 0, tzinfo=TZ).timestamp()
    due = datetime(2026, 12, 20, 18, 0, tzinfo=TZ)
    r = R(deadline=Deadline(has_deadline=True, what="فاتورة الكهرباء", kind="invoice", due_iso=due.isoformat()))
    store = ReminderStore()
    act = Actionable(r, store, clock=lambda: t0)
    txt = await act.offer(A, "فاتورة كهرباء، آخر موعد للدفع 20 كانون الأول")
    assert "فاتورة الكهرباء" in txt and "2026-12-19" in txt and "09:00" in txt  # invoices: morning before
    assert await act.try_handle(B, "ايه") is None and store.pending() == []  # another user cannot confirm A's offer
    assert await act.try_handle(A, "كيف الطقس") is None  # unrelated text keeps the offer alive
    assert "رح ذكّرك" in await act.try_handle(A, "إيه")
    row = store.pending()[0]
    assert row[1] == A and row[2] == "فاتورة الكهرباء"
    assert datetime.fromtimestamp(row[3], TZ).strftime("%Y-%m-%d %H:%M") == "2026-12-19 09:00"
    assert await act.try_handle(A, "إيه") is None  # offer is consumed


async def test_offer_declined_expired_past_or_nothing_found():
    t = [datetime(2026, 12, 7, 12, 0, tzinfo=TZ).timestamp()]
    fut = (datetime(2026, 12, 9, 20, 0, tzinfo=TZ)).isoformat()
    r = R(deadline=Deadline(has_deadline=True, what="حفلة", kind="event", due_iso=fut))
    store = ReminderStore()
    act = Actionable(r, store, clock=lambda: t[0])
    await act.offer(A, "poster")
    assert "ما حطيت" in await act.try_handle(A, "لا") and store.pending() == []
    await act.offer(A, "poster")
    t[0] += 3600
    assert await act.try_handle(A, "ايه") is None and store.pending() == []  # expired after 30 min
    t[0] = datetime(2026, 12, 7, 12, 0, tzinfo=TZ).timestamp()
    past = Actionable(R(deadline=Deadline(has_deadline=True, what="x", due_iso=(datetime.now(TZ) - timedelta(days=3)).isoformat())), store)
    assert await past.offer(A, "old invoice") == ""
    assert await Actionable(R(deadline=Deadline()), store).offer(A, "just a cat photo") == ""
    broken = R()

    async def boom(*a, **k): raise RuntimeError("down")
    broken.complete_structured = boom
    assert await Actionable(broken, store).offer(A, "x") == ""  # never breaks the file answer
    assert time.time() > 0
