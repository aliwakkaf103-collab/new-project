import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.telegram import TelegramPreparationError
from rex.telegram_durable import (
    TELEGRAM_CONSENT_DDL,
    TELEGRAM_CONSENT_STATES,
    TELEGRAM_DEDUP_DDL,
    telegram_consent_design,
    telegram_consent_evidence,
    telegram_consent_row,
    telegram_duplicate_guard,
    telegram_stop_propagation,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_consent_store_design_is_owner_bound_and_not_applied():
    design = telegram_consent_design()
    assert design["mode"] == "consent_store_design"
    assert design["states"] == list(TELEGRAM_CONSENT_STATES)
    assert design["consent_ddl"] == list(TELEGRAM_CONSENT_DDL)
    assert design["dedup_ddl"] == list(TELEGRAM_DEDUP_DDL)
    ddl_text = " ".join(design["consent_ddl"]) + " " + " ".join(design["dedup_ddl"])
    assert "PRIMARY KEY (chat_id, owner_user_id)" in ddl_text
    assert "PRIMARY KEY (update_id, owner_user_id)" in ddl_text
    assert "one consent row per owner per chat" in design["owner_binding"]
    assert "ON CONFLICT DO NOTHING" in design["duplicate_guard_design"]
    assert design["opt_in"]["source_command"] == "/start"
    assert design["opt_in"]["target_state"] == "opted_in"
    assert design["opt_out"]["source_command"] == "/stop"
    assert design["opt_out"]["target_state"] == "opted_out"
    assert design["designed_not_applied"] is True
    assert design["durable_records_written"] == 0
    assert design["enabled"] is False
    assert design["token_read"] is False
    assert design["network_enabled"] is False
    assert design["sending"] is False
    assert design["messages_sent"] == 0
    assert design["live"] is False
    blockers = " ".join(design["activation_blockers"])
    assert "owner explicit approval" in blockers
    assert "bot token provisioning" in blockers
    assert "no sending" in blockers
    assert any("No DDL executes" in item for item in design["non_actions"])
    assert any("No bot token is read" in item for item in design["non_actions"])


def test_consent_row_validates_owner_binding_and_state():
    row = telegram_consent_row(
        "synthetic-chat", "owner-1", "opted_in", now=NOW,
    )
    assert row == {
        "chat_id": "synthetic-chat",
        "owner_user_id": "owner-1",
        "state": "opted_in",
        "updated_at": NOW,
        "designed_not_applied": True,
    }
    # Every state on the allowlist is storable by design.
    for state in TELEGRAM_CONSENT_STATES:
        assert (
            telegram_consent_row("synthetic-chat", "owner-1", state, now=NOW)["state"]
            == state
        )

    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic-chat", "owner-1", "unsubscribed", now=NOW)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("", "owner-1", "opted_in", now=NOW)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic-chat", "  ", "opted_in", now=NOW)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic-chat", "owner-1", "opted_in", now=True)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic-chat", "owner-1", "opted_in", now="now")
    # Padded and control-character ids are invalid identifiers, not variants.
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row(" synthetic-chat", "owner-1", "opted_in", now=NOW)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic-chat", "owner-1 ", "opted_in", now=NOW)
    with pytest.raises(TelegramPreparationError):
        telegram_consent_row("synthetic\u0001chat", "owner-1", "opted_in", now=NOW)
    # C1 controls, internal whitespace, and invisible/format characters are
    # confusable id variants, never distinct consent rows.
    for bad_id in (
        "synthetic\u0085chat",   # C1 control (NEL)
        "synthetic\u009bchat",   # C1 control (CSI)
        "synthetic chat",        # internal space
        "synthetic\u00a0chat",   # NBSP
        "synthetic\u200bchat",   # zero-width space
        "synthetic\u202echat",   # bidi override
        "synthetic\u2060chat",   # word joiner
        "\ufeffsynthetic-chat",  # BOM
        "synthetic\u034fchat",   # combining grapheme joiner
        "synthetic\u115fchat",   # Hangul filler
        "synthetic\u2800chat",   # braille blank
        "synthetic\ufe0fchat",   # variation selector
        "synthetic\u180bchat",   # Mongolian free variation selector one
        "synthetic\u180cchat",   # Mongolian free variation selector two
        "synthetic\u180dchat",   # Mongolian free variation selector three
        "synthetic\u180echat",   # Mongolian vowel separator (Cf)
        "synthetic\u180fchat",   # Mongolian free variation selector four
        "synthetic\u2064chat",   # invisible plus (Cf)
        "synthetic\u061cchat",   # Arabic letter mark (Cf)
        "synthetic\U0001bca0chat",  # shorthand format control (Cf)
        "synthetic\U0001d173chat",  # musical format control (Cf)
        "synthetic\ufffcchat",   # object replacement character
        "synthetic\U000e0020chat",  # tag space (Cf, not enumerated before)
        "synthetic\ufff9chat",   # interlinear annotation anchor (Cf)
        "synthetic\ud800chat",   # lone surrogate (cannot encode as UTF-8)
        "synthetic\u2065chat",   # unassigned code point
    ):
        with pytest.raises(TelegramPreparationError):
            telegram_consent_row(bad_id, "owner-1", "opted_in", now=NOW)
    # Timestamps must be finite, non-negative Unix seconds within bounds.
    for bad_now in (math.nan, math.inf, -math.inf, -1, 4_102_444_801, 10**400):
        with pytest.raises(TelegramPreparationError):
            telegram_consent_row("synthetic-chat", "owner-1", "opted_in", now=bad_now)


