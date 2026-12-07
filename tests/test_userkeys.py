import pytest

from app.brain.assistant import Assistant
from app.brain.router import Candidate, ModelRouter
from app.userkeys import KeyFlow, UserKeyStore, candidates_for, looks_like_key, parse_add, scrub

GROQ = "gsk_" + "a" * 40
OR = "sk-or-v1-" + "b" * 40
OAI = "sk-proj-" + "c" * 40
ANT = "sk-ant-api03-" + "d" * 40


def mk(validate=None):
    seen = []

    async def ok(cand):
        seen.append(cand)
    return KeyFlow(UserKeyStore(":memory:", "secret"), validate or ok), seen


def test_parse_by_prefix_and_word():
    assert parse_add(f"ضيف مفتاح {GROQ}")[:2] == ("groq", GROQ)
    assert parse_add(OR)[0] == "openrouter"          # sk-or- beats the generic sk-
    assert parse_add(OAI)[0] == "openai" and parse_add(ANT)[0] == "anthropic"
    assert parse_add("/addkey mistral " + "z" * 32) == ("mistral", "z" * 32, "")
    acct = "0123456789abcdef0123456789abcdef"
    assert parse_add(f"ضيف مفتاح cloudflare {acct} {'T' * 40}") == ("cloudflare", "T" * 40, acct)
    assert parse_add("كلام عادي") == (None, None, "")
    assert looks_like_key(f"هاد مفتاحي {GROQ}") and not looks_like_key("مرحبا كيفك")


async def test_add_validates_stores_encrypted_never_echoes():
    f, seen = mk()
    r = await f.handle(1, f"ضيف مفتاح {GROQ}")
    assert r.delete_message and GROQ not in r.text and "…" + GROQ[-4:] in r.text and "groq" in r.text
    assert seen[0].kwargs["api_key"] == GROQ
    raw = f.store.db.execute("select enc from user_keys").fetchone()[0]
    assert GROQ.encode() not in raw
    lst = await f.handle(1, "مفاتيحي")
    assert GROQ not in lst.text and GROQ[-4:] in lst.text and not lst.delete_message


async def test_bare_pasted_key_is_detected_and_deleted():
    f, _ = mk()
    r = await f.handle(1, GROQ)
    assert r.delete_message and "اشتغل" in r.text


async def test_bad_key_not_stored_and_error_scrubbed():
    async def bad(cand):
        raise RuntimeError(f"401 invalid key {cand.kwargs['api_key']}")
    f, _ = mk(bad)
    r = await f.handle(1, f"ضيف مفتاح {GROQ}")
    assert r.delete_message and GROQ not in r.text and "ما اشتغل" in r.text and f.store.list(1) == []


async def test_unknown_provider_and_cloudflare_need_more():
    f, _ = mk()
    r = await f.handle(1, "ضيف مفتاح " + "q" * 30)
    assert r.delete_message and "اسم المزود" in r.text and f.store.list(1) == []
    r = await f.handle(1, "ضيف مفتاح cloudflare " + "T" * 40)
    assert "Account ID" in r.text and f.store.list(1) == []


async def test_remove_one_all_and_isolation_between_users():
    f, _ = mk()
    await f.handle(1, GROQ)
    await f.handle(1, OR)
    await f.handle(2, GROQ)
    assert "حذفت مفتاح groq" in (await f.handle(1, "احذف مفتاح groq")).text
    assert [x["provider"] for x in f.store.list(1)] == ["openrouter"] and len(f.store.list(2)) == 1
    assert "ما عندك" in (await f.handle(1, "احذف مفتاح groq")).text
    assert "حذفت كل" in (await f.handle(1, "احذف كل مفاتيحي")).text and f.store.list(1) == []
    assert f.candidates(1) == [] and f.candidates(2)


async def test_other_text_untouched_and_wrong_secret_is_safe():
    f, _ = mk()
    assert await f.handle(1, "كيفك") is None and await f.handle(1, "سعر الذهب") is None
    await f.handle(1, GROQ)
    f2 = KeyFlow(UserKeyStore(":memory:", "other"))
    f2.store.db = f.store.db  # same rows, wrong secret
    assert f2.candidates(1) == [] and f2.store.list(1) == []


async def test_disabled_without_secret():
    f = KeyFlow(None)
    assert "سر تشفير" in (await f.handle(1, "مفاتيحي")).text and await f.handle(1, "كيفك") is None


def test_candidates_shapes():
    c = candidates_for("cloudflare", "T", "acc")[0]
    assert c.kwargs["api_base"].endswith("/accounts/acc/ai/v1") and "مفتاحك" in c.provider
    assert candidates_for("github", "k")[0].kwargs["api_base"].startswith("https://models.github.ai")
    assert candidates_for("groq", "k", kind="vision") == [] and candidates_for("gemini", "k", kind="vision")


def test_scrub_hides_long_tokens():
    assert GROQ not in scrub(f"bad {GROQ} here", "x") and "short" in scrub("short word")


async def test_personal_chain_goes_first_then_falls_back_to_shared():
    calls = []

    async def comp(model, messages, **kw):
        calls.append((model, kw.get("api_key")))
        if kw.get("api_key") == GROQ:
            raise RuntimeError("quota")
        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "تمام"})()})()]
            usage = None
        return R()

    router = ModelRouter({"fast": [Candidate("gemini", "gemini/shared", {"api_key": "SHARED"})], "deep": []}, completion=comp)
    f, _ = mk()
    await f.handle(1, GROQ)
    a = Assistant(router, "sys", keys=f)
    assert await a.reply(1, "مرحبا") == "تمام"
    assert calls[0][1] == GROQ and calls[-1] == ("gemini/shared", "SHARED")  # personal first, then shared
    calls.clear()
    assert await a.reply(2, "مرحبا") == "تمام" and calls == [("gemini/shared", "SHARED")]  # other user: shared only


async def test_key_never_reaches_assistant_via_telegram_handler():
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    seen, deleted, sent = [], [], []

    class A:
        prefs = None
        async def reply(self, cid, text, **k):
            seen.append(text)
            return "x"

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)
        async def delete(self): deleted.append(1)

    f, _ = mk()
    r = build_router(A(), [1], keyflow=f)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    m = Msg(text=f"ضيف مفتاح {GROQ}", chat=SimpleNamespace(id=1), bot=None)
    await h(m)
    assert seen == [] and deleted == [1] and sent and GROQ not in sent[0]
    pytest.importorskip("aiogram")


async def test_rate_limited_key_is_accepted_and_busy_model_tries_next():
    class RateLimitError(Exception): ...
    class AuthenticationError(Exception): ...
    async def rl(c): raise RateLimitError("429")
    f, _ = mk(rl)
    r = await f.handle(1, GROQ)
    assert "حصته خلصت" in r.text and len(f.store.list(1)) == 1
    tried = []
    async def flaky(c):
        tried.append(c.model)
        if len(tried) == 1:
            raise RuntimeError("model gone")
    f, _ = mk(flaky)
    assert "اشتغل" in (await f.handle(1, GROQ)).text and len(tried) == 2
    async def auth(c):
        tried.append("x")
        raise AuthenticationError("401")
    tried.clear()
    f, _ = mk(auth)
    assert "ما اشتغل" in (await f.handle(1, GROQ)).text and tried == ["x"] and f.store.list(1) == []


def test_new_google_key_format_detected():
    k = "AQ." + "Ab9_" * 12
    assert parse_add(k)[:2] == ("gemini", k) and looks_like_key(k)
