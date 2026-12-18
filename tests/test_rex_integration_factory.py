from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import rex.integration_factory as factory_module
from rex.app import create_app
from rex.integration_factory import (
    IntegrationFactoryError,
    SyntheticIntegration,
    create_integration,
    integration_factory_catalog,
)
from rex.integrations import PROVIDER_LABELS

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_factory_constructs_only_synthetic_read_only_integrations():
    catalog = integration_factory_catalog()
    assert [item["provider"] for item in catalog] == list(PROVIDER_LABELS)
    assert all(item["mode"] == "simulation" for item in catalog)
    assert all(item["read_only"] is True for item in catalog)
    assert all(item["live"] is False for item in catalog)
    assert all(item["network_enabled"] is False for item in catalog)
    assert all(item["real_account_connections"] is False for item in catalog)

    for provider in PROVIDER_LABELS:
        integration = create_integration(provider, "partial")
        assert integration.describe()["scenario"] == "partial"
        result = integration.fetch(NOW)
        assert result["factory"] == "offline_synthetic"
        assert result["mode"] == "simulation"
        assert result["live"] is False
        assert result["network_enabled"] is False
        assert result["external_action"] is False
        assert result["real_account_connections"] is False
        assert result["source"] == f"synthetic://{provider}"
        assert len(result["items"]) == 1


def test_factory_rejects_live_unknown_and_invalid_requests():
    for provider in ("unknown", "google", "telegram", "live"):
        with pytest.raises(IntegrationFactoryError):
            create_integration(provider)
    for scenario in ("unknown", "live", "paid"):
        with pytest.raises(IntegrationFactoryError):
            create_integration("calendar", scenario)


def test_factory_delegates_to_offline_fixture_and_fails_closed(monkeypatch):
    calls = []

    def fake_fetch(provider, scenario, now):
        calls.append((provider, scenario, now))
        return {
            "provider": provider,
            "mode": "simulation",
            "live": False,
            "data_only": True,
            "source": f"synthetic://{provider}",
            "items": [],
        }

    monkeypatch.setattr(factory_module, "fetch_provider", fake_fetch)
    result = create_integration("calendar", "partial").fetch(NOW)
    assert calls == [("calendar", "partial", NOW)]
    assert result["factory"] == "offline_synthetic"
    assert result["network_enabled"] is False

    def unsafe_fetch(provider, scenario, now):
        del provider, scenario, now
        return {
            "provider": "calendar",
            "mode": "live",
            "live": True,
            "data_only": True,
            "source": "https://example.invalid/live",
        }

    monkeypatch.setattr(factory_module, "fetch_provider", unsafe_fetch)
    with pytest.raises(IntegrationFactoryError):
        create_integration("calendar").fetch(NOW)


