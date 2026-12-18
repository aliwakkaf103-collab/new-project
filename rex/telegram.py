"""Disabled Telegram preparation: command catalog, mention rules, loop evidence.

Simulation only — this module never reads a bot token, opens a network
connection, or sends anything.  ``simulate_update_decisions`` applies the
prepared response rules to a synthetic update stream and returns decision
labels (``would_respond`` / ``ignored``) with ``messages_sent`` pinned to 0:
a decision is not a send.
"""
from __future__ import annotations

from typing import Any

MAX_SIMULATED_UPDATES = 50
MAX_UPDATE_TEXT_CHARACTERS = 500
MAX_UPDATE_ID_LENGTH = 100

UPDATE_DECISION_REASONS = (
    "loop_guard_self_authored",
    "duplicate_message",
    "chat_not_consented",
    "no_directed_mention",
)


class TelegramPreparationError(ValueError):
    pass


def _command(
    name: str, description: str, *, scope: str, planned_behavior: str,
    consent_effect: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "command": f"/{name}",
        "name": name,
        "description": description,
        "scope": scope,
        "planned_behavior": planned_behavior,
        "status": "prepared_not_wired",
        "requires_live_bot": True,
        "network_enabled": False,
        "sending": False,
        "live": False,
    }
    if consent_effect is not None:
        entry["consent_effect"] = consent_effect
    return entry


def telegram_command_catalog() -> dict[str, Any]:
    """Prepared bot command catalog; nothing is wired, looked up, or sent."""
    return {
        "provider": "telegram",
        "mode": "command_catalog_preparation",
        "command_prefix": "/",
        "group_addressing": "commands in groups must be addressed /command@botname",
        "commands": [
            _command(
                "start",
                "Register intent to interact in this chat (preparation only).",
                scope="private_and_group",
                planned_behavior="local confirmation text; no message is sent",
                consent_effect="records intent for the per-chat consent flow (not stored)",
            ),
            _command(
                "stop",
                "Revoke per-chat intent (preparation only).",
                scope="private_and_group",
                planned_behavior="local confirmation text; no message is sent",
                consent_effect="revokes intent for the per-chat consent flow (not stored)",
            ),
            _command(
                "help",
                "List this catalog and its limits.",
                scope="private_and_group",
                planned_behavior="local static text from this manifest; no message is sent",
            ),
            _command(
                "status",
                "Show the disabled channel status manifest.",
                scope="private_and_group",
                planned_behavior="local readiness fields; no message is sent",
            ),
        ],
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "credential_lookup": False,
        "sending": False,
        "messages_sent": 0,
        "activation_blockers": [
            "owner explicit activation approval before any wiring",
            "bot token lookup stays disabled until activation approval",
            "per-chat consent flow proven before any response or send",
        ],
        "non_actions": [
            "No command handler is wired to a real bot.",
            "No bot token is read, stored, logged, or sent to a browser.",
            "No network request or message send is performed.",
        ],
    }


def telegram_mention_rules() -> dict[str, Any]:
    """Directed-mention rules for groups; ambient chatter is always ignored."""
    return {
        "provider": "telegram",
        "mode": "mention_rules_preparation",
        "group_policy": "directed_mention_only",
        "respond_when": [
            "explicit @bot mention in the message",
            "direct reply to one of the bot's messages",
            "command addressed as /command@botname",
        ],
        "ignore_when": [
            "ambient group message without a directed mention",
            "reply to another member's message",
            "forwarded content without a directed mention",
            "message authored by the bot itself (loop guard)",
            "previously handled (chat, message) pair (duplicate guard)",
        ],
        "private_chat_policy": "per-chat consent required before any response",
        "consent_required": True,
        "enabled": False,
        "live": False,
        "network_enabled": False,
        "sending": False,
        "messages_sent": 0,
        "non_actions": [
            "No rule is enforced by a live bot; these are prepared policies.",
            "No message is read from or sent to Telegram.",
        ],
    }


