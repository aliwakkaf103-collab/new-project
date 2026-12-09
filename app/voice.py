"""Voice: Telegram voice -> text (Gemini audio) and text -> Telegram voice (Edge TTS ar-SY, ffmpeg to OGG/Opus).

Rule: Ali sends voice -> he gets the text answer AND a voice answer when it is short (<= VOICE_MAX_CHARS).
Long answers, tables, links and numbers-heavy lists stay text only. TTS results are cached on disk by hash.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger("voice")
VOICE_MAX_CHARS = 450
VOICE = "gemini:Erinome"  # Gemini TTS with Syrian delivery; falls back to Edge ar-SY-Amany automatically
EDGE_FALLBACK = "ar-SY-AmanyNeural"  # warm female Syrian (per tree 4.2.1); ar-SY-LaithNeural is the male option
STT_PROMPT = ("أنت مفرّغ صوتي خبير باللهجة السورية الشامية. المتكلم شاب سوري يحكي مع مساعده الشخصي على تيليغرام بالعامية الدمشقية "
              "(هلق، شو، كيف، ليش، بدي، رح، منيح، يا زلمة، هيك، هالشي، بكرا، مبارح، شوي). كلمات مثل بوت، تيليغرام، تذكير، أداة، فريق، "
              "سعر الذهب، الدولار، ملخص، رسالة شائعة بكلامه. فرّغ كلامه حرفيا بالعامية كما نُطق: لا تحوّله للفصحى ولا تترجمه ولا تضف كلمة ما قيلت. "
              "إذا كلمة غير واضحة اختر الأقرب لجملة يومية سورية منطقية، ولا تخترع لهجة أخرى (لا عراقي ولا مصري ولا خليجي إلا إذا نطقها فعلا). "
              "اكتب النص فقط بدون شرح. إذا ما في كلام مفهوم اكتب: [غير مفهوم]")
WHISPER_HINT = "كلام بالعامية السورية الشامية: هلق، شو، كيف، ليش، بدي، رح، منيح، يا زلمة، بوت، تيليغرام، تذكير."
_LINK = re.compile(r"https?://|\[\d+\]")

# Exact-use items (Ali, 2:28): links, IDs/fingerprints and long numbers must be copyable TEXT,
# never only spoken. Voice stays for the conversational part; these ride next to it as text.
_EXACT = re.compile(r"https?://\S+|[0-9a-f]{10,}|\d{5,}|\d{1,3}(?:[,.]\d{3})+")


def exact_items(text: str) -> str | None:
    """The copyable exact-use items in an answer (links, IDs, long numbers), or None. Never read aloud."""
    if not text:
        return None
    items = [m.strip().strip(".,;،") for m in _EXACT.findall(text)]
    items = [x for x in items if x]
    return "\n".join(dict.fromkeys(items)) if items else None


def should_speak(answer: str, user_sent_voice: bool) -> bool:
    return user_sent_voice and 0 < len(answer) <= VOICE_MAX_CHARS and not _LINK.search(answer)


_MANNER = r"(?:هادي|عالي|واطي|ناعم|مرتفع)"
_ASK = re.compile(r"(جاوب\w*|ردّ?\w*|قل\w*|قول\w*|احك\w*|اقر\w*|ابعت\w*|خبّ?ر\w*|احكي\w*)[^\n]{0,15}?(بصوت\s+" + _MANNER + r"|بصوتك|بالصوت|بصوت|صوتيا|صوتي|voice)", re.I)
_BARE_MANNER = re.compile(r"^بصوت\s+" + _MANNER + r"\s+(.+)$", re.I)
_BARE_YOUR = re.compile(r"^بصوتك\s+((?:شو|كيف|ليش|لماذا|قديش|وين|مين|ايمتى|متى|هل|شلون)\b.+)$", re.I)
_READ = re.compile(r"^\s*(اقرا|اقرأ|إقرأ|اسمعني|سمّعني|قولها|قوليها|ابعتها|عيدها)\w*(\s+(ها|لي|الجواب|الرد|هالجواب|هالرد|إياها))*\s*(بصوتك|بالصوت|بصوت|صوتي|صوتيا)?\s*$")


def voice_ask(text: str) -> tuple[bool, str, bool]:
    """(asked_for_voice, text_without_the_voice_phrase, read_last_answer). A one-off request: 'جاوبني بصوتك ...', 'قلي بالصوت ...',
    or just 'اقرأها بصوتك' (read the previous answer aloud)."""
    t = text.strip()
    if len(t) > 400:
        return False, text, False
    if _READ.match(t):
        return True, "", True
    m = _BARE_MANNER.match(t)  # «بصوت هادي شو أخبارك»: no verb needed, the manner phrase is the request
    if m:
        return True, m.group(1).strip(), False
    m = _BARE_YOUR.match(t)  # «بصوتك شو الأخبار» (question word guards statements like «بصوتك في نشاز»)
    if m:
        return True, m.group(1).strip(), False
    m = _ASK.search(t)
    if not m:
        return False, text, False
    rest = (t[:m.start(2)] + " " + t[m.end(2):]).strip(" ،,.؟")
    rest = re.sub(r"\s+", " ", rest).strip()
    if re.fullmatch(r"(ابعت\w*|ردّ?\w*|جاوب\w*|قول\w*|اعطي\w*|احك\w*|احكي\w*|اقر\w*)\s*(ها|لي|ني|ردك|جوابك|الرد|الجواب)*", rest):
        return True, "", True  # "send me your answer by voice" with no new question: read the previous answer
    return True, rest, False


_SOURCES = re.compile(r"\n+\s*(المصادر|Sources)\s*:.*$", re.S)


_UNITS = {"km": "كيلومتر", "kg": "كيلو", "cm": "سنتيمتر", "mm": "ملّيمتر", "gb": "غيغابايت", "mb": "ميغابايت", "kb": "كيلوبايت",
          "ms": "ملّي ثانية", "m": "متر", "g": "غرام", "h": "ساعة", "s": "ثانية"}
_CUR_BEFORE = {"$": "دولار", "€": "يورو", "£": "جنيه إسترليني", "₺": "ليرة تركية"}
_CUR_RE = re.compile(r"([$€£₺])\s?(\d[\d,]*(?:\.\d+)?)")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_THOUSANDS_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+)(?![\d])")
_UNIT_RE = re.compile(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)\s?(km|kg|cm|mm|gb|mb|kb|ms|m|g|h|s)(?![A-Za-z0-9_])", re.I)
_TIME_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d|:)")
_RANGE_RE = re.compile(r"(?<![\d.:-])(\d+)\s?[–-]\s?(\d+)(?![\d:-])")


def spoken_numbers(text: str) -> str:
    """4.3.1: write numbers the way a Syrian says them so TTS does not stumble: $5 -> «5 دولار», 50% -> «50 بالمية»,
    1,500 -> «1500», 5km -> «5 كيلومتر», 3:30 -> «3 و30 دقيقة», 10-20 -> «10 إلى 20». Latin names and words are left as is."""
    t = _CUR_RE.sub(lambda m: f"{m.group(2).replace(',', '')} {_CUR_BEFORE[m.group(1)]}", text)
    t = _PCT_RE.sub(r"\1 بالمية", t)
    t = _THOUSANDS_RE.sub(lambda m: m.group(1).replace(",", ""), t)
    t = _UNIT_RE.sub(lambda m: f"{m.group(1)} {_UNITS[m.group(2).lower()]}", t)
    t = _TIME_RE.sub(lambda m: f"{int(m.group(1))} و{m.group(2)} دقيقة" if m.group(2) != "00" else f"{int(m.group(1))}", t)
    return _RANGE_RE.sub(r"\1 إلى \2", t)


def spoken_clean(text: str) -> str:
    """What is worth reading aloud: no source list, links, [n] markers or markdown symbols."""
    t = _SOURCES.sub("", text)
    t = re.sub(r"https?://\S+|\[\d+(?:\s*,\s*\d+)*\]", "", t)
    t = re.sub(r"\n\s*\(.*?\)\s*$", "", t.strip()) if t.strip().endswith(")") and "\n(" in t else t
    return re.sub(r"\s+", " ", speakable(spoken_numbers(t))).strip()


SPOKEN_SUMMARY = ("حوّل هالجواب لنسخة للإلقاء الصوتي بالعربية (لهجة سورية بسيطة): من 3 إلى 5 جمل قصيرة تحمل أهم ما فيه، "
                  "بدون جداول ولا قوائم ولا روابط ولا أرقام مصادر، وأكّد بجملة أخيرة أن التفاصيل الكاملة مكتوبة فوق.")


async def spoken_form(router, answer: str) -> str:
    """Text to synthesize: the answer itself when short, otherwise a short spoken summary (full text stays in the chat)."""
    t = spoken_clean(answer)
    if not t:
        return ""
    if len(t) <= VOICE_MAX_CHARS:
        return t
    try:
        if router is None:
            raise RuntimeError("no router")
        res = await router.complete([{"role": "system", "content": SPOKEN_SUMMARY}, {"role": "user", "content": t[:6000]}], kind="fast")
        out = spoken_clean(res.text)
        if out:
            return out[:VOICE_MAX_CHARS + 100]
    except Exception as e:
        log.warning("spoken summary failed: %s", type(e).__name__)
    cut = t[:VOICE_MAX_CHARS]
    return cut[:max(cut.rfind(". "), cut.rfind("؟"), cut.rfind("،"))] .strip() or cut


def speakable(text: str) -> str:
    return re.sub(r"[*_`#>|-]{1,}", " ", text)


STT_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest")


async def gemini_stt(data: bytes, mime: str, api_key: str, model: str, context: str = "", retries: int = 2) -> str:
    """Primary model, then lighter ones: free-tier 503 spikes hit one model at a time."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    cfg = types.GenerateContentConfig(temperature=0)  # a transcript must be deterministic, not creative
    prompt = STT_PROMPT + (f"\n\nسياق المحادثة الأخيرة (فقط لتمييز الكلمات المتشابهة؛ لا تنسخ منه ولا تضف منه شيئا للتفريغ):\n{context[:600]}" if context else "")
    last: Exception | None = None
    for mod in dict.fromkeys((model, *STT_FALLBACKS)):
        for i in range(retries):
            try:
                r = await client.aio.models.generate_content(
                    model=mod, contents=[types.Part.from_bytes(data=data, mime_type=mime), prompt], config=cfg)
                return (r.text or "").strip()
            except Exception as e:
                last = e
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    break  # not retried, try the next model
                await asyncio.sleep(1.0 * (i + 1))
    raise RuntimeError(f"stt failed: {type(last).__name__}")


