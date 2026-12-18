"""Syrian Arabic voice preparation without speech synthesis or network I/O.

This batch prepares bounded, owner-supplied text for a future explicitly approved
voice preview and deepens the disabled boundary with explicit speech-to-text and
text-to-speech readiness manifests, an owner-bound simulated transcript correction
flow, a no-storage retention policy, a typed-text fallback path, and a planned
(never run) ar-SY dialect evidence plan.  It does not generate audio, clone a
voice, capture or process audio, contact an STT/TTS provider, or deliver anything
externally.  Whitespace normalization is not a claim of dialect or pronunciation
accuracy.
"""
from __future__ import annotations

import hashlib
from typing import Any

SYRIAN_VOICE_LANGUAGE = "ar-SY"
MAX_SPEECH_TEXT_CHARACTERS = 1200
MAX_TRANSCRIPT_CHARACTERS = 4000
TRANSCRIPT_SOURCES = ("simulated_stt", "typed_fallback")

TRANSCRIPT_RETENTION_POLICY: dict[str, Any] = {
    "storage": "none",
    "storage_detail": (
        "Transcript text exists only inside a single request and its response; "
        "no store, database, file, or log write path accepts it."
    ),
    "audio_retained": False,
    "network_retention": "never",
    "persistent_audit": "sha256_hashes_only",
    "raw_text_in_persistent_audit": False,
    "durable_copies": 0,
    "deletion_note": (
        "No durable copy exists, so there is nothing to delete; this is the "
        "retention guarantee, not a claim of stored-then-deleted data."
    ),
    "status": "defined_for_preparation_only",
    "hands_free_claim_blocker": (
        "A live retention, deletion, and approval-confirmation policy review "
        "(LONG-B08) still blocks any hands-free or live claim."
    ),
}

_ACTIVATION_BLOCKERS = (
    "owner explicit approval; no activation without it",
    "free-only speech route with zero spend and no paid fallback",
    "measured Syrian dialect evidence on ar-SY tests before any dialect claim (VOI-B02)",
    "retention, deletion, and approval-confirmation policy before hands-free claims (LONG-B08)",
)


class VoicePreparationError(ValueError):
    pass


def text_fallback_status() -> dict[str, Any]:
    """Typed-text input remains the only path while speech-to-text is disabled."""
    return {
        "available": True,
        "mode": "text_only",
        "route": "/api/voice/syrian/text-preview",
        "function": "prepare_syrian_speech",
        "audio_required": False,
        "network_enabled": False,
        "max_text_characters": MAX_SPEECH_TEXT_CHARACTERS,
        "description": (
            "Speech-to-text is disabled, so input falls back to bounded typed "
            "text through the local preview route. No audio is accepted anywhere."
        ),
        "live": False,
        "audio_generated": False,
    }


def speech_to_text_readiness() -> dict[str, Any]:
    """Disabled speech-to-text boundary; no audio path exists at all."""
    return {
        "provider": "syrian_stt",
        "mode": "preparation_only",
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "audio_input_accepted": False,
        "engine": None,
        "engine_lookup": False,
        "credential_lookup": False,
        "transcript_sources": list(TRANSCRIPT_SOURCES),
        "transcript_correction": "owner_bound_simulation_only",
        "text_fallback": text_fallback_status(),
        "planned_capabilities": ["transcript_correction", "text_fallback"],
        "blocked_capabilities": [
            "audio_upload",
            "microphone_capture",
            "cloud_stt",
            "voice_biometrics",
            "speaker_identification",
            "publish",
        ],
        "activation_blockers": list(_ACTIVATION_BLOCKERS),
        "non_actions": [
            "No audio is captured, uploaded, or processed.",
            "No STT engine or credential is read or contacted.",
            "A simulated transcript is typed text and is never presented as recognised speech.",
        ],
    }


