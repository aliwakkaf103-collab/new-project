import pytest

from app.brain.assistant import Assistant
from app.guard import clean_script, has_promise, strip_opener, strip_promise_sentences
from tests.test_extras import R


@pytest.mark.parametrize("t", ["تمام، هلق بعمل لك الملف وبرجعلك", "ثواني وبجهزلك التقرير", "بخبرك أول ما يخلص", "بجهزلك ياه"])
def test_promises_are_detected(t):
    assert has_promise(t)


@pytest.mark.parametrize("t", ["الجواب 42 لأن الجمع واضح.", "بعمل هيك: أقسم المبلغ على 3", "ما عندي خبر بهالموضوع، بس بتقدر تسأل المحاسب."])
def test_normal_answers_are_not_flagged(t):
    assert not has_promise(t)


def test_openers_and_foreign_script():
    assert strip_opener("تكرم يا زلمة، هاد الجواب: 5") == "هاد الجواب: 5"
    assert strip_opener("تكرم") == "تكرم"
    assert clean_script("لخص", "الملخص 사용자 هنا") == "الملخص هنا".replace("  ", " ") or "사용자" not in clean_script("لخص", "الملخص 사용자 هنا")
    assert "사용자" not in clean_script("لخص", "الملخص 사용자 هنا")
    assert "사용자" in clean_script("ترجم لي إلى الكورية: مستخدم", "الكورية: 사용자")  # asked for that script: untouched
    assert clean_script("hi", "plain english") == "plain english"
    assert strip_promise_sentences("هاد الحل. هلق بعمل لك ملف.") == "هاد الحل."


class PR(R):
    """First answer promises; the retry (which carries the no-promise rule) answers for real."""

    async def complete(self, msgs, kind="fast", **k):
        self.systems.append(msgs[0]["content"])
        again = any("قاعدة صارمة: لا تعد" in m["content"] for m in msgs if m["role"] == "system")
        text = "هاد التقرير كامل: ... " if again else "تمام، هلق بعمل لك التقرير وبرجعلك"
        return type("T", (), {"text": text, "provider": "p"})()


async def test_assistant_regenerates_a_promise_and_cleans_opener():
    out = await Assistant(PR(), "sys").reply(1, "جهز لي ملخص عن الوضع")
    assert "برجعلك" not in out and "التقرير كامل" in out


async def test_assistant_strips_opener_and_foreign_script_from_final_reply():
    out = await Assistant(R("تكرم يا زلمة، الجواب هو 4 사용자"), "sys").reply(1, "كم اثنين زائد اثنين")
    assert out.startswith("الجواب") and "사용자" not in out


async def test_research_paper_request_is_not_a_web_search_and_insufficient_snippets_never_show_sources():
    from app.brain.research import Plan, Researcher
    from app.tools.search import SearchSkill
    from tests.test_quality import SRC, Searcher
    r = R("x", plan=Plan(needs_search=True, queries=["q"]))
    assert (await Researcher(r, Searcher(SRC)).plan("اكتب لي حلقة بحث عن الطاقة الشمسية", [])).needs_search is False
    assert SearchSkill(r).matches("ابحث عن سعر الذهب") and not SearchSkill(r).matches("بدي حلقة بحث عن الطاقة")

    class IR(R):
        async def complete(self, msgs, kind="fast", **k):
            has_ctx = "نتائج بحث حديثة" in msgs[0]["content"]
            return type("T", (), {"text": "المقتطفات ما بتكفي للجواب" if has_ctx else "جواب مباشر من معرفتي", "provider": "p"})()
    ir = IR(plan=Plan(needs_search=True, queries=["q"]))
    out = await Assistant(ir, "sys", researcher=Researcher(ir, Searcher(SRC))).reply(1, "شو رأيك بهالموضوع الغريب")
    assert out == "جواب مباشر من معرفتي" and "المصادر" not in out and "بتكفي" not in out
