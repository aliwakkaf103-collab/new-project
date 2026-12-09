import pytest

from app.brain.router import AllProvidersFailed, Candidate, ModelRouter


class FakeResp:
    def __init__(self, text, tokens=10):
        self.choices = [type("C", (), {"message": type("M", (), {"content": text})()})()]
        self.usage = type("U", (), {"total_tokens": tokens})()


def make(behaviors, clock=None):
    calls = []

    async def comp(model, messages, **kw):
        calls.append(model)
        b = behaviors[model]
        if isinstance(b, Exception):
            raise b
        return FakeResp(b)

    chains = {k: [Candidate("p", m) for m in behaviors] for k in ("fast", "deep", "code", "vision")}
    kw = {"clock": clock} if clock else {}
    return ModelRouter(chains, completion=comp, **kw), calls


async def test_primary_answers():
    r, calls = make({"a": "hi", "b": "x"})
    res = await r.complete([{"role": "user", "content": "q"}])
    assert res.text == "hi" and calls == ["a"]


async def test_fallback_on_429_and_cooldown(monkeypatch):
    t = [0.0]
    r, calls = make({"a": RuntimeError("429 rate limited"), "b": "ok"}, clock=lambda: t[0])
    async def no_sleep(_s):
        return None
    monkeypatch.setattr("asyncio.sleep", no_sleep)
    assert (await r.complete([{"role": "user", "content": "q"}])).text == "ok"
    assert calls == ["a", "a", "a", "b"]  # transient 429: 2 jittered retries, then fallback
    calls.clear()
    await r.complete([{"role": "user", "content": "q2"}])
    assert calls == ["b"]  # a is cooling down
    t[0] = 100
    calls.clear()
    await r.complete([{"role": "user", "content": "q3"}])
    assert calls[0] == "a"  # cooldown over, retried first


async def test_all_fail_raises_with_errors():
    r, _ = make({"a": RuntimeError("down"), "b": RuntimeError("down2")})
    with pytest.raises(AllProvidersFailed) as ei:
        await r.complete([{"role": "user", "content": "q"}])
    assert len(ei.value.errors) == 2


async def test_cache_and_usage():
    r, calls = make({"a": "hi"})
    m = [{"role": "user", "content": "same"}]
    await r.complete(m, use_cache=True, data_class="public")
    res = await r.complete(m, use_cache=True, data_class="public")
    assert res.cached and calls == ["a"]
    assert r.stats()["calls"]["p:a"] == 1 and r.stats()["tokens"]["p:a"] == 10


async def test_empty_response_falls_through():
    r, calls = make({"a": "", "b": "real"})
    assert (await r.complete([{"role": "user", "content": "q"}])).text == "real"


async def test_unknown_kind_and_no_provider():
    r = ModelRouter({"fast": []})
    with pytest.raises(ValueError):
        await r.complete([], kind="nope")
    with pytest.raises(AllProvidersFailed):
        await r.complete([{"role": "user", "content": "q"}])


def test_build_chains_only_with_keys():
    from app.brain.router import build_chains
    from app.config import Settings
    c = build_chains(Settings(gemini_api_key="k", _env_file=None))
    assert {x.provider for x in c["fast"]} == {"gemini"} and len(c["fast"]) == 3
    c = build_chains(Settings(gemini_api_key="k", groq_api_key="g", ollama_base_url="http://x", _env_file=None))
    assert [x.provider for x in c["deep"]] == ["gemini"] * 4 + ["groq"] * 3 + ["ollama"]
    assert {x.provider for x in c["vision"]} == {"gemini"}


