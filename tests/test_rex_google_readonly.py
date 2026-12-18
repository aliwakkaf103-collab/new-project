from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.google_readonly import (
    GOOGLE_READ_ONLY_OPERATIONS,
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
    assert set(plan["scopes"]) == set(GOOGLE_READ_ONLY_SCOPES.values())
    assert len(plan["operations"]) == len(GOOGLE_READ_ONLY_OPERATIONS)
    assert all(item["method"] == "GET" for item in plan["operations"])
    assert all(item["scope"].endswith(".readonly") for item in plan["operations"])
    assert all(item["endpoint"].startswith("https://www.googleapis.com/") for item in plan["operations"])


def test_google_plan_can_select_one_read_and_rejects_writes():
    selected = google_readonly_plan("calendar.list")
    assert [item["operation"] for item in selected["operations"]] == ["calendar.list"]
    assert selected["scopes"] == [GOOGLE_READ_ONLY_SCOPES["calendar"]]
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
