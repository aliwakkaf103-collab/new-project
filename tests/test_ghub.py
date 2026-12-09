import pytest

from app.ghub import COMMITS_RE, GHubSkill, GitHubReader


class Resp:
    def __init__(self, code, data): self.status_code, self._data = code, data

    def json(self): return self._data


class HTTP:
    def __init__(self, routes): self.routes, self.calls = routes, []

    async def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        for pat, resp in self.routes.items():
            if pat in url:
                return resp
        return Resp(404, {})


COMMITS = [{"sha": "abc1234567", "commit": {"message": "إصلاح زر الإرسال\nتفصيل زائد", "author": {"name": "Ali", "date": "2026-12-09T01:00:00Z"}}}]
ISSUES = [{"number": 12, "title": "الزر ما بيشتغل"}, {"number": 9, "title": "تحسين الصوت", "pull_request": {}}]
PULLS = [{"number": 5, "title": "دمج مهارة جديدة", "state": "open"}, {"number": 4, "title": "إصلاح", "state": "closed", "merged_at": "x"}]


def mk(routes, repo="ali/new-project"):
    return GHubSkill(GitHubReader(repo, http=HTTP(routes)))


async def test_commits_summary_quotes_real_numbers():
    sk = mk({"/commits": Resp(200, COMMITS)})
    out = await sk.try_handle(1, "شو آخر الكوميتات؟")
    assert "abc1234" in out and "إصلاح زر الإرسال" in out and "Ali" in out and "2026-12-09" in out
    assert "تفصيل زائد" not in out  # first line only


async def test_issues_filters_pull_requests_and_empty_is_good_news():
    sk = mk({"/issues": Resp(200, ISSUES)})
    out = await sk.try_handle(1, "شو المشاكل المفتوحة؟")
    assert "#12" in out and "#9" not in out  # the PR-shaped row is not an issue
    sk2 = mk({"/issues": Resp(200, [])})
    assert "ما في مشاكل مفتوحة" in await sk2.try_handle(1, "شو الإشوات؟")


async def test_pulls_states_and_release():
    sk = mk({"/pulls": Resp(200, PULLS), "/releases/latest": Resp(200, {"tag_name": "v3.98", "name": "طابور الإرسال", "published_at": "2026-12-09T02:00:00Z"})})
    out = await sk.try_handle(1, "شو آخر طلبات السحب؟")
    assert "#5 (مفتوح)" in out and "#4 (مدموج)" in out
    rel = await sk.try_handle(1, "شو آخر ريليز؟")
    assert "v3.98" in rel and "2026-12-09" in rel


async def test_failures_are_stated_plainly_and_unrelated_text_passes_through():
    sk = mk({"/commits": Resp(403, {})})
    out = await sk.try_handle(1, "شو آخر الكوميتات؟")
    assert "حدّ الطلبات" in out and "ما بقدر" not in out
    sk404 = mk({})
    assert "ما لقيت المستودع" in await sk404.try_handle(1, "شو آخر الكوميتات؟")
    assert await sk.try_handle(1, "كيف الطقس بدمشق اليوم") is None  # not a repo question


async def test_cooldown_saves_repeated_calls_and_per_chat_isolation():
    routes = {"/commits": Resp(200, COMMITS)}
    http = HTTP(routes)
    sk = GHubSkill(GitHubReader("ali/new-project", http=http))
    await sk.try_handle(1, "شو آخر الكوميتات؟")
    second = await sk.try_handle(1, "شو آخر الكوميتات؟")
    assert "قبل أقل من دقيقة" in second and len(http.calls) == 1
    await sk.try_handle(2, "شو آخر الكوميتات؟")  # another chat is not throttled
    assert len(http.calls) == 2
    assert COMMITS_RE.search("آخر commits")


async def test_no_repo_configured_stays_silent():
    sk = GHubSkill(GitHubReader("", http=HTTP({})))
    assert await sk.try_handle(1, "شو آخر الكوميتات؟") is None
    sk2 = GHubSkill(None)
    assert await sk2.try_handle(1, "شو آخر الكوميتات؟") is None


@pytest.mark.parametrize("text", [
    "شو آخر الكوميتات؟", "شو المشاكل المفتوحة؟", "شو الإشوات؟", "شو آخر طلبات السحب؟",
    "شو آخر ريليز؟", "في issues؟", "شو آخر إصدار من البوت", "ورجيني المشاكل المفتوحة بالمشروع",
])
def test_repo_questions_still_detected(text):
    assert GHubSkill(None)._kind(text) is not None


@pytest.mark.parametrize("text", [
    "شو المشاكل اللي عندي بالشغل", "عندي مشاكل بالنوم", "كيف أحل مشاكل الإنترنت",
    "شو رأيك بكوميت سيء", "شو آخر إصدار من الآيفون", "طلبات السحب من البنك",
])
def test_everyday_words_are_not_github(text):
    assert GHubSkill(None)._kind(text) is None