def test_stop_propagation_revokes_suppresses_and_sends_nothing():
    stop = telegram_stop_propagation(
        chat_id="synthetic-chat",
        owner_user_id="owner-1",
        sender_user_id="owner-1",
        pending_message_ids=["synthetic-msg-1", "synthetic-msg-2", "synthetic-msg-3"],
        now=NOW,
    )
    assert stop["mode"] == "stop_propagation"
    assert stop["consent_before"] == "opted_in"
    assert stop["consent_after"] == "opted_out"
    steps = [step["step"] for step in stop["steps"]]
    assert steps == [
        "command_ingested",
        "owner_binding_checked",
        "consent_revoked",
        "pending_outbound_suppressed",
        "future_sends_blocked",
        "acknowledgement",
    ]
    revocation = stop["steps"][2]
    assert revocation["state_after"] == "opted_out"
    assert revocation["revoked_at"] == NOW
    assert revocation["store"] == "designed_not_applied"
    assert revocation["durable_records_written"] == 0
    suppression = stop["steps"][3]
    assert suppression["suppressed"] == 3
    assert suppression["message_ids"] == [
        "synthetic-msg-1", "synthetic-msg-2", "synthetic-msg-3",
    ]
    acknowledgement = stop["steps"][5]
    assert acknowledgement["status"] == "not_sent_in_preparation"
    assert stop["messages_suppressed"] == 3
    assert stop["future_sends_blocked"] is True
    assert stop["acknowledgement_sent"] is False
    assert stop["durable_records_written"] == 0
    assert stop["messages_sent"] == 0
    assert stop["token_read"] is False
    assert stop["network_enabled"] is False
    assert stop["sending"] is False
    assert stop["live"] is False
    # Deterministic at a fixed clock.
    assert (
        telegram_stop_propagation(
            chat_id="synthetic-chat",
            owner_user_id="owner-1",
            sender_user_id="owner-1",
            pending_message_ids=["synthetic-msg-1", "synthetic-msg-2", "synthetic-msg-3"],
            now=NOW,
        )
        == stop
    )

    # A repeated pending id is one message, suppressed and counted once.
    deduped = telegram_stop_propagation(
        chat_id="synthetic-chat",
        owner_user_id="owner-1",
        sender_user_id="owner-1",
        pending_message_ids=["synthetic-msg-1", "synthetic-msg-2", "synthetic-msg-1"],
        now=NOW,
    )
    assert deduped["messages_suppressed"] == 2
    assert deduped["steps"][3]["message_ids"] == ["synthetic-msg-1", "synthetic-msg-2"]
    assert deduped["steps"][3]["suppressed"] == 2

    # Owner-bound revocation: a non-owner sender fails closed.
    with pytest.raises(TelegramPreparationError) as mismatch:
        telegram_stop_propagation(
            chat_id="synthetic-chat",
            owner_user_id="owner-1",
            sender_user_id="someone-else",
            now=NOW,
        )
    assert "owner" in str(mismatch.value)
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="", owner_user_id="owner-1", sender_user_id="owner-1", now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1", pending_message_ids=["ok", ""], now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1", pending_message_ids=[123], now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1",
            pending_message_ids=[" synthetic-msg-1 "], now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1",
            pending_message_ids=["synthetic\u0001msg"], now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1",
            pending_message_ids=["synthetic-msg"] * 51, now=NOW,
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1", now="now",
        )
    with pytest.raises(TelegramPreparationError):
        telegram_stop_propagation(
            chat_id="synthetic-chat", owner_user_id="owner-1",
            sender_user_id="owner-1",
            pending_message_ids=["synthetic\u202emsg"], now=NOW,
        )
    for bad_now in (math.nan, math.inf, -1):
        with pytest.raises(TelegramPreparationError):
            telegram_stop_propagation(
                chat_id="synthetic-chat", owner_user_id="owner-1",
                sender_user_id="owner-1", now=bad_now,
            )


