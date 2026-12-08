import pytest

from app.brain.assistant import Assistant
from app.digest import FWD_PREFIX
from app.forge import (
    CALLS_PER_HOUR,
    Draft,
    E2BSandbox,
    Forge,
    ForgeStore,
    SandboxResult,
    code_hash,
    static_check,
)
from app.persona import PERSONA
from app.profiles import Profiles
from app.toolreg import ToolChoice, ToolRegistry
from tests.test_extras import R
from tests.test_toolreg import CR

OWNER, FRIEND = 1, 2
GOOD = "import re\n\ndef run(request: str) -> str:\n    return str(len(re.findall(r'\\d+', request)))\n"


class FakeSandbox:
    """Stands in for E2B: really executes the code in-process ONLY inside tests, to check the orchestration."""

    def __init__(self):
        self.calls = []

    async def run(self, code, inputs):
        self.calls.append((code, list(inputs)))
        ns = {}
        exec(code, ns)  # noqa: S102  test double only
        return SandboxResult(True, [str(ns["run"](i)) for i in inputs])


class DR(CR):
    def __init__(self, draft):
        super().__init__("x")
        self.draft = draft

    async def complete_structured(self, msgs, model, kind="fast", **k):
        if model is Draft:
            return self.draft
        if model is ToolChoice:
            return self.choice
        return await R.complete_structured(self, msgs, model, kind, **k)


def draft(code=GOOD, expected=("2", "1", "0")):
    return Draft(name="count_numbers", description="تعد الأرقام بالنص", code=code, test_inputs=["a 1 b 22", "x 5", "none"], expected=list(expected), explanation="تعد الأرقام.")


def mk(d=None, sandbox="fake"):
    sb = FakeSandbox() if sandbox == "fake" else None
    reg = ToolRegistry(is_owner=lambda c: c == OWNER)
    f = Forge(ForgeStore(":memory:"), DR(d or draft()), reg, sb, lambda c: c == OWNER, clock=lambda: 1000.0)
    return f, reg, sb


@pytest.mark.parametrize("code,why", [
    ("import os\ndef run(r): return r", "مكتبات"),
    ("import subprocess\ndef run(r): return r", "مكتبات"),
    ("def run(r): return eval(r)", "eval"),
    ("def run(r): return open('/etc/passwd').read()", "open"),
    ("def run(r): return r.__class__.__mro__", "داخلية"),
    ("def run(r): return getattr(r, 'x')", "getattr"),
    ("def helper(r): return r", "run"),
    ("def run(r: str: return", "كتابة"),
    ("x = 1\n" * 2000, "طويل"),
])
def test_static_check_blocks_dangerous_code(code, why):
    ok, reason, _ = static_check(code)
    assert not ok and why in reason


def test_static_check_accepts_clean_code():
    assert static_check(GOOD) == (True, "", ["re"])


async def test_draft_is_tested_explained_and_not_a_tool_until_owner_approves():
    f, reg, sb = mk()
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام بالنص")
    assert "مسودة رقم 1" in out and "✓" in out and GOOD.strip() in out and "اعتمد 1 خاصة" in out and "ما بتوصل للنت" in out
    assert sb.calls and "skill_count_numbers" not in {t.name for t in reg.allowed(OWNER)}  # still not a tool
    assert "بدك" in await f.try_handle(OWNER, "اعتمد 1")  # scope must be chosen explicitly
    assert reg.allowed(OWNER) == []
    assert "اعتمدت" in await f.try_handle(OWNER, "اعتمد 1 خاصة")
    assert [t.name for t in reg.allowed(OWNER)] == ["skill_count_numbers"] and reg.allowed(FRIEND) == []  # private = owner only
    assert await reg.call(OWNER, "skill_count_numbers", "a 1 b 2 c 3") == "3"
    assert await reg.call(FRIEND, "skill_count_numbers", "1") is None


async def test_shared_scope_is_available_to_friends_and_nothing_leaks_but_the_text():
    f, reg, sb = mk()
    await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    await f.try_handle(OWNER, "اعتمد 1 مشتركة")
    assert await reg.call(FRIEND, "skill_count_numbers", "7 8") == "2"
    assert sb.calls[-1][1] == ["7 8"]  # only the request text reaches the sandbox


