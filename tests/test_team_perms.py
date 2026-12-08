import asyncio

from app.team import PERMS, Budget, SubJob, Team, can_use


class Searcher:
    def __init__(self): self.calls = []

    async def gather(self, q):
        self.calls.append(q)
        return [("عنوان", "http://x", "نص")]


class Router:
    async def complete(self, *a, **k):
        class R:
            text = "جواب"
        return R()


def test_matrix_only_researcher_may_search_and_nobody_writes():
    assert can_use("researcher", "search")
    assert not can_use("analyst", "search") and not can_use("reviewer", "search")
    assert not can_use("hacker", "search") and not can_use("researcher", "send_email")  # unknown role / tool: denied
    assert all(not p["writes"] for p in PERMS.values())


async def test_analyst_job_never_reaches_the_search_tool():
    sr = Searcher()
    team = Team(Router(), sr)
    job, _res, srcs = await team._work(Budget(), asyncio.Semaphore(1), SubJob(role="analyst", task="قارن الأرقام"))
    assert sr.calls == [] and srcs == []


async def test_researcher_job_searches():
    sr = Searcher()
    team = Team(Router(), sr)
    _job, _res, srcs = await team._work(Budget(), asyncio.Semaphore(1), SubJob(role="researcher", task="أسعار"))
    assert sr.calls == ["أسعار"] and len(srcs) == 1