def test_duplicate_guard_skips_replays_and_never_double_writes():
    guard = telegram_duplicate_guard(
        owner_user_id="owner-1",
        events=[
            {"event_id": "synthetic-u1", "kind": "opt_in", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u1", "kind": "opt_in", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u2", "kind": "stop", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u2", "kind": "stop", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u3", "kind": "publish", "chat_id": "synthetic-chat"},
        ],
    )
    assert guard["mode"] == "duplicate_guard"
    assert guard["events_total"] == 5
    assert guard["processed"] == 2
    assert guard["skipped_duplicates"] == 2
    assert guard["rejected_invalid"] == 1
    assert guard["consent_writes_designed"] == 2
    assert guard["duplicate_writes_suppressed"] == 2
    assert guard["consent_rows_written"] == 0
    assert guard["messages_sent"] == 0
    assert guard["token_read"] is False
    assert guard["network_enabled"] is False
    assert guard["sending"] is False
    assert guard["live"] is False
    assert "PRIMARY KEY (update_id, owner_user_id)" in guard["guard_design"]
    assert "ON CONFLICT DO NOTHING" in guard["guard_design"]
    assert "PRIMARY KEY (chat_id, owner_user_id)" in guard["guard_design"]
    hardening = " ".join(guard["hardening"])
    assert "restart" in hardening
    assert "second consent write" in hardening
    assert "idempotent" in hardening

    actions = [entry["action"] for entry in guard["ledger"]]
    assert actions == [
        "processed", "skipped_duplicate", "processed", "skipped_duplicate",
        "rejected_invalid",
    ]
    writes = [entry["consent_write"] for entry in guard["ledger"]]
    assert writes == [1, 0, 1, 0, 0]
    assert guard["ledger"][1]["reason"] == (
        "update_id already in telegram_processed_updates"
    )
    assert guard["ledger"][4]["reason"] == "event kind is not allowlisted"

    with pytest.raises(TelegramPreparationError):
        telegram_duplicate_guard(owner_user_id="owner-1", events=[])
    with pytest.raises(TelegramPreparationError):
        telegram_duplicate_guard(owner_user_id="", events=[
            {"event_id": "synthetic-u1", "kind": "opt_in"},
        ])
    with pytest.raises(TelegramPreparationError):
        telegram_duplicate_guard(owner_user_id="owner-1", events="not-a-list")
    with pytest.raises(TelegramPreparationError):
        telegram_duplicate_guard(owner_user_id="owner-1", events=["not-a-dict"])
    with pytest.raises(TelegramPreparationError):
        telegram_duplicate_guard(
            owner_user_id="owner-1",
            events=[{"event_id": "synthetic-u1", "kind": "opt_in"}] * 51,
        )
    # The ledger always partitions its inputs: nothing is processed twice,
    # nothing valid is dropped, and every event lands in exactly one bucket.
    assert (
        guard["processed"] + guard["skipped_duplicates"] + guard["rejected_invalid"]
        == guard["events_total"]
    )
    assert len(guard["ledger"]) == guard["events_total"]


