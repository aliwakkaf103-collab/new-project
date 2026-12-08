import pytest

from app.voice import Voice, should_speak, speakable


def test_decision_rule():
    assert should_speak("تمام يا علي", True)
    assert not should_speak("تمام يا علي", False)
    assert not should_speak("x" * 500, True)
    assert not should_speak("شوف https://a.example", True)
    assert not should_speak("", True)


def test_speakable_strips_markdown():
    assert "*" not in speakable("**مهم** جدا") and "مهم" in speakable("**مهم** جدا")


async def test_synthesize_caches(tmp_path):
    calls = []

    async def tts(text, voice, path):
        calls.append(1)
        path.write_bytes(b"mp3")

    async def conv(src, dst):
        dst.write_bytes(b"ogg:" + src.read_bytes())
    v = Voice(str(tmp_path), tts_fn=tts, convert_fn=conv)
    a = await v.synthesize("مرحبا")
    b = await v.synthesize("مرحبا")
    assert a == b == b"ogg:mp3" and len(calls) == 1
    assert not list((tmp_path / "tts_cache").glob("*.mp3"))


async def test_tts_down_returns_none_so_text_still_goes(tmp_path):
    async def bad(text, voice, path):
        raise RuntimeError("down")
    assert await Voice(str(tmp_path), tts_fn=bad).synthesize("مرحبا") is None


async def test_transcribe_delegates(tmp_path):
    async def stt(data, mime, key, model):
        return f"{len(data)}:{mime}:{model}"
    assert await Voice(str(tmp_path), "k", "m", stt_fn=stt).transcribe(b"abc") == "3:audio/ogg:m"


async def test_bot_voice_flow(tmp_path):
    from types import SimpleNamespace

    from aiogram import Dispatcher
    from aiogram.types import Update

    from bots.telegram_bot import build_router

    sent = []

    class Bot:
        async def download(self, f):
            import io
            return io.BytesIO(b"audio")

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(("text", t))
        async def answer_voice(self, v, **k): sent.append(("voice", len(v.data)))

    class A:
        async def reply(self, cid, text): return "جاوبتك: " + text

    async def stt(*a): return "كيفك"
    async def tts(t, v, p): p.write_bytes(b"x")
    async def conv(s, d): d.write_bytes(b"ogg")
    voice = Voice(str(tmp_path), stt_fn=stt, tts_fn=tts, convert_fn=conv)
    r = build_router(A(), [1], None, voice)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "on_voice").callback
    m = Msg(bot=Bot(), chat=SimpleNamespace(id=1), voice=SimpleNamespace(mime_type="audio/ogg"))
    await h(m)
    kinds = [k for k, _ in sent]
    assert kinds == ["text", "text", "voice"] and "سمعتك: كيفك" in sent[0][1]
    del Dispatcher, Update


@pytest.mark.live
async def test_live_roundtrip_tts_then_stt(tmp_path):
    import os
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        pytest.skip("no key")
    v = Voice(str(tmp_path), key)
    ogg = await v.synthesize("أهلين علي، كيفك اليوم؟ بدي ذكرني بالاجتماع بكرا الساعة عشرة")
    assert ogg and len(ogg) > 2000
    heard = await v.transcribe(ogg)
    print(heard)
    assert "اجتماع" in heard or "الاجتماع" in heard


async def test_stt_falls_back_to_whisper(tmp_path):
    async def bad(*a): raise RuntimeError("503")
    async def wh(d, m, k): return f"w:{k}"
    v = Voice(str(tmp_path), "k", "m", stt_fn=bad, fallback_stt_fn=wh, groq_api_key="gk")
    assert await v.transcribe(b"x") == "w:gk"
    import pytest
    with pytest.raises(RuntimeError):
        await Voice(str(tmp_path), "k", "m", stt_fn=bad).transcribe(b"x")


async def test_groq_whisper_request_shape():
    import httpx

    from app.voice import groq_whisper
    seen = {}

    def h(req):
        seen["auth"], seen["url"], seen["body"] = req.headers["authorization"], str(req.url), req.read()
        return httpx.Response(200, text=" كيفك \n")
    assert await groq_whisper(b"abc", "audio/ogg", "gk", transport=httpx.MockTransport(h)) == "كيفك"
    assert seen["auth"] == "Bearer gk" and "audio/transcriptions" in seen["url"] and b"whisper-large-v3-turbo" in seen["body"]
    bad = httpx.MockTransport(lambda r: httpx.Response(429))
    import pytest
    with pytest.raises(RuntimeError):
        await groq_whisper(b"a", "audio/ogg", "gk", transport=bad)


def test_exact_items_links_ids_numbers():
    from app.voice import exact_items
    out = exact_items("هاي رابط الربط:\nhttps://accounts.google.com/o/oauth2/v2/auth?state=abc\nورقم المشكلة: e9ec846a371d والرقم 78335185")
    assert "https://accounts.google.com/o/oauth2/v2/auth?state=abc" in out
    assert "e9ec846a371d" in out and "78335185" in out


def test_exact_items_ignores_conversational_text():
    from app.voice import exact_items
    assert exact_items("كيفك اليوم؟ عساك بخير") is None
    assert exact_items("اليوم 8 كانون الأول 2026 الجو برد") is None  # a year is not an exact-use item
    assert exact_items("عندك 3 مواعيد بكرا") is None


def test_spoken_never_reads_link_aloud():
    from app.voice import spoken_clean
    spoken = spoken_clean("الرابط جاهز: https://example.com/secret-state-123 افتحو")
    assert "https://" not in spoken and "example.com" not in spoken


def test_exact_items_dedup_and_clean():
    from app.voice import exact_items
    out = exact_items("كرر https://x.io/a مرتين https://x.io/a،")
    assert out == "https://x.io/a"
