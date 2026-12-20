"""Disabled Telegram wiring seams for Rex V1 (wave3-5, local prep only).

Implements the wave2-5 activation-readiness design as unwired seams:
consent scopes, owner locking, directed-only group rounds with caps,
approval-card binding for external sends, and a kill switch checked
first. This module is not imported by the app, catalog, or tools; it
reads no environment or credentials, opens no network, and every live
operation refuses unconditionally. There is deliberately no credential
parameter anywhere: a future reviewed wiring batch plus Ali's explicit
activation approval are required before any transport could exist.
Ali's separate private Arena bot is out of scope and untouched.
"""
from __future__ import annotations

import hashlib
import hmac
import json

ENABLED = False
CHANNEL_LIVE = False

ACTIVATION_PREREQUISITES = (
    "owner_explicit_activation_approval",
    "reviewed_wiring_batch_merged",
    "consent_flow_proven",
    "owner_claim_proven",
    "kill_switch_tested",
    "credential_in_secure_storage",  # boolean attestation only, never a value
    "group_rules_tested",
    "approval_card_binding_tested",
)
CONSENT_SCOPES = ("private_replies", "group_replies", "external_sends")
MAX_GROUP_REPLIES_PER_ROUND = 2
MAX_REPLIES_PER_CHAT_PER_DAY = 30
AUTO_TRIP_ERRORS_PER_HOUR = 5


class TelegramDisabledError(RuntimeError):
    pass


def activation_verdict(evidence: dict) -> dict:
    """Ready only when every prerequisite is explicitly True."""
    blockers = [k for k in ACTIVATION_PREREQUISITES if evidence.get(k) is not True]
    return {"ready": not blockers, "blockers": blockers}


def refuse_activation(*_args, **_kwargs):
    """No flag, consent record, or approval card activates Telegram here."""
    raise TelegramDisabledError("telegram_disabled")


# --- Consent: none -> informed -> granted(scope, expiry) -> revoked/expired.
def grant_consent(disclosure_version: str, scopes, expires_at: float) -> dict:
    scopes = tuple(scopes)
    if not disclosure_version or not scopes:
        raise ValueError("consent_needs_disclosure_and_scope")
    unknown = [s for s in scopes if s not in CONSENT_SCOPES]
    if unknown:
        raise ValueError("consent_unknown_scope")
    return {
        "state": "granted",
        "disclosure_version": disclosure_version,
        "scopes": scopes,
        "expires_at": float(expires_at),
    }


def consent_allows(consent: dict, scope: str, now: float) -> bool:
    return (
        consent.get("state") == "granted"
        and consent.get("disclosure_version") is not None
        and scope in consent.get("scopes", ())
        and now < float(consent.get("expires_at", 0))
    )


def revoke_consent(state: dict) -> dict:
    """Revoke clears scopes and trips the kill switch until re-consent."""
    consent = {**state.get("consent", {}), "state": "revoked", "scopes": ()}
    state["consent"] = consent
    trip_kill_switch(state, "consent_revoked")
    return consent


# --- Owner locking: one-time claim code (hash only), private chat only.
def issue_claim_code(state: dict, code: str, expires_at: float) -> None:
    """Store only the SHA-256 hash; the code itself is shown once in Rex UI."""
    if state.get("owner_user_id") is not None:
        raise ValueError("already_claimed")
    if not code:
        raise ValueError("claim_code_required")
    state["claim"] = {
        "code_hash": hashlib.sha256(code.encode()).hexdigest(),
        "expires_at": float(expires_at),
        "used": False,
    }


def claim_owner(state: dict, *, chat_type: str, user_id, code: str, now: float) -> dict:
    if state.get("owner_user_id") is not None:
        return {"ok": False, "reason": "already_claimed"}
    if chat_type != "private":
        return {"ok": False, "reason": "private_chat_only"}
    claim = state.get("claim") or {}
    if claim.get("used") or now >= float(claim.get("expires_at", 0)):
        return {"ok": False, "reason": "claim_code_expired_or_used"}
    digest = hashlib.sha256(code.encode()).hexdigest()
    if not hmac.compare_digest(digest, claim.get("code_hash", "")):
        return {"ok": False, "reason": "claim_code_mismatch"}
    state["owner_user_id"] = user_id
    state["claim"] = {**claim, "used": True}
    return {"ok": True, "reason": "owner_locked"}


def reset_owner(state: dict) -> None:
    """Owner-initiated reset in Rex UI: revokes consent, trips kill switch."""
    state["owner_user_id"] = None
    state.pop("claim", None)
    revoke_consent(state)


# --- Kill switch: manual + automatic trip; re-enable needs owner + reason.
def trip_kill_switch(state: dict, reason: str) -> None:
    state["kill_switch"] = True
    state["kill_reason"] = reason


def auto_trip_check(state: dict, *, errors_last_hour: int, loop_detected: bool) -> bool:
    if loop_detected or errors_last_hour >= AUTO_TRIP_ERRORS_PER_HOUR:
        trip_kill_switch(state, "auto_trip")
        return True
    return False


def reenable(state: dict, *, user_id, reason: str) -> dict:
    if user_id != state.get("owner_user_id"):
        return {"ok": False, "reason": "owner_only"}
    if not reason.strip():
        return {"ok": False, "reason": "reason_required"}
    state["kill_switch"] = False
    state["kill_reason"] = None
    return {"ok": True, "reason": "reenabled"}


