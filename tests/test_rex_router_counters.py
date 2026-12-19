"""Offline tests for counts-only router observability (no content/secrets)."""
import json

from rex.model_brain import PrivacyClass, RexModelBrain


def _ok(text="تمام"):
    return 200, {}, {"choices": [{"message": {"content": text}}]}


def _brain(transport):
    return RexModelBrain(transport=transport, credential="synthetic",
                         retention_confirmed=True)


def test_success_counted_per_model_without_content():
    brain = _brain(lambda *a: _ok("سرّي لا يُحفظ"))
    resp = brain.chat("نص خاص", PrivacyClass.PUBLIC)
    assert resp.live
    snap = brain.router_snapshot()
    slot = snap["models"]["groq/openai/gpt-oss-120b"]
    assert slot["requests"] == 1 and slot["successes"] == 1
    assert slot["errors"] == {} and slot["latency_count"] == 1
    assert slot["latency_avg_seconds"] is not None
    assert snap["recent_errors"] == [] and snap["cooldown_blocks"] == 0
    dumped = json.dumps(snap, ensure_ascii=False)
    assert "سرّي" not in dumped and "نص خاص" not in dumped
    assert "synthetic" not in dumped


def test_429_counted_and_cooldown_block_counted_without_new_request():
    calls = []

    def transport(*a):
        calls.append(1)
        return 429, {"Retry-After": "120"}, {}

    brain = _brain(transport)
    assert brain.chat("مرحبا", PrivacyClass.PUBLIC).degradation_reason \
        == "rate_limited_429"
    assert brain.chat("مرحبا", PrivacyClass.PUBLIC).degradation_reason \
        == "rate_limited"
    assert len(calls) == 1  # cooldown: no retry, no bypass
    snap = brain.router_snapshot()
    slot = snap["models"]["groq/openai/gpt-oss-120b"]
    assert slot["requests"] == 1 and slot["rate_limited_429"] == 1
    assert slot["errors"] == {"rate_limited_429": 1}
    assert 0 < slot["cooldown_remaining_seconds"] <= 120
    assert snap["cooldown_blocks"] == 1
    assert snap["recent_errors"][0]["reason"] == "rate_limited_429"


def test_fallback_errors_and_recent_ring_bounded():
    def transport(endpoint, headers, payload, timeout):
        if payload["model"] == "openai/gpt-oss-120b":
            return 500, {}, {}
        return _ok()

    brain = _brain(transport)
    assert brain.chat("مرحبا", PrivacyClass.PUBLIC).live
    snap = brain.router_snapshot()
    primary = snap["models"]["groq/openai/gpt-oss-120b"]
    fallback = snap["models"]["groq/qwen/qwen3.8-27b"]
    assert primary["errors"] == {"http_500": 1}
    assert fallback["successes"] == 1
    for i in range(15):
        brain.counters.record_attempt("groq", "m", 0.01, f"http_{500+i}")
    assert len(brain.router_snapshot()["recent_errors"]) == 10


def test_no_credential_records_no_request():
    brain = RexModelBrain()
    assert not brain.chat("مرحبا").live
    assert brain.router_snapshot()["models"] == {}


def test_snapshot_is_detached_copy():
    brain = _brain(lambda *a: (500, {}, {}))
    brain.chat("مرحبا", PrivacyClass.PUBLIC)
    snap = brain.router_snapshot()
    snap["recent_errors"][0]["reason"] = "tampered"
    snap["models"]["groq/openai/gpt-oss-120b"]["errors"]["x"] = 9
    fresh = brain.router_snapshot()
    assert fresh["recent_errors"][0]["reason"] != "tampered"
    assert "x" not in fresh["models"]["groq/openai/gpt-oss-120b"]["errors"]


def test_arbitrary_error_and_labels_never_stored_or_unbounded():
    # A malformed transport status must not leak body/credential text
    # into the snapshot via f"http_{status}".
    brain = _brain(lambda *a: ("500 Bearer SECRET body", {}, {}))
    brain.chat("مرحبا", PrivacyClass.PUBLIC)
    dumped = json.dumps(brain.router_snapshot())
    assert "SECRET" not in dumped and "Bearer" not in dumped
    slot = brain.router_snapshot()["models"]["groq/openai/gpt-oss-120b"]
    assert slot["errors"] == {"unknown_error": 1}
    # Distinct junk reasons/labels stay bounded.
    for i in range(200):
        brain.counters.record_attempt(f"prov {i} SECRET", f"m {i}",
                                      float("inf"), f"junk_{i}")
    snap = brain.router_snapshot()
    assert "SECRET" not in json.dumps(snap)
    assert len(snap["models"]) <= 17  # MAX_MODELS + overflow slot
    total_errors = sum(len(s["errors"]) for s in snap["models"].values())
    assert total_errors <= 3
    for s in snap["models"].values():
        assert s["latency_total_seconds"] == s["latency_total_seconds"]  # no NaN
        assert s["latency_max_seconds"] != float("inf")


def test_unacceptable_content_never_counts_as_success():
    # Regression: HTTP 200 with content Rex cannot accept (non-string or
    # empty) must be malformed, never a success.
    for bad in (["x"], {"x": 1}, "", "   ", None, 42):
        brain = _brain(lambda *a, b=bad: _ok(b))
        resp = brain.chat("مرحبا", PrivacyClass.PUBLIC)
        assert not resp.live
        snap = brain.router_snapshot()
        for slot in snap["models"].values():
            assert slot["successes"] == 0
            assert slot["errors"].get("malformed_response", 0) >= 1


def test_429_cooldown_pinned_before_counter_visible():
    # Regression: when the 429 is counted, cooldown must already be set.
    seen = {}
    brain = _brain(lambda *a: (429, {"Retry-After": "60"}, {}))
    orig = brain.counters.record_attempt
    def spy(provider, model, latency, reason):
        seen["cooldown_at_record"] = brain._rate_limited_until.get(provider, 0)
        return orig(provider, model, latency, reason)
    brain.counters.record_attempt = spy
    brain.chat("مرحبا", PrivacyClass.PUBLIC)
    assert seen["cooldown_at_record"] > 0
    slot = brain.router_snapshot()["models"]["groq/openai/gpt-oss-120b"]
    assert slot["rate_limited_429"] == 1
    assert slot["cooldown_remaining_seconds"] > 0
