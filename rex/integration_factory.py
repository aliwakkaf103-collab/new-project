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


@dataclass(frozen=True)
class SyntheticIntegration:
    provider: str
    scenario: str

    def fetch(self, now: float | None = None) -> dict[str, Any]:
        """Fetch only the bound synthetic fixture and enforce its safety labels."""
        result = fetch_provider(self.provider, self.scenario, now)
        if not isinstance(result, dict):
            raise IntegrationFactoryError("synthetic adapter returned a non-object result")
        if result.get("provider") != self.provider:
            raise IntegrationFactoryError("synthetic adapter returned the wrong provider")
        if result.get("mode") != "simulation" or result.get("live") is not False:
            raise IntegrationFactoryError("synthetic adapter returned live or unsafe metadata")
        if result.get("data_only") is not True:
            raise IntegrationFactoryError("synthetic adapter result is not data-only")
        source = result.get("source")
        if not isinstance(source, str) or not source.startswith("synthetic://"):
            raise IntegrationFactoryError("synthetic adapter returned a non-synthetic source")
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
    if provider not in PROVIDER_LABELS:
        raise IntegrationFactoryError("provider is not on the offline synthetic allowlist")
    if scenario not in SCENARIOS:
        raise IntegrationFactoryError("scenario is not on the offline synthetic allowlist")
    return SyntheticIntegration(provider=provider, scenario=scenario)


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
    "IntegrationFactoryError",
    "SyntheticIntegration",
    "create_integration",
    "integration_factory_catalog",
]
