from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.google_write import (
    GOOGLE_WRITE_FORBIDDEN_SCOPES,
    GOOGLE_WRITE_PROPOSALS,
    execute_write_proposal,
    google_write_evidence,
    google_write_proposal,
    google_write_proposal_catalog,
    google_write_scope_blockers,
    resolve_write_scope,
)
from rex.integrations import IntegrationError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_write_proposal_catalog_is_approval_gated_and_execution_blocked():
    catalog = google_write_proposal_catalog()
    assert catalog["mode"] == "write_proposal_preparation"
    assert catalog["enabled"] is False
    assert catalog["approval_required"] is True
    assert catalog["execution_blocked_in_preparation"] is True
    assert catalog["writes_executed"] == 0
    assert catalog["oauth_enabled"] is False
    assert catalog["credential_lookup"] is False
    assert catalog["network_enabled"] is False
    assert catalog["read_only_surface"] is True
    assert catalog["live"] is False

    operations = {item["operation"] for item in catalog["operations"]}
    assert operations == set(GOOGLE_WRITE_PROPOSALS)
    for item in catalog["operations"]:
        assert item["method"] in {"POST", "DELETE"}
        assert item["forbidden_scope"] in GOOGLE_WRITE_FORBIDDEN_SCOPES
        assert item["endpoint"].startswith("https://www.googleapis.com/")
    assert catalog["proposal_lifecycle"] == [
        "pending_approval", "execution_refused",
    ]
    blockers = " ".join(catalog["activation_blockers"])
    assert "owner explicit approval" in blockers
    assert "scope escalation" in blockers
    assert "zero-spend" in blockers
    assert "no approval flag executes a Google write" in blockers
    assert any("No write proposal is executed" in item for item in catalog["non_actions"])


def test_write_proposal_is_owner_bound_and_tamper_evident():
    proposal = google_write_proposal(
        "calendar.insert", owner_user_id="owner-1", now=NOW,
    )
    assert proposal["mode"] == "write_proposal"
    assert proposal["operation"] == "calendar.insert"
    assert proposal["owner_user_id"] == "owner-1"
    assert proposal["requested_at"] == NOW
    assert proposal["status"] == "pending_approval"
    assert proposal["approval_required"] is True
    assert proposal["execution"] == "blocked_in_preparation"
    assert proposal["writes_executed"] == 0
    assert proposal["simulated"] is True
    assert proposal["live"] is False
    assert proposal["oauth_enabled"] is False
    assert proposal["network_enabled"] is False
    assert len(proposal["proposal_id"]) == 16
    # Deterministic id: same inputs, same contract.
    assert (
        google_write_proposal("calendar.insert", owner_user_id="owner-1", now=NOW)
        == proposal
    )
    assert (
        google_write_proposal("gmail.send", owner_user_id="owner-1", now=NOW)["proposal_id"]
        != proposal["proposal_id"]
    )

    with pytest.raises(IntegrationError):
        google_write_proposal("calendar.delete", owner_user_id="owner-1", now=NOW)
    with pytest.raises(IntegrationError):
        google_write_proposal("gmail.send", owner_user_id="  ", now=NOW)
    with pytest.raises(IntegrationError):
        google_write_proposal("gmail.send", owner_user_id="owner-1", now=True)


def test_execute_write_proposal_refuses_every_attempt():
    proposal = google_write_proposal(
        "drive.delete", owner_user_id="owner-1", now=NOW,
    )
    for approved in (False, True):
        with pytest.raises(IntegrationError) as blocked:
            execute_write_proposal(proposal, approved=approved)
        assert "no approval flag executes a Google write" in str(blocked.value)

    # Tampering fails as an invalid proposal, before the refusal message.
    tampered = {**proposal, "operation": "gmail.send"}
    with pytest.raises(IntegrationError) as tamper:
        execute_write_proposal(tampered, approved=True)
    assert "does not match its contents" in str(tamper.value)

    forged_id = {**proposal, "proposal_id": "f" * 16}
    with pytest.raises(IntegrationError):
        execute_write_proposal(forged_id)

    wrong_status = {**proposal, "status": "approved"}
    with pytest.raises(IntegrationError) as status:
        execute_write_proposal(wrong_status)
    assert "not pending approval" in str(status.value)

    with pytest.raises(IntegrationError):
        execute_write_proposal("not-a-proposal")
    with pytest.raises(IntegrationError):
        execute_write_proposal({key: value for key, value in proposal.items() if key != "owner_user_id"})
    with pytest.raises(IntegrationError):
        execute_write_proposal(proposal, approved="yes")


