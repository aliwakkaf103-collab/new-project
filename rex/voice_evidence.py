"""Disabled voice evidence: correction audit trail, retention deletion proof,
and an ar-SY measurement harness over a synthetic corpus.

No audio, no engines, no credentials: the audit trail carries sha256 hashes
only, the deletion proof certifies that no raw transcript text or durable copy
survives retention, and the harness measures corpus properties while engine
quality metrics stay ``not_run`` until an approved free-only engine exists.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from .voice import (
    SYRIAN_VOICE_LANGUAGE,
    TRANSCRIPT_SOURCES,
    VoicePreparationError,
    correct_transcript,
    simulate_transcript,
    syrian_dialect_evidence_plan,
)

MAX_AUDIT_CORRECTIONS = 10
MAX_TRAIL_ENTRIES = 50
# Evidence timestamps are Unix seconds; absurd values fail closed instead
# of certifying a trail/harness generated at no real time.
MAX_EVIDENCE_TIMESTAMP = 4102444800.0  # 2100-01-01 UTC

_ARABIC_LETTERS = re.compile(r"[؀-ۿ]")
_SHA256_PATTERN = re.compile(r"\A[0-9a-f]{64}\Z")
_RAW_TEXT_KEYS = {"text", "corrected_text"}

_TRAIL_FIELDS = {
    "mode", "owner_user_id", "language", "created_at",
    "root_sha256", "entries",
    "hashes_only", "raw_text_included", "append_only", "audio_processed",
    "persisted", "live",
}
# Exactly the fields simulate_transcript emits. Anything else is rejected
# rather than copied into the purged record: a renamed raw-text field
# (``note``, ``nested.transcript``) must not survive a proof that certifies
# zero raw text remains.
_TRANSCRIPT_FIELDS = {
    "mode", "source", "simulated", "owner_user_id", "language",
    "language_verified", "text", "characters", "text_sha256",
    "audio_processed", "live", "persisted", "retention",
}
_RETENTION_BLOCK = {
    "storage": "none",
    "persisted": False,
    "raw_text_in_persistent_audit": False,
    "durable_copies": 0,
}
_ENTRY_FIELDS = {"seq", "before_sha256", "after_sha256", "changed", "source"}

# Synthetic corpus only — six coverage buckets matching the dialect evidence
# plan; nothing here is a real recording, transcript, or dialect claim.
_SYNTHETIC_CORPUS: tuple[tuple[str, str], ...] = (
    ("syrian_lexicon_items", "شلونك اليوم؟ منيح الحمد لله"),
    ("syrian_lexicon_items", "هلق بدها تجي الساعة هاي"),
    ("syrian_lexicon_items", "تكرم عينك خلصنا الشغل"),
    ("syrian_lexicon_items", "شوي شوي بتزبط الأمور"),
    ("syrian_lexicon_items", "كيفك عامل إيه صار وقت"),
    ("msa_baseline_items", "يرجى مراجعة الجدول الأسبوعي غدا"),
    ("msa_baseline_items", "تم تأكيد موعد الاجتماع القادم"),
    ("msa_baseline_items", "سيتم إرسال التقرير بعد المراجعة"),
    ("msa_baseline_items", "الحالة الحالية مستقرة والمشروع مكتمل"),
    ("msa_baseline_items", "نأمل الحصول على توضيحات إضافية بشأن الطلب"),
    ("code_switch_fr_en", "ممتاز the meeting is tomorrow"),
    ("code_switch_fr_en", "بعتلك the file عبر الإيميل"),
    ("code_switch_fr_en", "تمام see you later اليوم"),
    ("code_switch_fr_en", "خلصنا الـ deadline للأسبوع الجاي"),
    ("code_switch_fr_en", "شكراً on your help with the task"),
    ("numbers_and_dates", "الموعد 12/19 الساعة 09:00 صباحاً"),
    ("numbers_and_dates", "وصلت 3 رسائل اليوم و4 أمس"),
    ("numbers_and_dates", "الرصيد 2500 وتم دفع 750"),
    ("numbers_and_dates", "خلال 15 دقيقة سيصل الطلب"),
    ("numbers_and_dates", "السنة 2026 والشهر 12 يوم 18"),
    ("short_commands", "ابدأ المهمة"),
    ("short_commands", "أوقف التنبيهات"),
    ("short_commands", "اعرض الجدول"),
    ("short_commands", "احذف المسودة"),
    ("short_commands", "احفظ التغييرات"),
    ("latin_script_noise", "asdfgh test123 xyz"),
    ("latin_script_noise", "http://example.test/path?q=1"),
    ("latin_script_noise", "OK!! ... --- ???"),
    ("latin_script_noise", "lorem ipsum dolor sit amet"),
    ("latin_script_noise", "### +++ === ***"),
)


def _count_raw_text_fields(value: Any) -> int:
    """Count occurrences of raw transcript-text keys anywhere in a structure."""
    if isinstance(value, dict):
        total = sum(
            1 for key, item in value.items()
            if key in _RAW_TEXT_KEYS and isinstance(item, str)
        )
        return total + sum(_count_raw_text_fields(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_raw_text_fields(item) for item in value)
    return 0


def _require_evidence_timestamp(value: Any, label: str) -> float:
    """Return a finite in-range Unix-seconds timestamp or fail closed."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VoicePreparationError(f"{label} requires a valid timestamp")
    try:
        stamp = float(value)
    except OverflowError:
        raise VoicePreparationError(f"{label} requires a valid timestamp") from None
    if not math.isfinite(stamp) or not 0.0 <= stamp <= MAX_EVIDENCE_TIMESTAMP:
        raise VoicePreparationError(f"{label} requires a valid timestamp")
    return stamp


