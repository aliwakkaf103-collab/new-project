from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.calendar import (
    MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
    MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    CalendarError,
)
from rex.calendar_preparation import (
    calendar_sync_contract,
    calendar_timezone_evidence,
    canonical_calendar_event,
    simulate_calendar_sync,
)
from rex.store import Store

NOW = 1_800_000_000.0
ZONE = "Asia/Damascus"


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def create_event(store: Store, user_id: str, title: str, start: str, end: str, **kwargs):
    return store.create_calendar_event(
        user_id, title, start, end, timezone_name=ZONE, now=NOW + 1, **kwargs
    )


def event_payload(title="اجتماع", start="2026-12-18T10:00:00", end="2026-12-18T11:00:00", **extra):
    return {
        "title": title,
        "start_at": start,
        "end_at": end,
        "timezone": ZONE,
        **extra,
    }


def fixture(items, scenario="complete"):
    return {
        "source": "synthetic://calendar",
        "mode": "simulation",
        "live": False,
        "data_only": True,
        "status": {"complete": "ok", "partial": "partial"}.get(scenario, scenario),
        "items": items,
        "warning": "synthetic only",
    }


def test_sync_contract_is_disabled_and_explicitly_provider_agnostic():
    contract = calendar_sync_contract()
    assert contract["contract"] == "local-calendar-sync"
    assert contract["version"] == 1
    assert contract["simulation_only"] is True
    assert contract["mode"] == "preparation_only"
    assert contract["live"] is False
    assert contract["external_action"] is False
    assert contract["network_enabled"] is False
    assert contract["oauth_enabled"] is False
    assert contract["credential_lookup"] is False
    assert contract["real_account_connections"] is False
    assert contract["consent"]["granted"] is False
    assert "push" in contract["blocked_operations"]
    assert "remote_delete" in contract["blocked_operations"]
    assert contract["timestamp_policy"]["storage"] == "UTC epoch seconds"
    assert contract["matching_policy"]["missing_remote_means_delete"] is False
    assert contract["conflict_limits"]["report_items"] == MAX_CALENDAR_CONFLICT_REPORT_ITEMS
    assert contract["conflict_limits"]["preview_items"] == MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS
    assert contract["conflict_limits"]["early_stop"] is True
    assert "partial" in contract["conflict_limits"]["partial_fields"]
    assert "truncated" in contract["conflict_limits"]["partial_fields"]


def test_canonical_event_is_deterministic_and_rejects_untrusted_fields():
    first = canonical_calendar_event(event_payload(id="local-id"))
    second = canonical_calendar_event(event_payload(id="another-local-id"))
    assert first["content_key"] == second["content_key"]
    assert first["fingerprint"] == second["fingerprint"]
    assert first["start_at"] == second["start_at"]
    assert first["start_local"] == "2026-12-18T10:00:00+03:00"
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(unexpected="not allowed"))
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(source="https://calendar.example.invalid"))
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(end="2026-12-18T09:00:00"))
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(start_local="2026-12-18T09:00:00+03:00"))
    with pytest.raises(CalendarError):
        canonical_calendar_event({1: "non-string field"})
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(status=[]))
    with pytest.raises(CalendarError):
        canonical_calendar_event(event_payload(id="   "))


def test_fixture_aliases_are_normalized_without_accepting_mixed_aliases():
    item = {
        "id": "synthetic-calendar-1",
        "title": "تجريبي",
        "start": "2026-12-18T10:00:00+03:00",
        "end": "2026-12-18T11:00:00+03:00",
        "source": "synthetic://calendar",
    }
    normalized = canonical_calendar_event(item, fixture=True)
    assert normalized["start_at"] == 1_797_577_200.0
    assert normalized["end_at"] == 1_797_580_800.0
    with pytest.raises(CalendarError):
        canonical_calendar_event({**item, "start_at": item["start"]}, fixture=True)