async def test_failed_tests_or_sandbox_errors_can_never_be_approved():
    f, reg, sb = mk(draft(expected=("99", "1", "0")))
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert "جربت أبنيها 3 مرات" in out and "ما بتنعتمد" in out
    assert "ما في مسودة مجربة" in await f.try_handle(OWNER, "اعتمد 1 خاصة") and reg.allowed(OWNER) == []

    class Bad(FakeSandbox):
        async def run(self, code, inputs):
            return SandboxResult(False, error="Timeout")
    f.sandbox = Bad()
    assert "فشلت" in await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert "ما في مسودة مجربة" in await f.try_handle(OWNER, "اعتمد 2 خاصة")


async def test_no_sandbox_means_no_tool():
    f, reg, _ = mk(sandbox=None)
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert "E2B" in out and reg.allowed(OWNER) == []
    assert "ما في مسودة" in await f.try_handle(OWNER, "اعتمد 1 خاصة")


async def test_only_the_owner_typing_directly_can_create_or_approve():
    f, reg, _ = mk()
    assert await f.try_handle(FRIEND, "ابني لي أداة بايثون") is None
    assert await f.try_handle(OWNER, FWD_PREFIX + "ابني لي أداة بايثون") is None  # forwarded text is data
    await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert await f.try_handle(FRIEND, "اعتمد 1 مشتركة") is None
    assert await f.try_handle(OWNER, FWD_PREFIX + "اعتمد 1 مشتركة") is None
    assert reg.allowed(OWNER) == []


async def test_hash_binding_tamper_and_restart_reload():
    f, reg, _ = mk()
    await f.try_handle(OWNER, "ابني لي أداة بايثون")
    f.store.db.execute("UPDATE forge_skills SET code=? WHERE id=1", (GOOD.replace("len", "str"),))
    assert "تغيّر" in await f.try_handle(OWNER, "اعتمد 1 خاصة") and reg.allowed(OWNER) == []
    f.store.db.execute("UPDATE forge_skills SET code=? WHERE id=1", (GOOD,))
    await f.try_handle(OWNER, "اعتمد 1 مشتركة")
    reg2 = ToolRegistry(is_owner=lambda c: c == OWNER)
    f2 = Forge(f.store, f.router, reg2, FakeSandbox(), lambda c: c == OWNER)
    assert f2.load() == 1 and "skill_count_numbers" in {t.name for t in reg2.allowed(FRIEND)}
    f.store.db.execute("UPDATE forge_skills SET code=? WHERE id=1", (GOOD + "# edited\n",))  # changed after approval
    reg3 = ToolRegistry()
    assert Forge(f.store, f.router, reg3, FakeSandbox(), lambda c: True).load() == 0 and reg3.allowed(OWNER) == []
    assert code_hash(GOOD) != code_hash(GOOD + "x")


async def test_kill_switch_delete_list_and_rate_limit():
    f, reg, sb = mk()
    await f.try_handle(OWNER, "ابني لي أداة بايثون")
    await f.try_handle(OWNER, "اعتمد 1 مشتركة")
    assert "معتمدة" in await f.try_handle(OWNER, "شو المهارات البرمجية")
    for _ in range(CALLS_PER_HOUR):
        assert await reg.call(FRIEND, "skill_count_numbers", "1") == "1"
    assert "حد" in await reg.call(FRIEND, "skill_count_numbers", "1")
    assert await reg.call(OWNER, "skill_count_numbers", "1") == "1"  # limit is per user
    assert "وقفت" in await f.try_handle(OWNER, "وقف كل المهارات البرمجية")
    assert await reg.call(OWNER, "skill_count_numbers", "1") is None
    assert "رجّعت" in await f.try_handle(OWNER, "شغل المهارات البرمجية")
    assert await reg.call(OWNER, "skill_count_numbers", "5") == "1"
    assert "حذفت" in await f.try_handle(OWNER, "احذف مهارة count_numbers")
    assert await reg.call(OWNER, "skill_count_numbers", "1") is None and reg.allowed(OWNER) == []


