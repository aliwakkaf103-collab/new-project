import asyncio
from pathlib import Path
from types import SimpleNamespace

from app.autopr import AutoPR
from app.operator import ErrorStore, Operator

FP = "abcdef012345"
URL = "https://github.com/o/r/pull/7"


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakePR:
    def __init__(self, **kw):
        self.info = {"state": "open", "merged": False, "head_ref": "fix/abc-a1", "head_sha": "h", "merge_sha": None, "mergeable": True}
        self.info.update(kw)
        self.merged, self.closed, self.reverted = False, False, None
        self.revert_ok = True

    async def get_pr(self, n):
        return self.info

    async def merge_pr(self, n, title=""):
        self.merged = True
        return True, "m123456789"

    async def close_pr(self, n):
        self.closed = True
        return True

    async def revert_to_parent(self, sha, msg):
        self.reverted = sha
        return (True, "rev1234567") if self.revert_ok else (False, "newer commits exist")


def mk(pr, clock=None, health=None):
    s = ErrorStore()
    s.record("KeyError", "a", "x")
    s.set_diag(s.recent()[0]["fp"], None, "pr_open")
    s.db.execute("INSERT INTO op_prs(fp,number,url,state) VALUES(?,?,?, 'open')", (FP, 7, URL))
    s.db.commit()
    op = Operator(None, s, Path("."), 1, pr=pr, health=health, clock=clock or Clock())
    return op, s


def run(c):
    return asyncio.run(c)


def test_approve_merges_only_our_open_fix_pr():
    pr = FakePR()
    op, s = mk(pr)
    assert "دمجت" in run(op.acommand(f"اعتمد الإصلاح {FP}")) and pr.merged
    assert s.pr(FP)["state"] == "merged" and s.pr(FP)["merge_sha"] == "m123456789"


def test_foreign_branch_never_merged():
    pr = FakePR(head_ref="feature/other")
    op, s = mk(pr)
    assert "ما رح ألمسه" in run(op.acommand(f"اعتمد الإصلاح {FP}")) and not pr.merged


def test_conflict_not_merged_and_unknown_id():
    op, s = mk(FakePR(mergeable=False))
    assert "تعارض" in run(op.acommand(f"اعتمد الإصلاح {FP}"))
    assert "ما لقيت" in run(op.acommand("اعتمد الإصلاح 000000000000"))
    assert run(op.acommand("اعتمد شي ثاني")) is None


def test_reject_closes():
    pr = FakePR()
    op, s = mk(pr)
    assert "سكّرت" in run(op.acommand(f"ارفض الإصلاح {FP}")) and pr.closed and s.pr(FP)["state"] == "closed"


def _merged(op, s, clock):
    s.set_pr(FP, state="merged", merge_sha="m123", merged_at=clock.t)


def test_watch_starts_only_after_new_boot_then_verifies():
    clock, pr, sent = Clock(1000), FakePR(), []
    op, s = mk(pr, clock)

    async def send(c, t):
        sent.append(t)
    _merged(op, s, clock)
    clock.t = 1100
    run(op.watch(send))
    assert s.pr(FP)["state"] == "merged"  # same process as before the merge: not deployed yet
    op2 = Operator(None, s, Path("."), 1, pr=pr, clock=clock)  # a new process boots after the deploy
    clock.t = 1200
    op2.boot_ts = 1150
    run(op2.watch(send))
    assert s.pr(FP)["state"] == "watching"
    clock.t = 1150 + 301
    run(op2.watch(send))
    assert s.pr(FP)["state"] == "verified" and s.get_state("known_good") == "m123" and "ثبت" in sent[-1] and pr.reverted is None


def _watching(op, s, clock, boot=1150):
    s.set_pr(FP, state="watching", merge_sha="m123", merged_at=1000, watch_start=boot)
    op.boot_ts = boot