def test_timezone_evidence_covers_normal_fold_gap_and_dst_day_lengths():
    evidence = calendar_timezone_evidence("America/New_York", 2026)
    assert evidence["source"] == "local_zoneinfo"
    assert evidence["network_used"] is False
    assert evidence["live"] is False
    assert evidence["normal"]["classification"] == "normal"
    by_kind = {item["kind"]: item for item in evidence["transitions"]}
    gap = by_kind["spring_forward"]["local_time"]
    fold = by_kind["fall_back"]["local_time"]
    assert gap["classification"] == "nonexistent"
    # Evidence samples the middle of the actual gap, not an hourly bracket.
    assert gap["selected"]["local"] == "2026-03-08T03:00:00-04:00"
    assert gap["shifted_minutes"] == 30
    assert fold["classification"] == "ambiguous"
    assert fold["selected"]["fold"] == 0
    assert fold["selected"]["offset_seconds"] == -4 * 3600
    assert sorted(item["elapsed_hours"] for item in evidence["day_ranges"]) == [23.0, 25.0]
    assert evidence == calendar_timezone_evidence("America/New_York", 2026)
    # A 02:30 gap time is equally near 02:00 (invalid) and 03:00 (valid),
    # and the established resolver chooses the forward valid minute.
    from rex.scheduling import resolve_local
    resolved = resolve_local(datetime(2026, 3, 8, 2, 30), ZoneInfo("America/New_York"))
    assert resolved.isoformat() == "2026-03-08T03:00:00-04:00"

    # Half-hour and midnight transitions must not be hidden by hourly scans
    # or by resolving a day's start into the preceding date.
    lord_howe = calendar_timezone_evidence("Australia/Lord_Howe", 2026)
    lord_by_kind = {item["kind"]: item for item in lord_howe["transitions"]}
    assert lord_by_kind["fall_back"]["local_time"]["classification"] == "ambiguous"
    assert lord_by_kind["spring_forward"]["local_time"]["classification"] == "nonexistent"
    assert sorted(item["elapsed_hours"] for item in lord_howe["day_ranges"]) == [23.5, 24.5]
    santiago = calendar_timezone_evidence("America/Santiago", 2026)
    santiago_days = santiago["day_ranges"]
    assert all(item["valid"] for item in santiago_days)
    assert sorted(item["elapsed_hours"] for item in santiago_days) == [23.0, 25.0]
    santiago_gap = next(
        item for item in santiago["transitions"] if item["kind"] == "spring_forward"
    )
    assert santiago_gap["local_time"]["selected"]["local"] == "2026-09-06T01:00:00-03:00"


def test_timezone_evidence_rejects_invalid_zone_and_year():
    with pytest.raises(CalendarError):
        calendar_timezone_evidence("Not/A_Zone", 2026)
    with pytest.raises(CalendarError):
        calendar_timezone_evidence("UTC", 1999)
    with pytest.raises(CalendarError):
        calendar_timezone_evidence("UTC", True)


def test_conflict_preview_is_non_persisting_and_owner_scoped(tmp_path):
    store = Store(tmp_path / "preview.db")
    first = make_user(store, "preview-first")
    second = make_user(store, "preview-second")
    created = create_event(
        store, first["id"], "أول", "2026-12-18T10:00:00", "2026-12-18T11:00:00",
        buffer_after_minutes=30,
    )
    other_owner = create_event(
        store, second["id"], "آخر", "2026-12-18T10:30:00", "2026-12-18T11:30:00",
    )
    before_rows = store.db.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]
    before_audit = store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    preview = store.preview_calendar_event(first["id"], event_payload(
        "ثان", "2026-12-18T11:15:00", "2026-12-18T12:00:00",
    ))
    assert preview["has_conflicts"] is True
    assert preview["requires_confirmation"] is True
    assert preview["count"] == 1
    assert preview["total_count"] == 1
    assert preview["total_count_exact"] is True
    assert preview["truncated"] is False and preview["partial"] is False
    assert [item["id"] for item in preview["conflicts"]] == [created["item"]["id"]]
    assert other_owner["item"]["id"] not in {item["id"] for item in preview["conflicts"]}
    assert preview["mutated"] is False
    assert preview["live"] is False and preview["external_action"] is False
    assert store.db.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0] == before_rows
    assert store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == before_audit

    update_preview = store.preview_calendar_event(
        first["id"], {"title": "أول محدث"}, created["item"]["id"]
    )
    assert update_preview["conflicts"] == []
    assert store.get_calendar_event(first["id"], created["item"]["id"])["title"] == "أول"
    with pytest.raises(CalendarError, match="not found"):
        store.preview_calendar_event(second["id"], {}, created["item"]["id"])
    with pytest.raises(CalendarError):
        store.preview_calendar_event(first["id"], event_payload(status=[]))


