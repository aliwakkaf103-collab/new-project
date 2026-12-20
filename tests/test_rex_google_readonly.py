from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.google_readonly import (
    GOOGLE_READ_ONLY_OPERATIONS,
    GOOGLE_READ_ONLY_SCOPE_SET,
    GOOGLE_READ_ONLY_SCOPES,
    google_readonly_plan,
)
from rex.integrations import IntegrationError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_google_plan_is_read_only_disabled_and_allowlisted():
    plan = google_readonly_plan()
    assert plan["mode"] == "preparation_only"
    assert plan["live"] is False
    assert plan["network_enabled"] is False
    assert plan["oauth_enabled"] is False
    assert plan["real_account_connections"] is False
    assert plan["read_only"] is True
    assert set(plan["scopes"]) <= GOOGLE_READ_ONLY_SCOPE_SET
    assert len(plan["operations"]) == len(GOOGLE_READ_ONLY_OPERATIONS)
    assert all(item["method"] == "GET" for item in plan["operations"])
    assert all(item["scope"] in GOOGLE_READ_ONLY_SCOPE_SET for item in plan["operations"])
    assert all(item["endpoint"].startswith("https://www.googleapis.com/") for item in plan["operations"])


def test_google_plan_can_select_one_read_and_rejects_writes():
    selected = google_readonly_plan("calendar.list")
    assert [item["operation"] for item in selected["operations"]] == ["calendar.list"]
    assert selected["scopes"] == [GOOGLE_READ_ONLY_SCOPES["calendar"][0]]
    for operation in ("calendar.insert", "gmail.send", "drive.delete", "unknown"):
        with pytest.raises(IntegrationError):
            google_readonly_plan(operation)


def test_google_readiness_api_requires_auth_and_never_links_account(monkeypatch):
    monkeypatch.delenv("REX_STORAGE_KEY", raising=False)
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/integrations/google/readiness").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "google-readiness", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        response = client.get("/api/integrations/google/readiness?operation=calendar.list")
        assert response.status_code == 200
        payload = response.json()
        assert payload["live"] is False
        assert payload["oauth_enabled"] is False
        assert payload["real_account_connections"] is False
        assert payload["operations"][0]["method"] == "GET"
        assert client.get(
            "/api/integrations/google/readiness?operation=calendar.insert"
        ).status_code == 422


def test_service_scope_manifests_carry_consent_and_activation_blockers():
    from rex.google_readonly import (
        GOOGLE_BLOCKED_OPERATIONS,
        GOOGLE_SERVICES,
        google_scope_manifest,
    )

    manifests = google_scope_manifest()
    assert set(manifests["services"]) == set(GOOGLE_SERVICES)
    assert manifests["oauth_enabled"] is False
    assert manifests["network_enabled"] is False
    assert manifests["live"] is False

    for service in GOOGLE_SERVICES:
        manifest = manifests["services"][service]
        assert manifest["scopes"] == list(GOOGLE_READ_ONLY_SCOPES[service])
        assert manifest["scope"] == GOOGLE_READ_ONLY_SCOPES[service][0]
        assert manifest["method_allowlist"] == ["GET"]
        assert all(item["method"] == "GET" for item in manifest["operations"])
        assert manifest["operations"], service
        consent = manifest["consent"]
        assert consent["required"] is True
        assert consent["granted"] is False
        assert consent["status"] == "not_requested"
        assert consent["write_scopes_requested"] is False
        for blocked in ("insert", "send", "delete", "publish"):
            assert blocked in manifest["blocked_operations"]
        assert set(manifest["blocked_operations"]) == set(GOOGLE_BLOCKED_OPERATIONS)
        blockers = manifest["activation_blockers"]
        assert any("owner explicit approval" in item for item in blockers)
        assert any("zero-spend" in item and "no paid fallback" in item for item in blockers)
        assert any("narrow metadata/list readonly scopes only" in item for item in blockers)
        assert any(service in item and "access is limited to" in item for item in blockers)
        assert manifest["fixture_evidence"]["source"] == f"synthetic://{service}"
        assert manifest["fixture_evidence"]["real_account_data"] is False
        assert manifest["oauth_enabled"] is False
        assert manifest["credential_lookup"] is False
        assert manifest["read_only"] is True and manifest["live"] is False

    single = google_scope_manifest("calendar")
    assert set(single["services"]) == {"calendar"}
    with pytest.raises(IntegrationError):
        google_scope_manifest("contacts")
    with pytest.raises(IntegrationError):
        google_scope_manifest("")


def test_operation_catalog_is_get_only_and_fails_closed_on_unknown_service_or_scope():
    from rex.google_readonly import (
        google_operations_catalog,
        google_readonly_plan,
    )

    catalog = google_operations_catalog()
    assert catalog["methods_allowed"] == ["GET"]
    assert catalog["write_operations_allowed"] is False
    assert catalog["oauth_enabled"] is False
    assert catalog["network_enabled"] is False
    assert catalog["live"] is False
    names = {item["operation"] for item in catalog["operations"]}
    assert names == set(GOOGLE_READ_ONLY_OPERATIONS)
    assert all(item["method"] == "GET" for item in catalog["operations"])
    assert all(
        item["scope"] in GOOGLE_READ_ONLY_SCOPE_SET
        for item in catalog["operations"]
    )
    assert "calendar.events.list" in names
    assert "gmail.labels.list" in names

    calendar = google_operations_catalog(service="calendar")
    assert {item["operation"] for item in calendar["operations"]} == {
        "calendar.list", "calendar.events.list",
    }
    gmail_scope = google_operations_catalog(scope=GOOGLE_READ_ONLY_SCOPES["gmail"][0])
    assert {item["operation"] for item in gmail_scope["operations"]} == {
        "gmail.list", "gmail.labels.list",
    }

    # Unknown service, scope, and operation all fail closed.
    with pytest.raises(IntegrationError):
        google_operations_catalog(service="contacts")
    with pytest.raises(IntegrationError):
        google_operations_catalog(scope="https://www.googleapis.com/auth/calendar")
    with pytest.raises(IntegrationError):
        google_operations_catalog(scope="https://www.googleapis.com/auth/gmail.modify")
    with pytest.raises(IntegrationError):
        google_readonly_plan("gmail.send")


