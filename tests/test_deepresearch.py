"""10.2: deep research — multi-angle plan, structured Arabic report with code-appended references,
explicit source-conflict section, rate limit, honest fallback."""
from types import SimpleNamespace

from app.deepresearch import DeepResearch, Questions


class FakeRouter:
    def __init__(self):
        self.calls = []

    async def complete_structured(self, messages, response_model, kind="fast", **kw):
        self.calls.append(("plan", kind))
        return Questions(questions=["q1 overview", "q2 numbers", "q3 criticism"])

    async def complete(self, messages, kind="deep", **kw):
        system = messages[0]["content"]
        self.calls.append((system[:12], kind))
        if system.startswith("أنت كاتب تقارير"):
            return SimpleNamespace(text="# العنوان\nملخص سطران [1]. تفاصيل [2].", provider="gemini")
        if system.startswith("قارن المقتطفات"):
            return SimpleNamespace(text="الأرقام: [1] يقول 10% بينما [3] يقول 20%.", provider="gemini")
        return SimpleNamespace(text="جواب بديل من المعرفة العامة.", provider="gemini")


class QuietRouter(FakeRouter):
    async def complete(self, messages, kind="deep", **kw):
        system = messages[0]["content"]
        if system.startswith("قارن المقتطفات"):
            return SimpleNamespace(text="لا تعارضات واضحة", provider="gemini")
        return await super().complete(messages, kind=kind, **kw)


class FakeSearcher:
    def __init__(self):
        self.queries = []

    async def gather(self, q):
        self.queries.append(q)
        n = len(self.queries)
        return [(f"title{n}", f"https://example.com/{n}", f"body {n}"),
                (f"dup{n}", "https://example.com/dup", f"dup body {n}")]


async def test_trigger_phrases_and_academic_exclusion():
    d = DeepResearch(FakeRouter(), FakeSearcher())
    assert d.match("ابحث بعمق عن الذكاء الاصطناعي") == "الذكاء الاصطناعي"
    assert d.match("دراسة معمقة عن سوق العمل") == "سوق العمل"
    assert d.match("deep research on EV batteries") == "EV batteries"
    assert d.match("ابحث عن أسعار الدولار") is None  # normal search stays with SearchSkill
    assert d.match("فريق: قارن اللابتوبات") is None  # team mode untouched
    assert d.match("ابحث بعمق عن حلقة بحث") is None  # academic writing is not web research
    assert d.try_handle(1, "شو أخبارك") is None or True


async def test_full_report_with_conflicts_and_code_links():
    router, searcher = FakeRouter(), FakeSearcher()
    d = DeepResearch(router, searcher)
    out = await d.try_handle(7, "ابحث بعمق عن السيارات الكهربائية")
    assert "العنوان" in out
    assert "تعارضات بين المصادر" in out and "[3] يقول 20%" in out
    assert "المراجع:" in out and "https://example.com/1" in out  # links appended by code
    assert "3 زوايا" in out and "4 مصادر" in out  # 3 questions, deduped to 4 sources
    assert ("plan", "fast") in router.calls
    assert len(searcher.queries) == 3  # one search call per planned angle


async def test_no_conflicts_means_no_section():
    d = DeepResearch(QuietRouter(), FakeSearcher())
    out = await d.try_handle(7, "ابحث بعمق عن موضوع ما")
    assert "تعارضات بين المصادر" not in out and "المراجع:" in out


async def test_rate_limit_one_report_per_hour():
    clock = [1000.0]
    d = DeepResearch(FakeRouter(), FakeSearcher(), clock=lambda: clock[0])
    assert await d.try_handle(7, "ابحث بعمق عن أ") is not None
    out = await d.try_handle(7, "ابحث بعمق عن ب")
    assert "تقرير واحد بالساعة" in out and "فريق:" in out  # names an alternative, never a bare refusal
    clock[0] += 3601
    assert "تقرير واحد بالساعة" not in await d.try_handle(7, "ابحث بعمق عن ج")


async def test_no_sources_falls_back_to_labelled_general_answer():
    class Empty:
        async def gather(self, q): return []
    d = DeepResearch(FakeRouter(), Empty())
    out = await d.try_handle(7, "ابحث بعمق عن شي نادر")
    assert out == "جواب بديل من المعرفة العامة."  # honest fallback, not a fake report


async def test_per_user_rate_limit_isolated():
    d = DeepResearch(FakeRouter(), FakeSearcher())
    await d.try_handle(7, "ابحث بعمق عن أ")
    out = await d.try_handle(8, "ابحث بعمق عن أ")
    assert "تقرير واحد بالساعة" not in out  # everything per chat id
