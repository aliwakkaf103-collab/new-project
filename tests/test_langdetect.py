import pytest

from app.langdetect import detect, hint_for


@pytest.mark.parametrize("t,exp", [
    ("what is the weather in Damascus today", "en"), ("can you summarize this article for me", "en"), ("hello", "en"),
    ("play the mp3 file please", "en"), ("I have 3 apples and 7 pears", "en"),
    ("shou fi jdid ya habibi", "arabizi"), ("kifak ana ktir mnih", "arabizi"), ("3ml le 7aki ma3 ahmad yalla", "arabizi"),
    ("mar7aba kifak", "arabizi"),
    ("شو في جديد", "ar_levant"), ("بدي ذكرني بكرا", "ar_levant"), ("هلق وين وصلنا", "ar_levant"), ("كتير منيح هيك", "ar_levant"),
    ("ماذا حدث اليوم في الأخبار", "ar_msa"), ("هل يمكنك مساعدتي في كتابة رسالة", "ar_msa"), ("أريد أن أعرف لماذا تأخر الطلب", "ar_msa"),
    ("مرحبا", "ar"), ("12345", "other"), ("😀", "other"), ("", "other"),
    ("شو رأيك بـ Python وFastAPI", "ar_levant"),
])
def test_detect(t, exp):
    assert detect(t) == exp


def test_hints_only_when_the_reply_style_should_change():
    assert "بالإنجليزي" in hint_for("please translate this to French")
    assert "Arabizi" in hint_for("shou fi jdid")
    assert "فصحى" in hint_for("ماذا حدث اليوم")
    assert hint_for("شو في جديد") == "" and hint_for("مرحبا") == "" and hint_for("12345") == ""


async def test_assistant_adds_language_hint_to_system_prompt_only_when_useful():
    from app.brain.assistant import Assistant
    from app.brain.router import Candidate, ModelRouter
    seen = []

    async def comp(model, messages, **kw):
        seen.append(messages[0]["content"])
        return type("Rs", (), {"choices": [type("C", (), {"message": type("M", (), {"content": "ok"})()})()], "usage": None})()
    r = ModelRouter({k: [Candidate("p", "m")] for k in ("fast", "deep", "code", "vision")}, completion=comp)
    a = Assistant(r, "sys")
    await a.reply(1, "please explain how photosynthesis works in simple terms")
    assert "بالإنجليزي" in seen[-1]
    await a.reply(1, "شو رأيك فيك اليوم يا صاحبي كيف الحال")
    assert "بالإنجليزي" not in seen[-1] and "Arabizi" not in seen[-1]
