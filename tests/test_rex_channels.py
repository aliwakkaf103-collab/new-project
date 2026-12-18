from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from rex.app import create_app
from rex.channels import TELEGRAM_BOT_TOKEN_ENV, channels_catalog, telegram_readiness

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_telegram_preparation_is_disabled_and_has_no_delivery_capability():
    plan = telegram_readiness()
    assert plan["provider"] == "telegram"
    assert plan["mode"] == "preparation_only"
    assert plan["enabled"] is False
    assert plan["activation_approved"] is False
    assert plan["live"] is False
    assert plan["network_enabled"] is False
    assert plan["external_delivery"] is False
    assert plan["real_account_connections"] is False
    assert plan["credential_lookup"] is False
    assert plan["bot_token_env"] == TELEGRAM_BOT_TOKEN_ENV
    assert "send_message" in plan["blocked_capabilities"]
    assert "publish" in plan["blocked_capabilities"]
    assert plan["activation_blockers"]
    catalog = channels_catalog()
    assert len(catalog) == 1
    assert {item["provider"] for item in catalog} == {"telegram"}
    assert all(item["enabled"] is False and item["live"] is False for item in catalog)


def test_channels_api_is_authenticated_and_never_activates_telegram(monkeypatch):
    monkeypatch.delenv("REX_STORAGE_KEY", raising=False)
    monkeypatch.setenv(TELEGRAM_BOT_TOKEN_ENV, "synthetic-not-a-real-token")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/channels").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "channel-preparation", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        response = client.get("/api/channels/telegram/readiness")
        assert response.status_code == 200
        payload = response.json()
        assert payload["enabled"] is False
        assert payload["network_enabled"] is False
        assert payload["external_delivery"] is False
        assert "synthetic-not-a-real-token" not in response.text
        catalog = client.get("/api/channels").json()
        assert catalog["live"] is False and catalog["external_delivery"] is False
        assert catalog["items"][0]["activation_approved"] is False
        assert [item["provider"] for item in catalog["items"]] == ["telegram"]
        # WhatsApp was removed from the Rex scope by owner decision
        # (2026-12-18): no readiness or simulation surface remains.
        assert client.get("/api/channels/whatsapp/readiness").status_code == 404
        # POST to a removed path hits the static mount: 405, never a handler.
        assert client.post(
            "/api/channels/whatsapp/simulate", headers=headers, json={}
        ).status_code in {404, 405}
        # There is deliberately no send/publish endpoint to activate delivery.
        assert client.post("/api/channels/telegram/send", headers=headers, json={}).status_code in {
            404,
            405,
        }
