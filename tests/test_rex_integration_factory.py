from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import rex.integration_factory as factory_module
from rex.app import create_app
from rex.integration_factory import (
    IntegrationFactoryError,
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
