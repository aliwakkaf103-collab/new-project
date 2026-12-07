from app.brain.assistant import Assistant
from app.brain.picker import parse
from app.brain.router import Candidate, ModelRouter


def mk(fail=()):
    calls = []

    async def comp(model, messages, **kw):
        calls.append(model)
        if any(f in model for f in fail):
            raise RuntimeError("down")
        return type("Rs", (), {"choices": [type("C", (), {"message": type("M", (), {"content": f"من {model}"})()})()],
                               "usage": None})()
    chains = {k: [Candidate("gemini", "gemini/flash", {}), Candidate("groq", "groq/llama-3.3-70b", {}),
                  Candidate("github", "openai/openai/gpt-4.1", {})] for k in ("fast", "deep", "code", "vision")}
    return ModelRouter(chains, completion=comp), calls


def test_parse_commands():
    assert parse("/model").kind == "list"
    assert parse("/model auto").kind == "auto"
    c = parse("/model llama")
    assert (c.kind, c.alias) == ("set", "llama")
    c = parse("/model gpt-4.1 شو الجو")
    assert (c.kind, c.alias, c.rest) == ("oneshot", "gpt-4.1", "شو الجو")
    c = parse("جاوبني بنموذج llama")
    assert (c.kind, c.alias) == ("set", "llama")
    c = parse("جاوبني بنموذج llama: شو الجو")
    assert (c.kind, c.alias, c.rest) == ("oneshot", "llama", "شو الجو")
    assert parse("رجع تلقائي").kind == "auto"
    assert parse("شو النموذج اللي جاوب؟").kind == "who"
    assert parse("كيفك") is None and parse("سعر الذهب") is None


def test_resolve_matches_words_case_insensitive():
    r, _ = mk()
    assert [c.provider for c in r.resolve("GPT 4.1")] == ["github"] and [c.provider for c in r.resolve("llama")] == ["groq"]
    assert r.resolve("claude") == [] and len(r.all_models()) == 3


async def test_default_is_automatic_first_in_chain():
    r, calls = mk()
    a = Assistant(r, "s")
    assert "gemini/flash" in await a.reply(1, "مرحبا")
    assert calls == ["gemini/flash"]


async def test_sticky_pin_and_auto_reset_and_who():
    r, calls = mk()
    a = Assistant(r, "s")
    assert "تمام" in await a.reply(1, "/model llama")
    assert "llama" in await a.reply(1, "مرحبا") and calls[-1] == "groq/llama-3.3-70b"
    assert "llama-3.3-70b" in await a.reply(1, "شو النموذج اللي جاوب")
    assert "تلقائي" in await a.reply(1, "/model auto")
    await a.reply(1, "مرحبا")
    assert calls[-1] == "gemini/flash"
    assert a.pinned == {}


async def test_one_shot_does_not_stick_and_other_chats_unaffected():
    r, calls = mk()
    a = Assistant(r, "s")
    await a.reply(1, "/model gpt مرحبا")
    assert calls[-1] == "openai/openai/gpt-4.1" and 1 not in a.pinned
    await a.reply(1, "مرحبا")
    assert calls[-1] == "gemini/flash"
    await a.reply(1, "/model llama")
    await a.reply(2, "مرحبا")
    assert calls[-1] == "gemini/flash"


async def test_unknown_model_is_warm_and_list_shows_models():
    r, _ = mk()
    a = Assistant(r, "s")
    assert "ما لقيت" in await a.reply(1, "/model claude")
    lst = await a.reply(1, "/model")
    assert "groq:groq/llama-3.3-70b" in lst and "تلقائي" in lst


async def test_pinned_model_down_falls_back_and_says_so():
    r, calls = mk(fail=("llama",))
    a = Assistant(r, "s")
    await a.reply(1, "/model llama")
    out = await a.reply(1, "مرحبا")
    assert calls[:2] == ["groq/llama-3.3-70b", "gemini/flash"] and "ما ردّ" in out and "gemini/flash" in out
    assert "gemini" in await a.reply(1, "شو النموذج اللي جاوب")


async def test_who_when_no_model_used():
    r, _ = mk()
    assert "لسا ما جاوبتك" in await Assistant(r, "s").reply(1, "شو النموذج اللي جاوب")
