"""Disabled Telegram durable consent and revocation: store design and evidence.

Simulation only — no bot token, no network, no sending, no database write.
The opt-in/opt-out store, the ``/stop`` propagation chain, and the duplicate
guard exist as *designs* and *evidence*: DDL plus validated row templates the
future implementation would persist, a step-by-step revocation propagation
that always ends with zero durable records and zero sends, and a duplicate
guard ledger proving duplicates are skipped and never trigger a second
consent write.
"""
from __future__ import annotations

import math
import unicodedata
from typing import Any

from .telegram import TelegramPreparationError

TELEGRAM_CONSENT_STATES = ("opted_in", "opted_out", "pending_opt_in")
TELEGRAM_CONSENT_MAX_ID_LENGTH = 100
TELEGRAM_CONSENT_MAX_PENDING = 50
TELEGRAM_CONSENT_MAX_EVENTS = 50
TELEGRAM_DUPLICATE_EVENT_KINDS = ("opt_in", "stop")
# Consent timestamps are Unix seconds.  The upper bound is 2100-01-01 UTC:
# generous for a consent record, finite enough that NaN/infinity/absurd
# future values can never be designed into a durable row.
TELEGRAM_CONSENT_MIN_TIMESTAMP = 0.0
TELEGRAM_CONSENT_MAX_TIMESTAMP = 4_102_444_800.0

# Store design for the per-chat consent flow the command catalog already
# documents (/start records intent, /stop revokes it — both "not stored"
# today).  Designed, never applied: this module executes no DDL.
TELEGRAM_CONSENT_DDL = (
    "CREATE TABLE IF NOT EXISTS telegram_consent (",
    "    chat_id TEXT NOT NULL,",
    "    owner_user_id TEXT NOT NULL,",
    "    state TEXT NOT NULL CHECK (state IN ('opted_in', 'opted_out', 'pending_opt_in')),",
    "    updated_at TEXT NOT NULL,",
    "    PRIMARY KEY (chat_id, owner_user_id)",
    ")",
)

# Second-level duplicate protection: the first guard is the in-memory set in
# ``simulate_update_decisions`` (per simulation, lost on restart).  This
# design persists processed update ids behind a primary key so a restart or
# a second worker cannot double-process an update.
TELEGRAM_DEDUP_DDL = (
    "CREATE TABLE IF NOT EXISTS telegram_processed_updates (",
    "    update_id TEXT NOT NULL,",
    "    owner_user_id TEXT NOT NULL,",
    "    processed_at TEXT NOT NULL,",
    "    PRIMARY KEY (update_id, owner_user_id)",
    ")",
)

_CONSENT_ACTIVATION_BLOCKERS = (
    "owner explicit approval before any real Telegram consent record is written",
    "bot token provisioning only in a separately approved live-Telegram batch",
    "no sending while the surface is disabled: /stop and /start acknowledgements stay unsent",
    "zero network egress: the store design is local text until activation",
)

_CONSENT_NON_ACTIONS = (
    "No DDL executes, no consent row is written, and no durable record exists.",
    "No bot token is read, no network connection is opened, nothing is sent.",
    "/stop propagation and the duplicate guard are simulations over local data.",
)


# Assigned characters that render invisibly or as blank filler but are not
# in a Unicode "C" category: combining grapheme joiner, Hangul fillers,
# Khmer inherent vowels, braille blank, and the object replacement
# character.  Variation selectors are handled by range below, including
# the Mongolian free variation selectors (U+180B–U+180D, U+180F, category
# Mn), which the category rule alone would miss.
_INVISIBLE_ID_CODEPOINTS = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0xFFFC}
)


def _is_forbidden_id_character(ch: str) -> bool:
    """Whitespace, controls, and invisible/format characters are not ids.

    Any Unicode "C" category character is rejected: C0/C1 controls (Cc),
    format characters (Cf — zero-width, bidi controls/marks, word joiners,
    soft hyphen, BOM, interlinear annotation, and tag characters), lone
    surrogates (Cs, which cannot even encode as UTF-8 in a durable row),
    private-use (Co), and unassigned code points (Cn).  An enumerated list
    would silently miss the next confusable variant; the category rule
    cannot.  Invisible assigned characters outside category C are listed
    explicitly, plus the variation-selector ranges.  Variants that render
    like a clean id must never key a distinct consent/dedup row.
    """
    if ch.isspace() or unicodedata.category(ch).startswith("C"):
        return True
    code = ord(ch)
    return (
        code in _INVISIBLE_ID_CODEPOINTS
        or 0x180B <= code <= 0x180F
        or 0xFE00 <= code <= 0xFE0F
        or 0xE0100 <= code <= 0xE01EF
    )


