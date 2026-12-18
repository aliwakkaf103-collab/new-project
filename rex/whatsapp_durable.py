"""Durable WhatsApp consent preparation: store design, withdrawal evidence,
template lifecycle.

Simulation only — no sending, no credentials, no network, and no database
write.  This module *designs* the future owner/purpose-bound durable consent
store (schema, indexes, invariants, fail-closed row validation) without
creating it, records withdrawal-propagation evidence over synthetic queues,
and defines the template lifecycle state machine whose ``active`` state is
unreachable until an explicitly approved activation batch.
"""
from __future__ import annotations

import math
from typing import Any

from .whatsapp import (
    _CONTACT_LABEL,
    CONSENT_PURPOSES,
    CONSENT_SURFACES,
    TEMPLATES,
    WhatsAppPreparationError,
    consent_record,
    get_template,
    propagate_withdrawal,
    validate_template,
)

CONSENT_STORE_TARGET_SCHEMA_VERSION = 8  # current store schema is v7

CONSENT_RECORD_STATES = ("opted_in", "opted_out")

TEMPLATE_LIFECYCLE_STATES = (
    "draft",
    "validated",
    "approval_pending",
    "approved",
    "active",
    "paused",
    "retired",
)

# The full designed state machine; ``active`` is designed but unreachable
# during preparation (transition_template refuses it unconditionally).
_TEMPLATE_DESIGN_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"validated", "retired"},
    "validated": {"draft", "approval_pending", "retired"},
    "approval_pending": {"validated", "approved", "retired"},
    "approved": {"active", "paused", "retired"},
    "active": {"paused", "retired"},
    "paused": {"active", "retired"},
    "retired": set(),
}

# Shipped sample values used only to prove local validation; never sent.
_SAMPLE_VARIABLES: dict[str, dict[str, str]] = {
    "reminder": {"title": "اشرب مي", "due_local": "2026-12-19 09:00"},
    "approval_request": {"title": "حذف مهمة قديمة"},
    "task_completion": {"title": "تجديد الرخصة"},
    "delivery_update": {"status": "تم", "item": "طلب محلي"},
    "support_reply": {"message": "تم فتح التذكرة"},
}

_CONSENT_ROW_FIELDS = (
    "owner_user_id",
    "contact_label",
    "purpose",
    "surface",
    "opted_in",
    "decided_at",
)


