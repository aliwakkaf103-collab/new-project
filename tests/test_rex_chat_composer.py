"""Multiline chat composer contract (static, no browser needed)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "rex" / "static"


def test_chat_input_is_bounded_multiline_textarea():
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<textarea id="chat-input"' in index
    assert 'rows="1"' in index
    assert 'maxlength="4000"' in index
    assert 'aria-describedby="chat-hint"' in index
    assert 'id="chat-hint"' in index
    assert "Shift+Enter" in index


def test_enter_sends_shift_enter_newline_ime_safe():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'chatInput.addEventListener("keydown"' in app
    assert 'event.key === "Enter" && !event.shiftKey' in app
    assert "!event.isComposing" in app
    assert "event.keyCode !== 229" in app
    assert "requestSubmit()" in app


def test_composer_auto_resizes_and_resets_after_send():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'chatInput.addEventListener("input", resizeChatInput)' in app
    assert "Math.min(chatInput.scrollHeight, 160)" in app
    # reset happens in the submit handler after clearing the value
    submit = app.split('$("#chat-form").addEventListener("submit"', 1)[1]
    assert 'input.value = "";' in submit
    assert "resizeChatInput();" in submit.split("await api", 1)[0]


def test_composer_styles_cap_height_and_keep_button_visible():
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert ".inline-form textarea { flex: 1; max-height: 160px;" in css
    assert ".inline-form button { flex-shrink: 0; }" in css
    assert "align-items: flex-end" in css
