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


def mk_err(errs):
    """errs: model substring -> exception to raise."""
    async def comp(model, messages, **kw):
        for k, e in errs.items():
            if k in model:
                raise e
        return type("Rs", (), {"choices": [type("C", (), {"message": type("M", (), {"content": f"من {model}"})()})()],
                               "usage": None})()
    chains = {k: [Candidate("gemini", "gemini/flash", {}), Candidate("groq", "groq/llama-3.3-70b", {}),
                  Candidate("github", "openai/openai/gpt-4.1", {})] for k in ("fast", "deep", "code", "vision")}
    return ModelRouter(chains, completion=comp, cooldown_s=0)


class E429(Exception):
    status_code = 429


class E404(Exception):
    status_code = 404


def test_classify_error():
    from app.brain.router import classify_error
    assert classify_error(E429("x")) == "quota"
    assert classify_error(RuntimeError("RESOURCE_EXHAUSTED: quota")) == "quota"
    assert classify_error(E404("x")) == "retired"
    assert classify_error(RuntimeError("model has been decommissioned")) == "retired"
    assert classify_error(RuntimeError("401 invalid api key")) == "auth"
    assert classify_error(TimeoutError("timed out")) == "timeout"
    assert classify_error(RuntimeError("boom")) == "other"


async def test_model_list_probes_and_explains_failures():
    r = mk_err({"llama": E429("limit"), "gpt-4.1": E404("gone")})
    a = Assistant(r, "s")
    out = await a.reply(1, "/model")
    assert "✓ gemini:gemini/flash" in out
    assert "✗ groq:groq/llama-3.3-70b: الحصة المجانية خلصت" in out
    assert "✗ github:openai/openai/gpt-4.1: النموذج انسحب" in out
    assert "✓ groq" not in out and "✓ github" not in out


async def test_probe_is_cached_between_calls():
    r = mk_err({})
    n = {"c": 0}
    inner = r._completion

    async def counting(*a, **k):
        n["c"] += 1
        return await inner(*a, **k)
    r._completion = counting
    await Assistant(r, "s").reply(1, "/model")
    first = n["c"]
    await Assistant(r, "s").reply(1, "/model")
    assert first == 3 and n["c"] == 3


async def test_pinned_429_note_says_free_quota_finished():
    r = mk_err({"llama": E429("limit")})
    a = Assistant(r, "s")
    await a.reply(1, "/model llama")
    out = await a.reply(1, "مرحبا")
    assert "الحصة المجانية" in out and "خلصت مؤقتا" in out and "ما ردّ" not in out and "gemini/flash" in out


async def test_pinned_404_note_says_retired():
    r = mk_err({"llama": E404("gone")})
    a = Assistant(r, "s")
    await a.reply(1, "/model llama")
    assert "ما عاد موجود" in await a.reply(1, "مرحبا")


async def test_all_models_failing_list_is_plain():
    r = mk_err({"gemini": E429("l"), "llama": E429("l"), "gpt": E429("l")})
    out = await Assistant(r, "s").reply(1, "/model")
    assert "ولا نموذج ردّ" in out and out.count("✗") == 3


async def test_who_explains_trace_with_failures_and_first_try():
    r = mk_err({"gemini": E429("l")})
    a = Assistant(r, "s")
    await a.reply(1, "مرحبا")
    out = await a.reply(1, "شو النموذج اللي جاوب")
    assert "llama" in out and "جرّبت قبله" in out and "gemini:gemini/flash" in out and "الحصة المجانية" in out
    assert r.last_trace["fallback_used"] is True and r.last_trace["selected"] == "groq:groq/llama-3.3-70b"
    r2 = mk_err({})
    a2 = Assistant(r2, "s")
    await a2.reply(1, "مرحبا")
    assert "أول خيار" in await a2.reply(1, "شو النموذج اللي جاوب")
    assert r2.last_trace["fallback_used"] is False


