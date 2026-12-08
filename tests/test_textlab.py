import asyncio

from app.textlab import TextLab, normalize


def test_normalize_strips_tashkeel_tatweel_alef_variants():
    assert normalize("نَبِّهْنِي عَنِ السِّعْر") == "نبهني عن السعر"
    assert normalize("نبـــهني") == "نبهني"
    assert normalize("إنتبه ﻷنه") == "انتبه لانه"
    assert normalize("plain english") == "plain english"


def test_suggest_asks_and_yes_reruns_pipeline():
    tl = TextLab()
    ran = []

    async def rerun(cid, text):
        ran.append((cid, text))
        return f"نفذت: {text}"
    tl.set_rerun(rerun)
    q = tl.suggest(7, "نبهنى عن سعر البيتكوين لو سمحت")
    assert q and "قصدك" in q and "اي أو لا" in q
    out = asyncio.run(tl.try_handle(7, "اي"))
    assert out.startswith("نفذت: نبهني عن سعر البيتكوين")
    assert ran == [(7, "نبهني عن سعر البيتكوين")]
    assert asyncio.run(tl.try_handle(7, "اي")) is None  # pending consumed


def test_suggest_no_and_stale_and_guards():
    tl = TextLab()
    assert asyncio.run(tl.try_handle(7, "لا")) is None  # no pending -> None
    q = tl.suggest(7, "سويلي عرض تقديمى عن الدرس")
    assert q
    assert "تجاهلتها" in asyncio.run(tl.try_handle(7, "لا"))
    q = tl.suggest(7, "ذكرني بكرا الساعة ٩ أتصل بماما")
    assert q
    assert asyncio.run(tl.try_handle(7, "شو أخبار الطقس")) is None  # moved on: pending dropped
    assert tl.suggest(7, "خي") is None  # too short
    assert tl.suggest(7, "شوف هالرابط https://x.example/a") is None  # URLs never fuzzy-matched
    assert tl.suggest(7, "hello my friend how are you") is None  # non-Arabic
    assert tl.suggest(7, "شي ما اله علاقة بشي ابدا ومختلف كليا") is None  # nothing close


def test_pending_is_per_user():
    tl = TextLab()
    assert tl.suggest(1, "نبهنى عن سعر البيتكوين لو سمحت")
    assert asyncio.run(tl.try_handle(2, "اي")) is None  # other user has no pending


def test_assistant_normalized_matching_and_suggestion_hook():
    from app.brain.assistant import Assistant

    class Stub:
        async def try_handle(self, cid, text):
            return "تذكير تم" if text == "ذكرني بكرا" else None
    from app.brain.router import ModelRouter
    a = Assistant(ModelRouter([]), "sys", pre_skills=[Stub()])
    out = asyncio.run(a.reply(1, "ذَكِّرْنِي بكرا"))  # tashkeel form still matches the stub
    assert "تذكير تم" in out
