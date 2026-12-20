"""Fictional tests: conversation TTL, secret screening, atomic pair."""
from rex.secret_screen import screen_text


def test_fictional_key_redacted():
    out, n = screen_text("key sk-1234567890abcdefghij done")
    assert n == 1 and "sk-1234" not in out


def test_commit_hash_not_redacted():
    h = "2448799876f9a8f70ff56a540842f8e491bb4c43"
    out, n = screen_text(f"main {h}")
    assert n == 0 and h in out


def test_labeled_arabic_password_redacted():
    out, n = screen_text("كلمة السر: fictional-pass-123")
    assert n == 1 and "fictional-pass" not in out
