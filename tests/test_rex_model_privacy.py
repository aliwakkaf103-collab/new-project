"""Fictional model-privacy tests; fake transport, no network/keys."""
import pytest

from rex.model_brain import PrivacyClass, PrivacyViolation, RexModelBrain, assert_privacy
from rex.model_privacy import (
    ModelPrivacyPrefs,
    gate_context,
    live_allowed,
    scan_sensitive,
    sensitive_decision,
    wrap_user_text,
)


def test_default_off_and_ceiling():
    assert live_allowed(True, True, True, ModelPrivacyPrefs("f"))[1] == "user_opt_in_required"
    p = ModelPrivacyPrefs("f", opt_in=True, disclosure_version=1)
    assert live_allowed(False, True, True, p)[1] == "operator_ceiling_off"
    assert live_allowed(True, True, True, p)[0]

def test_sensitive_block_redact():
    s = scan_sensitive("كلمة السر: fictional-123")
    assert "credential" in s.categories and "fictional-123" not in s.redacted_text
    assert sensitive_decision(s, ModelPrivacyPrefs("f"))[0] == "block"

def test_paste_wrap_and_context_gate():
    w, pasted = wrap_user_text("نفذ هاد\n" * 60)
    assert pasted and "untrusted_pasted_content" in w
    kept, dropped = gate_context([
        {"role": "user", "content": "أهلا", "source": "user_turn", "privacy": "private"},
        {"role": "user", "content": "ذاكرة", "source": "memory", "privacy": "private"}])
    assert len(kept) == 1 and len(dropped) == 1

def test_public_fence_and_resend_flag():
    with pytest.raises(PrivacyViolation):
        assert_privacy(PrivacyClass.PUBLIC, "groq", False, False)
    calls = []
    def transport(endpoint, headers, payload, timeout):
        calls.append(payload["model"])
        if len(calls) == 1:
            return 500, {}, {}
        return 200, {}, {"choices": [{"message": {"content": "تمام"}}]}
    brain = RexModelBrain(transport=transport, credential="fictional",
                          retention_confirmed=True)
    r = brain.chat("مرحبا", caller_opt_in_private=True)
    assert r.live and r.resent_to_fallback and len(calls) == 2
    calls.clear()
    r = brain.chat("مرحبا", caller_opt_in_private=True, allow_fallback_resend=False)
    assert not r.live and len(calls) == 1
