import pytest

from rex.channels_hardening import (
    ChannelsDisabledError,
    assert_channels_disabled,
    channel_readiness,
    legacy_env_blockers,
    refuse_activation,
    scan_source_for_live_channels,
)


def test_readiness_disabled_and_no_credential_name():
    for provider in ("telegram", "google"):
        payload = channel_readiness(provider)
        assert_channels_disabled(payload)
        assert "TOKEN" not in str(payload)
        assert "SECRET" not in str(payload)


def test_unknown_provider_fails_closed():
    with pytest.raises(ValueError):
        channel_readiness("whatsapp")


def test_assert_rejects_live_flag():
    payload = channel_readiness("telegram")
    payload["live"] = True
    with pytest.raises(ChannelsDisabledError):
        assert_channels_disabled(payload)


def test_assert_rejects_published_credential_name():
    payload = channel_readiness("google")
    payload["bot_token_env"] = "TELEGRAM_BOT_TOKEN"
    with pytest.raises(ChannelsDisabledError):
        assert_channels_disabled(payload)


def test_activation_always_refused():
    for provider in ("telegram", "google"):
        with pytest.raises(ChannelsDisabledError):
            refuse_activation(provider, approved=True, consent=True)


def test_legacy_env_presence_blocks_by_name_only():
    assert legacy_env_blockers(["REX_HOST", "TELEGRAM_BOT_TOKEN"]) == [
        "TELEGRAM_BOT_TOKEN"
    ]
    assert legacy_env_blockers(["REX_HOST"]) == []
    assert legacy_env_blockers([]) == []


def test_source_scan_flags_legacy_and_live_markers():
    assert scan_source_for_live_channels('CMD uvicorn app.main:get_app') == [
        "legacy_entrypoint"
    ]
    assert "telegram_live_endpoint" in scan_source_for_live_channels(
        "https://api.telegram.org/bot"
    )
    assert scan_source_for_live_channels("rex.app:get_app") == []
