"""Offline integration-factory proof for Rex V1.

The factory constructs only the existing synthetic Calendar/Gmail/Drive
adapters.  It has no HTTP client, credential lookup, OAuth flow, or live-provider
registry.  Adapter results are checked again so an unsafe or live response cannot
be relabelled as a simulation by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .integrations import PROVIDER_LABELS, SCENARIOS, IntegrationError, fetch_provider


class IntegrationFactoryError(IntegrationError):
    pass


FACTORY_ACTION_PREFIX = "integration_factory:"


@dataclass(frozen=True)
class SyntheticIntegration:
    provider: str
    scenario: str

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or self.provider not in PROVIDER_LABELS:
            raise IntegrationFactoryError("provider is not on the offline synthetic allowlist")
        if not isinstance(self.scenario, str) or self.scenario not in SCENARIOS:
            raise IntegrationFactoryError("scenario is not on the offline synthetic allowlist")

    def fetch(self, now: float | None = None) -> dict[str, Any]:
        """Fetch only the bound synthetic fixture and enforce its safety labels."""
        try:
            result = fetch_provider(self.provider, self.scenario, now)
        except Exception as exc:
            raise IntegrationFactoryError("synthetic adapter failed closed") from exc
        if not isinstance(result, dict):
            raise IntegrationFactoryError("synthetic adapter returned a non-object result")
        if result.get("provider") != self.provider:
            raise IntegrationFactoryError("synthetic adapter returned the wrong provider")
        if result.get("mode") != "simulation" or result.get("live") is not False:
            raise IntegrationFactoryError("synthetic adapter returned live or unsafe metadata")
        if result.get("data_only") is not True:
            raise IntegrationFactoryError("synthetic adapter result is not data-only")
        source = result.get("source")
        if source != f"synthetic://{self.provider}":
            raise IntegrationFactoryError("synthetic adapter returned a non-synthetic source")
        items = result.get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise IntegrationFactoryError("synthetic adapter returned invalid fixture items")
        for key in ("network_enabled", "external_action", "real_account_connections"):
            if result.get(key, False) is not False:
                raise IntegrationFactoryError(f"synthetic adapter enabled unsafe capability: {key}")
        return {
            **result,
            "factory": "offline_synthetic",
            "network_enabled": False,
            "external_action": False,
            "real_account_connections": False,
        }

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "scenario": self.scenario,
            "mode": "simulation",
            "read_only": True,
            "live": False,
            "network_enabled": False,
            "external_action": False,
            "real_account_connections": False,
        }


def create_integration(provider: str, scenario: str = "complete") -> SyntheticIntegration:
    """Create one allowlisted synthetic integration; never create a live client."""
    return SyntheticIntegration(provider=provider, scenario=scenario)


def factory_action(provider: str) -> str:
    """Return the local approval action for a validated synthetic provider."""
    integration = create_integration(provider)
    return f"{FACTORY_ACTION_PREFIX}{integration.provider}"


def factory_payload(provider: str, scenario: str) -> dict[str, str]:
    """Build the exact payload that a human approval must match."""
    integration = create_integration(provider, scenario)
    return {"provider": integration.provider, "scenario": integration.scenario}


def run_factory_approval(action: str, payload: Any, now: float) -> dict[str, Any]:
    """Run only the bound synthetic fetch after an exact local approval."""
    if not isinstance(action, str) or not action.startswith(FACTORY_ACTION_PREFIX):
        raise IntegrationFactoryError("approval is not a factory proposal")
    provider = action[len(FACTORY_ACTION_PREFIX):]
    if not isinstance(payload, dict) or set(payload) != {"provider", "scenario"}:
        raise IntegrationFactoryError("factory approval requires an exact provider payload")
    if payload.get("provider") != provider:
        raise IntegrationFactoryError("factory approval provider does not match its action")
    return create_integration(provider, payload.get("scenario")).fetch(now)


def factory_proposal_dict(approval: dict[str, Any]) -> dict[str, Any]:
    """Describe an approval-backed proposal without implying live execution."""
    payload = approval.get("payload")
    if not isinstance(payload, dict):
        raise IntegrationFactoryError("factory proposal has an invalid payload")
    expected = factory_payload(payload.get("provider"), payload.get("scenario"))
    if payload != expected:
        raise IntegrationFactoryError("factory proposal has an invalid payload")
    return {
        "id": approval["id"],
        "provider": payload["provider"],
        "scenario": payload["scenario"],
        "status": approval["status"],
        "approval_required": True,
        "requires_approval": True,
        "executed": False,
        "simulation": True,
        "live": False,
        "external_action": False,
    }


def integration_factory_catalog() -> list[dict[str, Any]]:
    """Return a read-only description of the available synthetic factories."""
    return [
        {
            "provider": provider,
            "title": title,
            "mode": "simulation",
            "read_only": True,
            "live": False,
            "network_enabled": False,
            "external_action": False,
            "real_account_connections": False,
            "scenarios": sorted(SCENARIOS),
        }
        for provider, title in PROVIDER_LABELS.items()
    ]


__all__ = [
    "FACTORY_ACTION_PREFIX",
    "IntegrationFactoryError",
    "SyntheticIntegration",
    "create_integration",
    "factory_action",
    "factory_payload",
    "factory_proposal_dict",
    "integration_factory_catalog",
    "run_factory_approval",
]
