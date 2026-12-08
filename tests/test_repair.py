import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.autopr import AutoPR
from app.operator import Diagnosis, ErrorStore, Operator
from app.repair import (
    Edit,
    Plan,
    Repairer,
    RepairError,
    apply_edits,
    path_ok,
    related_tests,
    trace_paths,
)

SRC = "def f(x):\n    return x['a']\n"
TRACE = 'File "/srv/app/thing.py", line 2, in f\nKeyError: a'
D = Diagnosis(kind="code", cause="missing key", files=["app/thing.py"], fix="use get", risk="low")


class Router:
    def __init__(self, plans):
        self.plans = list(plans)

    async def complete_structured(self, messages, model, kind="fast", **kw):
        self.last = messages
        return self.plans.pop(0)


class PR:
    def __init__(self):
        self.proposed = None

    async def read_file(self, path, ref=""):
        return SRC if path == "app/thing.py" else None

    async def propose_change(self, slug, title, body, files):
        self.proposed = (slug, files)
        return SimpleNamespace(url="https://x/pr/1", error="")


class SB:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    async def run(self, files, tests):
        self.calls.append((files, tests))
        return self.results.pop(0)


GOOD = Plan(summary="use get", edits=[Edit(path="app/thing.py", old="x['a']", new="x.get('a')")])


def test_path_rules():
    assert path_ok("app/thing.py") and path_ok("tests/test_a.py")
    for bad in ("app/operator.py", "app/config.py", "../x.py", "/etc/a.py", "Dockerfile", "app/x.txt", ".github/ci.yml"):
        assert not path_ok(bad)


def test_apply_edits_unique_and_allowed():
    assert "get" in apply_edits({"app/thing.py": SRC}, GOOD.edits)["app/thing.py"]
    with pytest.raises(RepairError):
        apply_edits({"app/thing.py": SRC + SRC}, [Edit(path="app/thing.py", old="return", new="x")])
    with pytest.raises(RepairError):
        apply_edits({"app/operator.py": "a"}, [Edit(path="app/operator.py", old="a", new="b")])


def test_helpers():
    assert trace_paths(TRACE) == ["app/thing.py"]
    assert related_tests(["app/thing.py", "tests/test_x.py"]) == ["tests/test_thing.py", "tests/test_x.py"]


def test_success_opens_pr_after_sandbox_pass():
    pr, sb = PR(), SB([(True, "ok")])
    r = asyncio.run(Repairer(Router([GOOD]), pr, sb).repair("abc", "KeyError a", TRACE, D))
    assert r.pr_url and r.attempts == 1 and pr.proposed[0] == "abc-a1"
    assert "x.get('a')" in pr.proposed[1]["app/thing.py"]


def test_retry_after_sandbox_failure_then_pass():
    pr, sb = PR(), SB([(False, "1 failed"), (True, "ok")])
    r = asyncio.run(Repairer(Router([GOOD, GOOD]), pr, sb).repair("abc", "e", TRACE, D))
    assert r.pr_url and r.attempts == 2 and len(sb.calls) == 2


def test_all_attempts_fail_no_pr():
    pr, sb = PR(), SB([(False, "boom")] * 3)
    r = asyncio.run(Repairer(Router([GOOD] * 3), pr, sb).repair("abc", "e", TRACE, D))
    assert not r.pr_url and r.attempts == 3 and pr.proposed is None and "فشلت" in r.error


def test_syntax_error_never_reaches_sandbox():
    bad = Plan(summary="s", edits=[Edit(path="app/thing.py", old="return x['a']", new="return (")])
    pr, sb = PR(), SB([])
    r = asyncio.run(Repairer(Router([bad] * 3), pr, sb).repair("abc", "e", TRACE, D))
    assert not r.pr_url and sb.calls == []


def test_forbidden_file_edit_rejected():
    bad = Plan(summary="s", edits=[Edit(path="app/operator.py", old="a", new="b")])
    pr, sb = PR(), SB([])
    r = asyncio.run(Repairer(Router([bad] * 3), pr, sb).repair("abc", "e", TRACE, D))
    assert not r.pr_url and sb.calls == []