@pytest.mark.parametrize(
    "kind_fields",
    [
        {},
        {"kind": None},
        {"kind": "synthetic-unknown"},
        {"kind": " stop "},
        {"kind": 7},
        {"kind": False},
        {"kind": ["opt_in"]},
        {"kind": {"label": "synthetic-kind"}},
    ],
)
def test_duplicate_guard_rejects_invalid_kinds_without_echoing_them(kind_fields):
    guard = telegram_duplicate_guard(
        owner_user_id="synthetic-owner",
        events=[
            {"event_id": "synthetic-event", **kind_fields},
            {"event_id": "synthetic-event", "kind": "stop"},
        ],
    )

    assert guard["ledger"][0] == {
        "event_id": "synthetic-event",
        "kind": None,
        "action": "rejected_invalid",
        "consent_write": 0,
        "reason": "event kind is not allowlisted",
    }
    assert guard["ledger"][1]["kind"] == "stop"
    assert guard["ledger"][1]["action"] == "processed"
    assert guard["rejected_invalid"] == 1
    assert guard["skipped_duplicates"] == 0
    assert guard["consent_writes_designed"] == 1


def test_duplicate_guard_does_not_echo_invalid_kind_when_id_is_rejected_first():
    guard = telegram_duplicate_guard(
        owner_user_id="synthetic-owner",
        events=[{"event_id": " ", "kind": "synthetic-unknown"}],
    )

    assert guard["ledger"] == [{
        "event_id": None,
        "kind": None,
        "action": "rejected_invalid",
        "consent_write": 0,
        "reason": (
            "event_id must be a bounded, whitespace-free, "
            "control-character-free, format-character-free string"
        ),
    }]


