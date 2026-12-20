"""Disabled Google write preparation: approval-gated proposal contracts.

Simulation only — no OAuth, no credentials, no network, and no executed write.
Write operations exist only as *proposals*: creating one records a pending,
owner-bound contract, executing one is refused unconditionally while the
surface is disabled, no write scope ever resolves (scope escalation is
blocked), and synthetic evidence records the refusals alongside the local
fixture targets a future write would have touched.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .google_readonly import GOOGLE_READ_ONLY_SCOPE_SET, GOOGLE_SERVICES
from .integrations import IntegrationError, fetch_provider

# Proposed write operations.  Each names the write scope it *would* require —
# a scope that never resolves while this surface is disabled.
GOOGLE_WRITE_PROPOSALS: dict[str, dict[str, Any]] = {
    "calendar.insert": {
        "provider": "calendar",
        "method": "POST",
        "endpoint": "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        "forbidden_scope": "https://www.googleapis.com/auth/calendar.events",
        "description": "create a calendar event (proposal only; never executed)",
    },
    "gmail.send": {
        "provider": "gmail",
        "method": "POST",
        "endpoint": "https://www.googleapis.com/gmail/v1/users/me/messages/send",
        "forbidden_scope": "https://www.googleapis.com/auth/gmail.send",
        "description": "send an email (proposal only; never executed)",
    },
    "drive.delete": {
        "provider": "drive",
        "method": "DELETE",
        "endpoint": "https://www.googleapis.com/drive/v3/files/{fileId}",
        "forbidden_scope": "https://www.googleapis.com/auth/drive",
        "description": "delete a file (proposal only; never executed)",
    },
}

# Scopes that would enable writes; none may ever be requested or resolved.
GOOGLE_WRITE_FORBIDDEN_SCOPES = (
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.file",
)

_WRITE_ACTIVATION_BLOCKERS = (
    "owner explicit approval; no write proposal may be created without an owner identity",
    "scope escalation from narrow readonly to any broad or write scope requires a new explicitly approved batch; it is blocked in preparation",
    "zero-spend cost and quota review before any paid-capable route (CHAN-A12)",
    "official business account verification before any real write surface (CHAN-A13)",
    "execution stays blocked in preparation: no approval flag executes a Google write",
)


def _proposal_digest(operation: str, owner_user_id: str, requested_at: float) -> str:
    payload = json.dumps(
        {"operation": operation, "owner": owner_user_id, "at": requested_at},
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def google_write_proposal_catalog() -> dict[str, Any]:
    """Approval-gated write proposal contracts; execution is blocked."""
    return {
        "provider": "google",
        "mode": "write_proposal_preparation",
        "operations": [
            {**item, "operation": name} for name, item in GOOGLE_WRITE_PROPOSALS.items()
        ],
        "proposal_lifecycle": ["pending_approval", "execution_refused"],
        "approval_required": True,
        "execution_blocked_in_preparation": True,
        "writes_executed": 0,
        "enabled": False,
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "read_only_surface": True,
        "live": False,
        "activation_blockers": list(_WRITE_ACTIVATION_BLOCKERS),
        "non_actions": [
            "No write proposal is executed and no write request is performed.",
            "No OAuth flow, credential lookup, or network request happens.",
            "No real account data is read, modified, or deleted.",
        ],
    }


def google_write_proposal(
    operation: str, *, owner_user_id: str, now: float,
) -> dict[str, Any]:
    """Create one pending, owner-bound write proposal (a contract, not an action)."""
    if operation not in GOOGLE_WRITE_PROPOSALS:
        raise IntegrationError("Google write operation is not on the proposal allowlist")
    if not isinstance(owner_user_id, str) or not owner_user_id.strip():
        raise IntegrationError("write proposal requires an owner identity")
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise IntegrationError("write proposal requires a valid timestamp")
    requested_at = float(now)
    item = GOOGLE_WRITE_PROPOSALS[operation]
    return {
        "mode": "write_proposal",
        "proposal_id": _proposal_digest(operation, owner_user_id, requested_at),
        "operation": operation,
        "provider": item["provider"],
        "method": item["method"],
        "endpoint": item["endpoint"],
        "forbidden_scope": item["forbidden_scope"],
        "owner_user_id": owner_user_id,
        "requested_at": requested_at,
        "status": "pending_approval",
        "approval_required": True,
        "execution": "blocked_in_preparation",
        "writes_executed": 0,
        "oauth_enabled": False,
        "network_enabled": False,
        "simulated": True,
        "live": False,
    }


def _validate_write_proposal(proposal: Any) -> dict[str, Any]:
    if not isinstance(proposal, dict):
        raise IntegrationError("write proposal must be an object")
    required = {
        "mode", "proposal_id", "operation", "owner_user_id", "requested_at",
        "status", "approval_required", "execution",
    }
    missing = required - set(proposal)
    if missing:
        raise IntegrationError(f"write proposal missing fields: {sorted(missing)}")
    if proposal.get("mode") != "write_proposal":
        raise IntegrationError("write proposal mode mismatch")
    operation = proposal.get("operation")
    if operation not in GOOGLE_WRITE_PROPOSALS:
        raise IntegrationError("write proposal operation is not allowlisted")
    owner = proposal.get("owner_user_id")
    requested_at = proposal.get("requested_at")
    if not isinstance(owner, str) or not owner:
        raise IntegrationError("write proposal requires an owner identity")
    if isinstance(requested_at, bool) or not isinstance(requested_at, (int, float)):
        raise IntegrationError("write proposal timestamp is invalid")
    expected = _proposal_digest(operation, owner, float(requested_at))
    if proposal.get("proposal_id") != expected:
        raise IntegrationError("write proposal id does not match its contents")
    if proposal.get("status") != "pending_approval":
        raise IntegrationError("write proposal is not pending approval")
    if proposal.get("approval_required") is not True:
        raise IntegrationError("write proposal must require approval")
    if proposal.get("execution") != "blocked_in_preparation":
        raise IntegrationError("write proposal execution field is invalid")
    return proposal


def execute_write_proposal(proposal: Any, *, approved: bool = False) -> dict[str, Any]:
    """Refuse every write execution attempt while the surface is disabled.

    The proposal is validated first so tampering fails as an invalid
    proposal; a valid proposal is then refused unconditionally — no approval
    flag executes a Google write during preparation.
    """
    _validate_write_proposal(proposal)
    if not isinstance(approved, bool):
        raise IntegrationError("approval flag must be a boolean")
    raise IntegrationError(
        "write execution is blocked in preparation; no approval flag "
        "executes a Google write"
    )


def resolve_write_scope(scope: Any) -> str:
    """Fail closed: no scope ever resolves for a Google write operation."""
    raise IntegrationError(
        "no scope resolves for Google write operations in preparation; "
        "write scope escalation from the readonly allowlist is blocked"
    )


def google_write_scope_blockers(scope: str | None = None) -> dict[str, Any]:
    """Scope escalation blockers; supplying any scope fails closed."""
    if scope is not None:
        resolve_write_scope(scope)
    return {
        "provider": "google",
        "mode": "write_scope_blockers",
        "requested_write_scopes": [],
        "readonly_scopes_allowed": sorted(GOOGLE_READ_ONLY_SCOPE_SET),
        "forbidden_write_scopes": list(GOOGLE_WRITE_FORBIDDEN_SCOPES),
        "escalation_policy": (
            "no scope escalation: expanding the readonly allowlist to any "
            "write scope requires a new explicitly approved batch and is "
            "blocked in preparation"
        ),
        "fail_closed": (
            "resolve_write_scope rejects every input — write scopes, readonly "
            "scopes, empty, and non-string values alike"
        ),
        "approval_required": True,
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "live": False,
        "activation_blockers": list(_WRITE_ACTIVATION_BLOCKERS),
        "non_actions": [
            "No write scope is requested, resolved, or exchanged.",
            "No OAuth flow or credential lookup happens.",
            "No network request is performed.",
        ],
    }


def google_write_evidence(now: float) -> dict[str, Any]:
    """Record refusal evidence for every write proposal over synthetic fixtures."""
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise IntegrationError("write evidence requires a valid timestamp")
    proposals = []
    for operation in GOOGLE_WRITE_PROPOSALS:
        proposal = google_write_proposal(
            operation, owner_user_id="synthetic-owner", now=now,
        )
        refusal: str | None = None
        try:
            execute_write_proposal(proposal, approved=True)
        except IntegrationError as exc:
            refusal = str(exc)
        proposals.append(
            {
                "operation": operation,
                "proposal_id": proposal["proposal_id"],
                "status": proposal["status"],
                "execution_refused": refusal is not None,
                "refusal_reason": refusal,
                "writes_executed": 0,
            }
        )
    fixture_targets: dict[str, Any] = {}
    for service in GOOGLE_SERVICES:
        result = fetch_provider(service, "complete", now)
        items = result.get("items", [])
        fixture_targets[service] = {
            "source": result.get("source"),
            "synthetic": True,
            "item_count": len(items),
            "item_ids": [item.get("id") for item in items],
            "real_account_data": False,
        }
    all_refused = all(item["execution_refused"] for item in proposals)
    return {
        "provider": "google",
        "mode": "write_evidence",
        "proposals": proposals,
        "summary": {
            "proposals_created": len(proposals),
            "executions_attempted": len(proposals),
            "executions_refused": sum(
                1 for item in proposals if item["execution_refused"]
            ),
            "writes_executed": 0,
            "all_refused": all_refused,
        },
        "fixture_targets": fixture_targets,
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "external_delivery": False,
        "live": False,
        "note": (
            "Evidence that every write proposal is refused during preparation "
            "and that only synthetic fixtures would have been touched; no "
            "write, OAuth flow, credential read, or network call happened."
        ),
    }


__all__ = [
    "GOOGLE_WRITE_FORBIDDEN_SCOPES",
    "GOOGLE_WRITE_PROPOSALS",
    "execute_write_proposal",
    "google_write_evidence",
    "google_write_proposal",
    "google_write_proposal_catalog",
    "google_write_scope_blockers",
    "resolve_write_scope",
]