def test_conflict_report_counts_each_pair_once_and_includes_buffers(tmp_path):
    store = Store(tmp_path / "report.db")
    auth = make_user(store, "report-owner")
    other = make_user(store, "report-other")
    first = create_event(
        store, auth["id"], "أول", "2026-12-18T10:00:00", "2026-12-18T11:00:00",
        buffer_after_minutes=30,
    )
    second = create_event(
        store, auth["id"], "ثان", "2026-12-18T11:15:00", "2026-12-18T12:00:00",
        confirm_conflicts=True,
    )
    create_event(store, other["id"], "آخر", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    report = store.calendar_conflict_report(auth["id"])
    assert report["count"] == 1
    assert report["total_count"] == 1
    assert report["total_count_exact"] is True
    assert report["truncated"] is False and report["partial"] is False
    assert report["items"][0]["event_ids"] == sorted([first["item"]["id"], second["item"]["id"]])
    assert report["items"][0]["overlap_seconds"] == 15 * 60
    assert store.calendar_conflict_report(other["id"])["count"] == 0


def test_conflict_caps_have_exact_and_partial_boundaries(tmp_path, monkeypatch):
    store = Store(tmp_path / "conflict-caps.db")
    auth = make_user(store, "conflict-caps")

    def add(title: str, start: str, end: str):
        return create_event(
            store, auth["id"], title, start, end, confirm_conflicts=True
        )["item"]

    # C-A and A-B are the only two pairs in the exact-limit fixture.
    add("C", "2026-12-18T09:00:00", "2026-12-18T10:15:00")
    add("A", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    add("B", "2026-12-18T10:30:00", "2026-12-18T12:00:00")
    exact = store.calendar_conflict_report(auth["id"], limit=2)
    assert len(exact["items"]) == exact["count"] == 2
    assert exact["total_count"] == 2
    assert exact["total_count_exact"] is True
    assert exact["truncated"] is False and exact["partial"] is False
    assert exact["limit"] == 2

    # D adds only B-D, making three pairs.  The report stops at pair three
    # instead of materializing the remaining pair set or inventing a total.
    add("D", "2026-12-18T11:30:00", "2026-12-18T12:30:00")
    capped = store.calendar_conflict_report(auth["id"], limit=2)
    assert len(capped["items"]) == capped["count"] == 2
    assert capped["total_count"] is None
    assert capped["total_count_exact"] is False
    assert capped["truncated"] is True and capped["partial"] is True
    assert capped["conflict_truncated"] is True
    assert capped["event_scan_truncated"] is False

    simulated = store.simulate_calendar_sync(
        auth["id"], now=NOW, conflict_limit=2
    )
    assert len(simulated["local_conflicts"]) == 2
    assert simulated["local_conflicts_meta"]["limit"] == 2
    assert simulated["local_conflicts_meta"]["total_count"] is None
    assert simulated["local_conflicts_meta"]["total_count_exact"] is False
    assert simulated["local_conflicts_truncated"] is True
    assert simulated["local_conflicts_partial"] is True
    assert simulated["truncated"] is True and simulated["partial"] is True
    assert "local_conflict_report_truncated" in simulated["partial_reasons"]

    exact_simulation = store.simulate_calendar_sync(
        auth["id"], now=NOW, conflict_limit=3
    )
    assert len(exact_simulation["local_conflicts"]) == 3
    assert exact_simulation["local_conflicts_meta"]["total_count"] == 3
    assert exact_simulation["local_conflicts_meta"]["total_count_exact"] is True
    assert exact_simulation["truncated"] is False
    assert exact_simulation["partial"] is False

    candidate = event_payload(
        "candidate", "2026-12-18T09:00:00", "2026-12-18T13:00:00"
    )
    preview = store.preview_calendar_event(auth["id"], candidate, limit=2)
    assert len(preview["conflicts"]) == preview["count"] == 2
    assert preview["total_count"] is None
    assert preview["total_count_exact"] is False
    assert preview["truncated"] is True and preview["partial"] is True
    assert preview["has_conflicts"] is True
    assert preview["requires_confirmation"] is True
    exact_preview = store.preview_calendar_event(auth["id"], candidate, limit=4)
    assert len(exact_preview["conflicts"]) == 4
    assert exact_preview["total_count"] == 4
    assert exact_preview["total_count_exact"] is True
    assert exact_preview["truncated"] is False and exact_preview["partial"] is False

    for bad_limit in (0, -1, True, MAX_CALENDAR_CONFLICT_REPORT_ITEMS + 1):
        with pytest.raises(CalendarError):
            store.calendar_conflict_report(auth["id"], limit=bad_limit)
    for bad_limit in (0, True, MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS + 1):
        with pytest.raises(CalendarError):
            store.preview_calendar_event(auth["id"], candidate, limit=bad_limit)
    for bad_limit in (0, MAX_CALENDAR_CONFLICT_REPORT_ITEMS + 1):
        with pytest.raises(CalendarError):
            store.simulate_calendar_sync(
                auth["id"], now=NOW, conflict_limit=bad_limit
            )

    # The scan bound is independent of the response-item bound.  Simulate a
    # legacy over-cap store with a small test-only event cap.
    monkeypatch.setattr("rex.calendar.MAX_CALENDAR_EVENTS_PER_USER", 2)
    event_capped = store.calendar_conflict_report(auth["id"], limit=100)
    assert event_capped["event_scan_truncated"] is True
    assert event_capped["events_scanned"] == 2
    assert event_capped["event_scan_limit"] == 2
    assert event_capped["total_count"] is None
    assert event_capped["partial"] is True
    event_simulation = store.simulate_calendar_sync(auth["id"], now=NOW)
    assert event_simulation["local_conflicts_partial"] is True
    assert "local_conflict_event_scan_truncated" in event_simulation["partial_reasons"]


def test_dense_calendar_uses_default_conflict_cap(tmp_path):
    store = Store(tmp_path / "dense-conflicts.db")
    auth = make_user(store, "dense-conflicts")
    for index in range(15):
        create_event(
            store, auth["id"], f"event-{index}",
            "2026-12-18T10:00:00", "2026-12-18T11:00:00",
            confirm_conflicts=True,
        )
    report = store.calendar_conflict_report(auth["id"])
    assert report["limit"] == MAX_CALENDAR_CONFLICT_REPORT_ITEMS
    assert len(report["items"]) == report["count"] == MAX_CALENDAR_CONFLICT_REPORT_ITEMS
    assert report["total_count"] is None
    assert report["total_count_exact"] is False
    assert report["truncated"] is True and report["partial"] is True
    simulated = store.simulate_calendar_sync(auth["id"], now=NOW)
    assert len(simulated["local_conflicts"]) == MAX_CALENDAR_CONFLICT_REPORT_ITEMS
    assert simulated["local_conflicts_meta"]["limit"] == MAX_CALENDAR_CONFLICT_REPORT_ITEMS
    assert simulated["local_conflicts_truncated"] is True
    assert simulated["partial"] is True


def test_store_simulation_uses_only_synthetic_fixture_and_does_not_mutate(tmp_path):
    store = Store(tmp_path / "simulation.db")
    auth = make_user(store, "simulation-owner")
    created = create_event(
        store, auth["id"], "محلي", "2026-12-18T10:00:00", "2026-12-18T11:00:00"
    )
    before_rows = store.db.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]
    before_audit = store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    result = store.simulate_calendar_sync(auth["id"], now=NOW)
    assert result["mode"] == "simulation"
    assert result["source"] == "synthetic://calendar"
    assert result["real_account_data"] is False
    assert result["applied"] is False and result["mutated"] is False
    assert result["network_used"] is False and result["live"] is False
    assert result["external_action"] is False
    assert result["local_event_count"] == 1
    assert result["fixture_event_count"] == 2
    assert result["counts"]["would_create"] == 1
    assert result["counts"]["would_import"] == 2
    assert result["local_conflicts"] == []
    assert result["local_conflicts_meta"]["total_count"] == 0
    assert result["local_conflicts_meta"]["total_count_exact"] is True
    assert result["partial"] is False and result["truncated"] is False
    assert store.db.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0] == before_rows
    assert store.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == before_audit
    assert store.get_calendar_event(auth["id"], created["item"]["id"]) is not None