def consent_store_design() -> dict[str, Any]:
    """Design for the future durable, owner/purpose-bound consent store.

    Nothing is created or written: this is schema, indexes, invariants, and
    activation blockers for a later explicitly approved batch (CHAN-A06).
    """
    return {
        "provider": "whatsapp",
        "mode": "durable_consent_store_design",
        "implemented": False,
        "durable_records_written": 0,
        "storage_today": "process_local_preparation_records_only",
        "schema": {
            "tables": [
                {
                    "name": "whatsapp_consent",
                    "purpose": "current consent state per exact owner/purpose/contact triple",
                    "columns": [
                        {"name": "id", "type": "TEXT", "constraints": "PRIMARY KEY"},
                        {"name": "owner_user_id", "type": "TEXT", "constraints": "NOT NULL"},
                        {
                            "name": "contact_label",
                            "type": "TEXT",
                            "constraints": "NOT NULL — synthetic letter-led label, never a phone number",
                        },
                        {
                            "name": "purpose",
                            "type": "TEXT",
                            "constraints": (
                                "NOT NULL CHECK (purpose IN "
                                + ", ".join(f"'{p}'" for p in CONSENT_PURPOSES)
                                + ")"
                            ),
                        },
                        {
                            "name": "surface",
                            "type": "TEXT",
                            "constraints": (
                                "NOT NULL CHECK (surface IN "
                                + ", ".join(f"'{s}'" for s in CONSENT_SURFACES)
                                + ")"
                            ),
                        },
                        {
                            "name": "opted_in",
                            "type": "INTEGER",
                            "constraints": "NOT NULL CHECK (opted_in IN (0, 1))",
                        },
                        {"name": "decided_at", "type": "REAL", "constraints": "NOT NULL"},
                        {"name": "recorded_at", "type": "REAL", "constraints": "NOT NULL"},
                        {"name": "source", "type": "TEXT", "constraints": "NOT NULL"},
                    ],
                },
                {
                    "name": "whatsapp_consent_event",
                    "purpose": "append-only audit of every consent decision (before/after)",
                    "columns": [
                        {"name": "event_id", "type": "TEXT", "constraints": "PRIMARY KEY"},
                        {"name": "consent_id", "type": "TEXT", "constraints": "NOT NULL"},
                        {"name": "owner_user_id", "type": "TEXT", "constraints": "NOT NULL"},
                        {"name": "purpose", "type": "TEXT", "constraints": "NOT NULL"},
                        {"name": "contact_label", "type": "TEXT", "constraints": "NOT NULL"},
                        {"name": "from_opted_in", "type": "INTEGER", "constraints": "NOT NULL"},
                        {"name": "to_opted_in", "type": "INTEGER", "constraints": "NOT NULL"},
                        {"name": "actor", "type": "TEXT", "constraints": "NOT NULL"},
                        {"name": "occurred_at", "type": "REAL", "constraints": "NOT NULL"},
                    ],
                },
            ],
            "indexes": [
                {
                    "name": "uq_consent_triple",
                    "table": "whatsapp_consent",
                    "definition": "UNIQUE (owner_user_id, purpose, contact_label)",
                    "why": (
                        "one current row per exact triple; consent for one owner "
                        "or purpose can never satisfy another"
                    ),
                },
                {
                    "name": "idx_consent_owner_purpose",
                    "table": "whatsapp_consent",
                    "definition": "INDEX (owner_user_id, purpose)",
                    "why": "scoped withdrawal lookup without scanning other owners",
                },
                {
                    "name": "idx_consent_event_triple",
                    "table": "whatsapp_consent_event",
                    "definition": "INDEX (owner_user_id, purpose, contact_label)",
                    "why": "audit reads stay scoped to the same triple",
                },
            ],
        },
        "invariants": [
            "every row binds owner_user_id, purpose, and contact_label; a row missing any of the three is rejected",
            "purpose and surface are CHECK-allowlisted; unknown values fail closed",
            "withdrawal updates only the exact (owner, purpose, contact) triple and appends an event row",
            "opted_in=0 rows are retained as revocation evidence and never deleted",
            "queued-message suppression reads the same triple before any send (CHAN-A06)",
            "no phone number or real contact identifier is stored",
        ],
        "record_states": list(CONSENT_RECORD_STATES),
        "fail_closed_rules": [
            "validate_consent_row rejects rows missing owner, purpose, or contact",
            "unknown purpose or surface is rejected",
            "non-boolean opted_in and non-finite decided_at are rejected",
            "unknown extra fields are rejected",
        ],
        "migration": {
            "from_schema_version": 7,
            "to_schema_version": CONSENT_STORE_TARGET_SCHEMA_VERSION,
            "status": "designed_not_applied",
        },
        "activation_blockers": [
            "owner explicit approval before the store is created (CHAN-A06)",
            "store implementation and migration tested in their own batch",
            "withdrawal propagation evidence re-run against the real store",
            "zero-spend cost and quota review; free-only, no paid fallback",
        ],
        "network_enabled": False,
        "credential_lookup": False,
        "sending": False,
        "messages_sent": 0,
        "live": False,
        "non_actions": [
            "No table is created and no row is written.",
            "No credential is read, stored, or logged.",
            "No network request or message send is performed.",
        ],
    }


def validate_consent_row(row: Any) -> dict[str, Any]:
    """Fail closed on any row that violates the designed store invariants."""
    if not isinstance(row, dict):
        raise WhatsAppPreparationError(
            "consent row must be an object", "invalid_consent_row"
        )
    unknown = set(row) - set(_CONSENT_ROW_FIELDS)
    if unknown:
        raise WhatsAppPreparationError(
            f"unknown consent row fields: {sorted(unknown)}", "invalid_consent_row"
        )
    missing = set(_CONSENT_ROW_FIELDS) - set(row)
    if missing:
        raise WhatsAppPreparationError(
            f"missing consent row fields: {sorted(missing)}", "invalid_consent_row"
        )
    owner = row["owner_user_id"]
    if not isinstance(owner, str) or not owner or len(owner) > 64:
        raise WhatsAppPreparationError(
            "consent row requires an owner", "invalid_consent_row"
        )
    # Owner ids are synthetic local identifiers; phone-shaped values are
    # rejected outright (no phone number may enter the store).
    if owner.startswith("+") or owner.lstrip("+").isdigit():
        raise WhatsAppPreparationError(
            "consent row owner must never be a phone number", "invalid_consent_row"
        )
    contact = row["contact_label"]
    if not isinstance(contact, str) or not _CONTACT_LABEL.match(contact):
        raise WhatsAppPreparationError(
            "contact label must be a synthetic letter-led identifier, never a phone number",
            "invalid_consent_row",
        )
    if row["purpose"] not in CONSENT_PURPOSES:
        raise WhatsAppPreparationError(
            "consent row purpose is not allowlisted", "invalid_consent_row"
        )
    if row["surface"] not in CONSENT_SURFACES:
        raise WhatsAppPreparationError(
            "consent row surface is not allowlisted", "invalid_consent_row"
        )
    if not isinstance(row["opted_in"], bool):
        raise WhatsAppPreparationError(
            "consent row opted_in must be a boolean", "invalid_consent_row"
        )
    decided = row["decided_at"]
    if (
        isinstance(decided, bool)
        or not isinstance(decided, (int, float))
        or not math.isfinite(float(decided))
        or float(decided) < 0
    ):
        raise WhatsAppPreparationError(
            "consent row decided_at must be finite epoch seconds", "invalid_consent_row"
        )
    return dict(row)