# --- Update decision: kill switch first, directed-only groups, caps.
def decide(update: dict, state: dict, now: float) -> dict:
    """Return {action: allow|ignore|refuse, reason}; reasons are audit-only."""
    if state.get("kill_switch"):
        return {"action": "refuse", "reason": "kill_switch_on"}
    if update.get("update_id") in state.get("processed_update_ids", ()):
        return {"action": "ignore", "reason": "duplicate_update"}
    if update.get("from_is_bot"):
        return {"action": "ignore", "reason": "bot_sender"}
    owner = state.get("owner_user_id")
    if owner is None:
        return {"action": "refuse", "reason": "owner_not_claimed"}
    chat_id = update.get("chat_id")
    if chat_id in state.get("disabled_chats", ()):
        return {"action": "refuse", "reason": "chat_disabled"}
    is_owner = update.get("user_id") == owner
    consent = state.get("consent", {})
    if update.get("chat_type") == "private":
        if not is_owner:
            return {"action": "ignore", "reason": "not_owner_private"}
        if not consent_allows(consent, "private_replies", now):
            return {"action": "refuse", "reason": "consent_scope_missing"}
    else:  # group / supergroup: directed only, owner-opened rounds
        if not consent_allows(consent, "group_replies", now):
            return {"action": "refuse", "reason": "consent_scope_missing"}
        directed = bool(
            update.get("mentions_bot")
            or update.get("is_bot_command")
            or update.get("reply_to_bot")
        )
        if not directed:
            return {"action": "ignore", "reason": "not_directed"}
        if is_owner:
            state["round_open"] = True
            state["round_replies"] = 0
        elif not state.get("round_open"):
            return {"action": "ignore", "reason": "round_not_opened_by_owner"}
        if state.get("round_replies", 0) >= MAX_GROUP_REPLIES_PER_ROUND:
            state["round_open"] = False
            return {"action": "ignore", "reason": "round_reply_cap"}
    if state.get("replies_today", {}).get(chat_id, 0) >= MAX_REPLIES_PER_CHAT_PER_DAY:
        return {"action": "refuse", "reason": "daily_cap"}
    return {"action": "allow", "reason": "ok"}


def record_reply(state: dict, chat_id) -> None:
    state["round_replies"] = state.get("round_replies", 0) + 1
    today = state.setdefault("replies_today", {})
    today[chat_id] = today.get(chat_id, 0) + 1


def mark_processed(state: dict, update_id, *, keep: int = 1000) -> None:
    processed = list(state.get("processed_update_ids", ()))
    if update_id not in processed:
        processed.append(update_id)
    state["processed_update_ids"] = processed[-keep:]


# --- Approval-card binding for external sends (owner approves in Rex UI).
def send_fingerprint(*, chat_id, text: str, purpose: str, expires_at: float, nonce: str) -> str:
    payload = {
        "chat_id": chat_id,
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "purpose": purpose,
        "expires_at": expires_at,
        "nonce": nonce,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def issue_send_card(*, chat_id, text: str, purpose: str, expires_at: float, nonce: str) -> dict:
    return {
        "fingerprint": send_fingerprint(
            chat_id=chat_id, text=text, purpose=purpose,
            expires_at=expires_at, nonce=nonce,
        ),
        "expires_at": float(expires_at),
        "nonce": nonce,
        "used": False,
    }


def approve_send(card: dict, state: dict, *, chat_id, text: str, purpose: str,
                 now: float, approved_by) -> dict:
    """Single-use, exact-match, owner-only, consent-gated; never via Telegram."""
    if state.get("kill_switch"):
        return {"ok": False, "reason": "kill_switch_on"}
    if not consent_allows(state.get("consent", {}), "external_sends", now):
        return {"ok": False, "reason": "consent_scope_missing"}
    if card.get("used"):
        return {"ok": False, "reason": "card_already_used"}
    if now >= float(card.get("expires_at", 0)):
        return {"ok": False, "reason": "card_expired"}
    if approved_by != state.get("owner_user_id"):
        return {"ok": False, "reason": "owner_only"}
    expected = send_fingerprint(
        chat_id=chat_id, text=text, purpose=purpose,
        expires_at=card["expires_at"], nonce=card["nonce"],
    )
    if not hmac.compare_digest(expected, card.get("fingerprint", "")):
        return {"ok": False, "reason": "fingerprint_mismatch"}
    card["used"] = True
    return {"ok": True, "reason": "approved_once"}


class DisabledTelegramWiring:
    """Transport seam that refuses everything while disabled.

    A future reviewed batch may inject a transport only after the
    activation gate passes; this class never calls it.
    """

    def __init__(self, transport=None, state: dict | None = None):
        self.transport = transport
        self.state = state if state is not None else {}

    def readiness(self) -> dict:
        return {
            "provider": "telegram",
            "mode": "preparation_only",
            "enabled": False,
            "live": False,
            "network_enabled": False,
            "external_delivery": False,
            "sending": False,
            "activation": activation_verdict({}),
        }

    def poll_once(self, *_args, **_kwargs):
        refuse_activation()

    def send_message(self, *_args, **_kwargs):
        refuse_activation()