def test_simulation_matches_exact_content_and_keeps_changed_matches_for_review():
    local = event_payload(id="local-1", sync_key="shared-key")
    same_fixture = {
        "id": "fixture-1", "title": local["title"], "start_at": local["start_at"],
        "end_at": local["end_at"], "timezone": ZONE, "source": "synthetic://calendar",
        "sync_key": "shared-key",
    }
    result = simulate_calendar_sync([local], fixture([same_fixture]))
    assert result["counts"] == {"unchanged": 1}

    changed = {**same_fixture, "title": "عنوان مختلف"}
    result = simulate_calendar_sync([local], fixture([changed]))
    assert result["counts"] == {"review": 1}
    assert result["actions"][0]["changed_fields"] == ["title"]
    assert "applied" not in result["actions"][0] or result["actions"][0]["applied"] is False

    # A missing remote row is not a deletion instruction.
    result = simulate_calendar_sync([local], fixture([]))
    assert result["counts"] == {"would_create": 1}
    assert any("missing remote rows" in item for item in result["non_actions"])

    # Two identical fixture rows cannot be safely matched to one local row;
    # both remain blocked from a contradictory would_import action.
    local_without_key = event_payload(id="local-unique")
    duplicate_a = {
        "id": "fixture-a", "title": local_without_key["title"],
        "start_at": local_without_key["start_at"], "end_at": local_without_key["end_at"],
        "timezone": ZONE, "source": "synthetic://calendar",
    }
    duplicate_b = {**duplicate_a, "id": "fixture-b"}
    result = simulate_calendar_sync(
        [local_without_key], fixture([duplicate_a, duplicate_b])
    )
    assert result["counts"] == {"review": 1}
    assert result["actions"][0]["reason"] == "ambiguous_canonical_match"
    assert result["actions"][0]["fixture_event_ids"] == ["fixture-a", "fixture-b"]