def text_to_speech_readiness() -> dict[str, Any]:
    """Disabled text-to-speech boundary; no audio is ever generated."""
    return {
        "provider": "syrian_tts",
        "mode": "preparation_only",
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "audio_generated": False,
        "engine": None,
        "engine_lookup": False,
        "credential_lookup": False,
        "voice_cloning": False,
        "planned_capabilities": ["tts_preview_after_approval"],
        "blocked_capabilities": [
            "external_tts",
            "voice_cloning",
            "publish",
            "audio_delivery",
            "account_link",
        ],
        "activation_blockers": list(_ACTIVATION_BLOCKERS),
        "non_actions": [
            "No audio is generated and no TTS provider is contacted.",
            "No voice is cloned and no synthesis credential is read.",
            "Text preparation is not a pronunciation or dialect claim.",
        ],
    }


def syrian_dialect_evidence_plan() -> dict[str, Any]:
    """Planned, never-run measurement procedure behind the ar-SY claim gate."""
    return {
        "status": "planned_not_run",
        "measured": False,
        "language_tag": SYRIAN_VOICE_LANGUAGE,
        "claim_rule": (
            "No dialect, pronunciation, or quality claim may be made until every "
            "stage below has been run with thresholds fixed beforehand and raw "
            "counts recorded in V1_A_GAP_ANALYSIS, including failures."
        ),
        "stages": [
            {
                "stage": "corpus_assembly",
                "status": "planned",
                "detail": "owner-approved, license-clean ar-SY utterance set",
            },
            {
                "stage": "stt_measurement",
                "status": "planned",
                "detail": "WER/CER against reference transcripts, only after an "
                "approved free-only STT engine exists",
            },
            {
                "stage": "tts_intelligibility",
                "status": "planned",
                "detail": "human-rated intelligibility of approved free-only TTS output",
            },
            {
                "stage": "report",
                "status": "planned",
                "detail": "raw counts and failures appended to the gap analysis",
            },
        ],
        "corpus_target_utterances": 200,
        "coverage": [
            "syrian_lexicon_items",
            "msa_baseline_items",
            "code_switch_fr_en",
            "numbers_and_dates",
            "short_commands",
            "latin_script_noise",
        ],
        "metrics": ["word_error_rate", "character_error_rate", "human_intelligibility_score"],
        "thresholds": (
            "fixed before any run; a failed or partial run is reported as such"
        ),
        "free_only": True,
        "paid_fallback": False,
        "network_during_preparation": False,
    }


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
        "planned_capabilities": [
            "local_text_preview",
            "transcript_simulation",
            "transcript_correction",
            "text_fallback",
            "retention_policy",
        ],
        "future_capabilities": [
            "speech_to_text", "transcript_correction", "text_fallback",
            "tts_preview_after_approval",
        ],
        "activation_blockers": list(_ACTIVATION_BLOCKERS),
        "speech_to_text": speech_to_text_readiness(),
        "text_to_speech": text_to_speech_readiness(),
        "text_fallback": text_fallback_status(),
        "transcript_retention": dict(TRANSCRIPT_RETENTION_POLICY),
        "dialect_evidence_plan": syrian_dialect_evidence_plan(),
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


def _validate_transcript_text(text: Any) -> str:
    if not isinstance(text, str):
        raise VoicePreparationError("transcript text must be a string")
    if len(text) > MAX_TRANSCRIPT_CHARACTERS:
        raise VoicePreparationError("transcript text exceeds the preparation bound")
    if any(ord(character) < 32 and character not in "\t\n\r" for character in text):
        raise VoicePreparationError("transcript text contains unsupported control characters")
    prepared = " ".join(text.split())
    if not prepared:
        raise VoicePreparationError("transcript text is empty")
    try:
        prepared.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise VoicePreparationError("transcript text must contain valid Unicode") from exc
    return prepared


def _retention_block() -> dict[str, Any]:
    return {
        "storage": TRANSCRIPT_RETENTION_POLICY["storage"],
        "persisted": False,
        "raw_text_in_persistent_audit": False,
        "durable_copies": 0,
    }


