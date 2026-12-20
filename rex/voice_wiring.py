"""Rex voice wiring SKETCH — review only, disabled, no model code.

Based on 2026-12-20 synthetic measurement (30 Syrian sentences):
- TTS candidate Supertonic 3 (code MIT, weights BigScience OpenRAIL-M,
  pinned rev 724fb5ab, upstream archived 2026-09-09): voice F1, lang=ar,
  steps=8, mean RTF 0.241, peak RSS 612.6MB. OpenRAIL-M restrictions must
  be carried and AI-generated voice disclosed.
- STT faster-whisper (MIT): base WER 0.479/CER 0.123/RTF 0.226/RSS 333MB
  (safe co-resident); small WER 0.288/CER 0.080/RTF 0.566/RSS 792MB
  (accuracy pick, one-model-at-a-time only). Vosk ar-mgb2 measured worse
  on CER and is not wired. PyAV 19.1 breaks decode_audio: pin av<19 or
  decode via ffmpeg to 16kHz float32 before wiring.
Round-trip measures machine intelligibility only; it does NOT prove
Syrian naturalness. SYRIAN_CLAIM_ALLOWED stays False until Ali's blind
Syrian listener panel + coordinator decision.

No supertonic/whisper import, download, network, or audio device code:
engines are injected seams. Tests use fictional fakes only.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

VOICE_ENABLED = False
SYRIAN_CLAIM_ALLOWED = False
AI_VOICE_DISCLOSURE_AR = "هالصوت مولّد بالذكاء الاصطناعي."
MAX_TTS_CHARS = 1000
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 120.0
TTS_CONFIG = {"engine": "supertonic3", "voice": "F1", "lang": "ar", "steps": 8}
STT_MODELS = {"base": {"wer": 0.479, "rss_mb": 333, "co_resident": True},
              "small": {"wer": 0.288, "rss_mb": 792, "co_resident": False}}


class VoiceError(Exception):
    """Fixed-code error; never echoes text/audio content."""


@dataclass(frozen=True)
class VoiceResult:
    owner_id: str
    kind: str  # "tts" | "stt"
    payload: object
    disclosure: str | None
    audit: Mapping[str, object]


def _gate(enabled: bool, owner_id: str, consent: Callable[[str], bool]) -> None:
    if not enabled or not VOICE_ENABLED:
        raise VoiceError("voice_disabled")
    if not owner_id or not consent(owner_id):
        raise VoiceError("voice_no_consent")


def synthesise(owner_id, text, *, engine, consent, enabled=False):
    """engine(text, config) -> bytes. Disclosure always attached."""
    _gate(enabled, owner_id, consent)
    if not isinstance(text, str) or not text.strip():
        raise VoiceError("voice_empty_text")
    if len(text) > MAX_TTS_CHARS:
        raise VoiceError("voice_text_too_long")
    audio = engine(text, dict(TTS_CONFIG))
    if not isinstance(audio, (bytes, bytearray)) or not audio:
        raise VoiceError("voice_bad_audio")
    if len(audio) > MAX_AUDIO_BYTES:
        raise VoiceError("voice_audio_too_large")
    return VoiceResult(owner_id, "tts", bytes(audio), AI_VOICE_DISCLOSURE_AR,
                       {"kind": "tts", "chars": len(text),
                        "audio_bytes": len(audio), "engine": "supertonic3"})


def transcribe(owner_id, audio, *, seconds, engine, consent,
               model="base", enabled=False, co_resident=False):
    """engine(audio, model) -> str. Small refused while co-resident."""
    _gate(enabled, owner_id, consent)
    if model not in STT_MODELS:
        raise VoiceError("voice_unknown_model")
    if co_resident and not STT_MODELS[model]["co_resident"]:
        raise VoiceError("voice_model_too_large")
    if not isinstance(audio, (bytes, bytearray)) or not audio:
        raise VoiceError("voice_empty_audio")
    if len(audio) > MAX_AUDIO_BYTES or seconds > MAX_AUDIO_SECONDS or seconds <= 0:
        raise VoiceError("voice_audio_too_large")
    text = engine(bytes(audio), model)
    if not isinstance(text, str):
        raise VoiceError("voice_bad_transcript")
    return VoiceResult(owner_id, "stt", text, None,
                       {"kind": "stt", "model": model,
                        "audio_bytes": len(audio), "chars": len(text)})