def test_factory_api_is_authenticated_and_never_links_an_account(tmp_path, monkeypatch):
    monkeypatch.delenv("REX_STORAGE_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-not-a-real-key")
    app = create_app(tmp_path / "factory.db", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/integrations/factory/calendar").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "factory-api", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        response = client.get("/api/integrations/factory/calendar?scenario=partial")
        assert response.status_code == 200
        assert response.json()["factory"] == "offline_synthetic"
        assert response.json()["live"] is False
        assert response.json()["network_enabled"] is False
        assert response.json()["real_account_connections"] is False
        assert "synthetic-not-a-real-key" not in response.text
        catalog = client.get("/api/integrations").json()
        assert len(catalog["factory"]) == 3
        assert client.get("/api/integrations/factory/google").status_code == 422


def test_factory_proposal_requires_human_approval_and_exact_payload(tmp_path, monkeypatch):
    calls = []
    original = factory_module.fetch_provider

    def counted(provider, scenario, now=None):
        calls.append((provider, scenario))
        return original(provider, scenario, now)

    monkeypatch.setattr(factory_module, "fetch_provider", counted)
    app = create_app(tmp_path / "proposal.db", clock=lambda: NOW)
    with TestClient(app) as client:
        signup = client.post(
            "/api/auth/signup",
            json={"name": "factory-owner", "password": "offline-test-password"},
        )
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        response = client.post(
            "/api/integrations/factory/proposals",
            json={"provider": "calendar", "scenario": "partial"}, headers=headers,
        )
        assert response.status_code == 201
        proposal = response.json()["proposal"]
        assert proposal["status"] == "pending"
        assert proposal["executed"] is False
        assert proposal["live"] is False
        assert calls == []
        proposal_id = proposal["id"]
        payload = {"provider": "calendar", "scenario": "partial"}
        blocked = client.post(
            f"/api/integrations/factory/proposals/{proposal_id}/execute",
            json={"payload": payload}, headers=headers,
        )
        assert blocked.status_code == 409
        assert calls == []
        assert client.post(
            f"/api/integrations/factory/proposals/{proposal_id}/approve",
            headers=headers,
        ).status_code == 200
        assert calls == []
        tampered = client.post(
            f"/api/integrations/factory/proposals/{proposal_id}/execute",
            json={"payload": {**payload, "scenario": "complete"}}, headers=headers,
        )
        assert tampered.status_code == 409
        assert calls == []
        fresh = client.post(
            "/api/integrations/factory/proposals",
            json={"provider": "calendar", "scenario": "partial"}, headers=headers,
        )
        fresh_id = fresh.json()["proposal"]["id"]
        assert client.post(
            f"/api/integrations/factory/proposals/{fresh_id}/approve", headers=headers,
        ).status_code == 200
        executed = client.post(
            f"/api/integrations/factory/proposals/{fresh_id}/execute",
            json={"payload": payload}, headers=headers,
        )
        assert executed.status_code == 200
        assert executed.json()["result"]["source"] == "synthetic://calendar"
        assert executed.json()["live"] is False
        assert calls == [("calendar", "partial")]
        replay = client.post(
            f"/api/integrations/factory/proposals/{fresh_id}/execute",
            json={"payload": payload}, headers=headers,
        )
        assert replay.status_code == 409
        assert calls == [("calendar", "partial")]


def test_factory_unknown_provider_and_scenario_fail_closed(tmp_path):
    for provider in ("live-crm", "unknown"):
        with pytest.raises(IntegrationFactoryError):
            create_integration(provider)
    with pytest.raises(IntegrationFactoryError):
        create_integration("calendar", "real-send")
    app = create_app(tmp_path / "unknown.db", clock=lambda: NOW)
    with TestClient(app) as client:
        signup = client.post(
            "/api/auth/signup",
            json={"name": "factory-unknown", "password": "offline-test-password"},
        )
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        for payload in ({"provider": "live-crm"}, {"provider": "calendar", "scenario": "real-send"}):
            response = client.post(
                "/api/integrations/factory/proposals", json=payload, headers=headers,
            )
            assert response.status_code == 422
            assert response.json()["code"] == "invalid_integration_request"


def test_factory_proposal_is_owner_scoped_and_generic_execution_stays_synthetic(tmp_path):
    app = create_app(tmp_path / "factory-owner.db", clock=lambda: NOW)
    with TestClient(app) as owner, TestClient(app) as other:
        owner_signup = owner.post(
            "/api/auth/signup",
            json={"name": "factory-owner", "password": "offline-test-password"},
        )
        other_signup = other.post(
            "/api/auth/signup",
            json={"name": "factory-other", "password": "offline-test-password"},
        )
        owner_headers = {"X-Rex-CSRF": owner_signup.json()["csrf"]}
        other_headers = {"X-Rex-CSRF": other_signup.json()["csrf"]}
        created = owner.post(
            "/api/integrations/factory/proposals",
            json={"provider": "gmail", "scenario": "complete"}, headers=owner_headers,
        )
        proposal_id = created.json()["proposal"]["id"]
        payload = {"provider": "gmail", "scenario": "complete"}
        assert other.post(
            f"/api/integrations/factory/proposals/{proposal_id}/approve",
            headers=other_headers,
        ).status_code == 404
        assert other.post(
            f"/api/integrations/factory/proposals/{proposal_id}/execute",
            json={"payload": payload}, headers=other_headers,
        ).status_code == 404
        assert other.get("/api/approvals").json()["items"] == []
        assert owner.post(
            f"/api/integrations/factory/proposals/{proposal_id}/approve",
            headers=owner_headers,
        ).status_code == 200
        executed = owner.post(
            f"/api/approvals/{proposal_id}/execute",
            json={"payload": payload}, headers=owner_headers,
        )
        assert executed.status_code == 200
        assert executed.json()["result"]["source"] == "synthetic://gmail"
        assert executed.json()["result"]["live"] is False
        assert executed.json()["external_action"] is False


def test_factory_adapter_cannot_supply_non_synthetic_or_invalid_results(monkeypatch):
    monkeypatch.setattr(factory_module, "fetch_provider", lambda *_args: {
        "provider": "calendar", "mode": "simulation", "live": False,
        "data_only": True, "source": "https://example.invalid", "items": []})
    with pytest.raises(IntegrationFactoryError):
        SyntheticIntegration("calendar", "complete").fetch(NOW)
    monkeypatch.setattr(factory_module, "fetch_provider", lambda *_args: {
        "provider": "calendar", "mode": "simulation", "live": False,
        "data_only": True, "source": "synthetic://calendar", "items": ["not-an-object"]})
    with pytest.raises(IntegrationFactoryError):
        SyntheticIntegration("calendar", "complete").fetch(NOW)
    monkeypatch.setattr(factory_module, "fetch_provider", lambda *_args: 1 / 0)
    with pytest.raises(IntegrationFactoryError):
        SyntheticIntegration("calendar", "complete").fetch(NOW)
