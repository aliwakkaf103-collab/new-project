"""Fictional-data tests: narrow Google scopes in disabled preparation only."""
import pytest

from rex.google_readonly import (
    GOOGLE_FORBIDDEN_SCOPES,
    GOOGLE_READ_ONLY_OPERATIONS,
    GOOGLE_READ_ONLY_SCOPE_SET,
    GOOGLE_READ_ONLY_SCOPES,
    google_operations_catalog,
    google_readonly_plan,
    google_scope_manifest,
    resolve_readonly_scope,
)
from rex.google_write import google_write_scope_blockers, resolve_write_scope
from rex.integrations import IntegrationError

BASE = "https://www.googleapis.com/auth/"
EXPECTED = {
    "calendar": (
        BASE + "calendar.calendarlist.readonly",
        BASE + "calendar.events.readonly",
        BASE + "calendar.freebusy",
    ),
    "gmail": (BASE + "gmail.metadata",),
    "drive": (BASE + "drive.metadata.readonly",),
}


def test_exact_narrow_scope_allowlist():
    assert GOOGLE_READ_ONLY_SCOPES == EXPECTED
    assert GOOGLE_READ_ONLY_SCOPE_SET == frozenset(
        scope for scopes in EXPECTED.values() for scope in scopes
    )
    assert len(GOOGLE_READ_ONLY_SCOPE_SET) == 5


def test_broad_and_write_scopes_are_forbidden_and_never_resolve():
    for scope in GOOGLE_FORBIDDEN_SCOPES:
        assert scope not in GOOGLE_READ_ONLY_SCOPE_SET
        with pytest.raises(IntegrationError):
            resolve_readonly_scope(scope)
        with pytest.raises(IntegrationError):
            resolve_write_scope(scope)
        with pytest.raises(IntegrationError):
            google_operations_catalog(scope=scope)


def test_operations_use_narrow_scopes_get_only():
    assert GOOGLE_READ_ONLY_OPERATIONS["calendar.list"]["scope"] == EXPECTED["calendar"][0]
    assert GOOGLE_READ_ONLY_OPERATIONS["calendar.events.list"]["scope"] == EXPECTED["calendar"][1]
    assert GOOGLE_READ_ONLY_OPERATIONS["gmail.list"]["scope"] == EXPECTED["gmail"][0]
    assert GOOGLE_READ_ONLY_OPERATIONS["gmail.labels.list"]["scope"] == EXPECTED["gmail"][0]
    assert GOOGLE_READ_ONLY_OPERATIONS["drive.list"]["scope"] == EXPECTED["drive"][0]
    assert all(item["method"] == "GET" for item in GOOGLE_READ_ONLY_OPERATIONS.values())


def test_manifest_and_plan_stay_disabled():
    manifest = google_scope_manifest()
    assert manifest["oauth_enabled"] is False
    assert manifest["network_enabled"] is False
    assert manifest["live"] is False
    for service, scopes in EXPECTED.items():
        assert manifest["services"][service]["scopes"] == list(scopes)
        assert manifest["services"][service]["consent"]["granted"] is False
        assert manifest["services"][service]["consent"]["write_scopes_requested"] is False
    plan = google_readonly_plan()
    assert plan["oauth_enabled"] is False and plan["live"] is False
    assert set(plan["scopes"]) <= GOOGLE_READ_ONLY_SCOPE_SET


def test_write_blockers_list_only_narrow_readonly_scopes():
    blockers = google_write_scope_blockers()
    assert blockers["requested_write_scopes"] == []
    assert set(blockers["readonly_scopes_allowed"]) == GOOGLE_READ_ONLY_SCOPE_SET
    assert not set(blockers["forbidden_write_scopes"]) & GOOGLE_READ_ONLY_SCOPE_SET
