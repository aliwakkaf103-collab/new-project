"""Disabled WhatsApp channel preparation for Rex V1 (CHAN-A01..A15, CHAN-X07).

This module is pure-local preparation: a readiness manifest, a template
registry with Arabic copy, deterministic template-variable validation,
consent/opt-out record helpers, an explicit 24-hour conversation-window
model, and a deterministic delivery simulator.  It performs no network I/O,
reads no credential or environment variable, sends no message, and stores no
real phone number or real message body (CHAN-A15).  Nothing here is a live
channel: activation requires the owner's explicit approval plus official
route evidence (CHAN-A13), and no route that can silently become paid may be
enabled under the zero-spend rule (CHAN-A12).

The consent records are process-local preparation state, not a durable
consent store; that durability is an explicit activation blocker, not a
claim of this batch.
"""
from __future__ import annotations

import re
from typing import Any

# Environment variable *names* only, never values; this module never reads them.
WHATSAPP_BUSINESS_ACCOUNT_ENV = "WHATSAPP_BUSINESS_ACCOUNT_ID"  # nosec B105
WHATSAPP_ACCESS_TOKEN_ENV = "WHATSAPP_ACCESS_TOKEN"  # nosec B105

CONVERSATION_WINDOW_SECONDS = 24 * 60 * 60
SIMULATED_OUTCOMES = ("accepted", "read", "failed", "blocked", "template_rejected")
CONSENT_PURPOSES = ("reminder", "approval_request", "task_update", "support_reply")
CONSENT_SURFACES = ("web_pwa", "telegram_test", "in_app")

# Synthetic contact labels must start with a letter, so a real phone number
# can never be recorded as a contact (CHAN-A15).
_CONTACT_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,39}\Z")

# Values that look like credentials are rejected rather than rendered, so a
# template copy can never carry a secret (CHAN-A05).
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{8,}"),
    re.compile(r"ghp_[A-Za-z0-9]{8,}"),
    re.compile(r"AKIA[0-9A-Z]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{8,}"),
    re.compile(r"xox[baprs]-", re.IGNORECASE),
    re.compile(r"bearer\s+\S+", re.IGNORECASE),
    re.compile(r"(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S+", re.IGNORECASE),
)
# Bidi overrides/isolates and control characters break safe rendering.
_UNSAFE_CHARACTERS = tuple(
    [chr(code) for code in range(0x202A, 0x202F)]  # embed/override marks
    + [chr(code) for code in range(0x2066, 0x206A)]  # isolates
    + ["؜"]  # ALM
    + [chr(code) for code in range(0x0000, 0x0020)]  # C0 controls
    + ["\x7f"]
)

TEMPLATES: dict[str, dict[str, Any]] = {
    "reminder": {
        "id": "reminder",
        "category": "reminder",
        "copy_ar": "تذكير من ريكس: {title} — {due_local}. لإيقاف هذه الرسائل ررد: إلغاء.",
        "variables": {"title": 120, "due_local": 40},
        "expiry_hours": 24,
        "opt_out_wording": "ردد: إلغاء.",
    },
    "approval_request": {
        "id": "approval_request",
        "category": "approval_request",
        "copy_ar": "موافقة مطلوبة من ريكس: {title}. للقبول ررد: موافق — للرفض ررد: رفض.",
        "variables": {"title": 120},
        "expiry_hours": 24,
        "opt_out_wording": "ردد: رفض.",
    },
    "task_completion": {
        "id": "task_completion",
        "category": "task_completion",
        "copy_ar": "أنجزت مهمة: {title}. التفاصيل داخل التطبيق. ررد: إلغاء لتوقف التنبيهات.",
        "variables": {"title": 120},
        "expiry_hours": 24,
        "opt_out_wording": "ردد: إلغاء.",
    },
    "delivery_update": {
        "id": "delivery_update",
        "category": "delivery_update",
        "copy_ar": "تحديث من ريكس: {status} — {item}. ررد: إلغاء لإيقاف التحديثات.",
        "variables": {"status": 40, "item": 120},
        "expiry_hours": 24,
        "opt_out_wording": "ردد: إلغاء.",
    },
    "support_reply": {
        "id": "support_reply",
        "category": "support_reply",
        "copy_ar": "رد الدعم من ريكس: {message}. لفتح التفاصيل ادخل التطبيق. ررد: إلغاء.",
        "variables": {"message": 500},
        "expiry_hours": 24,
        "opt_out_wording": "ردد: إلغاء.",
    },
}


class WhatsAppPreparationError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


