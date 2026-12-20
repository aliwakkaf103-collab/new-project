import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rex import cloudflare_fallback as cf  # noqa: E402


def _req(**kw):
    base = dict(model="@cf/google/gemma-4-26b-a4b-it", system="s",
                user="مرحبا", opt_in=True, direct_stateless=True)
    base.update(kw)
    return cf.build_request(**base)


def test_disabled_by_default():
    try:
        _req()
        assert False
    except cf.FallbackDisabled:
        pass


def test_gates_when_enabled():
    cf.ENABLED = True
    try:
        assert _req(max_tokens=9999)["max_tokens"] == 400
        for kw in (dict(model="@cf/other"), dict(opt_in=False),
                   dict(gateway_logging=True), dict(storage=True),
                   dict(direct_stateless=False), dict(neurons_used=10000)):
            try:
                _req(**kw)
                assert False, kw
            except cf.FallbackRefused:
                pass
    finally:
        cf.ENABLED = False


def test_parse_honest():
    ok = cf.parse_response({"choices": [{"message": {"content": "أهلا"}}],
                            "neurons": 24.5})
    assert ok == {"live": True, "text": "أهلا", "neurons": 24.5}
    assert cf.parse_response({"status": 429})["live"] is False
    assert cf.parse_response({})["text"] is None
    assert cf.parse_response(None)["live"] is False
