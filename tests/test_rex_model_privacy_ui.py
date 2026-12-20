"""Fictional/static tests for the model-privacy disclosure/settings UI.

No live model, no network, no real user data. The disclosure text itself
lives in rex.model_privacy (Bundle 5); these tests pin that the UI reads
it from the API instead of hard-coding a second, divergent promise.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "rex" / "app.py").read_text(encoding="utf-8")
HTML = (ROOT / "rex" / "static" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "rex" / "static" / "app.js").read_text(encoding="utf-8")


def test_opt_in_default_off_and_disabled_until_loaded():
    assert 'id="model-privacy-opt-in" type="checkbox" disabled' in HTML
    assert 'id="model-privacy-opt-in" type="checkbox" checked' not in HTML
    assert "مطفي افتراضياً" in HTML
    assert "النموذج الحي مطفي. كل شي محلي." in HTML


def test_disclosure_single_source_from_api():
    assert "from .model_privacy import DISCLOSURE_AR, DISCLOSURE_VERSION" in APP
    assert '"disclosure_ar": DISCLOSURE_AR' in APP
    assert "data.disclosure_ar" in JS
    # Provider + what leaves / never leaves are rendered, not assumed.
    assert '"provider": "Groq"' in APP
    assert "what_leaves_ar" in APP and "never_leaves_ar" in APP
    assert "الذاكرة" in APP and "الملفات" in APP


def test_endpoints_auth_and_csrf():
    assert '@router.get("/api/model-privacy")' in APP
    assert '@router.patch("/api/model-privacy")' in APP
    get_block = APP.split('@router.get("/api/model-privacy")')[1][:200]
    patch_block = APP.split('@router.patch("/api/model-privacy")')[1][:300]
    assert "Depends(current_user)" in get_block
    assert "Depends(write_user)" in patch_block  # CSRF-checked write


def test_stale_disclosure_opt_in_refused():
    assert "payload.disclosure_version != DISCLOSURE_VERSION" in APP
    assert "disclosure_update_required" in APP
    assert "status_code=409" in APP
    # UI also treats a stale opt-in as off until re-consent.
    assert "disclosure_version < data.disclosure_version" in JS
    assert "حتى توافق على النسخة الجديدة" in JS


def test_revoke_path_exists_and_is_immediate():
    assert 'id="model-privacy-revoke"' in HTML
    assert "إلغاء الموافقة وإطفاء النموذج الحي" in HTML
    assert "opt_in: optIn" in JS
    assert '$("#model-privacy-opt-in").checked = false;' in JS


def test_session_isolation_clears_consent_ui():
    # Previous user's consent must never paint for the next user.
    assert "#model-privacy-status" in JS
    clear_block = JS.split("function clearOwnerUi()")[1][:1200]
    assert "model-privacy-opt-in" in clear_block
    assert "optIn.checked = false" in clear_block
    assert "version !== state.sessionVersion" in JS.split(
        "async function loadModelPrivacy()")[1][:600]


def test_sensitive_modes_and_resend_controls():
    for mode in ("block", "redact", "ask"):
        assert f'value="{mode}"' in HTML
        assert f'"{mode}"' in APP
    assert 'id="model-privacy-resend"' in HTML
    assert "allow_fallback_resend" in APP and "allow_fallback_resend" in JS
