"""Saved-conversation restore contract (static, no browser needed).

The chat log must show the owner's saved turns after sign-in/reload,
exactly once per sign-in, and must be cleared on sign-out so a
different user on the same page never sees the previous chat.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "rex" / "static"


def test_saved_turns_render_once_per_sign_in():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "conversationRendered: false" in app
    load = app.split("async function loadConversation()", 1)[1].split(
        "async function loadMemories()", 1)[0]
    assert "if (!state.conversationRendered)" in load
    assert "state.conversationRendered = true;" in load
    assert "data.items.forEach((item)" in load
    assert 'appendMessage(item.content, item.role === "user" ? "user" : "assistant", true)' in load


def test_sign_out_clears_chat_and_allows_next_user_restore():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    show_auth = app.split("function showAuth()", 1)[1].split(
        "function showDashboard(", 1)[0]
    assert "invalidateUiSession();" in show_auth
    invalidate = app.split("function invalidateUiSession()", 1)[1].split(
        "function showAuth()", 1)[0]
    assert "state.conversationRendered = false;" in invalidate
    assert '$("#chat-log").replaceChildren();' in invalidate


def test_restore_uses_text_content_not_html():
    # appendMessage builds nodes via element()/textContent, so restored
    # saved content cannot inject markup into the page.
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    append = app.split("function appendMessage(text, role, restored = false)", 1)[1].split(
        "async function initAuth()", 1)[0]
    assert 'element("div", `message ${role}`, text)' in append
    assert "innerHTML" not in append
