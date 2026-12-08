"""Privacy router data classes (external review item 9; design decided under Ali's standing order).

SECRET  keys, tokens, passwords, vault contents, card/ID numbers: never leave the app for any model or tool.
PRIVATE mail/calendar/Drive content, personal memory, contacts, and ANY unclassified call (fail closed): only to
        the already-configured providers (never new or unlisted ones), minimal excerpt, SECRET patterns
        redacted, never in the shared text cache.
PUBLIC  general questions, gold/FX, research: any configured provider.
Every call is redacted of SECRET patterns first, whatever its class."""
from __future__ import annotations

from app.logging_setup import _EXTRA, _SECRET, redact

SECRET_CLASS, PRIVATE, PUBLIC = "secret", "private", "public"
CLASSES = (SECRET_CLASS, PRIVATE, PUBLIC)
PRIVATE_MAX_CHARS = 24000  # per message: a minimal excerpt, not a whole mailbox or drive dump


def looks_secret(text: str) -> bool:
    return bool(_SECRET.search(text or "")) or any(v and v in (text or "") for v in _EXTRA)


def classify(text: str, declared: str | None = None) -> str:
    """Declared class wins unless the text itself carries a secret; unclassified means PRIVATE."""
    if looks_secret(text):
        return SECRET_CLASS
    return declared if declared in CLASSES else PRIVATE


def prepare(messages: list[dict], data_class: str | None) -> list[dict]:
    """The only door to a provider: validate the class, redact secrets, cap private excerpts."""
    cls = data_class if data_class in CLASSES else PRIVATE  # unknown label fails closed to PRIVATE
    if cls == SECRET_CLASS:
        raise ValueError("SECRET data never leaves the app")
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            c = redact(c)
            if cls == PRIVATE and len(c) > PRIVATE_MAX_CHARS:
                c = c[:PRIVATE_MAX_CHARS] + "\n[...اقتُطع للخصوصية]"
            m = {**m, "content": c}
        out.append(m)
    return out
