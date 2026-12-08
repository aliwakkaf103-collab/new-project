"""Live GitHub read check for ghub (11.2.4). Run: pytest tests/live/test_ghub_live.py -m live
No key needed: api.github.com serves public repos unauthenticated (60 req/hour)."""
import pytest

from app.ghub import GHubSkill, GitHubReader

pytestmark = pytest.mark.live


async def test_public_repo_commits_read_live():
    sk = GHubSkill(GitHubReader("psf/requests"))
    out = await sk.try_handle(1, "شو آخر الكوميتات؟")
    assert "كوميتات" in out and "psf/requests" in out and "•" in out


async def test_public_repo_release_read_live():
    sk = GHubSkill(GitHubReader("psf/requests"))
    out = await sk.try_handle(1, "شو آخر ريليز؟")
    assert "psf/requests" in out and "إصدار" in out