async def groq_whisper(data: bytes, mime: str, api_key: str, model: str = "whisper-large-v3-turbo",
                       transport=None) -> str:
    """Free fallback STT (Groq-hosted Whisper) for when Gemini audio is down or out of quota."""
    import httpx
    ext = "ogg" if "ogg" in mime or "opus" in mime else mime.split("/")[-1] or "ogg"
    async with httpx.AsyncClient(timeout=60, transport=transport) as c:
        r = await c.post("https://api.groq.com/openai/v1/audio/transcriptions",
                         headers={"Authorization": f"Bearer {api_key}"},
                         files={"file": (f"voice.{ext}", data, mime)},
                         data={"model": model, "language": "ar", "response_format": "text", "temperature": "0", "prompt": WHISPER_HINT})
    if r.status_code != 200:
        raise RuntimeError(f"groq stt http {r.status_code}")
    return r.text.strip()


GEMINI_TTS_MODELS = ("gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")
TTS_STYLE = "Say the following in natural Damascus Syrian Arabic dialect (not formal Arabic), warm and friendly, like a friend talking: "
GEMINI_VOICES = {"Kore": "أنثى", "Callirrhoe": "أنثى", "Erinome": "أنثى", "Laomedeia": "أنثى", "Achernar": "أنثى",
                 "Aoede": "أنثى", "Leda": "أنثى", "Zephyr": "أنثى", "Gacrux": "أنثى", "Sulafat": "أنثى",
                 "Autonoe": "أنثى", "Despina": "أنثى", "Vindemiatrix": "أنثى",
                 "Puck": "ذكر", "Charon": "ذكر", "Fenrir": "ذكر", "Orus": "ذكر", "Algenib": "ذكر", "Achird": "ذكر",
                 "Alnilam": "ذكر"}