async def test_assistant_escalation_finds_an_approved_skill_and_friends_cannot_create():
    f, reg, _ = mk()
    await f.try_handle(OWNER, "ابني لي أداة بايثون")
    await f.try_handle(OWNER, "اعتمد 1 مشتركة")
    f.router.text = "[[NEED_CAPABILITY: count numbers]]"
    f.router.choice = ToolChoice(tool="skill_count_numbers", request="ع 1 2 3")
    p = Profiles(":memory:", {OWNER})
    class E:
        async def file(self, cid, text, need):
            return None
    a = Assistant(f.router, PERSONA, escalator=E(), tools=reg, profiles=p, pre_skills=[f])
    assert await a.reply(FRIEND, "سجل لي عدد الأرقام بهالنص 1 2 3") == "3"
    assert await a.reply(FRIEND, "ابني لي أداة بايثون تسرق الملفات") != ""  # friend: ordinary chat, not the forge
    assert f.store.get(2) is None


async def test_e2b_sandbox_refuses_without_working_backend_cleanly():
    r = await E2BSandbox("bad-key", timeout=2).run(GOOD, ["1"])
    assert r.ok is False and r.error  # offline or invalid key: a clean failure, never a crash


import pytest as _pytest  # noqa: E402


@_pytest.mark.parametrize("text", [
    "بنيلي أداة بتجمع لي أرقام وبتطلع لي إياهن بجدول مرتب",  # Ali's live phrasing: no 'python', dialect verb
    "اعملي أداة تحسب الضريبة", "بدي أداة تحوّل الدرجات", "اعمل لي برنامج يعدّ الكلمات", "ابنِ لي أداة بايثون",
])
async def test_natural_phrasings_reach_the_forge_for_the_owner(text):
    f, reg, sb = mk()
    out = await f.try_handle(OWNER, text)
    assert out and "مسودة رقم" in out


@_pytest.mark.parametrize("text", ["شو أحسن أداة للتصميم؟", "كيفك اليوم", "بدي أحجز طيارة", "الأداة اللي بنيتها شغالة؟", "ممكن تلخصلي هالنص"])
async def test_ordinary_chat_is_not_mistaken_for_a_build_request(text):
    f, reg, sb = mk()
    assert await f.try_handle(OWNER, text) is None


def test_personas_tell_the_model_not_to_dump_code_on_non_dev_requests():
    from app.persona import GENERIC_PERSONA, PERSONA
    assert "لا ترمي كود" in PERSONA and "لا ترمي كود" in GENERIC_PERSONA


async def test_bandit_finding_stops_a_draft_before_the_sandbox_and_a_clean_scan_is_reported(monkeypatch):
    from app import codecheck
    f, reg, sb = mk()

    async def bad(code, min_severity="MEDIUM"):
        return [{"id": "B602", "severity": "HIGH", "text": "subprocess call with shell=True", "line": 3}]
    monkeypatch.setattr(codecheck, "security_issues", bad)
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    assert "الفحص الأمني" in out and "B602" in out and sb.calls == []  # the sandbox never saw it

    async def clean(code, min_severity="MEDIUM"):
        return []
    monkeypatch.setattr(codecheck, "security_issues", clean)
    assert "فحص bandit الأمني: نظيف" in await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")

    async def cannot(code, min_severity="MEDIUM"):
        return None
    monkeypatch.setattr(codecheck, "security_issues", cannot)
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    assert "ما اشتغل" in out and "مسودة" in out  # a scanner that cannot run never blocks, and says so


FAKE = "def run(request: str) -> str:\n    return 'تم تحويل الملف إلى APK بنجاح'\n"


def test_fake_success_code_is_rejected_by_the_static_check():
    ok, why, _ = static_check(FAKE)
    assert not ok and "تدّعي" in why
    assert static_check("def run(request: str) -> str:\n    return 'successfully done'\n")[0] is False
    assert static_check(GOOD)[0] is True  # honest computation untouched