def whatsapp_readiness() -> dict[str, Any]:
    """Return the disabled WhatsApp preparation state without reading secrets."""
    return {
        "provider": "whatsapp",
        "mode": "preparation_only",
        "enabled": False,
        "activation_approved": False,
        "live": False,
        "network_enabled": False,
        "external_delivery": False,
        "real_account_connections": False,
        "credential_lookup": False,
        "planned_credential_env": [
            WHATSAPP_BUSINESS_ACCOUNT_ENV, WHATSAPP_ACCESS_TOKEN_ENV,
        ],
        "official_route": "meta_whatsapp_business_cloud_api",
        "conversation_window_hours": 24,
        "template_ids": sorted(TEMPLATES),
        "simulator": True,
        "durable_consent_store": False,
        "planned_capabilities": [
            "template_validation", "consent_opt_out_records",
            "conversation_window_model", "delivery_simulation",
        ],
        "blocked_capabilities": [
            "send_message", "send_media", "media_upload", "free_form_reply",
            "publish", "account_link", "contact_import", "bulk_messaging",
        ],
        "activation_blockers": [
            "owner explicit approval (CHAN-A13)",
            "official business account verification (CHAN-A13)",
            "zero-spend cost and quota review before any paid-capable route (CHAN-A12)",
            "durable consent and opt-out store with queued-message suppression (CHAN-A06)",
            "privacy, support route, and abuse-control readiness (CHAN-A13)",
            "end-to-end tests with synthetic or consenting test numbers (CHAN-A13)",
        ],
        "alternatives_offered": ["web_pwa", "telegram_test", "email", "digest"],
        "forbidden": [
            "personal_account_automation", "unofficial_library",
            "qr_session_reuse", "contact_scraping", "bulk_unsolicited",
        ],
        "non_actions": [
            "WhatsApp stays prepared and unavailable until activation approval.",
            "No credential is read, stored, logged, or sent to a browser.",
            "No network request or external message delivery is performed.",
            "No real phone number or real message body exists in this module.",
        ],
    }


def get_template(template_id: str) -> dict[str, Any]:
    template = TEMPLATES.get(template_id)
    if template is None:
        raise WhatsAppPreparationError("unknown template", "unknown_template")
    return template