def validate_correction_audit_trail(trail: Any) -> dict[str, Any]:
    """Fail closed on any trail with a broken chain, hash, or raw text."""
    if not isinstance(trail, dict):
        raise VoicePreparationError("audit trail must be an object")
    unknown = set(trail) - _TRAIL_FIELDS
    if unknown:
        raise VoicePreparationError(
            f"unknown audit trail fields: {sorted(unknown)}"
        )
    required = _TRAIL_FIELDS - {"entries"}
    missing = required - set(trail)
    if missing:
        raise VoicePreparationError(f"missing audit trail fields: {sorted(missing)}")
    if trail.get("mode") != "correction_audit_trail":
        raise VoicePreparationError("audit trail mode mismatch")
    owner = trail.get("owner_user_id")
    if not isinstance(owner, str) or not owner or owner != owner.strip():
        raise VoicePreparationError("audit trail requires an owner")
    if trail.get("language") != SYRIAN_VOICE_LANGUAGE:
        raise VoicePreparationError("audit trail language mismatch")
    _require_evidence_timestamp(trail.get("created_at"), "audit trail")
    # A trail claiming live/persisted/audio processing is not evidence from
    # this disabled surface and must never validate as one.
    if (
        trail.get("hashes_only") is not True
        or trail.get("raw_text_included") is not False
        or trail.get("append_only") is not True
        or trail.get("audio_processed") is not False
        or trail.get("persisted") is not False
        or trail.get("live") is not False
    ):
        raise VoicePreparationError("audit trail must be hashes-only and disabled")
    root = trail.get("root_sha256")
    if not isinstance(root, str) or not _SHA256_PATTERN.match(root):
        raise VoicePreparationError("audit trail root_sha256 must be a sha256 hex digest")
    entries = trail.get("entries")
    if not isinstance(entries, list) or not entries:
        raise VoicePreparationError("audit trail needs at least one entry")
    if len(entries) > MAX_TRAIL_ENTRIES:
        raise VoicePreparationError("audit trail exceeds the entry bound")
    previous_after: str | None = None
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise VoicePreparationError("audit trail entry must be an object")
        unknown_entry = set(entry) - _ENTRY_FIELDS
        if unknown_entry:
            raise VoicePreparationError(
                f"unknown audit entry fields: {sorted(unknown_entry)}"
            )
        missing_entry = _ENTRY_FIELDS - set(entry)
        if missing_entry:
            raise VoicePreparationError(
                f"missing audit entry fields: {sorted(missing_entry)}"
            )
        if type(entry["seq"]) is not int or entry["seq"] != index:
            raise VoicePreparationError("audit entry sequence must be contiguous")
        for key in ("before_sha256", "after_sha256"):
            digest = entry[key]
            if not isinstance(digest, str) or not _SHA256_PATTERN.match(digest):
                raise VoicePreparationError(f"audit entry {key} must be a sha256 hex digest")
        if not isinstance(entry["changed"], bool):
            raise VoicePreparationError("audit entry changed must be a boolean")
        if entry["changed"] is not (
            entry["before_sha256"] != entry["after_sha256"]
        ):
            raise VoicePreparationError(
                "audit entry changed flag contradicts its hashes"
            )
        if entry["source"] not in TRANSCRIPT_SOURCES:
            raise VoicePreparationError("audit entry source is not allowlisted")
        expected_before = root if previous_after is None else previous_after
        if entry["before_sha256"] != expected_before:
            raise VoicePreparationError(
                "audit trail chain is broken: entry before_sha256 does not "
                "match the previous entry after_sha256 (or the trail root)"
            )
        previous_after = entry["after_sha256"]
    if _count_raw_text_fields(trail) != 0:
        raise VoicePreparationError("audit trail must never contain raw text")
    return trail


