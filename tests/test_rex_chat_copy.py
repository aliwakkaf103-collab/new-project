"""Assistant-reply copy button contract (static, no browser needed)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "rex" / "static"


def _append_message() -> str:
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    return app.split("function appendMessage(text, role) {", 1)[1].split(
        "async function initAuth()", 1)[0]


def test_copy_button_only_on_assistant_replies():
    body = _append_message()
    assert 'if (role === "assistant") {' in body
    assert '"text-button message-copy", "نسخ"' in body
    assert 'copy.setAttribute("aria-label", "نسخ الرد");' in body


def test_copy_writes_reply_text_only_and_reports_failure():
    body = _append_message()
    assert "await navigator.clipboard.writeText(text);" in body
    assert 'toast("تم نسخ الرد");' in body
    assert 'toast("تعذّر النسخ في هذا المتصفح", true);' in body
    # Message text stays textContent-rendered, never innerHTML.
    assert 'element("span", "message-text", text)' in body
    assert "innerHTML" not in body
