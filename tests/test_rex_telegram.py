from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.channels import TELEGRAM_BOT_TOKEN_ENV, telegram_readiness
from rex.telegram import (
    MAX_SIMULATED_UPDATES,
    TelegramPreparationError,
    simulate_update_decisions,
    telegram_command_catalog,
    telegram_mention_rules,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def _update(**overrides):
    base = {
        "update_id": 1,
        "chat_id": "chat-1",
        "message_id": "msg-1",
        "chat_type": "group",
        "sender_id": "user-1",
        "text": "مرحبا",
        "consented": True,
        "mentions_bot": False,
        "reply_to_bot": False,
        "command_addressed_to_bot": False,
    }
    base.update(overrides)
    return base


def test_telegram_command_catalog_is_prepared_and_never_sends():
    catalog = telegram_command_catalog()
    assert catalog["mode"] == "command_catalog_preparation"
    assert catalog["enabled"] is False and catalog["activation_approved"] is False
    assert catalog["live"] is False and catalog["network_enabled"] is False
    assert catalog["credential_lookup"] is False
    assert catalog["sending"] is False and catalog["messages_sent"] == 0

    names = {item["name"] for item in catalog["commands"]}
    assert names == {"start", "stop", "help", "status"}
    for command in catalog["commands"]:
        assert command["command"].startswith("/")
        assert command["status"] == "prepared_not_wired"
        assert command["requires_live_bot"] is True
        assert command["network_enabled"] is False
        assert command["sending"] is False and command["live"] is False
        assert "no message is sent" in command["planned_behavior"]
    start = next(item for item in catalog["commands"] if item["name"] == "start")
    stop = next(item for item in catalog["commands"] if item["name"] == "stop")
    assert "consent" in start["consent_effect"]
    assert "revokes" in stop["consent_effect"]

    blockers = catalog["activation_blockers"]
    assert any("activation approval" in item for item in blockers)
    assert any("token lookup stays disabled" in item for item in blockers)
    assert any("consent flow" in item for item in blockers)
    assert catalog["group_addressing"].startswith("commands in groups")


def test_telegram_mention_rules_gate_groups_and_require_consent():
    rules = telegram_mention_rules()
    assert rules["mode"] == "mention_rules_preparation"
    assert rules["group_policy"] == "directed_mention_only"
    assert rules["private_chat_policy"] == "per-chat consent required before any response"
    assert rules["consent_required"] is True
    respond = " ".join(rules["respond_when"])
    assert "@bot mention" in respond
    assert "reply to one of the bot's messages" in respond
    assert "/command@botname" in respond
    ignore = " ".join(rules["ignore_when"])
    assert "ambient group message" in ignore
    assert "bot itself (loop guard)" in ignore
    assert "duplicate guard" in ignore
    assert rules["enabled"] is False and rules["live"] is False
    assert rules["sending"] is False and rules["messages_sent"] == 0


def test_simulate_update_decisions_prevents_loops_and_duplicates():
    stream = [
        _update(mentions_bot=True),  # consented group mention -> would_respond
        _update(update_id=2, message_id="msg-1"),  # same (chat, msg) -> duplicate
        _update(update_id=3, message_id="msg-2", sender_id="synthetic-bot"),
        _update(update_id=4, message_id="msg-3"),  # ambient, no mention
        _update(
            update_id=5, message_id="msg-4", chat_type="private",
            consented=False,
        ),
        _update(
            update_id=6, message_id="msg-5", chat_type="private",
            consented=True,
        ),
        _update(update_id=7, message_id="msg-6", reply_to_bot=True),
        _update(update_id=8, message_id="msg-7", command_addressed_to_bot=True),
        _update(update_id=9, message_id="msg-8", mentions_bot=True),
    ]
    result = simulate_update_decisions(stream)
    actions = [item["action"] for item in result["decisions"]]
    reasons = [item["reason"] for item in result["decisions"]]
    assert actions == [
        "would_respond", "ignored", "ignored", "ignored", "ignored",
        "would_respond", "would_respond", "would_respond", "would_respond",
    ]
    assert reasons[1] == "duplicate_message"
    assert reasons[2] == "loop_guard_self_authored"
    assert reasons[3] == "no_directed_mention"
    assert reasons[4] == "chat_not_consented"

    counts = result["counts"]
    assert counts["total"] == 9
    assert counts["would_respond"] == 5
    assert counts["ignored"] == 4
    assert result["duplicate_ignored"] == 1
    assert result["loop_ignored"] == 1
    assert result["messages_sent"] == 0
    assert result["sending"] is False
    assert result["network_enabled"] is False
    assert result["credential_lookup"] is False
    assert result["external_delivery"] is False
    assert result["live"] is False

    # Deterministic: the same stream yields the same decisions, still zero sends.
    assert simulate_update_decisions(stream) == result


def test_update_simulation_fails_closed_on_bad_input():
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(consented="yes")])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(update_id=True)])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(chat_type="channel")])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(extra_field=1)])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(text="x" * 501)])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([_update(chat_id="")])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions(["not-an-object"])
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions(
            [_update(update_id=index) for index in range(MAX_SIMULATED_UPDATES + 1)]
        )
    with pytest.raises(TelegramPreparationError):
        simulate_update_decisions([], bot_user_id=" ")
    # An empty stream is valid and still sends nothing.
    empty = simulate_update_decisions([])
    assert empty["counts"]["total"] == 0 and empty["messages_sent"] == 0


