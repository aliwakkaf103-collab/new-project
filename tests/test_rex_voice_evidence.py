from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.voice import VoicePreparationError, simulate_transcript
from rex.voice_evidence import (
    ar_sy_measurement_harness,
    build_correction_audit_trail,
    retention_deletion_proof,
    validate_correction_audit_trail,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()

RAW_TEXT_KEYS = {"text","corrected_text"}


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def test_correction_audit_trail_is_hash_only_and_chain_linked():
    trail = build_correction_audit_trail(
        "شلونك اليوم",
        ["شلونك اليوم؟", "شلونك اليوم؟ منيح"],
        owner_user_id="owner-1",
        now=NOW,
    )
    assert trail["mode"] == "correction_audit_trail"
    assert trail["owner_user_id"] == "owner-1"
    assert trail["language"] == "ar-SY"
    assert trail["created_at"] == NOW
    assert trail["hashes_only"] is True
    assert trail["raw_text_included"] is False
    assert trail["append_only"] is True
    assert trail["audio_processed"] is False
    assert trail["persisted"] is False and trail["live"] is False

    entries = trail["entries"]
    assert [entry["seq"] for entry in entries] == [1, 2]
    # Chain linkage: each entry continues where the previous one ended.
    assert entries[1]["before_sha256"] == entries[0]["after_sha256"]
    for entry in entries:
        assert len(entry["before_sha256"]) == 64
        assert len(entry["after_sha256"]) == 64
        assert entry["changed"] is True
        assert entry["source"] in {"simulated_stt", "typed_fallback"}
    # Hashes only: no raw text key exists anywhere in the trail structure.
    assert not (set(_walk_keys(trail)) & RAW_TEXT_KEYS)
    # Self-validating output, deterministic for a fixed clock.
    assert validate_correction_audit_trail(trail) == trail
    assert build_correction_audit_trail(
        "شلونك اليوم", ["شلونك اليوم؟", "شلونك اليوم؟ منيح"],
        owner_user_id="owner-1", now=NOW,
    ) == trail

    with pytest.raises(VoicePreparationError):
        build_correction_audit_trail("x", [], owner_user_id="owner-1", now=NOW)
    with pytest.raises(VoicePreparationError):
        build_correction_audit_trail(
            "x", ["y"] * 11, owner_user_id="owner-1", now=NOW,
        )
    with pytest.raises(VoicePreparationError):
        build_correction_audit_trail("x", ["y"], owner_user_id="owner-1", now=True)


def test_audit_trail_validation_fails_closed_on_tampering():
    trail = build_correction_audit_trail(
        "نص أصلي", ["نص معدّل", "نص معدّل نهائياً"], owner_user_id="owner-1", now=NOW,
    )

    broken_chain = {
        **trail,
        "entries": [
            trail["entries"][0],
            {**trail["entries"][1], "before_sha256": "0" * 64},
        ],
    }
    with pytest.raises(VoicePreparationError) as chain:
        validate_correction_audit_trail(broken_chain)
    assert "chain is broken" in str(chain.value)

    bad_seq = {**trail, "entries": [{**trail["entries"][0], "seq": 2}]}
    with pytest.raises(VoicePreparationError) as seq:
        validate_correction_audit_trail(bad_seq)
    assert "contiguous" in str(seq.value)

    bad_hash = {
        **trail,
        "entries": [{**trail["entries"][0], "after_sha256": "not-a-hash"}],
    }
    with pytest.raises(VoicePreparationError) as digest:
        validate_correction_audit_trail(bad_hash)
    assert "sha256" in str(digest.value)

    with_raw_text = {
        **trail,
        "entries": [{**trail["entries"][0], "text": "النص الخام"}],
    }
    with pytest.raises(VoicePreparationError) as raw:
        validate_correction_audit_trail(with_raw_text)
    assert "raw text" in str(raw.value) or "unknown audit entry" in str(raw.value)

    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail({**trail, "entries": []})
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail({**trail, "owner_user_id": ""})
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail({**trail, "hashes_only": False})
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail({**trail, "extra_field": 1})
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail(["not", "a", "trail"])


def test_retention_deletion_proof_purges_all_raw_text():
    transcript = simulate_transcript("  مرحبا\nباليوم ", owner_user_id="owner-1")
    trail = build_correction_audit_trail(
        "مرحبا باليوم", ["مرحباً باليوم"], owner_user_id="owner-1", now=NOW,
    )
    proof = retention_deletion_proof(transcript, trail)

    assert proof["mode"] == "retention_deletion_proof"
    assert proof["raw_text_fields_before"] >= 1
    assert proof["raw_text_fields_after"] == 0
    assert proof["text_purged"] is True
    assert proof["durable_copies_before"] == 0
    assert proof["durable_copies_after"] == 0
    assert proof["audio_retained"] is False
    assert proof["network_retention"] == "never"
    assert len(proof["certificate_sha256"]) == 64
    assert proof["hashes_retained"][0] == transcript["text_sha256"]
    assert proof["hashes_retained"][-1] == trail["entries"][-1]["after_sha256"]
    assert "no raw transcript text remains" in proof["statement"]
    assert proof["live"] is False and proof["audio_generated"] is False

    # The purged structure carries no raw text key anywhere.
    assert not (set(_walk_keys(proof["purged_transcript"])) & RAW_TEXT_KEYS)
    assert "text" not in proof["purged_transcript"]
    assert proof["purged_transcript"]["text_purged"] is True
    assert proof["purged_transcript"]["text_sha256"] == transcript["text_sha256"]

    # Deterministic certificate for identical inputs.
    assert retention_deletion_proof(transcript, trail) == proof

    # Trail-less proof works too; bad inputs fail closed.
    solo = retention_deletion_proof(transcript)
    assert solo["raw_text_fields_after"] == 0
    assert solo["hashes_retained"] == [transcript["text_sha256"]]
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof({"mode": "other"})
    tampered = {**trail, "entries": [{**trail["entries"][0], "before_sha256": "f" * 64}]}
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof(transcript, tampered)


def test_ar_sy_harness_measures_corpus_and_keeps_engines_not_run():
    harness = ar_sy_measurement_harness(NOW)
    assert harness["mode"] == "ar_sy_measurement_harness"
    assert harness["language_tag"] == "ar-SY"
    assert harness["generated_at"] == NOW

    corpus = harness["corpus"]
    assert corpus["origin"] == "synthetic_text_only"
    assert corpus["utterance_count"] == 30
    assert corpus["all_plan_buckets_present"] is True
    assert set(corpus["bucket_counts"]) == {
        "syrian_lexicon_items", "msa_baseline_items", "code_switch_fr_en",
        "numbers_and_dates", "short_commands", "latin_script_noise",
    }
    assert all(count == 5 for count in corpus["bucket_counts"].values())
    ids = [item["id"] for item in corpus["items"]]
    assert len(set(ids)) == 30
    assert all(item["text"].strip() for item in corpus["items"])

    composition = harness["script_composition"]
    assert composition["total_characters"] > 0
    assert 0 < composition["arabic_characters"] < composition["total_characters"]
    assert 0 < composition["arabic_ratio"] < 1

    assert harness["corpus_properties_measured"] is True
    assert harness["engine_quality_measured"] is False
    assert harness["engines_used"] == []
    for metric in harness["engine_metrics"]:
        assert metric["status"] == "not_run"
        assert metric["engine_used"] is None
        assert "approved free-only" in metric["requires"]
    assert harness["plan_status"] == "planned_not_run"
    assert "No dialect, pronunciation, or quality claim" in harness["claim_rule"]
    assert harness["audio_generated"] is False
    assert harness["credentials_read"] is False
    assert harness["network_enabled"] is False
    assert harness["live"] is False
    assert ar_sy_measurement_harness(NOW) == harness


def test_voice_evidence_api_is_authenticated_and_never_touches_audio(monkeypatch):
    monkeypatch.setenv("REX_VOICE_API_KEY", "synthetic-not-a-real-key")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/voice/syrian/ar-sy-harness",
        ):
            assert client.get(path).status_code == 401
        for path in (
            "/api/voice/syrian/transcript/audit",
            "/api/voice/syrian/transcript/audit/validate",
            "/api/voice/syrian/retention/proof",
        ):
            assert client.post(path, json={}).status_code == 401

        signup = client.post(
            "/api/auth/signup",
            json={"name": "voice-evidence", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        audit = client.post(
            "/api/voice/syrian/transcript/audit",
            headers=headers,
            json={"text": "مرحبا باليوم", "corrections": ["مرحباً باليوم"]},
        )
        assert audit.status_code == 200
        trail = audit.json()
        assert trail["hashes_only"] is True
        assert trail["raw_text_included"] is False
        assert trail["entries"][0]["changed"] is True
        assert "synthetic-not-a-real-key" not in audit.text

        validated = client.post(
            "/api/voice/syrian/transcript/audit/validate",
            headers=headers,
            json={"trail": trail},
        )
        assert validated.status_code == 200
        assert validated.json()["valid"] is True
        assert validated.json()["chain_valid"] is True
        assert validated.json()["entries"] == 1

        tampered = dict(trail)
        tampered["entries"] = [dict(trail["entries"][0], before_sha256="0" * 64)]
        assert (
            client.post(
                "/api/voice/syrian/transcript/audit/validate",
                headers=headers,
                json={"trail": tampered},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/voice/syrian/transcript/audit",
                headers=headers,
                json={"text": "x", "corrections": []},
            ).status_code
            == 422
        )

        proof = client.post(
            "/api/voice/syrian/retention/proof",
            headers=headers,
            json={"text": "مرحبا باليوم", "corrections": ["مرحباً باليوم"]},
        )
        assert proof.status_code == 200
        proof_body = proof.json()
        assert proof_body["raw_text_fields_after"] == 0
        assert proof_body["durable_copies_after"] == 0
        assert proof_body["text_purged"] is True

        harness = client.get("/api/voice/syrian/ar-sy-harness")
        assert harness.status_code == 200
        harness_body = harness.json()
        assert harness_body["engine_quality_measured"] is False
        assert harness_body["engines_used"] == []
        assert harness_body["corpus"]["utterance_count"] == 30
        assert harness_body["live"] is False

        # Missing CSRF and extra fields fail closed; no speak route exists.
        assert (
            client.post(
                "/api/voice/syrian/transcript/audit",
                json={"text": "x", "corrections": ["y"]},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/voice/syrian/transcript/audit",
                headers=headers,
                json={"text": "x", "corrections": ["y"], "voice": "clone"},
            ).status_code
            == 422
        )
        assert (
            client.post("/api/voice/syrian/speak", headers=headers, json={}).status_code
            in {404, 405}
        )


def test_voice_evidence_rejects_live_or_malformed_claims():
    trail = build_correction_audit_trail(
        "شلونك", ["شلونك اليوم"], owner_user_id="owner-1", now=NOW,
    )
    for field, value in [
        ("live", True), ("persisted", True), ("audio_processed", True),
        ("append_only", False), ("language", "fr-FR"),
        ("owner_user_id", " owner-1 "), ("owner_user_id", "   "),
        ("created_at", float("nan")), ("created_at", float("inf")),
        ("created_at", -5), ("created_at", 4102444801),
    ]:
        with pytest.raises(VoicePreparationError):
            validate_correction_audit_trail({**trail, field: value})
    lying = {**trail, "entries": [{**trail["entries"][0], "changed": False}]}
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail(lying)
    bool_seq = {**trail, "entries": [{**trail["entries"][0], "seq": True}]}
    with pytest.raises(VoicePreparationError):
        validate_correction_audit_trail(bool_seq)
    for bad_now in (float("nan"), float("inf"), -1, 4102444801):
        with pytest.raises(VoicePreparationError):
            build_correction_audit_trail(
                "شلونك", ["شلونك اليوم"], owner_user_id="owner-1", now=bad_now,
            )
        with pytest.raises(VoicePreparationError):
            ar_sy_measurement_harness(bad_now)
    transcript = simulate_transcript("مرحبا", owner_user_id="owner-1")
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof({"mode": "transcript_preparation_only"})
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof({**transcript, "text_sha256": "not-a-hash"})
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof({**transcript, "live": True})
    other_trail = build_correction_audit_trail(
        "شلونك", ["شلونك اليوم"], owner_user_id="owner-2", now=NOW,
    )
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof(transcript, other_trail)
    # A renamed raw-text field must not survive into the purged record,
    # and contradictory simulation/retention claims fail closed.
    for forged in (
        {**transcript, "note": transcript["text"]},
        {**transcript, "simulated": False},
        {**transcript, "source": "real_stt"},
        {**transcript, "language_verified": True},
        {**transcript, "retention": {
            "storage": "disk", "persisted": True,
            "raw_text_in_persistent_audit": True, "durable_copies": 5,
        }},
        {**transcript, "text_sha256": "0" * 64},
        {**transcript, "characters": 999},
    ):
        with pytest.raises(VoicePreparationError):
            retention_deletion_proof(forged)
    # A same-owner trail correcting a different transcript is not bound
    # to this record and must not enter its certificate.
    unrelated = build_correction_audit_trail(
        "نص ثاني مختلف", ["نص ثاني معدّل"], owner_user_id="owner-1", now=NOW,
    )
    with pytest.raises(VoicePreparationError):
        retention_deletion_proof(transcript, unrelated)