def build_correction_audit_trail(
    text: str, corrections: list[Any], *, owner_user_id: str, now: float,
) -> dict[str, Any]:
    """Build an append-only, hash-only audit trail over a correction sequence."""
    if not isinstance(corrections, list) or not corrections:
        raise VoicePreparationError("audit trail needs at least one correction")
    if len(corrections) > MAX_AUDIT_CORRECTIONS:
        raise VoicePreparationError("too many corrections for one audit trail")
    _require_evidence_timestamp(now, "audit trail")
    current = simulate_transcript(text, owner_user_id=owner_user_id)
    root_sha256 = current["text_sha256"]
    entries: list[dict[str, Any]] = []
    for index, corrected in enumerate(corrections, start=1):
        correction = correct_transcript(
            current, corrected, owner_user_id=owner_user_id,
        )
        entries.append(
            {
                "seq": index,
                "before_sha256": correction["before_sha256"],
                "after_sha256": correction["after_sha256"],
                "changed": correction["changed"],
                "source": current["source"],
            }
        )
        current = simulate_transcript(
            correction["corrected_text"],
            owner_user_id=owner_user_id,
            source=current["source"],
        )
    trail = {
        "mode": "correction_audit_trail",
        "owner_user_id": owner_user_id,
        "language": SYRIAN_VOICE_LANGUAGE,
        "created_at": float(now),
        "root_sha256": root_sha256,
        "entries": entries,
        "hashes_only": True,
        "raw_text_included": False,
        "append_only": True,
        "audio_processed": False,
        "persisted": False,
        "live": False,
    }
    # Never emit a trail this module would itself reject.
    validate_correction_audit_trail(trail)
    return trail


