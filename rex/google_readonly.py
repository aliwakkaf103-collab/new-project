"""Read-only Google integration preparation without OAuth or network I/O.

This module is a policy manifest for a future, separately approved integration.
It does not create authorization URLs, read environment credentials, contact
Google, or expose write operations.  Existing Calendar/Gmail/Drive fixtures in
``integrations.py`` remain synthetic and are the only data sources available
here; this batch deepens the surface with per-service readonly scope manifests
(with consent state and activation blockers), GET-only operation catalogs that
fail closed on unknown services or scopes, and synthetic fixture evidence.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .integrations import IntegrationError, fetch_provider

# Narrow least-privilege scopes for a future explicitly approved integration,
# matching the disabled simulator surface.  Metadata scopes never expose
# message or file bodies.  These constants do not assert that a Google OAuth
# client or consent screen exists, and nothing here requests consent.
GOOGLE_READ_ONLY_SCOPES = {
    "calendar": (
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events.readonly",
        "https://www.googleapis.com/auth/calendar.freebusy",
    ),
    "gmail": ("https://www.googleapis.com/auth/gmail.metadata",),
    "drive": ("https://www.googleapis.com/auth/drive.metadata.readonly",),
}

GOOGLE_READ_ONLY_SCOPE_SET = frozenset(
    scope for scopes in GOOGLE_READ_ONLY_SCOPES.values() for scope in scopes
)

# Broad read scopes and every write scope are forbidden in this preparation:
# they never resolve, and requesting one requires a new approved batch.
GOOGLE_FORBIDDEN_SCOPES = (
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.file",
)

GOOGLE_SERVICES = ("calendar", "gmail", "drive")

GOOGLE_READ_ONLY_OPERATIONS = {
    "calendar.list": {
        "provider": "calendar",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["calendar"][0],
        "endpoint": "https://www.googleapis.com/calendar/v3/users/me/calendarList",
    },
    "calendar.events.list": {
        "provider": "calendar",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["calendar"][1],
        "endpoint": "https://www.googleapis.com/calendar/v3/calendars/primary/events",
    },
    "gmail.list": {
        "provider": "gmail",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["gmail"][0],
        "endpoint": "https://www.googleapis.com/gmail/v1/users/me/messages",
    },
    "gmail.labels.list": {
        "provider": "gmail",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["gmail"][0],
        "endpoint": "https://www.googleapis.com/gmail/v1/users/me/labels",
    },
    "drive.list": {
        "provider": "drive",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["drive"][0],
        "endpoint": "https://www.googleapis.com/drive/v3/files",
    },
}

# Actions that can never appear in this preparation surface, in any service.
GOOGLE_BLOCKED_OPERATIONS = (
    "insert", "create", "update", "patch", "delete", "trash", "send",
    "publish", "share", "upload", "move", "modify_labels", "empty_trash",
)

_GOOGLE_ACTIVATION_BLOCKERS = (
    "owner explicit approval; no OAuth, consent, or connection without it",
    "free-only zero-spend route with no paid fallback",
    "narrow metadata/list readonly scopes only; broad readonly and write, send, or delete scopes may never be requested",
    "synthetic fixture evidence recorded before any real-account test",
    "credential handling and network review before a first live request; none exists today",
)


def validate_readonly_catalog(catalog: dict[str, Any] | None = None) -> None:
    """Fail closed if any operation is not GET on an allowlisted readonly scope.

    Called with no argument this validates the shipped catalog; a caller-supplied
    catalog (tests) is validated against the same rules.
    """
    operations = GOOGLE_READ_ONLY_OPERATIONS if catalog is None else catalog
    if not isinstance(operations, dict) or not operations:
        raise IntegrationError("read-only operation catalog is empty")
    allowed_scopes = GOOGLE_READ_ONLY_SCOPE_SET
    for name, item in operations.items():
        if not isinstance(item, dict):
            raise IntegrationError("operation entry is malformed")
        if item.get("method") != "GET":
            raise IntegrationError(f"operation {name} is not GET-only")
        if item.get("scope") not in allowed_scopes:
            raise IntegrationError(f"operation {name} is outside the readonly scope allowlist")
        endpoint = item.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint.startswith("https://www.googleapis.com/"):
            raise IntegrationError(f"operation {name} endpoint is not a Google API URL")


def resolve_readonly_scope(scope: str) -> str:
    """Resolve a scope against the readonly allowlist; everything else fails closed."""
    if not isinstance(scope, str) or scope not in GOOGLE_READ_ONLY_SCOPE_SET:
        raise IntegrationError("scope is not on the Google read-only allowlist")
    return scope


def _service_manifest(service: str) -> dict[str, Any]:
    scopes = list(GOOGLE_READ_ONLY_SCOPES[service])
    scope = scopes[0]
    operations = [
        {**item, "operation": name}
        for name, item in GOOGLE_READ_ONLY_OPERATIONS.items()
        if item["provider"] == service
    ]
    return {
        "service": service,
        "scopes": scopes,
        "scope": scope,
        "scope_mode": "least_privilege_readonly",
        "method_allowlist": ["GET"],
        "operations": operations,
        "blocked_operations": list(GOOGLE_BLOCKED_OPERATIONS),
        "consent": {
            "required": True,
            "granted": False,
            "status": "not_requested",
            "grant_surface": "disabled_pending_activation",
            "revocable_when_granted": True,
            "write_scopes_requested": False,
        },
        "activation_blockers": [
            *_GOOGLE_ACTIVATION_BLOCKERS,
            f"{service} access is limited to {', '.join(scopes)}; any scope expansion "
            "requires a new explicitly approved batch",
        ],
        "fixture_evidence": {
            "source": f"synthetic://{service}",
            "real_account_data": False,
        },
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "real_account_connections": False,
        "read_only": True,
        "live": False,
    }


def google_scope_manifest(service: str | None = None) -> dict[str, Any]:
    """Per-service readonly scope manifests; an unknown service fails closed."""
    validate_readonly_catalog()
    if service is None:
        selected = GOOGLE_SERVICES
    elif service in GOOGLE_SERVICES:
        selected = (service,)
    else:
        raise IntegrationError("unknown Google service")
    return {
        "provider": "google",
        "mode": "scope_manifests",
        "services": {name: _service_manifest(name) for name in selected},
        "oauth_enabled": False,
        "network_enabled": False,
        "live": False,
        "fail_closed": "unknown services and scopes are rejected",
    }


def google_operations_catalog(
    service: str | None = None, scope: str | None = None,
) -> dict[str, Any]:
    """GET-only operation catalog; unknown service or scope fails closed."""
    validate_readonly_catalog()
    if service is not None and service not in GOOGLE_SERVICES:
        raise IntegrationError("unknown Google service")
    if scope is not None:
        scope = resolve_readonly_scope(scope)
    names = [
        name for name, item in GOOGLE_READ_ONLY_OPERATIONS.items()
        if (service is None or item["provider"] == service)
        and (scope is None or item["scope"] == scope)
    ]
    operations = [{**GOOGLE_READ_ONLY_OPERATIONS[name], "operation": name} for name in names]
    return {
        "provider": "google",
        "mode": "operation_catalog",
        "methods_allowed": ["GET"],
        "service": service,
        "scopes": scopes,
        "scope": scope,
        "operations": operations,
        "write_operations_allowed": False,
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "live": False,
        "fail_closed": "unknown services, scopes, and operations are rejected",
    }


def google_readonly_plan(operation: str | None = None) -> dict[str, Any]:
    """Return a disabled preparation plan, optionally for one allowlisted read."""
    validate_readonly_catalog()
    if operation is not None and operation not in GOOGLE_READ_ONLY_OPERATIONS:
        raise IntegrationError("Google operation is not on the read-only allowlist")
    names = [operation] if operation is not None else list(GOOGLE_READ_ONLY_OPERATIONS)
    operations = []
    for name in names:
        item = dict(GOOGLE_READ_ONLY_OPERATIONS[name])
        item["operation"] = name
        operations.append(item)
    scopes = sorted({item["scope"] for item in operations})
    return {
        "provider": "google",
        "mode": "preparation_only",
        "live": False,
        "data_only": True,
        "network_enabled": False,
        "oauth_enabled": False,
        "credential_lookup": False,
        "real_account_connections": False,
        "read_only": True,
        "operations": operations,
        "scopes": scopes,
        "synthetic_fixtures": ["calendar", "gmail", "drive"],
        "consent_required": True,
        "consent_granted": False,
        "activation_blockers": list(_GOOGLE_ACTIVATION_BLOCKERS),
        "non_actions": [
            "No OAuth flow or network request is performed.",
            "No real Google account is linked.",
            "No write, send, delete, publish, or account-linking operation is allowed.",
        ],
    }


def synthetic_fixture_evidence(now: float) -> dict[str, Any]:
    """Evidence that the only data sources are local synthetic fixtures.

    Runs the local fixture factory for each service and records counts, item
    ids, and a deterministic payload hash — proving what the readonly
    preparation would read, without any account, credential, or network call.
    """
    validate_readonly_catalog()
    services: dict[str, Any] = {}
    for service in GOOGLE_SERVICES:
        result = fetch_provider(service, "complete", now)
        items = result.get("items", [])
        payload = json.dumps(result, sort_keys=True, ensure_ascii=False).encode("utf-8")
        services[service] = {
            "scenario": "complete",
            "synthetic": True,
            "source": result.get("source"),
            "mode": result.get("mode"),
            "status": result.get("status"),
            "item_count": len(items),
            "item_ids": [item.get("id") for item in items],
            "payload_sha256": hashlib.sha256(payload).hexdigest(),
            "real_account_data": False,
            "network_used": False,
            "live": False,
        }
    return {
        "provider": "google",
        "mode": "synthetic_fixture_evidence",
        "fixture_origin": "rex.integrations local fixtures",
        "services": services,
        "oauth_enabled": False,
        "credential_lookup": False,
        "network_enabled": False,
        "real_account_connections": False,
        "live": False,
        "note": (
            "Evidence that readonly preparation reads only synthetic fixtures; "
            "this is not an accuracy, account, or live-integration claim."
        ),
    }


# Fail closed at import: a broken shipped catalog must never load silently.
validate_readonly_catalog()


__all__ = [
    "GOOGLE_BLOCKED_OPERATIONS",
    "GOOGLE_FORBIDDEN_SCOPES",
    "GOOGLE_READ_ONLY_SCOPE_SET",
    "GOOGLE_READ_ONLY_OPERATIONS",
    "GOOGLE_READ_ONLY_SCOPES",
    "GOOGLE_SERVICES",
    "google_operations_catalog",
    "google_readonly_plan",
    "google_scope_manifest",
    "resolve_readonly_scope",
    "synthetic_fixture_evidence",
    "validate_readonly_catalog",
]