def test_scope_escalation_fails_closed_for_every_input():
    blockers = google_write_scope_blockers()
    assert blockers["mode"] == "write_scope_blockers"
    assert blockers["requested_write_scopes"] == []
    assert set(blockers["forbidden_write_scopes"]) == set(GOOGLE_WRITE_FORBIDDEN_SCOPES)
    assert blockers["readonly_scopes_allowed"] == sorted(
        {
            "https://www.googleapis.com/auth/calendar.readonly",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/drive.readonly",
        }
    )
    assert "no scope escalation" in blockers["escalation_policy"]
    assert "explicitly approved batch" in blockers["escalation_policy"]
    assert "rejects every input" in blockers["fail_closed"]
    assert blockers["approval_required"] is True
    assert blockers["oauth_enabled"] is False
    assert blockers["credential_lookup"] is False
    assert blockers["network_enabled"] is False
    assert blockers["live"] is False

    # Every input fails closed — write scopes, readonly scopes, and junk alike.
    for scope in (
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/calendar.readonly",
        "",
        None,
        123,
    ):
        with pytest.raises(IntegrationError) as rejected:
            resolve_write_scope(scope)
        assert "escalation" in str(rejected.value)
    with pytest.raises(IntegrationError):
        google_write_scope_blockers("https://www.googleapis.com/auth/drive")


def test_write_evidence_records_refusals_over_synthetic_fixtures():
    evidence = google_write_evidence(NOW)
    assert evidence["mode"] == "write_evidence"
    summary = evidence["summary"]
    assert summary["proposals_created"] == 3
    assert summary["executions_attempted"] == 3
    assert summary["executions_refused"] == 3
    assert summary["writes_executed"] == 0
    assert summary["all_refused"] is True

    operations = {item["operation"] for item in evidence["proposals"]}
    assert operations == set(GOOGLE_WRITE_PROPOSALS)
    for item in evidence["proposals"]:
        assert item["status"] == "pending_approval"
        assert item["execution_refused"] is True
        assert "no approval flag executes a Google write" in item["refusal_reason"]
        assert item["writes_executed"] == 0
        assert len(item["proposal_id"]) == 16

    assert set(evidence["fixture_targets"]) == {"calendar", "gmail", "drive"}
    for target in evidence["fixture_targets"].values():
        assert target["synthetic"] is True
        assert target["source"].startswith("synthetic://")
        assert target["item_count"] == 2
        assert all(item_id.startswith("synthetic-") for item_id in target["item_ids"])
        assert target["real_account_data"] is False

    assert evidence["oauth_enabled"] is False
    assert evidence["credential_lookup"] is False
    assert evidence["network_enabled"] is False
    assert evidence["external_delivery"] is False
    assert evidence["live"] is False
    # Deterministic for a fixed clock.
    assert google_write_evidence(NOW) == evidence


def test_google_write_api_is_authenticated_and_never_executes(monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/synthetic/not/a/real.json")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/integrations/google/write-proposals",
            "/api/integrations/google/write-scopes",
            "/api/integrations/google/write-evidence",
        ):
            assert client.get(path).status_code == 401
        for path in (
            "/api/integrations/google/write-proposals/propose",
            "/api/integrations/google/write-proposals/execute",
        ):
            assert client.post(path, json={}).status_code == 401

        signup = client.post(
            "/api/auth/signup",
            json={"name": "google-write", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        catalog = client.get("/api/integrations/google/write-proposals")
        assert catalog.status_code == 200
        assert catalog.json()["writes_executed"] == 0
        assert catalog.json()["execution_blocked_in_preparation"] is True
        assert "not/a/real.json" not in catalog.text

        proposed = client.post(
            "/api/integrations/google/write-proposals/propose",
            headers=headers,
            json={"operation": "calendar.insert"},
        )
        assert proposed.status_code == 200
        proposal = proposed.json()
        assert proposal["status"] == "pending_approval"
        assert proposal["execution"] == "blocked_in_preparation"
        assert proposal["writes_executed"] == 0

        # Execution refuses even with approved=true — always 422.
        executed = client.post(
            "/api/integrations/google/write-proposals/execute",
            headers=headers,
            json={"proposal": proposal, "approved": True},
        )
        assert executed.status_code == 422
        assert "no approval flag executes a Google write" in executed.text

        # Unknown operation, missing CSRF, extra fields fail closed.
        assert (
            client.post(
                "/api/integrations/google/write-proposals/propose",
                headers=headers,
                json={"operation": "drive.purge"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/integrations/google/write-proposals/propose",
                json={"operation": "gmail.send"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/integrations/google/write-proposals/propose",
                headers=headers,
                json={"operation": "gmail.send", "approve_now": True},
            ).status_code
            == 422
        )

        scopes = client.get("/api/integrations/google/write-scopes")
        assert scopes.status_code == 200
        assert scopes.json()["requested_write_scopes"] == []
        assert scopes.json()["live"] is False
        # Any supplied scope escalates the request into a 422.
        assert (
            client.get(
                "/api/integrations/google/write-scopes?scope=https://www.googleapis.com/auth/drive"
            ).status_code
            == 422
        )

        evidence = client.get("/api/integrations/google/write-evidence")
        assert evidence.status_code == 200
        evidence_body = evidence.json()
        assert evidence_body["summary"]["all_refused"] is True
        assert evidence_body["summary"]["writes_executed"] == 0
        assert evidence_body["live"] is False

        # The read-only readiness route keeps working unchanged.
        readiness = client.get("/api/integrations/google/readiness")
        assert readiness.status_code == 200
        assert readiness.json()["oauth_enabled"] is False
        # And there is deliberately no generic write/execute route.
        assert (
            client.post("/api/integrations/google/write", headers=headers, json={}).status_code
            in {404, 405}
        )
