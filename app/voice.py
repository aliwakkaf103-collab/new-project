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
VOICE = "ar-SY-AmanyNeural"  # warm female Syrian (per tree 4.2.1); ar-SY-LaithNeural is the male option
STT_PROMPT = ("فرّغ هالتسجيل الصوتي حرفيا كما قيل (لهجة سورية غالبا). اكتب النص فقط بدون أي شرح. "
              "إذا ما في كلام مفهوم اكتب: [غير مفهوم]")
_LINK = re.compile(r"https?://|\[\d+\]")


def should_speak(answer: str, user_sent_voice: bool) -> bool:
    return user_sent_voice and 0 < len(answer) <= VOICE_MAX_CHARS and not _LINK.search(answer)


def speakable(text: str) -> str:
    return re.sub(r"[*_`#>|-]{1,}", " ", text)


STT_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest")


async def gemini_stt(data: bytes, mime: str, api_key: str, model: str, retries: int = 2) -> str:
    """Primary model, then lighter ones: free-tier 503 spikes hit one model at a time."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    last: Exception | None = None
    for mod in dict.fromkeys((model, *STT_FALLBACKS)):
        for i in range(retries):
            try:
                r = await client.aio.models.generate_content(
                    model=mod, contents=[types.Part.from_bytes(data=data, mime_type=mime), STT_PROMPT])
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
                         data={"model": model, "language": "ar", "response_format": "text"})
    if r.status_code != 200:
        raise RuntimeError(f"groq stt http {r.status_code}")
    return r.text.strip()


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


class Voice:
    def __init__(self, data_dir: str, api_key: str = "", stt_model: str = "gemini-3.5-flash",
                 stt_fn=None, tts_fn=None, convert_fn=None, voice: str = VOICE,
                 fallback_stt_fn=None, groq_api_key: str = ""):
        self.dir = Path(data_dir) / "tts_cache"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.api_key, self.stt_model, self.voice = api_key, stt_model, voice
        self.stt_fn = stt_fn or gemini_stt
        self.tts_fn = tts_fn or edge_tts_mp3
        self.convert_fn = convert_fn or to_ogg_opus
        self.groq_api_key = groq_api_key
        self.fallback_stt_fn = fallback_stt_fn or (groq_whisper if groq_api_key else None)

    async def transcribe(self, data: bytes, mime: str = "audio/ogg") -> str:
        try:
            return await self.stt_fn(data, mime, self.api_key, self.stt_model)
        except Exception as e:
            if not self.fallback_stt_fn:
                raise
            log.warning("primary stt failed (%s), trying whisper fallback", type(e).__name__)
            return await self.fallback_stt_fn(data, mime, self.groq_api_key)

    async def synthesize(self, text: str) -> bytes | None:
        """OGG/Opus bytes for Telegram, or None if TTS is down (caller then sends text only)."""
        text = speakable(text).strip()
        key = hashlib.sha256(f"{self.voice}|{text}".encode()).hexdigest()[:32]
        ogg = self.dir / f"{key}.ogg"
        if ogg.exists():
            return ogg.read_bytes()
        mp3 = self.dir / f"{key}.mp3"
        try:
            await self.tts_fn(text, self.voice, mp3)
            await self.convert_fn(mp3, ogg)
            return ogg.read_bytes()
        except Exception as e:
            log.warning("tts failed: %s", type(e).__name__)
            return None
        finally:
            mp3.unlink(missing_ok=True)
