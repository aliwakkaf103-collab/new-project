"""Model router: one interface, fallback chain across providers (LiteLLM does the calls).

Chain per task kind: Gemini -> Groq -> OpenRouter :free -> Ollama (last, unlimited).
On 429 / outage a candidate is put on cooldown and the next one answers.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import instructor
import litellm

from app.config import Settings

log = logging.getLogger("router")

KINDS = ("fast", "deep", "code", "vision")


from app.dataclass import PRIVATE, PUBLIC, prepare  # noqa: E402


class AllProvidersFailed(Exception):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__("all providers failed: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))


class PrivateUnavailable(AllProvidersFailed):
    """Item 9: no allowed provider can take a non-public call. Nothing was sent; callers say so honestly."""

    def __init__(self, why: str = "no allowed provider"):
        super().__init__({"privacy": why})


@dataclass
class Candidate:
    provider: str
    model: str
    kwargs: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class Result:
    text: str
    model: str
    provider: str
    cached: bool = False
    usage: dict[str, int] = field(default_factory=dict)


CompletionFn = Callable[..., Awaitable[Any]]


def build_chains(s: Settings) -> dict[str, list[Candidate]]:
    """Only providers that have credentials are included."""
    def many(provider: str, models: str, key_kw: dict, enabled: bool) -> list[Candidate]:
        if not enabled:
            return []
        return [Candidate(provider, m.strip(), dict(key_kw)) for m in models.split(",") if m.strip()]

    def gem(m): return many("gemini", m, {"api_key": s.gemini_api_key}, bool(s.gemini_api_key))
    def groq(m): return many("groq", m, {"api_key": s.groq_api_key}, bool(s.groq_api_key))
    def orr(m): return many("openrouter", m, {"api_key": s.openrouter_api_key}, bool(s.openrouter_api_key))
    def ghm(m): return many("github", m, {"api_key": s.github_models_token, "api_base": "https://models.github.ai/inference"},
                            bool(s.github_models_token))
    def cfw(m): return many("cloudflare", m, {"api_key": s.cloudflare_api_token,
                                              "api_base": f"https://api.cloudflare.com/client/v4/accounts/{s.cloudflare_account_id}/ai/v1"},
                            bool(s.cloudflare_api_token and s.cloudflare_account_id))
    def oll(m): return many("ollama", m, {"api_base": s.ollama_base_url}, bool(s.ollama_base_url))

    deep = (gem(s.model_gemini_deep) + groq(s.model_groq_deep) + ghm(s.model_github_deep) + cfw(s.model_cloudflare_deep)
            + orr(s.model_openrouter) + oll(s.model_ollama))
    return {
        "fast": (gem(s.model_gemini_fast) + groq(s.model_groq_fast) + ghm(s.model_github_fast)
                 + cfw(s.model_cloudflare_fast) + orr(s.model_openrouter) + oll(s.model_ollama)),
        "deep": deep,
        "code": deep,
        # Vision: Gemini only for now (others vary by model); Ollama vision added later.
        "vision": gem(s.model_gemini_deep),
    }


def _hide_key(text: str, c: Candidate) -> str:
    k = str(c.kwargs.get("api_key") or "")
    if len(k) >= 8:
        text = text.replace(k, "[مخفي]")
    from app.logging_setup import redact
    return redact(text)  # provider errors can embed OTHER keys too (request URLs, payloads)


class ModelRouter:
    def __init__(self, chains: dict[str, list[Candidate]], *, completion: CompletionFn | None = None,
                 cooldown_s: float = 60.0, cache_size: int = 256, clock: Callable[[], float] = time.monotonic,
                 timeout_s: float = 45.0, warn_at: dict[str, int] | None = None):
        self.chains = chains
        self._completion = completion or litellm.acompletion
        self.cooldown_s = cooldown_s
        self._clock = clock
        self._cooldown_until: dict[str, float] = {}
        self._cache: dict[str, Result] = {}
        self._cache_size = cache_size
        self._scache: dict[str, Any] = {}  # parsed structured outputs (intent, research plans): identical input -> identical answer
        self.timeout_s = timeout_s
        self.usage_calls: dict[str, int] = defaultdict(int)
        self.usage_tokens: dict[str, int] = defaultdict(int)
        self.failures: dict[str, int] = defaultdict(int)
        self.warn_at = warn_at or {}
        self.fail_streak = 0  # consecutive requests where every provider failed (health monitor)
        self.last: Result | None = None  # the model that produced the most recent answer

    @classmethod
    def from_settings(cls, s: Settings, **kw) -> ModelRouter:
        return cls(build_chains(s), **kw)

    def all_models(self) -> list[str]:
        """Every distinct provider:model across chains, in chain order (for the manual picker)."""
        seen: list[str] = []
        for kind in KINDS:
            for c in self.chains.get(kind, []):
                if c.key not in seen:
                    seen.append(c.key)
        return seen

    def resolve(self, alias: str) -> list[Candidate]:
        """Candidates whose provider:model contains every word of the alias (case-insensitive)."""
        words = [w for w in alias.lower().replace("-", " ").replace("/", " ").replace(":", " ").split() if w]
        out: list[Candidate] = []
        for kind in KINDS:
            for c in self.chains.get(kind, []):
                hay = c.key.lower().replace("-", " ").replace("/", " ").replace(":", " ")
                if words and all(w in hay for w in words) and all(c.key != o.key for o in out):
                    out.append(c)
        return out

    def available(self, kind: str) -> list[str]:
        return [c.key for c in self.chains.get(kind, [])]

    def _cache_key(self, kind: str, messages: list[dict]) -> str:
        return hashlib.sha256(json.dumps([kind, messages], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    @staticmethod
    def _transient(e: Exception) -> bool:
        """503/429/5xx and connection wobbles deserve a jittered retry before falling back."""
        name = type(e).__name__.lower()
        text = str(e)[:300].lower()
        return any(k in name for k in ("ratelimit", "serviceunavailable", "internalserver", "apiconnection", "timeout", "apitimeout")) \
            or any(k in text for k in ("429", "500", "502", "503", "504", "overloaded", "unavailable"))

    async def _call(self, c: Candidate, messages: list[dict], params: dict):
        """One provider call with up to 2 jittered retries on transient errors before we give up on it."""
        import random
        attempt = 0
        while True:
            try:
                return await self._completion(model=c.model, messages=messages, timeout=self.timeout_s,
                                              **c.kwargs, **params)
            except Exception as e:
                if attempt >= 2 or not self._transient(e):
                    raise
                attempt += 1
                await asyncio.sleep(random.uniform(0.4, 1.2) * attempt)  # jitter: no thundering herd on a sick provider

    async def complete(self, messages: list[dict], kind: str = "fast", *, use_cache: bool = False,
                       force: str | None = None, prepend: list[Candidate] | None = None,
                       exclude: set[str] | None = None, data_class: str = PRIVATE, **params: Any) -> Result:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind}")
        messages = prepare(messages, data_class)  # item 9: redact always, cap private excerpts, SECRET raises
        if data_class != PUBLIC:
            use_cache = False  # private/unclassified text never enters the shared answer cache
        ck = self._cache_key(kind, messages) if use_cache else ""
        if use_cache and ck in self._cache:
            r = self._cache[ck]
            return Result(r.text, r.model, r.provider, cached=True, usage=r.usage)

        chain = self.chains.get(kind, [])
        if not chain and kind in ("deep", "code"):
            chain = self.chains.get("fast", [])  # a setup with only a fast chain still answers
        if prepend:  # per-user keys (in-bot key entry) go ahead of the shared chain
            chain = list(prepend) + chain
            use_cache = False
        if force:  # manual pick goes first; the normal chain stays behind it as the safety net
            picked = self.resolve(force)
            chain = picked + [c for c in chain if all(c.key != p.key for p in picked)]
            use_cache = False
        if exclude:  # e.g. an independent reviewer must not be the provider that wrote the draft
            chain = [c for c in chain if c.provider not in exclude]
            use_cache = False
        if not chain:
            if data_class != PUBLIC:
                raise PrivateUnavailable("no allowed provider configured for " + kind)
            raise AllProvidersFailed({"config": "no provider configured for " + kind})
        now = self._clock()
        live = [c for c in chain if self._cooldown_until.get(c.key, 0) <= now]
        # If everything is cooling down, try them all anyway rather than refuse.
        order = live or chain
        errors: dict[str, str] = {}
        for c in order:
            try:
                resp = await self._call(c, messages, params)
            except Exception as e:  # retries exhausted -> next provider; the owner hears only if ALL fail
                errors[c.key] = _hide_key(f"{type(e).__name__}: {str(e)[:200]}", c)
                self.failures[c.key] += 1
                self._cooldown_until[c.key] = self._clock() + self.cooldown_s
                log.warning("provider failed, falling back: %s %s", c.key, errors[c.key])
                continue
            text = (resp.choices[0].message.content or "").strip()
            if not text:
                errors[c.key] = "empty response"
                continue
            u = getattr(resp, "usage", None)
            tokens = int(getattr(u, "total_tokens", 0) or 0) if u else 0
            self.usage_calls[c.key] += 1
            self.usage_tokens[c.key] += tokens
            res = Result(text, c.model, c.provider, usage={"total_tokens": tokens})
            self.last = res
            self.fail_streak = 0
            if use_cache:
                if len(self._cache) >= self._cache_size:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[ck] = res
            self._check_quota(c.key)
            return res
        self.fail_streak += 1
        raise AllProvidersFailed(errors)

    async def complete_structured(self, messages: list[dict], response_model: type, kind: str = "fast",
                                  use_cache: bool = False, data_class: str = PRIVATE, **params: Any):
        """Standard structured-output call: Instructor on top of the same fallback chain.
        use_cache caches the parsed object by (kind, model, messages): for classifiers/planners with static prompts."""
        messages = prepare(messages, data_class)  # item 9: same door for structured calls
        ck = ""
        if use_cache:  # structured caches hold derived plans/intents keyed by the exact input, not answer text
            ck = self._cache_key(kind + ":" + response_model.__name__, messages)
            if ck in self._scache:
                return self._scache[ck]
        chain = self.chains.get(kind, [])
        if not chain:
            if data_class != PUBLIC:
                raise PrivateUnavailable("no allowed provider configured for " + kind)
            raise AllProvidersFailed({"config": "no provider configured for " + kind})
        now = self._clock()
        order = [c for c in chain if self._cooldown_until.get(c.key, 0) <= now] or chain
        client = instructor.from_litellm(self._completion, mode=instructor.Mode.JSON)
        errors: dict[str, str] = {}
        for c in order:
            try:
                out = await client.chat.completions.create(
                    model=c.model, messages=messages, response_model=response_model, max_retries=2,
                    timeout=self.timeout_s, **c.kwargs, **params)
            except Exception as e:  # provider failure or invalid output after retries -> next
                errors[c.key] = f"{type(e).__name__}: {str(e)[:200]}"
                self.failures[c.key] += 1
                self._cooldown_until[c.key] = self._clock() + self.cooldown_s
                continue
            self.usage_calls[c.key] += 1
            if use_cache:
                if len(self._scache) >= self._cache_size:
                    self._scache.pop(next(iter(self._scache)))
                self._scache[ck] = out
            return out
        raise AllProvidersFailed(errors)

    def _check_quota(self, key: str) -> None:
        limit = self.warn_at.get(key)
        if limit and self.usage_calls[key] >= limit:
            log.warning("quota warning: %s used %d calls (threshold %d)", key, self.usage_calls[key], limit)

    def stats(self) -> dict[str, Any]:
        return {"calls": dict(self.usage_calls), "tokens": dict(self.usage_tokens),
                "failures": dict(self.failures)}


async def _panel_call(router: "ModelRouter", c: Candidate, messages: list[dict], **params: Any) -> Result:
    resp = await router._completion(model=c.model, messages=messages, timeout=router.timeout_s, **c.kwargs, **params)
    text = (resp.choices[0].message.content or "").strip()
    if not text:
        raise RuntimeError("empty response")
    u = getattr(resp, "usage", None)
    tokens = int(getattr(u, "total_tokens", 0) or 0) if u else 0
    router.usage_calls[c.key] += 1
    router.usage_tokens[c.key] += tokens
    return Result(text, c.model, c.provider, usage={"total_tokens": tokens})


async def complete_panel(self: "ModelRouter", messages: list[dict], n: int = 3, kind: str = "deep", **params: Any) -> list[Result]:
    """Ask up to n DIFFERENT providers the same thing in parallel (no fallback to a repeat). Failed ones are dropped."""
    import asyncio
    chain = self.chains.get(kind) or self.chains.get("fast", [])
    now = self._clock()
    picked, seen = [], set()
    for c in [x for x in chain if self._cooldown_until.get(x.key, 0) <= now] + list(chain):
        if c.provider not in seen and c.key not in {p.key for p in picked}:
            seen.add(c.provider)
            picked.append(c)
        if len(picked) >= n:
            break
    outs = await asyncio.gather(*[_panel_call(self, c, messages, **params) for c in picked], return_exceptions=True)
    good = []
    for c, o in zip(picked, outs, strict=True):
        if isinstance(o, Exception):
            self.failures[c.key] += 1
            self._cooldown_until[c.key] = self._clock() + self.cooldown_s
            log.warning("panel provider failed: %s %s", c.key, _hide_key(type(o).__name__, c))
        else:
            good.append(o)
    return good


ModelRouter.complete_panel = complete_panel
