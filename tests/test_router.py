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


async def test_fallback_on_429_and_cooldown():
    t = [0.0]
    r, calls = make({"a": RuntimeError("429 rate limited"), "b": "ok"}, clock=lambda: t[0])
    assert (await r.complete([{"role": "user", "content": "q"}])).text == "ok"
    assert calls == ["a", "b"]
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
    await r.complete(m, use_cache=True)
    res = await r.complete(m, use_cache=True)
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
    assert {x.provider for x in c["fast"]} == {"gemini"} and len(c["fast"]) == 2
    c = build_chains(Settings(gemini_api_key="k", groq_api_key="g", ollama_base_url="http://x", _env_file=None))
    assert [x.provider for x in c["deep"]] == ["gemini"] * 3 + ["groq", "ollama"]
    assert {x.provider for x in c["vision"]} == {"gemini"}
