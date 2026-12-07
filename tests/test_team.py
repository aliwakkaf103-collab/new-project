import asyncio

from app.brain.assistant import Assistant
from app.brain.router import AllProvidersFailed, Candidate, ModelRouter
from app.digest import FWD_PREFIX
from app.persona import PERSONA
from app.profiles import Profiles
from app.team import JOBS_PER_HOUR, MAX_CALLS, SubJob, Team, TeamPlan
from tests.test_router import FakeResp


class Res:
    def __init__(self, text, provider):
        self.text, self.provider = text, provider


class FakeRouter:
    """Workers answer as provider 'w'; the reviewer must be called with exclude={'w'} and answers as 'rev'."""

    def __init__(self, plan, fail_review_independent=False):
        self.plan, self.calls, self.running, self.peak = plan, [], 0, 0
        self.fail_independent = fail_review_independent

    async def complete_structured(self, msgs, model, kind="fast", **k):
        self.calls.append("plan")
        return self.plan

    async def complete(self, msgs, kind="fast", exclude=None, **k):
        sysm = msgs[0]["content"]
        if "مراجع مستقل" in sysm:
            self.calls.append(f"review:{sorted(exclude or [])}")
            if exclude and self.fail_independent:
                raise AllProvidersFailed({"x": "none"})
            return Res("الجواب النهائي [2]\nملاحظات المراجعة: صححت رقما", "rev")
        self.calls.append("work")
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.02)
        self.running -= 1
        return Res("نتيجة [1]" if "باحث" in sysm else "جدول", "w")


class Searcher:
    async def gather(self, q):
        return [("T", f"https://s.example/{q[:3]}", "نص")]


def plan3():
    return TeamPlan(jobs=[SubJob(role="researcher", task="ابحث أ"), SubJob(role="researcher", task="ابحث ب"), SubJob(role="analyst", task="قارن")])


async def test_parallel_workers_independent_reviewer_sources_renumbered_and_budget():
    r, sent = FakeRouter(plan3()), []

    async def send(c, t): sent.append(t)
    t = Team(r, Searcher(), send)
    out = await t.try_handle(1, "فريق: قارن لي بين أ وب")
    assert r.peak == 3 and r.calls.count("work") == 3 and "review:['w']" in r.calls  # parallel, reviewer on another provider
    assert "الجواب النهائي" in out and "ملاحظات المراجعة" in out and "مراجع rev" in out and "5 استدعاء" in out
    assert out.count("https://s.example/") == 2 and "[1] T" in out and "[2] T" in out  # global source numbering, links by code
    assert sent and "الفريق" in sent[0] and "الباحث" in sent[0] and "المحلل" in sent[0]  # progress message
    assert len(r.calls) <= MAX_CALLS


async def test_max_three_jobs_and_unknown_roles_dropped():
    many = TeamPlan(jobs=[SubJob(role="researcher", task=f"م{i}") for i in range(6)] + [SubJob(role="coder", task="شغل كود")])
    r = FakeRouter(many)
    await Team(r, Searcher()).try_handle(1, "فريق: شي كبير")
    assert r.calls.count("work") == 3


async def test_two_jobs_per_hour_per_user_then_normal_chat_still_works():
    now = [1000.0]
    r = FakeRouter(plan3())
    t = Team(r, Searcher(), clock=lambda: now[0])
    for _ in range(JOBS_PER_HOUR):
        assert "الجواب" in await t.try_handle(1, "فريق: س")
    assert "جرب بعد شوي" in await t.try_handle(1, "فريق: س")
    assert "الجواب" in await t.try_handle(2, "فريق: س")  # other user has their own allowance
    now[0] += 3601
    assert "الجواب" in await t.try_handle(1, "فريق: س")


async def test_only_explicit_trigger_no_automatic_splitting():
    r = FakeRouter(plan3())
    t = Team(r, Searcher())
    for text in ("قارن لي بين أ وب وابحث وحلل", "الفريق ممتاز", "team work makes it", "شو رأيك بفريق: برشلونة؟"):
        assert await t.try_handle(1, text) is None
    assert r.calls == []
    assert "اكتب الطلب" in await t.try_handle(1, "فريق:   ")


async def test_empty_plan_or_planner_failure_falls_back_to_one_normal_answer():
    r = FakeRouter(TeamPlan(jobs=[]))
    out = await Team(r, Searcher()).try_handle(1, "فريق: سؤال")
    assert "عادي" in out and r.calls[0] == "plan"

    class Boom(FakeRouter):
        async def complete_structured(self, *a, **k): raise RuntimeError("down")
    assert "عادي" in await Team(Boom(None), Searcher()).try_handle(1, "فريق: سؤال")


async def test_one_failed_worker_does_not_sink_the_job_and_single_provider_is_admitted():
    class Flaky(FakeRouter):
        async def complete(self, msgs, kind="fast", exclude=None, **k):
            if "ابحث أ" in msgs[1]["content"]:
                raise RuntimeError("provider down")
            return await super().complete(msgs, kind, exclude, **k)
    r = Flaky(plan3(), fail_review_independent=True)
    out = await Team(r, Searcher()).try_handle(1, "فريق: س")
    assert "الجواب النهائي" in out and "بدون مزود مستقل" in out


async def test_deadline_falls_back_and_progress_failure_is_harmless():
    class Slow(FakeRouter):
        async def complete(self, msgs, kind="fast", exclude=None, **k):
            if "مراجع مستقل" in msgs[0]["content"] or "باحث" in msgs[0]["content"] or "محلل" in msgs[0]["content"]:
                await asyncio.sleep(5)
            return Res("جواب عادي", "w")

    async def bad_send(c, t): raise RuntimeError("tg down")
    import app.team as tm
    old, tm.DEADLINE_S = tm.DEADLINE_S, 0.2
    try:
        out = await Team(Slow(plan3()), Searcher(), bad_send).try_handle(1, "فريق: س")
    finally:
        tm.DEADLINE_S = old
    assert "جواب عادي" in out and "عادي" in out


async def test_real_router_exclude_skips_the_workers_provider():
    calls = []

    async def comp(model, messages, **kw):
        calls.append(model)
        return FakeResp("ok")
    chains = {k: [Candidate("gemini", "g"), Candidate("groq", "q")] for k in ("fast", "deep", "code", "vision")}
    r = ModelRouter(chains, completion=comp)
    res = await r.complete([{"role": "user", "content": "x"}], kind="deep", exclude={"gemini"})
    assert res.provider == "groq" and calls == ["q"]
    try:
        await r.complete([{"role": "user", "content": "x"}], kind="deep", exclude={"gemini", "groq"})
        raise AssertionError("expected failure")
    except AllProvidersFailed:
        pass


async def test_assistant_routes_trigger_to_team_and_forwarded_text_cannot_start_it():
    from tests.test_extras import R
    r = FakeRouter(plan3())
    team = Team(r, Searcher())
    a = Assistant(R("رد عادي"), PERSONA, profiles=Profiles(":memory:", {1}), pre_skills=[team])
    assert "الجواب النهائي" in await a.reply(2, "فريق: حلل لي هالموضوع")  # any whitelisted user, not owner-only
    assert "الجواب النهائي" not in await a.reply(2, FWD_PREFIX + "فريق: حلل لي هالموضوع")
