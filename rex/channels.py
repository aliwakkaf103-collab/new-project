"""Disabled channel preparation for Rex V1.

Telegram is a policy placeholder only.  This module does not read bot tokens,
create authorization URLs, open network connections, or implement delivery.
Activation requires a separate explicit user approval and a later tested batch.
"""
from __future__ import annotations

from typing import Any

# This is an environment variable name, not credential material.
TELEGRAM_BOT_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"  # nosec B105


def telegram_readiness() -> dict[str, Any]:
    """Return the disabled Telegram preparation state without reading secrets."""
    return {
        "provider": "telegram",
        "mode": "preparation_only",
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "external_delivery": False,
        "real_account_connections": False,
        "credential_lookup": False,
        "bot_token_env": TELEGRAM_BOT_TOKEN_ENV,
        "planned_capabilities": ["status", "read_only_updates"],
        "blocked_capabilities": [
            "send_message",
            "send_media",
            "delete_message",
            "publish",
            "account_link",
        ],
        "non_actions": [
            "Telegram is disabled until explicit activation approval.",
            "No bot token is read, stored, logged, or sent to a browser.",
            "No network request or external message delivery is performed.",
        ],
    }


def channels_catalog() -> list[dict[str, Any]]:
    """List currently prepared channels; none are active."""
    return [telegram_readiness()]


__all__ = ["TELEGRAM_BOT_TOKEN_ENV", "channels_catalog", "telegram_readiness"]