async def test_trace_on_cooldown_lists_resting_models():
    r = mk_err({"gemini": E429("l")})
    r.cooldown_s = 60
    a = Assistant(r, "s")
    await a.reply(1, "مرحبا")
    await a.reply(1, "ثاني")
    assert r.last_trace["cooling"] == ["gemini:gemini/flash"]
    assert "مستريحة مؤقتا" in await a.reply(1, "شو النموذج اللي جاوب")


class Ch:
    def __init__(self, content, finish):
        self.message = type("M", (), {"content": content})()
        self.finish_reason = finish


def mk_empty(content_by_model):
    async def comp(model, messages, **kw):
        content, finish = content_by_model.get(model, ("ok", "stop"))
        return type("Rs", (), {"choices": [Ch(content, finish)], "usage": None})()
    chains = {k: [Candidate("gemini", "gemini/flash", {}), Candidate("groq", "groq/gpt-oss", {}), Candidate("groq", "groq/dead", {})]
              for k in ("fast", "deep", "code", "vision")}
    return ModelRouter(chains, completion=comp, cooldown_s=0)


async def test_reasoning_model_out_of_budget_counts_as_alive_but_empty_stop_is_dead():
    r = mk_empty({"groq/gpt-oss": ("", "length"), "groq/dead": ("", "stop")})
    res = await r.probe_models()
    assert res["groq:groq/gpt-oss"] == (True, "") and res["groq:groq/dead"] == (False, "empty")


def test_classify_plain_ok_endpoint_and_parse_errors():
    from app.brain.router import classify_error

    class InternalServerError(Exception):
        pass
    assert classify_error(InternalServerError("OK\r\n")) == "bad_endpoint"
    assert classify_error(RuntimeError("Expecting value: line 1 column 1")) == "bad_endpoint"
    assert classify_error(InternalServerError("upstream exploded in a long way that is not ok at all " * 3)) == "other"


async def test_known_dead_models_are_skipped_in_normal_traffic_but_not_when_pinned():
    r, calls = mk()
    await r.probe_models()
    r._probe["gemini:gemini/flash"] = (r._clock(), False, "bad_endpoint")
    calls.clear()
    await r.complete([{"role": "user", "content": "hi"}], kind="fast")
    assert calls == ["groq/llama-3.3-70b"]  # gemini skipped
    calls.clear()
    await r.complete([{"role": "user", "content": "hi"}], kind="fast", force="gemini")
    assert calls[0] == "gemini/flash"  # an explicit pick is still tried first
    r._probe["gemini:gemini/flash"] = (r._clock(), False, "quota")
    calls.clear()
    await r.complete([{"role": "user", "content": "hi"}], kind="fast")
    assert calls == ["gemini/flash"]  # quota is temporary: not skipped


def test_github_models_are_off_by_default_and_env_can_turn_them_back_on():
    from app.brain.router import build_chains
    from app.config import Settings
    base = dict(gemini_api_key="g", groq_api_key="q", github_models_token="t", _env_file=None)
    chains = build_chains(Settings(**base))
    assert not any(c.provider == "github" for k in chains.values() for c in k)
    assert any(c.provider == "gemini" for c in chains["fast"])
    on = build_chains(Settings(**base, model_github_fast="openai/openai/gpt-4.1-mini"))
    assert [c.key for c in on["fast"] if c.provider == "github"] == ["github:openai/openai/gpt-4.1-mini"]


import pytest  # noqa: E402


@pytest.mark.parametrize("t", ["النماذج", "شو النماذج", "شو النماذج المتاحة", "اعرض النماذج", "نماذجك", "models", "list models", "available models?", "ايش النماذج الشغالة؟"])
def test_natural_aliases_open_the_model_list(t):
    assert parse(t).kind == "list"


@pytest.mark.parametrize("t", ["نماذج امتحانات للصف التاسع", "شو النماذج الرياضية الحديثة", "بدي نماذج عن الذكاء الاصطناعي", "models of cars", "النماذج المتاحة بالمشروع الفلاني", "رجع النماذج"])
def test_model_words_inside_normal_chat_do_not_open_the_list(t):
    assert parse(t) is None or parse(t).kind != "list"
