"""Item 9 privacy router: SECRET never leaves, PRIVATE (and unclassified) restricted, PUBLIC free."""
import pytest

from app.brain.router import AllProvidersFailed, Candidate, ModelRouter, PrivateUnavailable
from app.dataclass import PRIVATE, PRIVATE_MAX_CHARS, PUBLIC, SECRET_CLASS, classify, prepare
from app.intent import Intent

KEY = "sk-" + "a1B2c3D4e5F6g7H8"


class FakeResp:
    def __init__(self, text):
        self.choices = [type("C", (), {"message": type("M", (), {"content": text})()})()]
        self.usage = type("U", (), {"total_tokens": 1})()


def router(empty=False):
    seen = []

    async def comp(model, messages, **kw):
        seen.append(messages)
        return FakeResp("ok")
    chains = {k: ([] if empty else [Candidate("p", "m")]) for k in ("fast", "deep", "code", "vision")}
    return ModelRouter(chains, completion=comp), seen


def test_classify_rules():
    assert classify("مفتاحي " + KEY) == SECRET_CLASS
    assert classify("شو الطقس") == PRIVATE  # unclassified fails closed
    assert classify("شو الطقس", PUBLIC) == PUBLIC
    assert classify("شو الطقس", "weird") == PRIVATE
    assert classify("token " + KEY, PUBLIC) == SECRET_CLASS  # a secret overrides a public label


def test_prepare_secret_class_raises():
    with pytest.raises(ValueError):
        prepare([{"role": "user", "content": "x"}], SECRET_CLASS)


def test_prepare_redacts_every_class():
    for cls in (PRIVATE, PUBLIC, "unknown"):
        out = prepare([{"role": "user", "content": "a " + KEY + " b"}], cls)
        assert KEY not in out[0]["content"]


def test_private_excerpt_capped_public_not():
    big = "ش" * (PRIVATE_MAX_CHARS + 500)
    assert len(prepare([{"role": "user", "content": big}], PRIVATE)[0]["content"]) < len(big)
    assert prepare([{"role": "user", "content": big}], PUBLIC)[0]["content"] == big


async def test_secret_never_reaches_provider():
    r, seen = router()
    with pytest.raises(ValueError):
        await r.complete([{"role": "user", "content": "x"}], data_class=SECRET_CLASS)
    assert seen == []
    await r.complete([{"role": "user", "content": "key " + KEY}])
    assert KEY not in seen[0][0]["content"]


async def test_private_not_cached_public_cached():
    r, seen = router()
    m = [{"role": "user", "content": "سؤال"}]
    await r.complete(m, use_cache=True)
    await r.complete(m, use_cache=True)
    assert len(seen) == 2  # default (private): cache bypassed
    await r.complete(m, use_cache=True, data_class=PUBLIC)
    await r.complete(m, use_cache=True, data_class=PUBLIC)
    assert len(seen) == 3  # public: second call served from cache


async def test_no_allowed_provider_private_is_honest_and_sends_nothing():
    r, seen = router(empty=True)
    with pytest.raises(PrivateUnavailable) as e:
        await r.complete([{"role": "user", "content": "إيميلي"}])
    assert isinstance(e.value, AllProvidersFailed) and seen == []  # existing handlers still catch it
    with pytest.raises(PrivateUnavailable):
        await r.complete_structured([{"role": "user", "content": "x"}], Intent)
    with pytest.raises(AllProvidersFailed) as e2:
        await r.complete([{"role": "user", "content": "x"}], data_class=PUBLIC)
    assert not isinstance(e2.value, PrivateUnavailable)


async def test_unclassified_default_equals_private():
    r, seen = router()
    await r.complete([{"role": "user", "content": "x" * (PRIVATE_MAX_CHARS + 50)}])
    assert len(seen[0][0]["content"]) < PRIVATE_MAX_CHARS + 50
