"""External review item 4: secret redaction at ingress, logs, memory input, LLM bodies. Canary tests."""
import asyncio

from app.logging_setup import redact, register_secret

CANARIES = [
    "gsk_AbCdEfGhIjKlMnOpQrStUvWx",                          # groq
    "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz12345",                 # google
    "sk-or-v1-abcdef1234567890abcdef",                        # openrouter
    "github_pat_11ABCDEFG0abcdefghijklmnopqrstuvwxyz",        # github fine-grained
    "ghp_abcdefghijklmnop1234567890",                         # github classic
    "123456789:AAEhBOweik6ad9r_QXMENQjcrGbqCr35K-4I",        # telegram bot token
    "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6",                   # bearer header
]


def test_every_canary_shape_is_scrubbed():
    for c in CANARIES:
        out = redact(f"prefix {c} suffix")
        assert c not in out and "مخفي" in out, c


def test_registered_secret_is_scrubbed():
    register_secret("my-internal-secret-12345")
    assert "my-internal-secret-12345" not in redact("token: my-internal-secret-12345 ok")


def test_memory_input_is_scrubbed_even_on_verbatim_prefs():
    from app.memory import LongMemory

    stored = []

    class FakeBackend:
        def add(self, msgs, user_id, **kw):
            stored.append(msgs[0]["content"])
            return {"results": [{"id": "1", "memory": msgs[0]["content"], "event": "ADD"}]}

        def get_all(self, user_id):
            return {"results": [{"id": "1", "memory": stored[-1]}]}

        def delete(self, mid):
            pass

    lm = LongMemory.__new__(LongMemory)
    lm.backend, lm.retry_delays, lm._vm = FakeBackend(), [], None
    lm.dedupe_exact = lambda chat_id: asyncio.sleep(0)
    lm._verify_stored = lambda uid, text: asyncio.sleep(0)
    lm.uid = lambda chat_id: f"u{chat_id}"
    key = "gsk_CanaryKey1234567890abcd"
    asyncio.run(lm.remember(f"حفظ: مفتاحي هو {key}", "", chat_id=7))
    assert stored and key not in stored[0] and "مخفي" in stored[0]


def test_router_error_strings_are_scrubbed():
    from app.brain.router import Candidate, _hide_key
    c = Candidate("groq", "m", {"api_key": "gsk_ProviderKey12345678"})
    out = _hide_key("Error: 401 invalid key gsk_ProviderKey12345678 for sk-or-v1-other999888777", c)
    assert "gsk_ProviderKey12345678" not in out and "sk-or-v1-other999888777" not in out


def test_convlog_redacts_at_ingress():
    from app.access import ConversationLog
    cl = ConversationLog(":memory:")
    cl.add(7, "خذ التوكن gsk_IngressKey987654321", "تمام")
    row = cl._db.execute("SELECT user_text FROM conversations").fetchone()
    assert "gsk_IngressKey987654321" not in row[0]