def test_simulation_partial_outages_and_malformed_fixtures_fail_closed():
    local = [event_payload()]
    partial = simulate_calendar_sync(local, fixture([], scenario="partial"), scenario="partial")
    assert partial["status"] == "partial"
    assert partial["partial"] is True
    assert "partial_synthetic_fixture" in partial["partial_reasons"]
    assert partial["fixture_event_count"] == 0
    assert partial["counts"] == {"would_create": 1}
    for scenario in ("rate_limited", "unavailable"):
        result = simulate_calendar_sync(local, fixture([], scenario=scenario), scenario=scenario)
        assert result["actions"] == []
        assert result["fixture_event_count"] == 0
        assert result["applied"] is False and result["network_used"] is False
        assert result["warnings"]
    with pytest.raises(CalendarError):
        simulate_calendar_sync(
            local, fixture([event_payload()], scenario="unavailable"), scenario="unavailable"
        )
    with pytest.raises(CalendarError):
        simulate_calendar_sync(local, {"source": "live://calendar"}, scenario="complete")
    with pytest.raises(CalendarError):
        simulate_calendar_sync(local, fixture([]), scenario="not-a-scenario")
    with pytest.raises(CalendarError):
        simulate_calendar_sync(
            [event_payload(status=[])], fixture([], scenario="unavailable"),
            scenario="unavailable",
        )
    with pytest.raises(CalendarError):
        simulate_calendar_sync(
            [event_payload(id="duplicate"), event_payload(id="duplicate", title="other")],
            fixture([]),
        )


def test_simulation_does_not_mix_owner_events(tmp_path):
    store = Store(tmp_path / "owners.db")
    first = make_user(store, "simulation-first")
    second = make_user(store, "simulation-second")
    create_event(store, first["id"], "أول", "2026-12-18T10:00:00", "2026-12-18T11:00:00")
    create_event(store, second["id"], "ثان", "2026-12-19T10:00:00", "2026-12-19T11:00:00")
    first_result = store.simulate_calendar_sync(first["id"], now=NOW)
    second_result = store.simulate_calendar_sync(second["id"], now=NOW)
    first_ids = {
        action["local_event_id"] for action in first_result["actions"] if "local_event_id" in action
    }
    second_ids = {
        action["local_event_id"] for action in second_result["actions"] if "local_event_id" in action
    }
    assert first_ids.isdisjoint(second_ids)
    assert first_result["local_event_count"] == 1
    assert second_result["local_event_count"] == 1