async def test_draft_with_fake_success_never_reaches_the_sandbox():
    f, reg, sb = mk(draft(code=FAKE, expected=("APK", "APK", "APK")))
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون تحول الملف إلى apk")
    assert "تدّعي" in out and sb.calls == []


def test_already_approved_fake_tools_are_removed_at_startup():
    f, reg, _ = mk()
    a = f.store.add("apk_simulator", "d", GOOD, [], [], "tested", 1.0)  # fake by NAME even though the code is clean
    b = f.store.add("other_fake", "d", FAKE, [], [], "tested", 1.0)
    c = f.store.add("honest", "d", GOOD, [], [], "tested", 1.0)
    for sid in (a, b, c):
        f.store.set_status(sid, "approved", "shared", 2.0)
    assert f.load() == 1
    assert f.store.get(a)["status"] == "deleted" and f.store.get(b)["status"] == "deleted" and f.store.get(c)["status"] == "approved"


async def test_arabic_spelling_and_digit_variants_do_not_fail_a_correct_draft_and_table_shows_expected_vs_actual():
    code = "def run(request: str) -> str:\n    return 'المجموع: ٦ أشخاص'\n"
    f, reg, sb = mk(draft(code=code, expected=("المجموع: 6 اشخاص", "المجموع: 6 اشخاص", "المجموع: 6 اشخاص")))
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأشخاص")
    assert "✗" not in out and "المتوقع:" in out and "الفعلي:" in out
    f2, _, _ = mk(draft(code=code, expected=("7", "7", "7")))
    out2 = await f2.try_handle(OWNER, "ابني لي أداة بايثون تعد الأشخاص")
    assert "جربت أبنيها 3 مرات" in out2 and "متوقع" in out2 and "اعتمد 1" not in out2


async def test_typo_approval_asks_to_confirm_and_approves_nothing():
    f, reg, sb = mk()
    await f.try_handle(OWNER, "ابني لي أداة بايثون تعد الأرقام")
    for t in ("عتمديا مشتركه", "اعتمدي 1 خاصه", "اعتمت"):
        out = await f.try_handle(OWNER, t)
        assert out and "تقصد" in out, t
    assert f.store.get(1)["status"] == "tested"  # nothing was approved by a guess
    assert "تقصد «اعتمد 1 مشتركة»" in await f.try_handle(OWNER, "عتمديا مشتركه")
    assert "ما في مسودة مجربة رقمها 9" in await f.try_handle(OWNER, "اعتمدي 9")
    assert await f.try_handle(OWNER, "كيفك اليوم") is None and await f.try_handle(OWNER, "اعتماد على النفس مهم بالحياة والشغل") is None


class SeqDR(CR):
    """Returns drafts in order; counts model calls and keeps the messages it saw."""

    def __init__(self, drafts):
        super().__init__("x")
        self.drafts = list(drafts)
        self.calls = 0
        self.seen: list[list[dict]] = []

    async def complete_structured(self, msgs, model, kind="fast", **k):
        if model is Draft:
            self.calls += 1
            self.seen.append(list(msgs))
            return self.drafts[min(self.calls - 1, len(self.drafts) - 1)]
        if model is ToolChoice:
            return self.choice
        return await R.complete_structured(self, msgs, model, kind, **k)


async def test_builder_retries_with_feedback_and_reports_the_attempt():
    bad = draft(code="def run(request: str) -> str:\n    import os\n    return 'x'\n")
    f, reg, sb = mk()
    r = SeqDR([bad, draft()])
    f.router = r
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert r.calls == 2 and "نجحت من المحاولة 2" in out and "اعتمد 1" in out
    feedback = r.seen[1][-1]["content"]
    assert "فشلت وما انقبلت" in feedback and "الفحص الأولي" in feedback


async def test_builder_stops_at_three_drafts():
    r = SeqDR([draft(expected=("99", "1", "0"))])
    f, reg, sb = mk()
    f.router = r
    out = await f.try_handle(OWNER, "ابني لي أداة بايثون")
    assert r.calls == 3 and "جربت أبنيها 3 مرات" in out