def _is_valid_id(value: Any) -> bool:
    """Single source of truth for identifier validity across this module.

    An id must be a bounded, non-empty string with no whitespace, control,
    zero-width, or bidi/format characters anywhere, so padded or visually
    confusable variants cannot process as distinct events or poison the
    dedup set.
    """
    if not isinstance(value, str) or not 1 <= len(value) <= TELEGRAM_CONSENT_MAX_ID_LENGTH:
        return False
    return not any(_is_forbidden_id_character(ch) for ch in value)


def _require_id(value: Any, field: str) -> str:
    if not _is_valid_id(value):
        raise TelegramPreparationError(
            f"{field} must be a bounded, whitespace-free, "
            "control-character-free, format-character-free non-empty string"
        )
    return value


def _require_timestamp(now: Any) -> float:
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise TelegramPreparationError("a valid timestamp is required")
    try:
        value = float(now)
    except OverflowError:
        raise TelegramPreparationError("a valid timestamp is required") from None
    if not math.isfinite(value) or not (
        TELEGRAM_CONSENT_MIN_TIMESTAMP <= value <= TELEGRAM_CONSENT_MAX_TIMESTAMP
    ):
        raise TelegramPreparationError("a valid timestamp is required")
    return value


def telegram_consent_design() -> dict[str, Any]:
    """Owner-bound opt-in/opt-out store design; nothing is applied."""
    return {
        "provider": "telegram",
        "mode": "consent_store_design",
        "states": list(TELEGRAM_CONSENT_STATES),
        "consent_ddl": list(TELEGRAM_CONSENT_DDL),
        "dedup_ddl": list(TELEGRAM_DEDUP_DDL),
        "owner_binding": (
            "PRIMARY KEY (chat_id, owner_user_id): exactly one consent row "
            "per owner per chat — duplicate opt-ins cannot accumulate"
        ),
        "duplicate_guard_design": (
            "telegram_processed_updates PRIMARY KEY (update_id, owner_user_id) "
            "with INSERT ... ON CONFLICT DO NOTHING: a replayed update is "
            "skipped and never triggers a second consent write"
        ),
        "opt_in": {
            "source_command": "/start",
            "target_state": "opted_in",
            "designed_not_applied": True,
            "durable_records_written": 0,
        },
        "opt_out": {
            "source_command": "/stop",
            "target_state": "opted_out",
            "designed_not_applied": True,
            "durable_records_written": 0,
        },
        "designed_not_applied": True,
        "durable_records_written": 0,
        "enabled": False,
        "token_read": False,  # nosec B105
        "network_enabled": False,
        "sending": False,
        "messages_sent": 0,
        "live": False,
        "activation_blockers": list(_CONSENT_ACTIVATION_BLOCKERS),
        "non_actions": list(_CONSENT_NON_ACTIONS),
    }


def telegram_consent_row(
    chat_id: str, owner_user_id: str, state: str, *, now: float,
) -> dict[str, Any]:
    """Validate one consent row — the exact shape a future write would store."""
    _require_id(chat_id, "chat_id")
    _require_id(owner_user_id, "owner_user_id")
    if state not in TELEGRAM_CONSENT_STATES:
        raise TelegramPreparationError("consent state is not on the allowlist")
    return {
        "chat_id": chat_id,
        "owner_user_id": owner_user_id,
        "state": state,
        "updated_at": _require_timestamp(now),
        "designed_not_applied": True,
    }