def test_new_free_providers_join_chain_only_with_credentials_and_in_order():
    from app.brain.router import build_chains
    from app.config import Settings
    base = build_chains(Settings(gemini_api_key="k", _env_file=None))
    assert {c.provider for c in base["fast"]} == {"gemini"}
    s = Settings(gemini_api_key="k", groq_api_key="g", github_models_token="gh",
                 cloudflare_account_id="acc", cloudflare_api_token="cf", openrouter_api_key="o", _env_file=None,
                 model_github_fast="openai/openai/gpt-4.1-mini", model_github_deep="openai/openai/gpt-4.1")  # github is opt-in now
    c = build_chains(s)
    order = []
    for x in c["deep"]:
        if x.provider not in order:
            order.append(x.provider)
    assert order == ["gemini", "groq", "github", "cloudflare", "openrouter"]
    gh = next(x for x in c["fast"] if x.provider == "github")
    assert gh.kwargs["api_base"] == "https://models.github.ai/inference" and gh.model.startswith("openai/")
    cf = next(x for x in c["fast"] if x.provider == "cloudflare")
    assert "/accounts/acc/ai/v1" in cf.kwargs["api_base"]
    # half-configured Cloudflare (token without account id) must not be added
    half = build_chains(Settings(cloudflare_api_token="cf", _env_file=None))
    assert not half["fast"]



async def test_transient_503_retries_same_provider_before_fallback(monkeypatch):
    r, calls = make({"a": "ok"})
    orig = r._completion
    attempts = {"n": 0}

    class Boom(Exception):
        pass
    Boom.__name__ = "ServiceUnavailableError"

    async def flaky(model, messages, **kw):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise Boom("503 Service Unavailable")
        return await orig(model, messages, **kw)

    async def no_sleep(_s):
        return None
    monkeypatch.setattr("asyncio.sleep", no_sleep)
    r._completion = flaky
    res = await r.complete([{"role": "user", "content": "q"}])
    assert res.text == "ok" and attempts["n"] == 3


async def test_transient_exhausted_then_falls_back(monkeypatch):
    r, calls = make({"a": "x", "b": "ok"})
    async def no_sleep(_s):
        return None
    monkeypatch.setattr("asyncio.sleep", no_sleep)
    r._completion = _transient_bomb_then_ok(r._completion)
    res = await r.complete([{"role": "user", "content": "q"}])
    assert res.text == "ok" and "b" in calls


def _transient_bomb_then_ok(orig):
    class Boom(Exception):
        pass
    Boom.__name__ = "ServiceUnavailableError"

    async def comp(model, messages, **kw):
        if model == "a":
            raise Boom("503")
        return await orig(model, messages, **kw)
    return comp


async def test_permanent_error_no_retries(monkeypatch):
    r, calls = make({"a": "x", "b": "ok"})
    n = {"c": 0}
    orig = r._completion

    async def comp(model, messages, **kw):
        if model == "a":
            n["c"] += 1
            raise ValueError("bad config")
        return await orig(model, messages, **kw)
    r._completion = comp
    res = await r.complete([{"role": "user", "content": "q"}])
    assert res.text == "ok" and n["c"] == 1


async def test_structured_cache_hits_on_identical_input():
    from pydantic import BaseModel

    class Intent(BaseModel):
        kind: str = "chat"

    calls = {"n": 0}

    async def comp(model, messages, **kw):
        calls["n"] += 1

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": '{"kind": "chat"}', "tool_calls": None})(), "finish_reason": "stop"})()]
            usage = None
        return R()

    r = ModelRouter({"fast": [Candidate("p", "m")], "deep": [Candidate("p", "m")]}, completion=comp)
    msgs = [{"role": "user", "content": "نفس السؤال"}]
    a = await r.complete_structured(msgs, Intent, kind="fast", use_cache=True)
    b = await r.complete_structured(msgs, Intent, kind="fast", use_cache=True)
    assert a.kind == b.kind == "chat" and calls["n"] == 1  # second call served from the structured cache


def test_hydrogen_leads_gemini_chains():
    # Ali 9 كانون الأول: gemini-4-hydrogen (free AI Studio tier, verified against Google docs) heads fast/deep/vision
    from app.brain.router import build_chains
    from app.config import Settings
    c = build_chains(Settings(gemini_api_key="k", _env_file=None))
    assert c["fast"][0].model == "gemini/gemini-4-hydrogen"
    assert c["deep"][0].model == "gemini/gemini-4-hydrogen"
    assert c["vision"][0].model == "gemini/gemini-4-hydrogen"
    assert any(m.model == "gemini/gemini-3.5-flash" for m in c["deep"])  # fallbacks kept
    assert all(m.provider == "gemini" and m.kwargs["api_key"] == "k" for m in c["fast"][:3])