def test_resolve_readonly_scope_and_catalog_validation_fail_closed():
    from rex.google_readonly import (
        resolve_readonly_scope,
        validate_readonly_catalog,
    )

    for scope in GOOGLE_READ_ONLY_SCOPE_SET:
        assert resolve_readonly_scope(scope) == scope
    for bad in (
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/calendar.readonly.write",
        "https://www.googleapis.com/auth/gmail.modify",
        "",
        None,
        123,
    ):
        with pytest.raises(IntegrationError):
            resolve_readonly_scope(bad)

    # The shipped catalog passes its own gate...
    validate_readonly_catalog()
    # ...and malformed catalogs fail closed instead of loading.
    ok_scope = GOOGLE_READ_ONLY_SCOPES["calendar"][0]
    with pytest.raises(IntegrationError):
        validate_readonly_catalog({})
    with pytest.raises(IntegrationError):
        validate_readonly_catalog({
            "bad.insert": {
                "provider": "calendar", "method": "POST", "scope": ok_scope,
                "endpoint": "https://www.googleapis.com/calendar/v3/events",
            },
        })
    with pytest.raises(IntegrationError):
        validate_readonly_catalog({
            "bad.scope": {
                "provider": "calendar", "method": "GET",
                "scope": "https://www.googleapis.com/auth/calendar",
                "endpoint": "https://www.googleapis.com/calendar/v3/events",
            },
        })
    with pytest.raises(IntegrationError):
        validate_readonly_catalog({
            "bad.endpoint": {
                "provider": "calendar", "method": "GET", "scope": ok_scope,
                "endpoint": "http://example.com/steal",
            },
        })


def test_synthetic_fixture_evidence_is_deterministic_and_local():
    from rex.google_readonly import GOOGLE_SERVICES, synthetic_fixture_evidence

    evidence = synthetic_fixture_evidence(NOW)
    assert evidence["mode"] == "synthetic_fixture_evidence"
    assert evidence["oauth_enabled"] is False
    assert evidence["credential_lookup"] is False
    assert evidence["network_enabled"] is False
    assert evidence["real_account_connections"] is False
    assert evidence["live"] is False
    assert set(evidence["services"]) == set(GOOGLE_SERVICES)
    for service in GOOGLE_SERVICES:
        entry = evidence["services"][service]
        assert entry["synthetic"] is True
        assert entry["source"] == f"synthetic://{service}"
        assert entry["mode"] == "simulation"
        assert entry["item_count"] == 2
        assert entry["item_ids"] and all(
            item_id.startswith("synthetic-") for item_id in entry["item_ids"]
        )
        assert len(entry["payload_sha256"]) == 64
        assert entry["real_account_data"] is False
        assert entry["network_used"] is False
        assert entry["live"] is False
    # Deterministic for a fixed clock: same evidence, same hash.
    assert synthetic_fixture_evidence(NOW) == evidence


def test_google_deepened_api_requires_auth_and_fails_closed(monkeypatch):
    monkeypatch.delenv("REX_STORAGE_KEY", raising=False)
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/integrations/google/manifests",
            "/api/integrations/google/operations",
            "/api/integrations/google/fixture-evidence",
        ):
            assert client.get(path).status_code == 401

        signup = client.post(
            "/api/auth/signup",
            json={"name": "google-deepened", "password": "synthetic-password"},
        )
        assert signup.status_code == 200

        manifests = client.get("/api/integrations/google/manifests?service=drive")
        assert manifests.status_code == 200
        body = manifests.json()
        assert set(body["services"]) == {"drive"}
        assert body["services"]["drive"]["consent"]["granted"] is False
        assert body["services"]["drive"]["live"] is False
        assert client.get(
            "/api/integrations/google/manifests?service=contacts"
        ).status_code == 422

        operations = client.get("/api/integrations/google/operations")
        assert operations.status_code == 200
        catalog = operations.json()
        assert catalog["methods_allowed"] == ["GET"]
        assert all(item["method"] == "GET" for item in catalog["operations"])
        assert catalog["write_operations_allowed"] is False
        assert client.get(
            "/api/integrations/google/operations?service=gmail.send"
        ).status_code == 422
        assert client.get(
            "/api/integrations/google/operations?scope=https://www.googleapis.com/auth/gmail.modify"
        ).status_code == 422

        evidence = client.get("/api/integrations/google/fixture-evidence")
        assert evidence.status_code == 200
        evidence_body = evidence.json()
        assert evidence_body["live"] is False
        assert evidence_body["network_enabled"] is False
        assert evidence_body["services"]["calendar"]["item_count"] == 2
        assert evidence_body["services"]["gmail"]["synthetic"] is True
        assert evidence_body["services"]["drive"]["real_account_data"] is False

        # The original readiness route keeps its allowlist behavior.
        assert client.get(
            "/api/integrations/google/readiness?operation=calendar.events.list"
        ).status_code == 200
        assert client.get(
            "/api/integrations/google/readiness?operation=drive.delete"
        ).status_code == 422