def test_repeated_new_error_triggers_revert_and_report():
    clock, pr, sent = Clock(1300), FakePR(), []
    op, s = mk(pr, clock)
    _watching(op, s, clock)
    for _ in range(3):
        s.record("ValueError", "new bug", "x")
    s.db.execute("UPDATE op_errors SET first=1200 WHERE exc_type='ValueError'")
    s.db.commit()

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert pr.reverted == "m123" and s.pr(FP)["state"] == "reverted" and "رجّعت" in sent[0]


def test_unhealthy_triggers_revert():
    clock, pr, sent = Clock(1300), FakePR(), []

    async def bad():
        return False
    op, s = mk(pr, clock, health=bad)
    _watching(op, s, clock)

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert pr.reverted == "m123"


def test_revert_failure_escalates_urgently():
    clock, pr, sent = Clock(1300), FakePR(), []
    pr.revert_ok = False

    async def bad():
        return False
    op, s = mk(pr, clock, health=bad)
    _watching(op, s, clock)

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert s.pr(FP)["state"] == "revert_failed" and "عاجل" in sent[0]


def test_env_errors_do_not_count_against_deploy():
    clock, pr, sent = Clock(1300), FakePR(), []
    op, s = mk(pr, clock)
    _watching(op, s, clock)
    for _ in range(12):
        s.record("RuntimeError", "429 quota exceeded", "y")
    s.db.execute("UPDATE op_errors SET first=1200 WHERE exc_type='RuntimeError'")
    s.db.commit()

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert pr.reverted is None


def test_deploy_stalled_reported_not_reverted():
    clock, pr, sent = Clock(1000), FakePR(), []
    op, s = mk(pr, clock)
    _merged(op, s, clock)
    clock.t = 1000 + 901

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert s.pr(FP)["state"] == "deploy_stalled" and pr.reverted is None and "Railway" in sent[0]


def test_manual_merge_on_github_is_detected():
    clock, pr, sent = Clock(1000), FakePR(merged=True, state="closed", merge_sha="zz9"), []
    op, s = mk(pr, clock)

    async def send(c, t):
        sent.append(t)
    run(op.watch(send))
    assert s.pr(FP)["state"] == "merged" and s.pr(FP)["merge_sha"] == "zz9"


class GH:
    def __init__(self, head="m123"):
        self.updated, self.created = None, None
        outer, head_ = self, head

        class P:
            def __init__(s, d): s.parsed_data = d

        class Git:
            async def async_get_ref(s, o, n, ref): return P(SimpleNamespace(object_=SimpleNamespace(sha=head_)))
            async def async_get_commit(s, o, n, sha):
                if sha == "m123":
                    return P(SimpleNamespace(parents=[SimpleNamespace(sha="p1")], tree=SimpleNamespace(sha="t-m")))
                return P(SimpleNamespace(parents=[], tree=SimpleNamespace(sha="t-parent")))
            async def async_create_commit(s, o, n, data=None):
                outer.created = data
                return P(SimpleNamespace(sha="newc"))
            async def async_update_ref(s, o, n, ref, data=None): outer.updated = (ref, data)

        class Repos:
            async def async_get(s, o, n): return P(SimpleNamespace(default_branch="main"))
        self.rest = SimpleNamespace(git=Git(), repos=Repos())


def test_real_revert_restores_parent_tree_fast_forward_only():
    gh = GH()
    ok, sha = run(AutoPR("t", "o/r", gh=gh).revert_to_parent("m123", "revert"))
    assert ok and sha == "newc" and gh.created["tree"] == "t-parent" and gh.created["parents"] == ["m123"]
    assert gh.updated == ("heads/main", {"sha": "newc", "force": False})


def test_revert_refused_when_newer_commits_exist():
    gh = GH(head="later")
    ok, why = run(AutoPR("t", "o/r", gh=gh).revert_to_parent("m123", "revert"))
    assert not ok and why == "newer commits exist" and gh.created is None
