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


async def test_no_results_is_honest_not_invented():
    r = FakeRouter()
    out = await SearchSkill(r, client(), lambda q, n: []).try_handle(1, "دورلي على شي")
    assert "ما طلعلي" in out and r.msgs is None


async def test_non_search_ignored():
    assert await SearchSkill(FakeRouter(), client(), lambda q, n: HITS).try_handle(1, "كيفك") is None


def test_clean_query():
    assert clean_query("ابحث عن سعر البيتكوين") == "سعر البيتكوين"
