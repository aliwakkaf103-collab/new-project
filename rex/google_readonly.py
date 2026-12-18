"""Read-only Google integration preparation without OAuth or network I/O.

This module is a policy manifest for a future, separately approved integration.
It does not create authorization URLs, read environment credentials, contact
Google, or expose write operations.  Existing Calendar/Gmail/Drive fixtures in
``integrations.py`` remain synthetic and are the only data sources available here.
"""
from __future__ import annotations

from typing import Any

from .integrations import IntegrationError

# Proposed least-privilege scopes for a future explicitly approved integration.
# These constants do not assert that a Google OAuth client or consent screen exists.
GOOGLE_READ_ONLY_SCOPES = {
    "calendar": "https://www.googleapis.com/auth/calendar.readonly",
    "gmail": "https://www.googleapis.com/auth/gmail.readonly",
    "drive": "https://www.googleapis.com/auth/drive.readonly",
}

GOOGLE_READ_ONLY_OPERATIONS = {
    "calendar.list": {
        "provider": "calendar",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["calendar"],
        "endpoint": "https://www.googleapis.com/calendar/v3/users/me/calendarList",
    },
    "gmail.list": {
        "provider": "gmail",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["gmail"],
        "endpoint": "https://www.googleapis.com/gmail/v1/users/me/messages",
    },
    "drive.list": {
        "provider": "drive",
        "method": "GET",
        "scope": GOOGLE_READ_ONLY_SCOPES["drive"],
        "endpoint": "https://www.googleapis.com/drive/v3/files",
    },
}


def google_readonly_plan(operation: str | None = None) -> dict[str, Any]:
    """Return a disabled preparation plan, optionally for one allowlisted read."""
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
        "real_account_connections": False,
        "read_only": True,
        "operations": operations,
        "scopes": scopes,
        "synthetic_fixtures": ["calendar", "gmail", "drive"],
        "non_actions": [
            "No OAuth flow or network request is performed.",
            "No real Google account is linked.",
            "No write, send, delete, publish, or account-linking operation is allowed.",
        ],
    }


__all__ = [
    "GOOGLE_READ_ONLY_OPERATIONS",
    "GOOGLE_READ_ONLY_SCOPES",
    "google_readonly_plan",
]
