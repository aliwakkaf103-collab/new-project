import httpx

from app.tools.search import SearchSkill, clean_query


class FakeRouter:
    def __init__(self): self.msgs = None
    async def complete(self, msgs, kind="fast", **k):
        self.msgs = msgs
        return type("R", (), {"text": "الجواب [1]"})()


HITS = [{"title": "T1", "href": "https://a.example/1", "body": "snippet one"},
        {"title": "T2", "href": "https://b.example/2", "body": "snippet two"}]


def client():
    html = "<html><body><article><p>" + "نص المقال الطويل عن الموضوع. " * 20 + "</p></article></body></html>"
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
        200 if "a.example" in str(r.url) else 500, text=html)))


async def test_answer_has_real_links_added_by_code():
    r = FakeRouter()
    out = await SearchSkill(r, client(), lambda q, n: HITS).try_handle(1, "ابحث عن اخبار الذهب")
    assert "https://a.example/1" in out and "https://b.example/2" in out and "الجواب [1]" in out
    assert "snippet two" in r.msgs[1]["content"]  # failed fetch falls back to the search snippet


async def test_no_results_answers_from_general_knowledge_labelled_never_cant_read():
    r = FakeRouter()
    out = await SearchSkill(r, client(), lambda q, n: []).try_handle(1, "دورلي على شي")
    assert out == "الجواب [1]" and "معرفتك العامة" in r.msgs[0]["content"]
    assert "ما قدرت أقرأ" not in out


async def test_no_results_and_router_down_is_honest():
    class Down:
        async def complete(self, *a, **k): raise RuntimeError("x")
    out = await SearchSkill(Down(), client(), lambda q, n: []).try_handle(1, "دورلي على شي")
    assert "ما طلعلي" in out


async def test_flaky_search_is_called_once_per_attempt_and_retried():
    calls = []

    def flaky(q, n):
        calls.append(n)
        return [] if len(calls) == 1 else HITS
    out = await SearchSkill(FakeRouter(), client(), flaky).try_handle(1, "ابحث عن اخبار الذهب")
    assert "https://a.example/1" in out and calls == [4, 4]  # no extra probe search (n=1) any more


async def test_pages_unreadable_still_answers_from_snippets_or_titles():
    r = FakeRouter()
    dead = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    hits = [{"title": "عنوان فقط", "href": "https://c.example/3"}]
    out = await SearchSkill(r, dead, lambda q, n: hits).try_handle(1, "ابحث عن شي")
    assert "الجواب [1]" in out and "https://c.example/3" in out and "عنوان فقط" in r.msgs[1]["content"]


async def test_non_search_ignored():
    assert await SearchSkill(FakeRouter(), client(), lambda q, n: HITS).try_handle(1, "كيفك") is None


def test_clean_query():
    assert clean_query("ابحث عن سعر البيتكوين") == "سعر البيتكوين"