def retention_deletion_proof(
    transcript: Any, trail: Any = None,
) -> dict[str, Any]:
    """Certify that no raw transcript text or durable copy survives retention.

    The transcript record's raw ``text`` field is purged, any supplied audit
    trail is validated as hashes-only, and the certificate records before/after
    raw-text counts with zero durable copies either way.
    """
    if (
        not isinstance(transcript, dict)
        or transcript.get("mode") != "transcript_preparation_only"
    ):
        raise VoicePreparationError("a simulated transcript record is required")
    unknown = set(transcript) - _TRANSCRIPT_FIELDS
    if unknown:
        raise VoicePreparationError(
            f"unknown transcript fields: {sorted(unknown)}"
        )
    missing = (_TRANSCRIPT_FIELDS - {"text"}) - set(transcript)
    if missing:
        raise VoicePreparationError(
            f"missing transcript fields: {sorted(missing)}"
        )
    if (
        transcript.get("source") not in TRANSCRIPT_SOURCES
        or transcript.get("simulated") is not True
        or transcript.get("language_verified") is not False
    ):
        raise VoicePreparationError(
            "retention proof requires a simulated transcript record"
        )
    retention = transcript.get("retention")
    if (
        not isinstance(retention, dict)
        or set(retention) != set(_RETENTION_BLOCK)
        or retention.get("storage") != _RETENTION_BLOCK["storage"]
        or retention.get("persisted") is not False
        or retention.get("raw_text_in_persistent_audit") is not False
        or type(retention.get("durable_copies")) is not int
        or retention.get("durable_copies") != 0
    ):
        raise VoicePreparationError(
            "retention proof requires a zero-copy retention block"
        )
    transcript_hash = transcript.get("text_sha256")
    if not isinstance(transcript_hash, str) or not _SHA256_PATTERN.match(
        transcript_hash
    ):
        raise VoicePreparationError(
            "retention proof requires a valid retained transcript hash"
        )
    owner = transcript.get("owner_user_id")
    if not isinstance(owner, str) or not owner or owner != owner.strip():
        raise VoicePreparationError("retention proof requires an owner")
    if transcript.get("language") != SYRIAN_VOICE_LANGUAGE:
        raise VoicePreparationError("retention proof language mismatch")
    if (
        transcript.get("audio_processed") is not False
        or transcript.get("persisted") is not False
        or transcript.get("live") is not False
    ):
        raise VoicePreparationError(
            "retention proof requires a disabled transcript record"
        )
    # The retained hash must bind to the text being purged; otherwise the
    # certificate could retain an arbitrary hash while the real text's
    # hash is lost. simulate_transcript stores the whitespace-normalised
    # text, so the stored form must already be normalised.
    characters = transcript.get("characters")
    if type(characters) is not int or characters <= 0:
        raise VoicePreparationError(
            "retention proof requires a valid character count"
        )
    text = transcript.get("text")
    if text is not None:
        try:
            text_hash = (
                hashlib.sha256(text.encode("utf-8")).hexdigest()
                if isinstance(text, str)
                else None
            )
        except UnicodeEncodeError:
            text_hash = None
        if (
            not isinstance(text, str)
            or not text
            or text != " ".join(text.split())
            or characters != len(text)
            or text_hash != transcript_hash
        ):
            raise VoicePreparationError(
                "retention proof hash does not match the transcript text"
            )
    if trail is not None:
        validate_correction_audit_trail(trail)
        if trail.get("owner_user_id") != owner:
            raise VoicePreparationError(
                "retention proof trail belongs to another owner"
            )
        # The trail must correct this transcript, not merely share its
        # owner: its root is the hash of the text corrections started from.
        if trail.get("root_sha256") != transcript_hash:
            raise VoicePreparationError(
                "retention proof trail does not belong to this transcript"
            )
    raw_before = _count_raw_text_fields(transcript) + (
        _count_raw_text_fields(trail) if trail is not None else 0
    )
    purged = {key: value for key, value in transcript.items() if key != "text"}
    purged["text_purged"] = True
    raw_after = _count_raw_text_fields(purged) + (
        _count_raw_text_fields(trail) if trail is not None else 0
    )
    if raw_after != 0:
        raise VoicePreparationError("raw transcript text survived retention")
    hashes_retained = [purged.get("text_sha256")]
    if trail is not None:
        hashes_retained.extend(
            entry["after_sha256"] for entry in trail["entries"]
        )
    certificate_payload = json.dumps(
        {"purged": purged, "trail": trail, "hashes": hashes_retained},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return {
        "mode": "retention_deletion_proof",
        "raw_text_fields_before": raw_before,
        "raw_text_fields_after": raw_after,
        "text_purged": True,
        "durable_copies_before": 0,
        "durable_copies_after": 0,
        "hashes_retained": hashes_retained,
        "certificate_sha256": hashlib.sha256(
            certificate_payload.encode("utf-8")
        ).hexdigest(),
        "purged_transcript": purged,
        "audio_retained": False,
        "network_retention": "never",
        "statement": (
            "no durable copy existed before deletion; after the retention "
            "pass no raw transcript text remains in any record — only "
            "sha256 hashes are retained"
        ),
        "live": False,
        "audio_generated": False,
    }


def ar_sy_measurement_harness(now: float) -> dict[str, Any]:
    """Measure corpus properties over a synthetic ar-SY corpus; no engines.

    Engine quality metrics (WER/CER, intelligibility) are declared with
    ``status: not_run``: measuring them requires an approved free-only engine
    that does not exist in this disabled surface.
    """
    _require_evidence_timestamp(now, "harness")
    plan = syrian_dialect_evidence_plan()
    corpus = [
        {"id": f"syn-{index:03d}", "bucket": bucket, "text": text}
        for index, (bucket, text) in enumerate(_SYNTHETIC_CORPUS, start=1)
    ]
    bucket_counts: dict[str, int] = {}
    for item in corpus:
        bucket_counts[item["bucket"]] = bucket_counts.get(item["bucket"], 0) + 1
    all_text = "".join(item["text"] for item in corpus)
    arabic_chars = len(_ARABIC_LETTERS.findall(all_text))
    engine_metrics = [
        {
            "metric": "word_error_rate",
            "status": "not_run",
            "requires": "approved free-only STT engine",
            "engine_used": None,
        },
        {
            "metric": "character_error_rate",
            "status": "not_run",
            "requires": "approved free-only STT engine",
            "engine_used": None,
        },
        {
            "metric": "human_intelligibility_score",
            "status": "not_run",
            "requires": "approved free-only TTS output and human raters",
            "engine_used": None,
        },
    ]
    return {
        "provider": "syrian_voice",
        "mode": "ar_sy_measurement_harness",
        "language_tag": SYRIAN_VOICE_LANGUAGE,
        "generated_at": float(now),
        "corpus": {
            "origin": "synthetic_text_only",
            "utterance_count": len(corpus),
            "bucket_counts": bucket_counts,
            "all_plan_buckets_present": set(bucket_counts) == set(plan["coverage"]),
            "items": corpus,
        },
        "script_composition": {
            "total_characters": len(all_text),
            "arabic_characters": arabic_chars,
            "arabic_ratio": round(arabic_chars / len(all_text), 4) if all_text else 0.0,
        },
        "corpus_properties_measured": True,
        "engine_metrics": engine_metrics,
        "engine_quality_measured": False,
        "engines_used": [],
        "audio_generated": False,
        "credentials_read": False,
        "network_enabled": False,
        "live": False,
        "plan_status": plan["status"],
        "claim_rule": plan["claim_rule"],
        "note": (
            "The harness measures synthetic corpus properties only. Engine "
            "quality metrics stay not_run and no dialect, pronunciation, or "
            "quality claim is made."
        ),
    }


__all__ = [
    "MAX_AUDIT_CORRECTIONS",
    "MAX_EVIDENCE_TIMESTAMP",
    "ar_sy_measurement_harness",
    "build_correction_audit_trail",
    "retention_deletion_proof",
    "validate_correction_audit_trail",
]
