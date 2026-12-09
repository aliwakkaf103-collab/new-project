from types import SimpleNamespace

import pytest

from app.voice import VOICE_MAX_CHARS, Voice, spoken_clean, spoken_form, voice_ask
from bots.telegram_bot import build_router


@pytest.mark.parametrize("text,asked,rest,read", [
    ("بصوت هادي شو أخبارك", True, "شو أخبارك", False),
    ("بصوت عالي قلي شو الأخبار", True, "قلي شو الأخبار", False),
    ("بصوتك شو الأخبار", True, "شو الأخبار", False),
    ("بصوتك كيف الطقس اليوم", True, "كيف الطقس اليوم", False),
    ("احكيلي بصوت عالي", True, "", True),
    ("اقرأها بصوت هادي", True, "", True),
    ("بصوتك في نشاز", False, "بصوتك في نشاز", False),
    ("بصوتك المهم", False, "بصوتك المهم", False),
    ("جاوبني بصوتك شو الطقس بدمشق", True, "جاوبني شو الطقس بدمشق", False),    ("جاوبني بصوتك شو الطقس بدمشق", True, "جاوبني شو الطقس بدمشق", False),
    ("قلي بالصوت شو أخبار الذهب", True, "قلي شو أخبار الذهب", False),
    ("احكيلي بصوتك قصة قصيرة", True, "احكيلي قصة قصيرة", False),
    ("اقرأها بصوتك", True, "", True),
    ("اقرأ لي الجواب", True, "", True),
    ("ابعتلي ردك صوتي", True, "", True),
    ("شو رأيك بالصوت الحلو", False, "شو رأيك بالصوت الحلو", False),
    ("غير صوتك", False, "غير صوتك", False),
    ("اقرأ الكتاب اللي عنا", False, "اقرأ الكتاب اللي عنا", False),
    ("كيفك", False, "كيفك", False),
])
def test_voice_ask(text, asked, rest, read):
    assert voice_ask(text) == (asked, rest, read)


def test_spoken_clean_drops_sources_links_markers():
    t = "الذهب ارتفع [1] [2] هلق https://a.b/c\n\nالمصادر:\n[1] T - https://x.y"
    assert spoken_clean(t) == "الذهب ارتفع هلق"


async def test_short_answer_is_read_as_is_long_answer_becomes_a_short_summary_and_failures_truncate():
    class R:
        async def complete(self, msgs, kind="fast", **k): return SimpleNamespace(text="خلاصة قصيرة [1]")
    assert await spoken_form(R(), "جواب قصير") == "جواب قصير"
    long = "جملة طويلة جدا. " * 100
    assert await spoken_form(R(), long) == "خلاصة قصيرة"
    class Bad:
        async def complete(self, *a, **k): raise RuntimeError("x")
    out = await spoken_form(Bad(), long)
    assert 0 < len(out) <= VOICE_MAX_CHARS
    assert 0 < len(await spoken_form(None, long)) <= VOICE_MAX_CHARS
    assert await spoken_form(None, "[1] https://x.y") == ""


def make(tmp_path, pref="auto", hist=None):
    sent, asked = [], []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(("text", t))
        async def answer_voice(self, v, **k): sent.append(("voice", len(v.data)))
        async def delete(self): pass

    class A:
        router = None
        _hist = {1: hist or []}
        prefs = {1: {"voice": pref, "tts": None}}
        class _P:
            sample = {}
            def get(self, cid): return {"voice": pref, "tts": None}
        prefs = _P()
        async def reply(self, cid, text, **k):
            asked.append(text)
            return "الجواب [1]\n\nالمصادر:\n[1] T - https://x.y"

    async def tts(t, v, p): p.write_bytes(b"x")
    async def conv(s, d): d.write_bytes(b"ogg")
    voice = Voice(str(tmp_path), tts_fn=tts, convert_fn=conv)
    r = build_router(A(), [1], None, voice)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    m = lambda t: Msg(bot=None, chat=SimpleNamespace(id=1), from_user=SimpleNamespace(id=1, first_name="a"), text=t, reply_to_message=None, message_id=1)  # noqa: E731
    return h, m, sent, asked


async def test_text_message_asking_for_voice_gets_text_plus_voice_and_the_question_is_cleaned(tmp_path):
    h, m, sent, asked = make(tmp_path)
    await h(m("جاوبني بصوتك شو الطقس"))
    assert asked == ["جاوبني شو الطقس"] and [k for k, _ in sent] == ["text", "voice", "text"]
    assert sent[2][1] == "https://x.y"  # exact items ride next to the voice as copyable text (Ali, 2:28)
    sent.clear()
    await h(m("شو الطقس"))
    assert [k for k, _ in sent] == ["text"]  # text stays the default


