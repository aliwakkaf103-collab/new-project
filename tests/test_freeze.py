"""External review item 1: self-modification freeze."""
import asyncio

from app import freeze
from app.autopr import AutoPR


def test_defaults_frozen_and_protected_paths():
    assert freeze.frozen("fix") and freeze.frozen("merge")
    assert freeze.protected(".github/workflows/ci.yml") and freeze.protected("app/vault.py")
    assert freeze.protected("app/access.py") and freeze.protected("app/freeze.py")
    assert not freeze.protected("app/reminders.py")


def test_auto_revert_stays_live_per_alis_authorization():
    """Ali pre-authorized auto-revert of a bad deploy (11:13); only he can flip SELF_DEPLOY off."""
    assert not freeze.frozen("deploy")


def test_merge_refused_when_frozen():
    ok, why = asyncio.run(AutoPR("", "o/r", gh=object()).merge_pr(1, "x"))
    assert not ok and "frozen" in why


def test_propose_change_refuses_protected_paths():
    pr = asyncio.run(AutoPR("", "o/r", gh=object()).propose_change("testslug", "t", "b", {".github/workflows/ci.yml": "x"}))
    assert pr.error == "protected path"
    pr2 = asyncio.run(AutoPR("", "o/r", gh=object()).propose_change("testslug", "t", "b", {"app/vault.py": "x"}))
    assert pr2.error == "protected path"


def test_try_repair_is_read_only_by_default():
    """With the freeze on (default), the repairer is never invoked even for a clean low-risk code fix."""
    import asyncio
    from pathlib import Path
    from types import SimpleNamespace

    from app.operator import Diagnosis, ErrorStore, Operator
    s = ErrorStore()
    s.record("KeyError", "a", 'File "app/x.py", line 1, in f\nKeyError: a')
    called = []

    class Rep:
        async def repair(self, *a):
            called.append(1)
            return SimpleNamespace(pr_url="https://x/pr/1", error="", attempts=1)

    op = Operator(SimpleNamespace(complete_structured=None), s, Path("."), 5, repairer=Rep())
    e = s.recent()[0]

    async def send(c, t):
        pass

    d = Diagnosis(kind="code", cause="c", files=["app/x.py"], fix="f", risk="low")
    assert asyncio.run(op.try_repair(e, d, send)) == 0 and not called