def _op(repairer):
    s = ErrorStore()
    s.record("KeyError", "a", TRACE)
    return Operator(SimpleNamespace(complete_structured=None), s, Path("."), 5, repairer=repairer), s


def test_operator_reports_pr_and_caps_attempts(monkeypatch):
    monkeypatch.setattr("app.freeze.SELF_FIX", True)  # unfrozen in this test: the repair flow is still exercised
    class Rep:
        calls = 0

        async def repair(self, *a):
            Rep.calls += 1
            return SimpleNamespace(pr_url="https://x/pr/9", error="", attempts=1)
    op, s = _op(Rep())
    e = s.recent()[0]
    sent = []

    async def send(c, t):
        sent.append(t)
    asyncio.run(op.try_repair(e, D, send))
    assert "https://x/pr/9" in sent[0] and "ما انتشر شي" in sent[0]
    asyncio.run(op.try_repair(e, D, send))
    asyncio.run(op.try_repair(e, D, send))
    assert Rep.calls == 2  # 2 per problem per day


def test_operator_skips_high_risk_and_env():
    class Rep:
        async def repair(self, *a):
            raise AssertionError("must not run")
    op, s = _op(Rep())
    e = s.recent()[0]
    async def send(c, t): ...
    for d in (Diagnosis(kind="code", cause="c", fix="f", risk="high"), Diagnosis(kind="environment", cause="c", fix="f")):
        assert asyncio.run(op.try_repair(e, d, send)) == 0


def test_operator_escalates_on_failed_repair(monkeypatch):
    monkeypatch.setattr("app.freeze.SELF_FIX", True)
    class Rep:
        async def repair(self, *a):
            return SimpleNamespace(pr_url="", error="فشلت كل المحاولات: x", attempts=3)
    op, s = _op(Rep())
    sent = []

    async def send(c, t):
        sent.append(t)
    asyncio.run(op.try_repair(s.recent()[0], D, send))
    assert "بحاجة قرارك" in sent[0]


class FakeGH:
    """Minimal githubkit stand-in recording calls."""
    def __init__(self):
        self.files, self.refs, self.prs = {}, [], []
        outer = self

        class P:
            def __init__(s, d): s.parsed_data = d

        class Repos:
            async def async_get(s, o, n): return P(SimpleNamespace(default_branch="main"))
            async def async_get_content(s, o, n, path, params=None):
                if path in outer.files:
                    return P(SimpleNamespace(content="", sha="s1"))
                raise KeyError(path)
            async def async_create_or_update_file_contents(s, o, n, path, data=None): outer.files[path] = data

        class Git:
            async def async_get_ref(s, o, n, ref): return P(SimpleNamespace(object_=SimpleNamespace(sha="base")))
            async def async_create_ref(s, o, n, data=None):
                if data["ref"] in outer.refs:
                    raise Exception("422 Reference already exists")
                outer.refs.append(data["ref"])

        class Pulls:
            async def async_create(s, o, n, data=None):
                outer.prs.append(data)
                return P(SimpleNamespace(html_url="https://gh/pr/2"))
        self.rest = SimpleNamespace(repos=Repos(), git=Git(), pulls=Pulls())


def test_autopr_propose_change_branch_and_dedupe():
    gh = FakeGH()
    a = AutoPR("t", "o/r", gh=gh)
    r = asyncio.run(a.propose_change("abc-a1", "Fix x", "body", {"app/thing.py": "x=1\n"}))
    assert r.url == "https://gh/pr/2" and gh.refs == ["refs/heads/fix/abc-a1"] and gh.prs[0]["base"] == "main"
    assert asyncio.run(a.propose_change("abc-a1", "Fix x", "body", {"app/thing.py": "x"})).error == "already proposed"
    assert asyncio.run(a.propose_change("../bad", "t", "b", {"a": "b"})).error