def telegram_stop_propagation(
    *,
    chat_id: str,
    owner_user_id: str,
    sender_user_id: str,
    pending_message_ids: list[Any] = (),
    now: float,
) -> dict[str, Any]:
    """Simulate the /stop revocation chain; writes nothing and sends nothing."""
    _require_id(chat_id, "chat_id")
    _require_id(owner_user_id, "owner_user_id")
    _require_id(sender_user_id, "sender_user_id")
    revoked_at = _require_timestamp(now)
    if not isinstance(pending_message_ids, (list, tuple)):
        raise TelegramPreparationError("pending_message_ids must be a list")
    if len(pending_message_ids) > TELEGRAM_CONSENT_MAX_PENDING:
        raise TelegramPreparationError(
            f"at most {TELEGRAM_CONSENT_MAX_PENDING} pending messages may be suppressed"
        )
    # A repeated pending id is one message: suppress (and count) it once,
    # preserving first-seen order for deterministic evidence.
    pending = list(dict.fromkeys(
        _require_id(raw, "pending_message_id") for raw in pending_message_ids
    ))

    if sender_user_id != owner_user_id:
        raise TelegramPreparationError(
            "stop sender must match the consent owner (owner-bound revocation)"
        )

    steps = [
        {"step": "command_ingested", "command": "/stop", "chat_id": chat_id,
         "sender_user_id": sender_user_id, "status": "ok"},
        {"step": "owner_binding_checked", "owner_user_id": owner_user_id,
         "sender_user_id": sender_user_id, "status": "matched"},
        {"step": "consent_revoked", "state_before": "opted_in",
         "state_after": "opted_out", "revoked_at": revoked_at,
         "store": "designed_not_applied", "durable_records_written": 0,
         "status": "simulated"},
        {"step": "pending_outbound_suppressed", "message_ids": pending,
         "suppressed": len(pending), "status": "simulated"},
        {"step": "future_sends_blocked",
         "gate": "consent_state must be opted_in to send", "status": "active_by_design"},
        {"step": "acknowledgement", "command": "/stop",
         "status": "not_sent_in_preparation", "messages_sent": 0},
    ]
    return {
        "mode": "stop_propagation",
        "chat_id": chat_id,
        "owner_user_id": owner_user_id,
        "sender_user_id": sender_user_id,
        "consent_before": "opted_in",
        "consent_after": "opted_out",
        "steps": steps,
        "messages_suppressed": len(pending),
        "future_sends_blocked": True,
        "acknowledgement_sent": False,
        "durable_records_written": 0,
        "messages_sent": 0,
        "token_read": False,  # nosec B105
        "network_enabled": False,
        "sending": False,
        "live": False,
    }


def telegram_duplicate_guard(
    *, owner_user_id: str, events: list[Any],
) -> dict[str, Any]:
    """Feed consent events through the durable duplicate-guard design.

    Each *unique* event maps to exactly one designed consent write; replayed
    update ids are skipped with zero writes, and unknown event kinds are
    rejected without processing.  Nothing is persisted — the ledger is the
    evidence a future store would enforce via primary keys.
    """
    _require_id(owner_user_id, "owner_user_id")
    if not isinstance(events, list):
        raise TelegramPreparationError("events must be a list")
    if not events:
        raise TelegramPreparationError("at least one event is required")
    if len(events) > TELEGRAM_CONSENT_MAX_EVENTS:
        raise TelegramPreparationError(
            f"at most {TELEGRAM_CONSENT_MAX_EVENTS} events per guard run"
        )

    seen: set[str] = set()  # stand-in for the telegram_processed_updates PK
    ledger: list[dict[str, Any]] = []
    processed = skipped_duplicates = rejected_invalid = 0
    consent_writes_designed = 0
    duplicate_writes_suppressed = 0

    for raw in events:
        if not isinstance(raw, dict):
            raise TelegramPreparationError("each event must be an object")
        event_id = raw.get("event_id")
        raw_kind = raw.get("kind")
        # Reflect only recognized kinds, even when the ID is rejected first.
        kind = (
            raw_kind
            if isinstance(raw_kind, str) and raw_kind in TELEGRAM_DUPLICATE_EVENT_KINDS
            else None
        )
        if not _is_valid_id(event_id):
            ledger.append({
                "event_id": None, "kind": kind, "action": "rejected_invalid",
                "consent_write": 0,
                "reason": (
                    "event_id must be a bounded, whitespace-free, "
                    "control-character-free, format-character-free string"
                ),
            })
            rejected_invalid += 1
            continue
        if kind is None:
            ledger.append({
                "event_id": event_id, "kind": kind, "action": "rejected_invalid",
                "consent_write": 0, "reason": "event kind is not allowlisted",
            })
            rejected_invalid += 1
            continue
        if event_id in seen:
            ledger.append({
                "event_id": event_id, "kind": kind,
                "action": "skipped_duplicate", "consent_write": 0,
                "reason": "update_id already in telegram_processed_updates",
            })
            skipped_duplicates += 1
            duplicate_writes_suppressed += 1
            continue
        seen.add(event_id)
        processed += 1
        consent_writes_designed += 1
        ledger.append({
            "event_id": event_id, "kind": kind, "action": "processed",
            "consent_write": 1,
            "reason": "unique update_id; one designed consent write",
        })

    return {
        "mode": "duplicate_guard",
        "owner_user_id": owner_user_id,
        "guard_design": (
            "telegram_processed_updates PRIMARY KEY (update_id, owner_user_id) "
            "with INSERT ... ON CONFLICT DO NOTHING, plus consent PRIMARY KEY "
            "(chat_id, owner_user_id) as the second level"
        ),
        "hardening": [
            "persists processed update ids (the in-memory set in simulate_update_decisions is per-simulation and lost on restart)",
            "primary keys make double-processing impossible across restarts and workers",
            "a replayed event is skipped and never triggers a second consent write",
            "duplicate /stop is idempotent: consent stays opted_out with no extra suppression",
        ],
        "events_total": len(events),
        "processed": processed,
        "skipped_duplicates": skipped_duplicates,
        "rejected_invalid": rejected_invalid,
        "consent_writes_designed": consent_writes_designed,
        "duplicate_writes_suppressed": duplicate_writes_suppressed,
        "consent_rows_written": 0,
        "messages_sent": 0,
        "token_read": False,  # nosec B105
        "network_enabled": False,
        "sending": False,
        "live": False,
        "ledger": ledger,
    }


