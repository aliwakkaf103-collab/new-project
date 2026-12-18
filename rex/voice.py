"""Syrian Arabic voice preparation without speech synthesis or network I/O.

This batch prepares bounded, owner-supplied text for a future explicitly approved
voice preview.  It does not generate audio, clone a voice, contact a TTS provider,
or deliver audio externally.  Whitespace normalization is not a claim of dialect
or pronunciation accuracy.
"""
from __future__ import annotations

import hashlib
from typing import Any

SYRIAN_VOICE_LANGUAGE = "ar-SY"
MAX_SPEECH_TEXT_CHARACTERS = 1200


class VoicePreparationError(ValueError):
    pass


def syrian_voice_readiness() -> dict[str, Any]:
    """Describe the disabled voice boundary without reading credentials."""
    return {
        "provider": "syrian_voice",
        "mode": "preparation_only",
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "external_delivery": False,
        "real_account_connections": False,
        "audio_generated": False,
        "language": SYRIAN_VOICE_LANGUAGE,
        "max_text_characters": MAX_SPEECH_TEXT_CHARACTERS,
        "planned_capabilities": ["local_text_preview"],
        "future_capabilities": [
            "speech_to_text", "transcript_correction", "text_fallback",
            "tts_preview_after_approval",
        ],
        "activation_blockers": [
            "owner explicit approval; no activation without it",
            "free-only speech route with zero spend and no paid fallback",
            "measured Syrian dialect evidence on ar-SY tests before any dialect claim (VOI-B02)",
            "retention, deletion, and approval-confirmation policy before hands-free claims (LONG-B08)",
        ],
        "blocked_capabilities": [
            "external_tts",
            "voice_cloning",
            "publish",
            "account_link",
        ],
        "non_actions": [
            "No audio is generated and no TTS provider is contacted.",
            "No voice is cloned and no real account is linked.",
            "Text normalization does not claim Syrian pronunciation accuracy.",
        ],
    }


def prepare_syrian_speech(text: str) -> dict[str, Any]:
    """Return a bounded local text preview with metadata only for audit."""
    if not isinstance(text, str):
        raise VoicePreparationError("voice text must be a string")
    if len(text) > MAX_SPEECH_TEXT_CHARACTERS:
        raise VoicePreparationError("voice text exceeds the preview bound")
    if any(ord(character) < 32 and character not in "\t\n\r" for character in text):
        raise VoicePreparationError("voice text contains unsupported control characters")
    prepared = " ".join(text.split())
    if not prepared:
        raise VoicePreparationError("voice text is empty")
    try:
        encoded = prepared.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise VoicePreparationError("voice text must contain valid Unicode") from exc
    return {
        "mode": "text_preparation_only",
        "language": SYRIAN_VOICE_LANGUAGE,
        "text": prepared,
        "characters": len(prepared),
        "text_sha256": hashlib.sha256(encoded).hexdigest(),
        "live": False,
        "audio_generated": False,
        "external_delivery": False,
        "data_only": True,
    }


__all__ = [
    "MAX_SPEECH_TEXT_CHARACTERS",
    "SYRIAN_VOICE_LANGUAGE",
    "VoicePreparationError",
    "prepare_syrian_speech",
    "syrian_voice_readiness",
]