def _scenario(name: str, expected: str, run) -> dict[str, Any]:
    """Run one evidence scenario and record what actually happened."""
    try:
        observed = run()
    except WhatsAppPreparationError as exc:
        return {
            "name": name,
            "expected": expected,
            "observed": f"raised:{exc.code}",
            "status": "passed" if expected == f"raised:{exc.code}" else "failed",
        }
    return {
        "name": name,
        "expected": expected,
        "observed": observed,
        "status": "passed" if expected == observed else "failed",
    }


def withdrawal_evidence(now: float) -> dict[str, Any]:
    """Run prepared withdrawal rules over synthetic queues and record evidence."""
    withdrawn = consent_record(
        "owner-1", "tester-a", "reminder", "in_app", False, now,
    )
    queue = [
        {"id": "q1", "owner_user_id": "owner-1", "purpose": "reminder", "contact_label": "tester-a", "status": "queued"},
        {"id": "q2", "owner_user_id": "owner-1", "purpose": "reminder", "contact_label": "tester-a", "status": "queued"},
        {"id": "q3", "owner_user_id": "owner-1", "purpose": "reminder", "contact_label": "tester-b", "status": "queued"},
        {"id": "q4", "owner_user_id": "owner-1", "purpose": "support_reply", "contact_label": "tester-a", "status": "queued"},
        {"id": "q5", "owner_user_id": "owner-2", "purpose": "reminder", "contact_label": "tester-a", "status": "queued"},
        {"id": "q6", "owner_user_id": "owner-1", "purpose": "approval_request", "contact_label": "tester-a", "status": "queued"},
    ]

    def scoped() -> str:
        result = propagate_withdrawal(withdrawn, queue)
        suppressed = sorted(item["id"] for item in result["suppressed"])
        remaining = sorted(item["id"] for item in result["remaining"])
        if suppressed != ["q1", "q2"] or remaining != ["q3", "q4", "q5", "q6"]:
            return f"unexpected:{suppressed}:{remaining}"
        if result["external_delivery"] is not False:
            return "unexpected_external_delivery"
        return "suppressed=q1,q2;remaining=q3,q4,q5,q6;external=false"

    scenarios = [
        _scenario(
            "scoped_triple_suppression", "suppressed=q1,q2;remaining=q3,q4,q5,q6;external=false",
            scoped,
        ),
        _scenario(
            "missing_owner_fails_closed", "raised:invalid_queue",
            lambda: propagate_withdrawal(withdrawn, [{"purpose": "reminder", "contact_label": "tester-a"}]) and "no_raise",
        ),
        _scenario(
            "missing_purpose_fails_closed", "raised:invalid_queue",
            lambda: propagate_withdrawal(withdrawn, [{"owner_user_id": "owner-1", "contact_label": "tester-a"}]) and "no_raise",
        ),
        _scenario(
            "missing_contact_label_fails_closed", "raised:invalid_contact_label",
            lambda: propagate_withdrawal(
                {"opted_in": False, "owner_user_id": "owner-1", "purpose": "reminder"}, queue[:1],
            ) and "no_raise",
        ),
        _scenario(
            "opted_in_record_rejected", "raised:invalid_consent",
            lambda: propagate_withdrawal(
                consent_record("owner-1", "tester-a", "reminder", "in_app", True, now), queue[:1],
            ) and "no_raise",
        ),
    ]
    passed = sum(1 for item in scenarios if item["status"] == "passed")
    suppressed_total = 2 if scenarios[0]["status"] == "passed" else 0
    return {
        "provider": "whatsapp",
        "mode": "withdrawal_evidence",
        "scenarios": scenarios,
        "summary": {
            "scenarios_run": len(scenarios),
            "scenarios_passed": passed,
            "fail_closed_incidents": sum(
                1 for item in scenarios if item["observed"].startswith("raised:")
            ),
            "messages_suppressed": suppressed_total,
            "messages_remaining": 4 if scenarios[0]["status"] == "passed" else 0,
            "all_passed": passed == len(scenarios),
        },
        "durable_records_written": 0,
        "sending": False,
        "messages_sent": 0,
        "network_enabled": False,
        "credential_lookup": False,
        "external_delivery": False,
        "live": False,
        "note": (
            "Evidence for the prepared propagation rules over synthetic queues; "
            "no message is sent, no record is written, and no network is used."
        ),
    }


