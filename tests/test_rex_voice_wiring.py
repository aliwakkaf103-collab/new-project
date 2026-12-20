import pytest

import rex.voice_wiring as v


def consent(owner):
    return owner == "owner-1"


def tts_engine(text, cfg):
    assert cfg == {"engine": "supertonic3", "voice": "F1", "lang": "ar", "steps": 8}
    return b"RIFF-fictional"


def stt_engine(audio, model):
    return "مرحبا فيك"


@pytest.fixture()
def voice_on():
    v.VOICE_ENABLED = True
    yield
    v.VOICE_ENABLED = False


def test_disabled_by_default_even_with_consent():
    with pytest.raises(v.VoiceError, match="voice_disabled"):
        v.synthesise("owner-1", "مرحبا", engine=tts_engine, consent=consent, enabled=True)


def test_tts_gates_and_success(voice_on):
    with pytest.raises(v.VoiceError, match="voice_no_consent"):
        v.synthesise("other", "مرحبا", engine=tts_engine, consent=consent, enabled=True)
    with pytest.raises(v.VoiceError, match="voice_empty_text"):
        v.synthesise("owner-1", " ", engine=tts_engine, consent=consent, enabled=True)
    with pytest.raises(v.VoiceError, match="voice_text_too_long"):
        v.synthesise("owner-1", "ا" * 1001, engine=tts_engine, consent=consent, enabled=True)
    r = v.synthesise("owner-1", "مرحبا فيك", engine=tts_engine, consent=consent, enabled=True)
    assert r.payload == b"RIFF-fictional"
    assert r.disclosure == v.AI_VOICE_DISCLOSURE_AR
    assert "مرحبا" not in str(r.audit)


def test_stt_gates_and_success(voice_on):
    with pytest.raises(v.VoiceError, match="voice_unknown_model"):
        v.transcribe("owner-1", b"x", seconds=1, engine=stt_engine,
                     consent=consent, model="vosk", enabled=True)
    with pytest.raises(v.VoiceError, match="voice_model_too_large"):
        v.transcribe("owner-1", b"x", seconds=1, engine=stt_engine,
                     consent=consent, model="small", enabled=True, co_resident=True)
    with pytest.raises(v.VoiceError, match="voice_audio_too_large"):
        v.transcribe("owner-1", b"x", seconds=999, engine=stt_engine,
                     consent=consent, enabled=True)
    r = v.transcribe("owner-1", b"fictional", seconds=2, engine=stt_engine,
                     consent=consent, enabled=True)
    assert r.payload == "مرحبا فيك"
    assert r.audit["model"] == "base"
    assert v.SYRIAN_CLAIM_ALLOWED is False
