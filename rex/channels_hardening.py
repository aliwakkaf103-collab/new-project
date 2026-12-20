"""Channels-disabled hardening seams for Rex V1 (review-only batch).

Telegram and Google stay disabled and unwired. This module is not imported
by the app, catalog, or tools; it reads no environment, credentials, or
network, and every activation attempt refuses unconditionally. Wiring it
in, or any live linking, needs a separate reviewed batch plus explicit
owner approval.
"""
from __future__ import annotations

TELEGRAM_ENABLED = False
GOOGLE_ENABLED = False
CHANNELS_LIVE = False

_PROVIDERS = ("telegram", "google")
_FALSE_KEYS = (
    "enabled",
    "live",
    "network_enabled",
    "external_delivery",
    "real_account_connections",
    "credential_lookup",
    "oauth_enabled",
    "sending",
)
# Legacy credential variable names whose mere presence must block a Rex
# start rather than silently arming legacy live-capable code. Names only;
# values are never read or echoed.
_LEGACY_CREDENTIAL_ENV = (
    "TELEGRAM_BOT_TOKEN",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_REFRESH_TOKEN",
    "GMAIL_REFRESH_TOKEN",
)
_FORBIDDEN_SOURCE_MARKERS = {
    "api.telegram.org": "telegram_live_endpoint",
    "accounts.google.com": "google_oauth_endpoint",
    "oauth2.googleapis.com": "google_oauth_endpoint",
    "app.main:get_app": "legacy_entrypoint",
    "bots.telegram_bot": "legacy_telegram_bot",
    "app.gcal": "legacy_google_oauth",
    "aiogram": "legacy_telegram_library",
}


class ChannelsDisabledError(RuntimeError):
    pass


def channel_readiness(provider: str) -> dict:
    """Disabled readiness payload; publishes no credential variable name."""
    if provider not in _PROVIDERS:
        raise ValueError("unknown_provider")
    payload = {"provider": provider, "mode": "preparation_only"}
    payload.update({key: False for key in _FALSE_KEYS})
    payload["activation_blockers"] = [
        "owner explicit activation approval",
        "separate reviewed wiring batch",
        "consent flow proven before any send or link",
    ]
    return payload


def assert_channels_disabled(payload: dict) -> None:
    """Fail closed if a readiness payload claims anything live or leaks
    a credential variable name."""
    for key in _FALSE_KEYS:
        if payload.get(key) is not False:
            raise ChannelsDisabledError(f"channel_flag_not_false:{key}")
    for name in _LEGACY_CREDENTIAL_ENV:
        if name in str(payload):
            raise ChannelsDisabledError("credential_env_name_published")


def refuse_activation(provider: str, *_args, **_kwargs):
    """No flag, consent record, or approval card activates a channel here."""
    if provider not in _PROVIDERS:
        raise ValueError("unknown_provider")
    raise ChannelsDisabledError(f"{provider}_disabled")


def legacy_env_blockers(env_names) -> list[str]:
    """Given variable *names* present (never values), list legacy channel
    credentials that must block starting Rex until removed."""
    present = set(env_names or ())
    return [name for name in _LEGACY_CREDENTIAL_ENV if name in present]


def scan_source_for_live_channels(source: str) -> list[str]:
    """Static guard: flag live-endpoint / legacy-entrypoint markers in a
    source or deploy-descriptor text. Returns finding codes only."""
    text = source or ""
    return sorted(
        {code for marker, code in _FORBIDDEN_SOURCE_MARKERS.items() if marker in text}
    )