def telegram_consent_evidence(now: float) -> dict[str, Any]:
    """Combined consent + revocation + duplicate evidence at a fixed clock."""
    _require_timestamp(now)
    design = telegram_consent_design()
    stop = telegram_stop_propagation(
        chat_id="synthetic-chat",
        owner_user_id="synthetic-owner",
        sender_user_id="synthetic-owner",
        pending_message_ids=["synthetic-msg-1", "synthetic-msg-2"],
        now=now,
    )
    guard = telegram_duplicate_guard(
        owner_user_id="synthetic-owner",
        events=[
            {"event_id": "synthetic-u1", "kind": "opt_in", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u1", "kind": "opt_in", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u2", "kind": "stop", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u2", "kind": "stop", "chat_id": "synthetic-chat"},
            {"event_id": "synthetic-u3", "kind": "publish", "chat_id": "synthetic-chat"},
        ],
    )
    return {
        "provider": "telegram",
        "mode": "consent_revocation_evidence",
        "consent_store": {
            "designed_not_applied": design["designed_not_applied"],
            "durable_records_written": design["durable_records_written"],
            "owner_binding": design["owner_binding"],
            "states": design["states"],
        },
        "stop_propagation": stop,
        "duplicate_guard": guard,
        "summary": {
            "store_design": "designed_not_applied",
            "stop_propagated": True,
            "consent_after_stop": stop["consent_after"],
            "messages_suppressed": stop["messages_suppressed"],
            "future_sends_blocked": stop["future_sends_blocked"],
            "duplicates_skipped": guard["skipped_duplicates"],
            "invalid_rejected": guard["rejected_invalid"],
            "duplicate_writes_suppressed": guard["duplicate_writes_suppressed"],
            "consent_rows_written": 0,
            "messages_sent": 0,
            "all_refused_or_simulated": True,
        },
        "token_read": False,  # nosec B105
        "network_enabled": False,
        "sending": False,
        "live": False,
        "note": (
            "Evidence that the owner-bound consent store is design-only, /stop "
            "propagates to revocation and suppression without writing or "
            "sending, and replayed events never produce a second consent "
            "write."
        ),
    }


__all__ = [
    "TELEGRAM_CONSENT_DDL",
    "TELEGRAM_CONSENT_MAX_TIMESTAMP",
    "TELEGRAM_CONSENT_MIN_TIMESTAMP",
    "TELEGRAM_CONSENT_STATES",
    "TELEGRAM_DEDUP_DDL",
    "TELEGRAM_DUPLICATE_EVENT_KINDS",
    "telegram_consent_design",
    "telegram_consent_evidence",
    "telegram_consent_row",
    "telegram_duplicate_guard",
    "telegram_stop_propagation",
]
