import pytest

from app.apkanswer import ApkAnswerSkill
from app.arabizi import candidates, looks_arabizi
from app.images import Images
from app.langdetect import detect
from app.smalltalk import SmalltalkSkill


def test_looks_arabizi_signals():
    assert looks_arabizi("3tini soura l shams") and looks_arabizi("shu a5barak") and looks_arabizi("barmajli apk la3be")
    assert not looks_arabizi("show me a picture of a cat") and not looks_arabizi("عطيني صورة") and not looks_arabizi("")
    assert not looks_arabizi("2026") and not looks_arabizi("play mp3 now please")


def test_detect_digit_strength():
    assert detect("3tini soura l shams") == "arabizi" and detect("la3be 7ilwe") == "arabizi"
    assert detect("play mp3 now") == "en" and detect("h264 file") == "en"


def test_candidates_transliterate_and_attach_the_article():
    c = candidates("3tini soura l shams")
    assert "عطيني صوره الشمس" in c and len(c) <= 96
    assert "عطيني صوره فيل من النت" in candidates("3tini soura feel men l net")
    assert candidates("show me a picture of a cat") == []


def test_candidates_keep_tech_terms_latin():
    c = candidates("barmajli apk la3be")
    assert any("برمجلي apk" in x for x in c)


def test_staged_order_surfaces_single_token_deviations_early():
    c = candidates("3tini soura l shams")
    assert c.index("عطيني صوره الشمس") < 40


def test_images_intent_understands_arabizi():
    im = Images(None)
    assert im.intent("3tini soura l shams") == "generate"
    assert im.intent("3tini soura feel men l net") == "find"
    assert im.intent("badi soura l 2amar") == "generate"
    assert im.intent("show me a picture of a cat") == "generate"  # English path untouched


@pytest.mark.parametrize("t", ["shu fiik tsa3edni", "kifak", "shu a5barak", "shu a5barak l yom"])
async def test_smalltalk_understands_arabizi(t):
    assert await SmalltalkSkill().try_handle(1, t) is not None


async def test_smalltalk_arabizi_real_questions_pass_through():
    assert await SmalltalkSkill().try_handle(1, "shu a5bar l match") is None


async def test_apk_answer_understands_arabizi():
    class DM:
        def __init__(self): self._files = {}
    dm = DM()
    out = await ApkAnswerSkill(dm).try_handle(1, "barmajli apk la3be xo nafiz bas")
    assert out and "ما بيطلع من عندي" in out and dm._files[1][0] == "xo.html"
    dm2 = DM()
    out2 = await ApkAnswerSkill(dm2).try_handle(1, "badi app android l l mwada3")
    assert out2 and "ما بيطلع من عندي" in out2 and not dm2._files


def test_original_text_is_never_rewritten():
    from app.imgintent import classify
    assert classify("3tini soura l shams") == ("generate", "الشمس")  # subject in Arabic for the search query