def test_duplicate_guard_rejects_invalid_event_identifiers():
    """Regression: whitespace/control-character ids must never be processed.

    A padded variant like " synthetic-u1 " must neither count as a unique
    event (inflating consent writes) nor poison the dedup set so the clean
    id is later mistaken for a duplicate — the ledger evidence has to stay
    consistent with the identifier rules.
    """
    guard = telegram_duplicate_guard(
        owner_user_id="owner-1",
        events=[
            {"event_id": "synthetic-u1", "kind": "opt_in"},          # clean
            {"event_id": "   ", "kind": "opt_in"},                   # blank
            {"event_id": " synthetic-u1 ", "kind": "opt_in"},        # padded
            {"event_id": "synthetic-u1", "kind": "opt_in"},          # clean replay
            {"event_id": "synthetic\u0001u2", "kind": "stop"},       # control char
            {"event_id": 123, "kind": "opt_in"},                     # non-string
            {"event_id": "", "kind": "opt_in"},                      # empty
        ],
    )
    assert guard["events_total"] == 7
    assert guard["processed"] == 1
    assert guard["skipped_duplicates"] == 1
    assert guard["rejected_invalid"] == 5
    assert guard["consent_writes_designed"] == 1
    assert guard["duplicate_writes_suppressed"] == 1
    # Partition invariant: every event lands in exactly one bucket.
    assert (
        guard["processed"] + guard["skipped_duplicates"] + guard["rejected_invalid"]
        == guard["events_total"]
    )
    assert len(guard["ledger"]) == guard["events_total"]

    # Only the clean id is processed; every invalid id is rejected in-ledger
    # with zero consent writes and never enters the dedup set.
    actions = [entry["action"] for entry in guard["ledger"]]
    assert actions == [
        "processed",
        "rejected_invalid",
        "rejected_invalid",
        "skipped_duplicate",
        "rejected_invalid",
        "rejected_invalid",
        "rejected_invalid",
    ]
    writes = [entry["consent_write"] for entry in guard["ledger"]]
    assert writes == [1, 0, 0, 0, 0, 0, 0]
    id_reason = guard["ledger"][1]["reason"]
    assert "whitespace-free" in id_reason
    assert "control-character-free" in id_reason
    for index in (1, 2, 4, 5, 6):
        assert guard["ledger"][index]["event_id"] is None
        assert guard["ledger"][index]["consent_write"] == 0
    # The padded variant did not poison the dedup set: the clean replay is
    # recognized as the duplicate of the clean original.
    assert guard["ledger"][3]["event_id"] == "synthetic-u1"
    assert guard["ledger"][3]["action"] == "skipped_duplicate"
    # Missing/oversized event ids are rejected inside the ledger, not processed.
    mixed = telegram_duplicate_guard(
        owner_user_id="owner-1",
        events=[{"event_id": "", "kind": "opt_in"}, {"kind": "opt_in"}],
    )
    assert mixed["processed"] == 0
    assert mixed["rejected_invalid"] == 2
    assert mixed["consent_writes_designed"] == 0
    # Visually confusable variants never process or poison the dedup set.
    confusable = telegram_duplicate_guard(
        owner_user_id="owner-1",
        events=[
            {"event_id": "synthetic\u0085u9", "kind": "opt_in"},
            {"event_id": "synthetic\u200bu9", "kind": "opt_in"},
            {"event_id": "synthetic\u202eu9", "kind": "opt_in"},
            {"event_id": "synthetic u9", "kind": "opt_in"},
            {"event_id": "synthetic-u9", "kind": "opt_in"},
            {"event_id": "synthetic-u9", "kind": "opt_in"},
        ],
    )
    assert confusable["processed"] == 1
    assert confusable["skipped_duplicates"] == 1
    assert confusable["rejected_invalid"] == 4
    assert confusable["consent_writes_designed"] == 1


def test_consent_evidence_is_complete_and_deterministic():
    evidence = telegram_consent_evidence(NOW)
    assert evidence["mode"] == "consent_revocation_evidence"
    assert evidence["consent_store"]["designed_not_applied"] is True
    assert evidence["consent_store"]["durable_records_written"] == 0
    assert evidence["stop_propagation"]["consent_after"] == "opted_out"
    assert evidence["duplicate_guard"]["skipped_duplicates"] == 2

    summary = evidence["summary"]
    assert summary["store_design"] == "designed_not_applied"
    assert summary["stop_propagated"] is True
    assert summary["consent_after_stop"] == "opted_out"
    assert summary["messages_suppressed"] == 2
    assert summary["future_sends_blocked"] is True
    assert summary["duplicates_skipped"] == 2
    assert summary["invalid_rejected"] == 1
    assert summary["duplicate_writes_suppressed"] == 2
    assert summary["consent_rows_written"] == 0
    assert summary["messages_sent"] == 0
    assert summary["all_refused_or_simulated"] is True

    assert evidence["token_read"] is False
    assert evidence["network_enabled"] is False
    assert evidence["sending"] is False
    assert evidence["live"] is False
    assert telegram_consent_evidence(NOW) == evidence
    with pytest.raises(TelegramPreparationError):
        telegram_consent_evidence(True)