def template_lifecycle() -> dict[str, Any]:
    """Template lifecycle manifest; current states are measured, not asserted."""
    current_states: dict[str, str] = {}
    for template_id in TEMPLATES:
        try:
            validate_template(template_id, _SAMPLE_VARIABLES[template_id])
        except WhatsAppPreparationError:
            current_states[template_id] = "draft"
        else:
            current_states[template_id] = "validated"
    return {
        "provider": "whatsapp",
        "mode": "template_lifecycle_preparation",
        "states": list(TEMPLATE_LIFECYCLE_STATES),
        "current_states": current_states,
        "current_state_basis": (
            "each shipped template renders through local validate_template "
            "with shipped sample variables; none is approved or active"
        ),
        "design_transitions": {
            state: sorted(targets) for state, targets in _TEMPLATE_DESIGN_TRANSITIONS.items()
        },
        "unreachable_in_preparation": ["active"],
        "retired_terminal": True,
        "rules": [
            "active is unreachable: transition_template refuses it regardless of approval flags (activation batch only)",
            "approval_pending to approved requires an explicit simulated approval flag and never activates anything",
            "retired is terminal",
            "every transition is a simulated label; no template is published or sent",
        ],
        "sending": False,
        "messages_sent": 0,
        "network_enabled": False,
        "credential_lookup": False,
        "external_delivery": False,
        "live": False,
        "activation_blockers": [
            "owner explicit activation approval",
            "official business account verification (CHAN-A13)",
            "zero-spend cost and quota review before any paid-capable route (CHAN-A12)",
            "active state gated on the explicit activation batch",
        ],
        "non_actions": [
            "No template is activated, published, or sent.",
            "No credential is read.",
            "No network request is performed.",
        ],
    }


def transition_template(
    template_id: str, from_state: str, to_state: str, *, approved: bool = False,
) -> dict[str, Any]:
    """Simulate one template lifecycle transition; activation always fails closed."""
    get_template(template_id)
    if from_state not in TEMPLATE_LIFECYCLE_STATES or to_state not in TEMPLATE_LIFECYCLE_STATES:
        raise WhatsAppPreparationError(
            "unknown lifecycle state", "invalid_transition"
        )
    if from_state == to_state:
        raise WhatsAppPreparationError(
            "no-op lifecycle transition", "invalid_transition"
        )
    if to_state == "active":
        raise WhatsAppPreparationError(
            "active state is unreachable until the explicit activation batch; "
            "no approval flag can activate a template",
            "activation_blocked",
        )
    if to_state not in _TEMPLATE_DESIGN_TRANSITIONS[from_state]:
        raise WhatsAppPreparationError(
            f"transition {from_state} -> {to_state} is not allowed",
            "invalid_transition",
        )
    if to_state == "approved" and approved is not True:
        raise WhatsAppPreparationError(
            "approval_pending to approved requires the explicit approval flag",
            "approval_required",
        )
    return {
        "template_id": template_id,
        "from_state": from_state,
        "to_state": to_state,
        "simulated": True,
        "approval_flag": approved,
        "activated": False,
        "sending": False,
        "messages_sent": 0,
        "network_enabled": False,
        "external_delivery": False,
        "live": False,
        "note": (
            "simulated lifecycle transition; no template becomes active and "
            "nothing is published or sent"
        ),
    }


__all__ = [
    "CONSENT_RECORD_STATES",
    "CONSENT_STORE_TARGET_SCHEMA_VERSION",
    "TEMPLATE_LIFECYCLE_STATES",
    "consent_store_design",
    "template_lifecycle",
    "transition_template",
    "validate_consent_row",
    "withdrawal_evidence",
]
