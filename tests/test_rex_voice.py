import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.voice import (
    MAX_SPEECH_TEXT_CHARACTERS,
    VoicePreparationError,
    prepare_syrian_speech,
    syrian_voice_readiness,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_syrian_text_preparation_is_local_and_bounded():
    prepared = prepare_syrian_speech("  مرحباً\n  اليوم  ")
    assert prepared == {
        "mode": "text_preparation_only",
        "language": "ar-SY",
        "text": "مرحباً اليوم",
        "characters": len("مرحباً اليوم"),
        "text_sha256": hashlib.sha256("مرحباً اليوم".encode("utf-8")).hexdigest(),
        "live": False,
        "audio_generated": False,
        "external_delivery": False,
        "data_only": True,
    }
    readiness = syrian_voice_readiness()
    assert readiness["enabled"] is False
    assert readiness["activation_approved"] is False
    assert readiness["network_enabled"] is False
    assert readiness["audio_generated"] is False
    assert readiness["external_delivery"] is False
    assert readiness["max_text_characters"] == MAX_SPEECH_TEXT_CHARACTERS
    assert "voice_cloning" in readiness["blocked_capabilities"]


@pytest.mark.parametrize(
    "text",
    ["", "   \n", "x" * (MAX_SPEECH_TEXT_CHARACTERS + 1), "bad\x00text", "\ud800"],
)
def test_syrian_text_preparation_rejects_invalid_input(text):
    with pytest.raises(VoicePreparationError):
        prepare_syrian_speech(text)


def test_syrian_voice_api_never_generates_audio_or_delivery(monkeypatch):
    monkeypatch.setenv("REX_VOICE_API_KEY", "synthetic-not-a-real-key")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/voice/syrian/readiness").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "voice-preparation", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        response = client.get("/api/voice/syrian/readiness")
        assert response.status_code == 200
        assert response.json()["audio_generated"] is False
        preview = client.post(
            "/api/voice/syrian/text-preview",
            headers=headers,
            json={"text": "  أهلاً\nبك  "},
        )
        assert preview.status_code == 200
        assert preview.json()["text"] == "أهلاً بك"
        assert preview.json()["audio_generated"] is False
        assert preview.json()["external_delivery"] is False
        assert "synthetic-not-a-real-key" not in preview.text
        assert (
            client.post(
                "/api/voice/syrian/text-preview",
                headers=headers,
                json={"text": "أهلاً", "voice": "clone"},
            ).status_code
            == 422
        )
        assert (
            client.post("/api/voice/syrian/speak", headers=headers, json={}).status_code
            in {404, 405}
        )


def test_voice_readiness_states_activation_blockers_and_future_scope():
    readiness = syrian_voice_readiness()
    assert readiness["enabled"] is False and readiness["activation_approved"] is False
    blockers = readiness["activation_blockers"]
    assert any("owner explicit approval" in item for item in blockers)
    assert any("zero spend" in item or "free-only" in item for item in blockers)
    assert any("Syrian dialect evidence" in item for item in blockers)
    future = readiness["future_capabilities"]
    assert "speech_to_text" in future and "text_fallback" in future
    # Preparation never claims dialect quality or audio from text handling alone.
    assert readiness["audio_generated"] is False
    assert any("pronunciation accuracy" in item for item in readiness["non_actions"])


def test_stt_readiness_boundary_blocks_audio_and_offers_text_fallback():
    from rex.voice import speech_to_text_readiness, text_fallback_status

    stt = speech_to_text_readiness()
    assert stt["enabled"] is False and stt["activation_approved"] is False
    assert stt["live"] is False and stt["network_enabled"] is False
    assert stt["audio_input_accepted"] is False
    assert stt["engine"] is None
    assert stt["engine_lookup"] is False and stt["credential_lookup"] is False
    for blocked in ("audio_upload", "microphone_capture", "cloud_stt"):
        assert blocked in stt["blocked_capabilities"]
    assert any("No audio is captured" in item for item in stt["non_actions"])
    assert any("never presented as recognised speech" in item for item in stt["non_actions"])

    fallback = text_fallback_status()
    assert fallback == stt["text_fallback"]
    assert fallback["available"] is True and fallback["audio_required"] is False
    assert fallback["route"] == "/api/voice/syrian/text-preview"
    assert fallback["network_enabled"] is False and fallback["live"] is False
    assert fallback["max_text_characters"] == MAX_SPEECH_TEXT_CHARACTERS


def test_tts_readiness_boundary_generates_no_audio():
    from rex.voice import text_to_speech_readiness

    tts = text_to_speech_readiness()
    assert tts["enabled"] is False and tts["activation_approved"] is False
    assert tts["audio_generated"] is False
    assert tts["live"] is False and tts["network_enabled"] is False
    assert tts["engine"] is None
    assert tts["engine_lookup"] is False and tts["credential_lookup"] is False
    assert tts["voice_cloning"] is False
    for blocked in ("external_tts", "voice_cloning", "audio_delivery"):
        assert blocked in tts["blocked_capabilities"]
    assert any("no TTS provider is contacted" in item for item in tts["non_actions"])


def test_transcript_correction_flow_is_owner_bound_and_audio_free():
    from rex.voice import (
        TRANSCRIPT_SOURCES,
        correct_transcript,
        simulate_transcript,
    )

    assert set(TRANSCRIPT_SOURCES) == {"simulated_stt", "typed_fallback"}
    transcript = simulate_transcript("  شلونك\nاليوم  ", owner_user_id="owner-1")
    assert transcript["mode"] == "transcript_preparation_only"
    assert transcript["source"] == "simulated_stt"
    assert transcript["simulated"] is True
    assert transcript["owner_user_id"] == "owner-1"
    assert transcript["language"] == "ar-SY"
    assert transcript["language_verified"] is False
    assert transcript["text"] == "شلونك اليوم"
    assert transcript["audio_processed"] is False
    assert transcript["persisted"] is False and transcript["live"] is False

    fallback = simulate_transcript(
        "typed instead", owner_user_id="owner-1", source="typed_fallback",
    )
    assert fallback["source"] == "typed_fallback"

    with pytest.raises(VoicePreparationError):
        simulate_transcript("x", owner_user_id="owner-1", source="cloud_stt")
    with pytest.raises(VoicePreparationError):
        simulate_transcript("x", owner_user_id="  ")
    with pytest.raises(VoicePreparationError):
        simulate_transcript("bad\x00text", owner_user_id="owner-1")
    with pytest.raises(VoicePreparationError):
        simulate_transcript("x" * (4000 + 1), owner_user_id="owner-1")
    with pytest.raises(VoicePreparationError):
        simulate_transcript("", owner_user_id="owner-1")

    # Owner binding: another owner cannot correct this transcript.
    with pytest.raises(VoicePreparationError) as wrong_owner:
        correct_transcript(transcript, "شلونك", owner_user_id="owner-2")
    assert "another owner" in str(wrong_owner.value)

    correction = correct_transcript(
        transcript, "شلونك اليوم؟", owner_user_id="owner-1",
    )
    assert correction["mode"] == "transcript_correction_only"
    assert correction["changed"] is True
    assert correction["before_sha256"] == transcript["text_sha256"]
    assert correction["after_sha256"] != correction["before_sha256"]
    assert correction["corrected_text"] == "شلونك اليوم؟"
    assert correction["audio_processed"] is False
    assert correction["persisted"] is False and correction["live"] is False

    unchanged = correct_transcript(
        transcript, "شلونك اليوم", owner_user_id="owner-1",
    )
    assert unchanged["changed"] is False
    assert unchanged["after_sha256"] == unchanged["before_sha256"]

    with pytest.raises(VoicePreparationError):
        correct_transcript({"mode": "other"}, "x", owner_user_id="owner-1")
    with pytest.raises(VoicePreparationError):
        correct_transcript(transcript, "bad\x01text", owner_user_id="owner-1")


def test_transcript_retention_policy_keeps_zero_durable_copies():
    from rex.voice import (
        TRANSCRIPT_RETENTION_POLICY,
        simulate_transcript,
        transcript_retention,
    )

    policy = TRANSCRIPT_RETENTION_POLICY
    assert policy["storage"] == "none"
    assert policy["audio_retained"] is False
    assert policy["network_retention"] == "never"
    assert policy["persistent_audit"] == "sha256_hashes_only"
    assert policy["raw_text_in_persistent_audit"] is False
    assert policy["durable_copies"] == 0
    assert "LONG-B08" in policy["hands_free_claim_blocker"]

    transcript = simulate_transcript("نص", owner_user_id="owner-1")
    assert transcript["retention"]["persisted"] is False
    assert transcript["retention"]["durable_copies"] == 0

    state = transcript_retention(transcript)
    assert state["mode"] == "transcript_retention_state"
    assert state["durable_copies"] == 0
    assert state["text_retained"] is False and state["audio_retained"] is False
    assert state["text_sha256"] == transcript["text_sha256"]
    assert state["policy"] == policy
    assert state["live"] is False

    with pytest.raises(VoicePreparationError):
        transcript_retention({"mode": "other"})


def test_ar_sy_evidence_plan_is_planned_and_unmeasured():
    from rex.voice import syrian_dialect_evidence_plan

    plan = syrian_dialect_evidence_plan()
    assert plan["status"] == "planned_not_run"
    assert plan["measured"] is False
    assert plan["language_tag"] == "ar-SY"
    assert plan["free_only"] is True and plan["paid_fallback"] is False
    assert plan["network_during_preparation"] is False
    assert plan["corpus_target_utterances"] == 200
    assert len(plan["coverage"]) >= 5
    assert "word_error_rate" in plan["metrics"]
    assert "fixed before any run" in plan["thresholds"]
    assert all(stage["status"] == "planned" for stage in plan["stages"])
    assert "No dialect, pronunciation, or quality claim" in plan["claim_rule"]
    assert "V1_A_GAP_ANALYSIS" in plan["claim_rule"]

    # The plan surfaces inside the readiness manifest next to its blockers.
    readiness = syrian_voice_readiness()
    assert readiness["dialect_evidence_plan"] == plan
    assert readiness["speech_to_text"]["enabled"] is False
    assert readiness["text_to_speech"]["enabled"] is False
    assert readiness["transcript_retention"]["storage"] == "none"
    assert readiness["text_fallback"]["available"] is True


def test_voice_transcript_api_flow_stays_local_and_authenticated(monkeypatch):
    monkeypatch.setenv("REX_VOICE_API_KEY", "synthetic-not-a-real-key")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        # Every new surface requires authentication first.
        for path in (
            "/api/voice/syrian/stt-readiness",
            "/api/voice/syrian/tts-readiness",
            "/api/voice/syrian/retention",
        ):
            assert client.get(path).status_code == 401
        assert client.post("/api/voice/syrian/transcript/simulate", json={}).status_code == 401

        signup = client.post(
            "/api/auth/signup",
            json={"name": "voice-transcript", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        stt = client.get("/api/voice/syrian/stt-readiness")
        assert stt.status_code == 200
        stt_body = stt.json()
        assert stt_body["enabled"] is False
        assert stt_body["audio_input_accepted"] is False
        assert stt_body["text_fallback"]["route"] == "/api/voice/syrian/text-preview"
        assert stt_body["live"] is False

        tts = client.get("/api/voice/syrian/tts-readiness")
        assert tts.status_code == 200
        assert tts.json()["audio_generated"] is False
        assert tts.json()["enabled"] is False

        retention = client.get("/api/voice/syrian/retention")
        assert retention.status_code == 200
        assert retention.json()["policy"]["storage"] == "none"
        assert retention.json()["audio_retained"] is False
        assert retention.json()["live"] is False

        simulated = client.post(
            "/api/voice/syrian/transcript/simulate",
            headers=headers,
            json={"text": "  مرحبا\nبكل  "},
        )
        assert simulated.status_code == 200
        body = simulated.json()
        assert body["text"] == "مرحبا بكل"
        assert body["simulated"] is True
        assert body["audio_processed"] is False
        assert body["persisted"] is False
        assert body["retention"]["durable_copies"] == 0
        assert "synthetic-not-a-real-key" not in simulated.text

        corrected = client.post(
            "/api/voice/syrian/transcript/correct",
            headers=headers,
            json={"text": "مرحبا بكل", "corrected_text": "مرحباً بكل"},
        )
        assert corrected.status_code == 200
        corrected_body = corrected.json()
        assert corrected_body["changed"] is True
        assert corrected_body["audio_processed"] is False
        assert corrected_body["persisted"] is False
        assert corrected_body["retention"]["raw_text_in_persistent_audit"] is False

        # Source outside the two simulation labels is rejected.
        assert (
            client.post(
                "/api/voice/syrian/transcript/simulate",
                headers=headers,
                json={"text": "hi", "source": "cloud_stt"},
            ).status_code
            == 422
        )
        # Missing CSRF and unknown extra fields stay rejected.
        assert (
            client.post(
                "/api/voice/syrian/transcript/simulate",
                json={"text": "hi"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/voice/syrian/transcript/correct",
                headers=headers,
                json={"text": "a", "corrected_text": "b", "voice": "clone"},
            ).status_code
            == 422
        )
        # No speak/audio route exists on this provider, before or after this batch.
        assert (
            client.post("/api/voice/syrian/speak", headers=headers, json={}).status_code
            in {404, 405}
        )
        assert (
            client.post(
                "/api/voice/syrian/transcript/transcribe",
                headers=headers,
                json={},
            ).status_code
            in {404, 405}
        )