def _validate_update(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise TelegramPreparationError("each update must be an object")
    required = {
        "update_id", "chat_id", "message_id", "chat_type", "sender_id",
        "text", "consented", "mentions_bot", "reply_to_bot",
        "command_addressed_to_bot",
    }
    unknown = set(item) - required
    if unknown:
        raise TelegramPreparationError(f"unknown update fields: {sorted(unknown)}")
    missing = required - set(item)
    if missing:
        raise TelegramPreparationError(f"missing update fields: {sorted(missing)}")
    update_id = item["update_id"]
    if isinstance(update_id, bool) or not isinstance(update_id, int):
        raise TelegramPreparationError("update_id must be an integer")
    for key in ("chat_id", "message_id", "sender_id"):
        value = item[key]
        if not isinstance(value, str) or not value or len(value) > MAX_UPDATE_ID_LENGTH:
            raise TelegramPreparationError(f"{key} must be a non-empty short string")
    if item["chat_type"] not in ("group", "private"):
        raise TelegramPreparationError("chat_type must be group or private")
    text = item["text"]
    if not isinstance(text, str) or len(text) > MAX_UPDATE_TEXT_CHARACTERS:
        raise TelegramPreparationError("text must be a bounded string")
    for key in ("consented", "mentions_bot", "reply_to_bot", "command_addressed_to_bot"):
        if not isinstance(item[key], bool):
            raise TelegramPreparationError(f"{key} must be a boolean")
    return item


def simulate_update_decisions(
    updates: list[Any], *, bot_user_id: str = "synthetic-bot",
) -> dict[str, Any]:
    """Apply prepared Telegram response rules to a synthetic update stream.

    Rule order per update: loop guard (self-authored), duplicate guard on the
    (chat, message) pair, per-chat consent, then the directed-mention gate for
    group chats.  Every outcome is a local decision label — ``messages_sent``
    is always 0 and no network is involved.
    """
    if not isinstance(bot_user_id, str) or not bot_user_id.strip():
        raise TelegramPreparationError("bot_user_id must be a non-empty string")
    if not isinstance(updates, list):
        raise TelegramPreparationError("updates must be a list")
    if len(updates) > MAX_SIMULATED_UPDATES:
        raise TelegramPreparationError(
            f"at most {MAX_SIMULATED_UPDATES} updates per simulation"
        )

    decisions: list[dict[str, Any]] = []
    handled: set[tuple[str, str]] = set()
    by_reason = {reason: 0 for reason in UPDATE_DECISION_REASONS}
    would_respond = 0

    for raw in updates:
        item = _validate_update(raw)
        key = (item["chat_id"], item["message_id"])
        if item["sender_id"] == bot_user_id:
            action, reason = "ignored", "loop_guard_self_authored"
        elif key in handled:
            action, reason = "ignored", "duplicate_message"
        elif item["consented"] is not True:
            action, reason = "ignored", "chat_not_consented"
        elif item["chat_type"] == "group" and not (
            item["mentions_bot"] or item["reply_to_bot"]
            or item["command_addressed_to_bot"]
        ):
            action, reason = "ignored", "no_directed_mention"
        else:
            action, reason = "would_respond", None
            handled.add(key)

        if action == "ignored":
            by_reason[reason] += 1
        else:
            would_respond += 1
        decisions.append(
            {
                "update_id": item["update_id"],
                "chat_id": item["chat_id"],
                "message_id": item["message_id"],
                "chat_type": item["chat_type"],
                "action": action,
                "reason": reason,
            }
        )

    return {
        "mode": "update_decision_simulation",
        "bot_user_id": bot_user_id,
        "decisions": decisions,
        "counts": {
            "total": len(decisions),
            "would_respond": would_respond,
            "ignored": len(decisions) - would_respond,
            "by_reason": by_reason,
        },
        "duplicate_ignored": by_reason["duplicate_message"],
        "loop_ignored": by_reason["loop_guard_self_authored"],
        "messages_sent": 0,
        "sending": False,
        "network_enabled": False,
        "credential_lookup": False,
        "external_delivery": False,
        "live": False,
        "note": (
            "would_respond is a local decision label under the prepared rules; "
            "nothing is sent and no network is used."
        ),
    }


__all__ = [
    "MAX_SIMULATED_UPDATES",
    "MAX_UPDATE_TEXT_CHARACTERS",
    "TelegramPreparationError",
    "UPDATE_DECISION_REASONS",
    "simulate_update_decisions",
    "telegram_command_catalog",
    "telegram_mention_rules",
]
