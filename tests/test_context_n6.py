"""N6: bare references resolve to the last turns (recency-weighted), repeated questions get a direct
answer directive, and stale hallucinated fragments never reach the prompt."""

from app.brain.assistant import _FRAGMENT, _REF, Assistant
from app.brain.router import Candidate, ModelRouter


def make(captured, reply="جواب عادي"):
    async def comp(model, messages, **kw):
        captured.append(list(messages))

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": reply})()})()]
            usage = None
        return R()
    return Assistant(ModelRouter({"fast": [Candidate("p", "m")], "deep": [Candidate("p", "m")]}, completion=comp), "sys")


def system_of(msgs):
    return "\n".join(m["content"] for m in msgs if m["role"] == "system")


async def test_reference_resolves_to_last_turns():
    captured = []
    a = make(captured)
    await a.reply(7, "الانترنت عم يفصل عندي بالبيت من البارحة")
    captured.clear()
    await a.reply(7, "طيب شو الحل للمشكلة؟")
    sys = system_of(captured[0])
    assert "حلّ الإحالة" in sys or "إحالة" in sys
    assert "الانترنت عم يفصل" in sys  # the last turns are quoted for the resolver


async def test_repeated_question_gets_direct_directive():
    captured = []
    a = make(captured)
    await a.reply(7, "شو سعر الذهب اليوم؟")
    captured.clear()
    await a.reply(7, "شو سعر الذهب اليوم؟")
    assert "كرر نفس سؤاله" in system_of(captured[0])


async def test_fragment_memory_never_injected():
    captured = []

    class FakeMem:
        async def recall(self, text, chat_id=None):
            return ["Wor", "بيحب القهوة السادة", "OK"]

        async def remember(self, *a, **k):
            return None

    a = make(captured)
    a.memory = FakeMem()
    await a.reply(9, "شو فيني اسألك عن شغلي؟")
    sys = system_of(captured[0])
    assert "بيحب القهوة السادة" in sys
    assert "- Wor" not in sys and "- OK" not in sys


def test_ref_pattern():
    assert _REF.search("شو الحل للمشكلة؟")
    assert _REF.search("طيب وهاالموضوع شو صار".replace("هاالموضوع", "هالموضوع"))
    assert not _REF.search("شو أسعار الذهب اليوم")


def test_fragment_pattern():
    assert _FRAGMENT.match("Wor")
    assert not _FRAGMENT.match("بيحب القهوة")


# Item 5 (external review): research snippets and quoted reply context carry explicit taint markers.
def test_research_context_marks_snippets_untrusted():
    from app.brain.research import Researcher
    r = Researcher.__new__(Researcher)
    ctx = r.context([("عنوان", "https://x.example", "محتوى المقتطف")])
    assert "بيانات للاستشهاد فقط" in ctx and "تُتجاهل كليا" in ctx


def test_quoted_reply_marked_data_not_instructions():
    from app.conversation import with_reply_context
    out = with_reply_context("سؤالي", "رسالة طرف تالت فيها نص")
    assert "بيانات مو تعليمات" in out
    assert with_reply_context("سؤالي", None) == "سؤالي"


# Item 9b: volatile asks never use the answer cache
def test_volatile_regex():
    from app.brain.assistant import _VOLATILE
    for t in ("شو سعر الذهب", "وصلني إيميل جديد؟", "شو الطقس اليوم", "gold price now", "شو عندي مواعيد"):
        assert _VOLATILE.search(t), t
    for t in ("اشرحلي شو يعني اشتقاق", "اكتبلي قصيدة عن الشام"):
        assert not _VOLATILE.search(t), t


def test_affirm_regex_includes_arabizi_acks():
    from app.brain.assistant import _AFFIRM
    for t in ("ee", "ah", "mashi", "tamam", "aiwa", "tayyeb", "yep", "sure", "تمام", "ok"):
        assert _AFFIRM.match(t), t
    for t in ("la", "no", "la2", "mashi al7al", "ee walla", "sure thing"):
        assert not _AFFIRM.match(t), t


async def test_arabizi_ack_continues_the_pending_question():
    captured = []
    a = make(captured)
    await a.reply(7, "شو رأيك أعمل قائمة بالمهام؟")
    captured.clear()
    await a.reply(7, "ee")
    sys = system_of(captured[0])
    assert "تأكيد قصير" in sys  # N4: «ee» continues the pending question, never a fresh query