def test_telegram_consent_api_is_authenticated_and_sends_nothing(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "synthetic-token-not-read")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/channels/telegram/consent/store",
            "/api/channels/telegram/consent/evidence",
        ):
            assert client.get(path).status_code == 401
        for path in (
            "/api/channels/telegram/consent/stop",
            "/api/channels/telegram/consent/duplicate-guard",
        ):
            assert client.post(path, json={}).status_code == 401

        signup = client.post(
            "/api/auth/signup",
            json={"name": "telegram-consent", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        user_id = signup.json()["user"]["id"]

        store = client.get("/api/channels/telegram/consent/store")
        assert store.status_code == 200
        body = store.json()
        assert body["designed_not_applied"] is True
        assert body["durable_records_written"] == 0
        assert body["messages_sent"] == 0
        assert "synthetic-token-not-read" not in store.text

        # Owner matches sender: /stop propagates fully.
        stop = client.post(
            "/api/channels/telegram/consent/stop",
            headers=headers,
            json={
                "chat_id": "synthetic-chat",
                "owner_user_id": user_id,
                "pending_message_ids": ["synthetic-msg-1"],
            },
        )
        assert stop.status_code == 200
        stop_body = stop.json()
        assert stop_body["consent_after"] == "opted_out"
        assert stop_body["messages_suppressed"] == 1
        assert stop_body["messages_sent"] == 0
        assert stop_body["acknowledgement_sent"] is False

        # Owner mismatch fails closed with 422.
        mismatch = client.post(
            "/api/channels/telegram/consent/stop",
            headers=headers,
            json={"chat_id": "synthetic-chat", "owner_user_id": "someone-else"},
        )
        assert mismatch.status_code == 422
        assert "owner" in mismatch.text

        # CSRF missing, extra fields, and empty payloads fail closed.
        assert (
            client.post(
                "/api/channels/telegram/consent/stop",
                json={"chat_id": "synthetic-chat", "owner_user_id": user_id},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/channels/telegram/consent/stop",
                headers=headers,
                json={
                    "chat_id": "synthetic-chat",
                    "owner_user_id": user_id,
                    "force": True,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/channels/telegram/consent/duplicate-guard",
                headers=headers,
                json={"events": []},
            ).status_code
            == 422
        )

        guard = client.post(
            "/api/channels/telegram/consent/duplicate-guard",
            headers=headers,
            json={
                "events": [
                    {"event_id": "synthetic-u1", "kind": "opt_in"},
                    {"event_id": "synthetic-u1", "kind": "opt_in"},
                    {"event_id": "synthetic-u2", "kind": "publish"},
                    {"event_id": "   ", "kind": "opt_in"},
                    {"event_id": " synthetic-u1 ", "kind": "opt_in"},
                ],
            },
        )
        assert guard.status_code == 200
        guard_body = guard.json()
        assert guard_body["processed"] == 1
        assert guard_body["skipped_duplicates"] == 1
        assert guard_body["rejected_invalid"] == 3
        assert guard_body["ledger"][2] == {
            "event_id": "synthetic-u2",
            "kind": None,
            "action": "rejected_invalid",
            "consent_write": 0,
            "reason": "event kind is not allowlisted",
        }
        assert guard_body["consent_writes_designed"] == 1
        assert (
            guard_body["processed"]
            + guard_body["skipped_duplicates"]
            + guard_body["rejected_invalid"]
            == guard_body["events_total"]
        )
        assert guard_body["consent_rows_written"] == 0
        assert guard_body["messages_sent"] == 0

        evidence = client.get("/api/channels/telegram/consent/evidence")
        assert evidence.status_code == 200
        assert evidence.json()["summary"]["messages_sent"] == 0
        assert evidence.json()["summary"]["consent_rows_written"] == 0
        assert evidence.json()["sending"] is False
        assert "synthetic-token-not-read" not in evidence.text

        # The existing simulation route keeps working unchanged.
        simulated = client.post(
            "/api/channels/telegram/simulate-updates",
            headers=headers,
            json={
                "bot_user_id": "synthetic-bot",
                "updates": [
                    {
                        "update_id": 1,
                        "chat_id": "synthetic-chat",
                        "message_id": "synthetic-m1",
                        "sender_id": "synthetic-user",
                        "chat_type": "private",
                        "text": "/start",
                        "consented": True,
                        "mentions_bot": False,
                        "reply_to_bot": False,
                        "command_addressed_to_bot": True,
                    }
                ],
            },
        )
        assert simulated.status_code == 200
        assert simulated.json()["messages_sent"] == 0
        # And there is deliberately no generic send route.
        assert (
            client.post(
                "/api/channels/telegram/send",
                headers=headers,
                json={"chat_id": "synthetic-chat", "text": "hi"},
            ).status_code
            in {404, 405}
        )