EDGE_VOICES = {"ar-SY-AmanyNeural": "سوري أنثى (الصوت القديم)", "ar-SY-LaithNeural": "سوري ذكر",
               "ar-LB-LaylaNeural": "لبناني أنثى", "ar-LB-RamiNeural": "لبناني ذكر",
               "ar-EG-SalmaNeural": "مصري أنثى", "ar-EG-ShakirNeural": "مصري ذكر",
               "ar-SA-HamedNeural": "سعودي ذكر", "ar-SA-ZariyahNeural": "سعودي أنثى"}


def _wav(pcm: bytes, rate: int = 24000) -> bytes:
    import io
    import wave
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return b.getvalue()


async def gemini_tts_audio(text: str, voice_name: str, api_key: str, retries: int = 1) -> bytes:
    """WAV bytes from Gemini TTS (free key). Tries the TTS models in order."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name))))
    last: Exception | None = None
    for model in GEMINI_TTS_MODELS:
        for i in range(retries + 1):
            try:
                r = await client.aio.models.generate_content(model=model, contents=TTS_STYLE + text, config=cfg)
                pcm = r.candidates[0].content.parts[0].inline_data.data
                if pcm:
                    return _wav(pcm)
                raise RuntimeError("empty audio")
            except Exception as e:
                last = e
                if "404" in str(e) or "NOT_FOUND" in str(e) or "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                    break  # next model; retrying cannot help
                await asyncio.sleep(0.8)
    raise RuntimeError(f"gemini tts failed: {type(last).__name__}")


async def edge_tts_mp3(text: str, voice: str, path: Path) -> None:
    import edge_tts
    await edge_tts.Communicate(text, voice).save(str(path))


async def to_ogg_opus(src: Path, dst: Path) -> None:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg missing")
    p = await asyncio.create_subprocess_exec(ff, "-loglevel", "error", "-y", "-i", str(src), "-c:a", "libopus",
                                             "-b:a", "32k", "-ar", "48000", "-ac", "1", str(dst),
                                             stderr=asyncio.subprocess.PIPE)
    _, err = await p.communicate()
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {err.decode()[:200]}")


LONG_AUDIO_BYTES, SEGMENT_SECONDS, MAX_SEGMENTS = 2_500_000, 300, 12  # ~10 min of Telegram opus; 5-min pieces; ~1 hour cap


async def split_audio(data: bytes, mime: str, seconds: int = SEGMENT_SECONDS) -> list[tuple[bytes, str]]:
    """4.1.4: cut long audio into fixed-length pieces with ffmpeg (stream copy, no re-encode) so each STT call stays small."""
    import tempfile
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg missing")
    ext = "ogg" if "ogg" in mime or "opus" in mime else (mime.split("/")[-1] or "ogg")
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / f"in.{ext}"
        src.write_bytes(data)
        p = await asyncio.create_subprocess_exec(ff, "-loglevel", "error", "-y", "-i", str(src), "-f", "segment", "-segment_time", str(seconds),
                                                 "-c", "copy", str(Path(d) / f"seg_%03d.{ext}"), stderr=asyncio.subprocess.PIPE)
        _, err = await p.communicate()
        if p.returncode != 0:
            raise RuntimeError(f"ffmpeg split failed: {err.decode()[:200]}")
        return [(f.read_bytes(), mime) for f in sorted(Path(d).glob(f"seg_*.{ext}"))]


class Voice:
    def __init__(self, data_dir: str, api_key: str = "", stt_model: str = "gemini-3.5-flash",
                 stt_fn=None, tts_fn=None, convert_fn=None, voice: str = VOICE,
                 fallback_stt_fn=None, groq_api_key: str = "", gemini_tts_fn=None, split_fn=None):
        self.dir = Path(data_dir) / "tts_cache"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.api_key, self.stt_model, self.voice = api_key, stt_model, voice
        self.stt_fn = stt_fn or gemini_stt
        self.tts_fn = tts_fn or edge_tts_mp3
        self.convert_fn = convert_fn or to_ogg_opus
        self.groq_api_key = groq_api_key
        self.gemini_tts_fn = gemini_tts_fn or (gemini_tts_audio if api_key else None)
        self._gem_down_until = 0.0
        self.split_fn = split_fn or split_audio
        self.fallback_stt_fn = fallback_stt_fn or (groq_whisper if groq_api_key else None)

    async def transcribe(self, data: bytes, mime: str = "audio/ogg", context: str = "") -> str:
        if len(data) <= LONG_AUDIO_BYTES:
            return await self._transcribe_one(data, mime, context)
        try:
            pieces = (await self.split_fn(data, mime))[:MAX_SEGMENTS]
        except Exception as e:
            log.warning("audio split failed (%s), sending whole file", type(e).__name__)
            return await self._transcribe_one(data, mime, context)
        if len(pieces) <= 1:
            return await self._transcribe_one(data, mime, context)
        texts = []
        for i, (chunk, cmime) in enumerate(pieces):
            t = await self._transcribe_one(chunk, cmime, context if i == 0 else "")  # context only helps the opening piece
            if t and t != "[غير مفهوم]":
                texts.append(t)
        return " ".join(texts).strip() or "[غير مفهوم]"

    async def _transcribe_one(self, data: bytes, mime: str = "audio/ogg", context: str = "") -> str:
        try:
            return await (self.stt_fn(data, mime, self.api_key, self.stt_model, context) if context else self.stt_fn(data, mime, self.api_key, self.stt_model))
        except Exception as e:
            if not self.fallback_stt_fn:
                raise
            log.warning("primary stt failed (%s), trying whisper fallback", type(e).__name__)
            return await self.fallback_stt_fn(data, mime, self.groq_api_key)

    async def synthesize(self, text: str, voice: str | None = None) -> bytes | None:
        """OGG/Opus bytes for Telegram, or None if every TTS engine is down (caller then sends text only).
        voice is "gemini:Erinome" or "edge:ar-SY-AmanyNeural"; Gemini failures fall back to the Edge Syrian voice."""
        import time
        text = speakable(text).strip()
        spec = voice or self.voice
        if spec.startswith("edge:"):
            spec = spec[5:]
        elif not spec.startswith("gemini:") and "Neural" not in spec:
            spec = "gemini:" + spec
        key = hashlib.sha256(f"{spec}|{text}".encode()).hexdigest()[:32]
        ogg = self.dir / f"{key}.ogg"
        if ogg.exists():
            return ogg.read_bytes()
        src = self.dir / f"{key}.src"
        try:
            if spec.startswith("gemini:") and self.gemini_tts_fn and time.monotonic() >= self._gem_down_until:
                try:
                    src.write_bytes(await self.gemini_tts_fn(text, spec[7:], self.api_key))
                    await self.convert_fn(src, ogg)
                    return ogg.read_bytes()
                except Exception as e:
                    self._gem_down_until = time.monotonic() + 300  # quota/outage: skip Gemini for 5 minutes
                    log.warning("gemini tts failed, using edge: %s", type(e).__name__)
            edge = spec if "Neural" in spec else EDGE_FALLBACK
            await self.tts_fn(text, edge, src)
            await self.convert_fn(src, ogg)
            return ogg.read_bytes()
        except Exception as e:
            log.warning("tts failed: %s", type(e).__name__)
            return None
        finally:
            src.unlink(missing_ok=True)
