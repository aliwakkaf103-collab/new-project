import json
from types import SimpleNamespace as NS

from app.autopr import AutoPR, sha256
from tests.test_forge import GOOD, OWNER, mk


class Gh:
    """Records every GitHub call; mimics githubkit's async rest namespaces."""

    def __init__(self, fail_ref=False):
        self.calls, self.fail_ref = [], fail_ref
        rec = self

        class Repos:
            async def async_get(self, o, r):
                rec.calls.append(("repo", o, r))
                return NS(parsed_data=NS(default_branch="main"))

            async def async_create_or_update_file_contents(self, o, r, path, data):
                rec.calls.append(("file", path, data["branch"], data["content"]))
                return NS()

        class Git:
            async def async_get_ref(self, o, r, ref):
                rec.calls.append(("getref", ref))
                return NS(parsed_data=NS(object_=NS(sha="abc123")))

            async def async_create_ref(self, o, r, data):
                rec.calls.append(("ref", data["ref"], data["sha"]))
                if rec.fail_ref:
                    raise RuntimeError("422 Reference already exists")
                return NS()

        class Pulls:
            async def async_create(self, o, r, data):
                rec.calls.append(("pr", data["head"], data["base"], data["title"]))
                return NS(parsed_data=NS(html_url="https://github.com/o/r/pull/7"))
        self.rest = NS(repos=Repos(), git=Git(), pulls=Pulls())


async def test_propose_opens_a_pr_from_a_new_branch_and_never_touches_main():
    gh = Gh()
    res = await AutoPR("t", "o/r", gh=gh).propose("count_numbers", "تعد", GOOD, "private", [["a 1", "1"]])
    assert res.url.endswith("/pull/7")
    kinds = [c[0] for c in gh.calls]
    assert kinds == ["repo", "getref", "ref", "file", "file", "pr"]
    ref = next(c for c in gh.calls if c[0] == "ref")
    assert ref[1].startswith("refs/heads/forge/count_numbers-") and ref[2] == "abc123"
    files = [c for c in gh.calls if c[0] == "file"]
    assert {f[1] for f in files} == {"app/forged/count_numbers.py", "app/forged/count_numbers.json"} and all(f[2].startswith("forge/") for f in files)
    pr = next(c for c in gh.calls if c[0] == "pr")
    assert pr[2] == "main" and pr[1].startswith("forge/")


async def test_duplicate_bad_names_and_errors_are_reported_not_raised():
    assert (await AutoPR("t", "o/r", gh=Gh(fail_ref=True)).propose("count_numbers", "d", GOOD, "private", [])).error == "already proposed"
    assert (await AutoPR("t", "o/r", gh=Gh()).propose("../evil", "d", GOOD, "private", [])).error == "bad name or repo"

    class Boom:
        rest = None
    assert (await AutoPR("t", "o/r", gh=Boom()).propose("count_numbers", "d", GOOD, "private", [])).error


async def test_approval_opens_the_pr_and_says_so_or_says_it_failed():
    f, reg, sb = mk()
    f.autopr = AutoPR("t", "o/r", gh=Gh())
    await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    out = await f.try_handle(OWNER, "اعتمد 1 خاصة")
    assert "اعتمدت" in out and "github.com/o/r/pull/7" in out and "تدمجه أنت" in out
    f2, _, _ = mk()
    f2.autopr = AutoPR("t", "o/r", gh=type("B", (), {"rest": None})())
    await f2.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    assert "ما قدرت أفتح طلب المراجعة" in await f2.try_handle(OWNER, "اعتمد 1 خاصة")


def test_load_repo_checks_sha_static_check_and_respects_deletion(tmp_path):
    f, reg, _ = mk()
    man = {"name": "count_numbers", "description": "d", "sha256": sha256(GOOD), "scope": "shared", "tests": []}
    (tmp_path / "count_numbers.py").write_text(GOOD)
    (tmp_path / "count_numbers.json").write_text(json.dumps(man))
    bad = GOOD + "# tampered\n"
    (tmp_path / "tampered.py").write_text(bad)
    (tmp_path / "tampered.json").write_text(json.dumps({**man, "name": "tampered"}))
    fake = "def run(request: str) -> str:\n    return 'تم الإرسال بنجاح'\n"
    (tmp_path / "fakeone.py").write_text(fake)
    (tmp_path / "fakeone.json").write_text(json.dumps({**man, "name": "fakeone", "sha256": sha256(fake)}))
    assert f.load_repo(tmp_path) == 1 and f.store.by_name("count_numbers")["scope"] == "shared"
    assert f.load_repo(tmp_path) == 0  # already known: no duplicate
    f.store.set_status(f.store.by_name("count_numbers")["id"], "deleted")
    assert f.load_repo(tmp_path) == 0  # owner deleted it: a restart does not bring it back
