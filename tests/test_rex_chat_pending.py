"""Chat send pending-state contract (static, no browser needed).

While a chat request is in flight the form must show a pending bubble,
block duplicate sends, and on failure restore the draft instead of
losing it. The pending bubble is removed on both success and failure.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "rex" / "static"


def _chat_handler() -> str:
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    return app.split('$("#chat-form").addEventListener("submit"', 1)[1].split(
        '$("#memory-form")', 1)[0]


def test_duplicate_send_blocked_while_pending():
    handler = _chat_handler()
    assert "if (!text || state.chatSending) return;" in handler
    assert "state.chatSending = true;" in handler
    assert "button.disabled = true;" in handler
    assert 'form.setAttribute("aria-busy", "true");' in handler
    # finally-block always re-enables, even after an error
    assert "state.chatSending = false;" in handler
    assert "button.disabled = false;" in handler
    assert 'form.removeAttribute("aria-busy");' in handler


def test_pending_bubble_removed_on_success_and_failure():
    handler = _chat_handler()
    assert 'const pending = appendMessage("عم فكّر…", "assistant pending");' in handler
    assert handler.count("pending.remove();") == 2


def test_failed_send_restores_draft_without_overwriting_new_text():
    handler = _chat_handler()
    assert "if (!input.value) { input.value = text; resizeChatInput(); }" in handler
