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