def test_calendar_preparation_api_auth_csrf_and_owner_lifecycle(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/calendar/sync/contracts").status_code == 401
        auth = client.post(
            "/api/auth/signup", json={"name": "calendar-preparation-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        contract = client.get("/api/calendar/sync/contracts")
        assert contract.status_code == 200
        assert contract.json()["simulation_only"] is True
        evidence = client.get(
            "/api/calendar/timezone/evidence", params={"timezone": "America/New_York", "year": 2026}
        )
        assert evidence.status_code == 200
        assert evidence.json()["transitions"]
        assert client.post("/api/calendar/sync/simulate", json={}).status_code == 403
        simulated = client.post("/api/calendar/sync/simulate", json={}, headers=headers)
        assert simulated.status_code == 200, simulated.text
        assert simulated.json()["network_used"] is False
        payload = event_payload("API اجتماع")
        assert client.post("/api/calendar/conflicts/preview", json=payload).status_code == 403
        preview = client.post("/api/calendar/conflicts/preview", json=payload, headers=headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["mutated"] is False
        created = client.post("/api/calendar/events", json=payload, headers=headers)
        assert created.status_code == 201, created.text
        event_id = created.json()["item"]["id"]
        assert client.get(f"/api/calendar/events/{event_id}").status_code == 200
        cancelled = client.post(f"/api/calendar/events/{event_id}/cancel", headers=headers)
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["item"]["status"] == "cancelled"
        assert cancelled.json()["external_action"] is False
        assert client.get("/api/calendar/conflicts").json()["count"] == 0

        other_app = create_app(tmp_path, clock=lambda: NOW)
        with TestClient(other_app) as other_client:
            other = other_client.post(
                "/api/auth/signup", json={"name": "calendar-preparation-other", "password": "synthetic-password"}
            ).json()
            other_headers = {"X-Rex-CSRF": other["csrf"]}
            assert other_client.get(f"/api/calendar/events/{event_id}").status_code == 404
            assert other_client.post(
                f"/api/calendar/events/{event_id}/cancel", headers=other_headers
            ).status_code == 404


def test_api_simulation_invalid_input_does_not_create_events(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "calendar-invalid", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        response = client.post(
            "/api/calendar/sync/simulate", json={"scenario": "not-real"}, headers=headers
        )
        assert response.status_code == 422
        response = client.post(
            "/api/calendar/sync/simulate", json={"timezone": "Not/A_Zone"}, headers=headers
        )
        assert response.status_code == 400
        assert client.get("/api/calendar/conflicts?limit=0").status_code == 422
        assert client.get(
            "/api/calendar/conflicts",
            params={"limit": MAX_CALENDAR_CONFLICT_REPORT_ITEMS + 1},
        ).status_code == 422
        assert client.post(
            "/api/calendar/sync/simulate", json={"conflict_limit": 0}, headers=headers
        ).status_code == 422
        assert client.post(
            "/api/calendar/sync/simulate",
            json={"conflict_limit": MAX_CALENDAR_CONFLICT_REPORT_ITEMS + 1},
            headers=headers,
        ).status_code == 422
        assert client.post(
            "/api/calendar/conflicts/preview",
            json=event_payload(conflict_limit=0), headers=headers,
        ).status_code == 422
        assert client.post(
            "/api/calendar/conflicts/preview",
            json=event_payload(
                conflict_limit=MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS + 1
            ), headers=headers,
        ).status_code == 422

        conflicts = client.get("/api/calendar/conflicts?limit=1")
        assert conflicts.status_code == 200
        assert conflicts.json()["limit"] == 1
        assert conflicts.json()["total_count"] == 0
        assert conflicts.json()["total_count_exact"] is True
        assert conflicts.json()["partial"] is False
        simulated = client.post(
            "/api/calendar/sync/simulate", json={"conflict_limit": 1}, headers=headers
        )
        assert simulated.status_code == 200
        assert simulated.json()["local_conflicts_meta"]["limit"] == 1
        assert simulated.json()["partial"] is False
        preview = client.post(
            "/api/calendar/conflicts/preview",
            json=event_payload(conflict_limit=1), headers=headers,
        )
        assert preview.status_code == 200
        assert preview.json()["limit"] == 1
        assert preview.json()["partial"] is False
        assert client.get("/api/calendar/events").json()["items"] == []