def simulate_transcript(
    text: str, *, owner_user_id: str, source: str = "simulated_stt",
) -> dict[str, Any]:
    """Register typed text as a simulated transcript for correction (no audio).

    Speech-to-text is disabled, so no recognised transcript can exist: the
    ``simulated_stt`` source is preparation stand-in text and ``typed_fallback``
    is the text path used when STT would be unavailable.  The record is bound to
    its owner like consent records and is never stored.
    """
    if not isinstance(owner_user_id, str) or not owner_user_id.strip():
        raise VoicePreparationError("transcript requires an owner identity")
    if source not in TRANSCRIPT_SOURCES:
        raise VoicePreparationError("unsupported transcript source")
    prepared = _validate_transcript_text(text)
    encoded = prepared.encode("utf-8")
    return {
        "mode": "transcript_preparation_only",
        "source": source,
        "simulated": True,
        "owner_user_id": owner_user_id,
        "language": SYRIAN_VOICE_LANGUAGE,
        "language_verified": False,
        "text": prepared,
        "characters": len(prepared),
        "text_sha256": hashlib.sha256(encoded).hexdigest(),
        "audio_processed": False,
        "live": False,
        "persisted": False,
        "retention": _retention_block(),
    }


def correct_transcript(
    transcript: dict[str, Any], corrected_text: str, *, owner_user_id: str,
) -> dict[str, Any]:
    """Apply an owner-bound correction to a simulated transcript (no audio)."""
    if (
        not isinstance(transcript, dict)
        or transcript.get("mode") != "transcript_preparation_only"
    ):
        raise VoicePreparationError("a simulated transcript record is required")
    if transcript.get("owner_user_id") != owner_user_id:
        raise VoicePreparationError("transcript belongs to another owner")
    corrected = _validate_transcript_text(corrected_text)
    before_text = transcript.get("text", "")
    corrected_bytes = corrected.encode("utf-8")
    return {
        "mode": "transcript_correction_only",
        "owner_user_id": owner_user_id,
        "source": transcript.get("source"),
        "language": SYRIAN_VOICE_LANGUAGE,
        "language_verified": False,
        "before_sha256": transcript.get("text_sha256"),
        "after_sha256": hashlib.sha256(corrected_bytes).hexdigest(),
        "changed": corrected != before_text,
        "characters_before": transcript.get("characters"),
        "characters_after": len(corrected),
        "corrected_text": corrected,
        "audio_processed": False,
        "live": False,
        "persisted": False,
        "retention": _retention_block(),
    }


def transcript_retention(transcript: dict[str, Any]) -> dict[str, Any]:
    """State the applied retention policy for a transcript: no durable copies."""
    if (
        not isinstance(transcript, dict)
        or transcript.get("mode") != "transcript_preparation_only"
    ):
        raise VoicePreparationError("a simulated transcript record is required")
    return {
        "mode": "transcript_retention_state",
        "text_sha256": transcript.get("text_sha256"),
        "durable_copies": 0,
        "text_retained": False,
        "audio_retained": False,
        "policy": dict(TRANSCRIPT_RETENTION_POLICY),
        "live": False,
    }


__all__ = [
    "MAX_SPEECH_TEXT_CHARACTERS",
    "MAX_TRANSCRIPT_CHARACTERS",
    "SYRIAN_VOICE_LANGUAGE",
    "TRANSCRIPT_RETENTION_POLICY",
    "TRANSCRIPT_SOURCES",
    "VoicePreparationError",
    "correct_transcript",
    "prepare_syrian_speech",
    "simulate_transcript",
    "speech_to_text_readiness",
    "syrian_dialect_evidence_plan",
    "syrian_voice_readiness",
    "text_fallback_status",
    "text_to_speech_readiness",
    "transcript_retention",
]
