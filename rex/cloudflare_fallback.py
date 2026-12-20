"""Disabled-by-default Cloudflare Workers AI fallback adapter (Phase: prep).

No signup, key, network, or live wiring here: transport is an injected seam
and credentials never enter this module. Privacy gate from catalog report:
direct stateless inference only — no AI Gateway logging, no storage/batch.
"""
from __future__ import annotations

ENABLED = False
ALLOWLIST = frozenset({"@cf/google/gemma-4-26b-a4b-it"})
DAILY_NEURON_BUDGET = 10_000
MAX_OUTPUT_TOKENS = 400


class FallbackDisabled(RuntimeError):
    pass


class FallbackRefused(ValueError):
    pass


def build_request(*, model, system, user, opt_in, direct_stateless,
                  gateway_logging=False, storage=False, neurons_used=0,
                  max_tokens=MAX_OUTPUT_TOKENS):
    if not ENABLED:
        raise FallbackDisabled("cloudflare_fallback_disabled")
    if model not in ALLOWLIST:
        raise FallbackRefused("model_not_allowlisted")
    if not opt_in:
        raise FallbackRefused("private_opt_in_required")
    if not direct_stateless or gateway_logging or storage:
        raise FallbackRefused("privacy_wiring_refused")
    if neurons_used >= DAILY_NEURON_BUDGET:
        raise FallbackRefused("neuron_budget_exhausted")
    if not isinstance(user, str) or not user.strip():
        raise FallbackRefused("empty_user_message")
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max(1, min(int(max_tokens), MAX_OUTPUT_TOKENS)),
        "stream": False,
    }


def parse_response(payload):
    """Return honest result; malformed/429 shapes never fabricate text."""
    if not isinstance(payload, dict):
        return {"live": False, "text": None, "error": "bad_response"}
    if payload.get("status") == 429:
        return {"live": False, "text": None, "error": "rate_limited",
                "retry_after": payload.get("retry_after")}
    try:
        text = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"live": False, "text": None, "error": "bad_response"}
    if not isinstance(text, str) or not text.strip():
        return {"live": False, "text": None, "error": "empty_response"}
    neurons = payload.get("neurons")
    return {"live": True, "text": text,
            "neurons": neurons if isinstance(neurons, (int, float)) else None}
