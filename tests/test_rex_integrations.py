from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from rex.integrations import IntegrationError, build_briefing, fetch_provider
from rex.store import Store

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_complete_provider_is_explicitly_synthetic_and_read_only():
    result = fetch_provider("calendar", "complete", NOW)
    assert result["live"] is False
    assert result["mode"] == "simulation"
    assert result["source"] == "synthetic://calendar"
    assert len(result["items"]) == 2
    assert result["data_only"] is True


def test_partial_and_failed_providers_do_not_invent_items():
    partial = fetch_provider("gmail", "partial", NOW)
    assert partial["status"] == "partial"
    assert len(partial["items"]) == 1
    assert "جزئية" in partial["warning"]
    for scenario in ("rate_limited", "unavailable"):
        failed = fetch_provider("drive", scenario, NOW)
        assert failed["items"] == []
        assert failed["completeness"] == "unavailable"
        assert failed["error"]["type"] in {"rate_limit", "unavailable"}


def test_briefing_keeps_local_tasks_scoped_and_names_missing_sources(tmp_path):
    store = Store(tmp_path / "rex.db")
    first = store.create_user("briefing-one", "synthetic-password", now=NOW)
    second = store.create_user("briefing-two", "synthetic-password", now=NOW)
    store.create_task(first["id"], "مهمة تجريبية", NOW + 60, now=NOW)
    store.create_task(second["id"], "لا تظهر", NOW + 60, now=NOW)

    result = build_briefing(store, first["id"], "rate_limited", NOW)
    assert result["live"] is False
    assert result["completeness"] == "partial_simulation"
    assert all(section["items"] == [] for section in result["sections"][:3])
    local = result["sections"][-1]
    assert [item["title"] for item in local["items"]] == ["مهمة تجريبية"]
    assert len(result["warnings"]) == 3
    assert any("حساب حقيقي" in note for note in result["non_actions"])


def test_invalid_simulation_requests_are_rejected():
    with pytest.raises(IntegrationError):
        fetch_provider("unknown", "complete", NOW)
    with pytest.raises(IntegrationError):
        fetch_provider("calendar", "unknown", NOW)
    with pytest.raises(IntegrationError):
        fetch_provider([], "complete", NOW)
    with pytest.raises(IntegrationError):
        fetch_provider("calendar", [], NOW)