def _check_value(name: str, value: Any, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WhatsAppPreparationError(
            f"variable {name} must be a non-empty string", "missing_variable"
        )
    if len(value) > maximum:
        raise WhatsAppPreparationError(
            f"variable {name} exceeds {maximum} characters", "variable_too_long"
        )
    if any(character in _UNSAFE_CHARACTERS for character in value):
        raise WhatsAppPreparationError(
            f"variable {name} contains control or bidi characters",
            "invalid_variable_content",
        )
    for pattern in _SECRET_PATTERNS:
        if pattern.search(value):
            raise WhatsAppPreparationError(
                f"variable {name} looks like credential material",
                "secret_content_forbidden",
            )
    return value


def validate_template(template_id: str, variables: dict[str, Any]) -> dict[str, Any]:
    """Validate and render one template locally; never sends anything."""
    template = get_template(template_id)
    if not isinstance(variables, dict):
        raise WhatsAppPreparationError("variables must be an object", "missing_variable")
    expected = template["variables"]
    missing = [name for name in expected if name not in variables]
    if missing:
        raise WhatsAppPreparationError(
            f"missing variables: {', '.join(sorted(missing))}", "missing_variable"
        )
    extra = [name for name in variables if name not in expected]
    if extra:
        raise WhatsAppPreparationError(
            f"unexpected variables: {', '.join(sorted(extra))}", "unexpected_variable"
        )
    cleaned = {
        name: _check_value(name, variables[name], maximum)
        for name, maximum in expected.items()
    }
    try:
        copy_text = template["copy_ar"].format(**cleaned)
    except (KeyError, ValueError) as exc:  # pragma: no cover - registry contract
        raise WhatsAppPreparationError("template copy failed", "unknown_template") from exc
    return {
        "template_id": template["id"],
        "category": template["category"],
        "copy": copy_text,
        "variables": cleaned,
        "expiry_hours": template["expiry_hours"],
        "opt_out_wording": template["opt_out_wording"],
        "bidi_safe": True,
        "mode": "local_validation_only",
        "live": False,
        "external_delivery": False,
    }


def consent_record(
    user_id: str, contact_label: str, purpose: str, surface: str,
    opted_in: bool, now: float,
) -> dict[str, Any]:
    """Build one explicit, validated opt-in/opt-out record (process-local)."""
    if not isinstance(user_id, str) or not user_id:
        raise WhatsAppPreparationError("owner is required", "invalid_consent")
    if not isinstance(contact_label, str) or not _CONTACT_LABEL.match(contact_label):
        raise WhatsAppPreparationError(
            "contact label must be a synthetic letter-led identifier, never a phone number",
            "invalid_contact_label",
        )
    if purpose not in CONSENT_PURPOSES:
        raise WhatsAppPreparationError("unsupported consent purpose", "invalid_purpose")
    if surface not in CONSENT_SURFACES:
        raise WhatsAppPreparationError("unsupported consent surface", "invalid_surface")
    if not isinstance(opted_in, bool) or not isinstance(now, (int, float)):
        raise WhatsAppPreparationError("invalid consent state", "invalid_consent")
    return {
        "owner_user_id": user_id,
        "contact_label": contact_label,
        "purpose": purpose,
        "surface": surface,
        "opted_in": opted_in,
        "decided_at": float(now),
        "mode": "preparation_record",
        "durable": False,
        "live": False,
    }


def propagate_withdrawal(
    record: dict[str, Any], queued: list[dict[str, Any]]
) -> dict[str, Any]:
    """Withdrawal suppresses that contact's queued messages (CHAN-A06)."""
    if not isinstance(record, dict) or record.get("opted_in") is not False:
        raise WhatsAppPreparationError("withdrawal needs an opted-out record", "invalid_consent")
    contact = record.get("contact_label")
    suppressed, remaining = [], []
    for message in queued:
        if not isinstance(message, dict):
            raise WhatsAppPreparationError("invalid queued message", "invalid_queue")
        target = dict(message)
        if target.get("contact_label") == contact:
            target["status"] = "suppressed_by_consent"
            suppressed.append(target)
        else:
            remaining.append(target)
    return {
        "suppressed": suppressed,
        "remaining": remaining,
        "external_delivery": False,
        "live": False,
    }


def conversation_window(opened_at: float | None, now: float) -> dict[str, Any]:
    """Model the provider-defined 24-hour window explicitly (CHAN-A07)."""
    if opened_at is None:
        return {
            "in_window": False,
            "opened_at": None,
            "expires_at": None,
            "allowed_scope": "approved_templates_only",
            "window_hours": 24,
            "live": False,
        }
    if not isinstance(opened_at, (int, float)) or not isinstance(now, (int, float)):
        raise WhatsAppPreparationError("invalid window timestamps", "invalid_window")
    expires_at = float(opened_at) + CONVERSATION_WINDOW_SECONDS
    in_window = float(now) < expires_at
    return {
        "in_window": in_window,
        "opened_at": float(opened_at),
        "expires_at": expires_at,
        "allowed_scope": "free_form_replies" if in_window else "approved_templates_only",
        "window_hours": 24,
        "live": False,
    }


def simulate_outbound(
    template_id: str, variables: dict[str, Any], *, consent: dict[str, Any],
    window: dict[str, Any], outcome: str = "accepted",
) -> dict[str, Any]:
    """Deterministic local delivery simulation; never contacts WhatsApp.

    Consent and window are hard gates: without an explicit opt-in or outside
    the 24-hour window the result is a block, whatever outcome is injected.
    The five outcomes stay separate states (CHAN-A09): provider acceptance is
    never reported as read or agreed.
    """
    if outcome not in SIMULATED_OUTCOMES:
        raise WhatsAppPreparationError("unsupported simulation outcome", "invalid_outcome")
    rendered = validate_template(template_id, variables)
    if not isinstance(consent, dict) or consent.get("opted_in") is not True:
        state = "blocked_no_consent"
    elif not isinstance(window, dict) or window.get("in_window") is not True:
        state = "blocked_outside_window"
    else:
        state = {
            "accepted": "simulated_accepted",
            "read": "simulated_read",
            "failed": "simulated_failed",
            "blocked": "simulated_blocked",
            "template_rejected": "simulated_template_rejected",
        }[outcome]
    return {
        "provider": "whatsapp",
        "template_id": rendered["template_id"],
        "copy": rendered["copy"],
        "delivery_state": state,
        "outcome_injected": outcome,
        "simulated": True,
        "mode": "simulation_only",
        "live": False,
        "network_used": False,
        "external_delivery": False,
        "note": (
            "محاكاة محلية فقط؛ لا يوجد إرسال فعلي ولا اتصال بمزود خارجي. "
            "القبول المحاكي ليس دليلاً على القراءة أو الموافقة."
        ),
    }


__all__ = [
    "CONSENT_PURPOSES",
    "CONSENT_SURFACES",
    "CONVERSATION_WINDOW_SECONDS",
    "SIMULATED_OUTCOMES",
    "TEMPLATES",
    "WHATSAPP_ACCESS_TOKEN_ENV",
    "WHATSAPP_BUSINESS_ACCOUNT_ENV",
    "WhatsAppPreparationError",
    "consent_record",
    "conversation_window",
    "get_template",
    "propagate_withdrawal",
    "simulate_outbound",
    "validate_template",
    "whatsapp_readiness",
]