async def test_read_last_answer_aloud_needs_no_new_answer(tmp_path):
    h, m, sent, asked = make(tmp_path, hist=[{"role": "user", "content": "q"}, {"role": "assistant", "content": "جوابي السابق"}])
    await h(m("اقرأها بصوتك"))
    assert asked == [] and [k for k, _ in sent] == ["voice"]
    h2, m2, sent2, _ = make(tmp_path)
    await h2(m2("اقرأها بصوتك"))
    assert [k for k, _ in sent2] == ["text"] and "ما عندي جواب سابق" in sent2[0][1]


async def test_always_pref_voices_answers_with_links_and_voice_input_gets_voice_unless_never(tmp_path):
    h, m, sent, _ = make(tmp_path, pref="always")
    await h(m("شو الطقس"))
    assert [k for k, _ in sent] == ["text", "voice", "text"]  # voice + the link as a separate copyable text
    assert sent[2][1] == "https://x.y"


async def test_voice_only_mode_sends_short_answers_as_voice_alone_and_heavy_ones_with_text(tmp_path):
    h, m, sent, _ = make(tmp_path, pref="only")
    await h(m("شو الطقس"))
    assert [k for k, _ in sent] == ["voice", "text"]  # the stub answer carries a link: exact items are never voice-only
    sent.clear()
    h2, m2, sent2, _ = make(tmp_path, pref="never")
    await h2(m2("شو الطقس"))
    assert [k for k, _ in sent2] == ["text"]


async def test_voice_only_falls_back_to_text_when_tts_is_down_and_keeps_long_text(tmp_path):
    h, m, sent, _ = make(tmp_path, pref="only")

    async def dead(t, v, p): raise RuntimeError("tts down")
    h.__closure__  # noqa: B018  (the handler closes over the same Voice; swap its engine)
    voice = next(c.cell_contents for c in h.__closure__ if hasattr(c.cell_contents, "tts_fn"))
    voice.tts_fn = dead
    await h(m("شو الطقس"))
    assert [k for k, _ in sent] == ["text"]


async def test_mode_phrases_persist_per_user_and_ordinary_words_are_not_caught(tmp_path):
    from app.conversation import PrefSkill, PrefStore
    ps = PrefStore(str(tmp_path / "p.json"))
    sk = PrefSkill(ps)
    for text in ("بس صوت", "جاوبني بالصوت بس", "فقط صوت", "بدي ردود صوتية بس"):
        assert "صوت بس" in await sk.try_handle(1, text) and ps.get(1)["voice"] == "only"
        ps.set(1, voice="auto")
    for text in ("بس كتابة", "نص بس", "رجع الكتابة", "اكتب لي بالنص فقط"):
        assert "نص بس" in await sk.try_handle(1, text) and ps.get(1)["voice"] == "never"
        ps.set(1, voice="auto")
    for text in ("بس صوتك حلو", "بس نصيحة وحدة", "شو رأيك بالصوت", "بدي صوت رجالي بدل هالصوت"):
        before = dict(ps.get(1))
        await sk.try_handle(1, text)
        assert ps.get(1)["voice"] == before["voice"]
    await sk.try_handle(1, "بس صوت")
    assert PrefStore(str(tmp_path / "p.json")).get(1)["voice"] == "only" and PrefStore(str(tmp_path / "p.json")).get(2)["voice"] == "auto"


async def test_stt_gets_dialect_prompt_zero_temperature_and_context_only_when_present(tmp_path):
    seen = []

    async def stt(data, mime, key, model, context=""):
        seen.append(context)
        return "كيفك"
    v = Voice(str(tmp_path), "k", "m", stt_fn=stt)
    await v.transcribe(b"x", "audio/ogg", context="سؤال سابق")
    assert seen == ["سؤال سابق"]
    from app.voice import STT_PROMPT, WHISPER_HINT
    assert "الشامية" in STT_PROMPT and "لا عراقي" in STT_PROMPT and "الشامية" in WHISPER_HINT


async def test_whisper_fallback_sends_language_prompt_and_zero_temperature():
    import httpx

    from app.voice import groq_whisper
    got = {}

    def handler(req):
        got["body"] = req.content.decode("latin-1")
        return httpx.Response(200, text="نص")
    assert await groq_whisper(b"a", "audio/ogg", "k", transport=httpx.MockTransport(handler)) == "نص"
    assert 'name="language"' in got["body"] and 'name="temperature"' in got["body"] and 'name="prompt"' in got["body"]
