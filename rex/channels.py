"""Disabled channel preparation for Rex V1.

Telegram is a policy placeholder only. WhatsApp was removed from the Rex scope by owner decision (2026-12-18) and has no preparation surface.  This module does not
read bot tokens or business credentials, create authorization URLs, open
network connections, or implement delivery.  Activation requires a separate
explicit owner approval and a later tested batch.
"""
from __future__ import annotations

from typing import Any

from .telegram import telegram_command_catalog, telegram_mention_rules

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
        "consent_policy": {
            "required": True,
            "granted": False,
            "status": "not_requested",
            "scope": "per_chat_opt_in_before_any_response_or_send",
            "revocable": True,
            "stored": False,
            "note": (
                "No consent record exists; the update simulation fails closed "
                "without an explicit consented flag, and no response or send "
                "may happen before a real per-chat consent flow exists."
            ),
        },
        "command_catalog": telegram_command_catalog(),
        "mention_rules": telegram_mention_rules(),
        "activation_blockers": [
            "owner explicit activation approval",
            "official bot registration with test-bot evidence before any tester live level",
            "identity and group isolation proven before production live (CHAN-Z02)",
            "bot token lookup stays disabled until activation approval",
            "per-chat consent flow proven before any response or send",
            "directed-mention, duplicate, and loop prevention evidence recorded before group use",
        ],
        "non_actions": [
            "Telegram is disabled until explicit activation approval.",
            "No bot token is read, stored, logged, or sent to a browser.",
            "No network request or external message delivery is performed.",
            "Update simulations produce decision labels only; no message is sent.",
        ],
    }


def channels_catalog() -> list[dict[str, Any]]:
    """List currently prepared channels; none are active."""
    return [telegram_readiness()]


__all__ = [
    "TELEGRAM_BOT_TOKEN_ENV",
    "channels_catalog",
    "telegram_command_catalog",
    "telegram_mention_rules",
    "telegram_readiness",
]