def test_telegram_readiness_gains_consent_and_deepened_blockers():
    readiness = telegram_readiness()
    # Existing disabled-boundary assertions stay true.
    assert readiness["enabled"] is False and readiness["activation_approved"] is False
    assert readiness["live"] is False and readiness["network_enabled"] is False
    assert readiness["credential_lookup"] is False
    assert "send_message" in readiness["blocked_capabilities"]

    consent = readiness["consent_policy"]
    assert consent["required"] is True
    assert consent["granted"] is False
    assert consent["status"] == "not_requested"
    assert consent["stored"] is False and consent["revocable"] is True
    assert consent["scope"] == "per_chat_opt_in_before_any_response_or_send"

    blockers = readiness["activation_blockers"]
    assert any("owner explicit activation approval" == item for item in blockers)
    assert any("CHAN-Z02" in item for item in blockers)
    assert any("token lookup stays disabled" in item for item in blockers)
    assert any("per-chat consent flow" in item for item in blockers)
    assert any("loop prevention evidence" in item for item in blockers)

    assert readiness["command_catalog"]["sending"] is False
    assert readiness["mention_rules"]["enabled"] is False
    assert any("decision labels only" in item for item in readiness["non_actions"])


def test_telegram_deepened_api_is_authenticated_and_never_sends(monkeypatch):
    monkeypatch.setenv(TELEGRAM_BOT_TOKEN_ENV, "synthetic-not-a-real-token")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/channels/telegram/commands",
            "/api/channels/telegram/mentions",
        ):
            assert client.get(path).status_code == 401
        assert (
            client.post("/api/channels/telegram/simulate-updates", json={}).status_code
            == 401
        )

        signup = client.post(
            "/api/auth/signup",
            json={"name": "telegram-preparation", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        commands = client.get("/api/channels/telegram/commands")
        assert commands.status_code == 200
        commands_body = commands.json()
        assert commands_body["sending"] is False
        assert commands_body["messages_sent"] == 0
        assert commands_body["credential_lookup"] is False
        assert "synthetic-not-a-real-token" not in commands.text

        mentions = client.get("/api/channels/telegram/mentions")
        assert mentions.status_code == 200
        assert mentions.json()["group_policy"] == "directed_mention_only"
        assert mentions.json()["messages_sent"] == 0

        simulated = client.post(
            "/api/channels/telegram/simulate-updates",
            headers=headers,
            json={
                "updates": [
                    {
                        "update_id": 1, "chat_id": "c1", "message_id": "m1",
                        "chat_type": "group", "sender_id": "u1", "text": "hi",
                        "consented": True, "mentions_bot": True,
                    },
                    {
                        "update_id": 2, "chat_id": "c1", "message_id": "m1",
                        "chat_type": "group", "sender_id": "u1", "text": "hi",
                        "consented": True, "mentions_bot": True,
                    },
                ],
            },
        )
        assert simulated.status_code == 200
        body = simulated.json()
        assert body["counts"]["would_respond"] == 1
        assert body["counts"]["by_reason"]["duplicate_message"] == 1
        assert body["messages_sent"] == 0
        assert body["live"] is False
        assert "synthetic-not-a-real-token" not in simulated.text

        # Missing CSRF, unknown fields, and bad enum values fail closed.
        assert (
            client.post(
                "/api/channels/telegram/simulate-updates",
                json={"updates": []},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/channels/telegram/simulate-updates",
                headers=headers,
                json={"updates": [{"update_id": 1, "extra": True}]},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/channels/telegram/simulate-updates",
                headers=headers,
                json={
                    "updates": [
                        {
                            "update_id": 1, "chat_id": "c", "message_id": "m",
                            "chat_type": "channel", "sender_id": "u", "text": "x",
                            "consented": True,
                        },
                    ],
                },
            ).status_code
            == 422
        )
        # There is deliberately no send route.
        assert (
            client.post("/api/channels/telegram/send", headers=headers, json={}).status_code
            in {404, 405}
        )
