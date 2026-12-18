from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.whatsapp import WhatsAppPreparationError
from rex.whatsapp_durable import (
    CONSENT_STORE_TARGET_SCHEMA_VERSION,
    TEMPLATE_LIFECYCLE_STATES,
    consent_store_design,
    template_lifecycle,
    transition_template,
    validate_consent_row,
    withdrawal_evidence,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def _valid_row(**overrides):
    row = {
        "owner_user_id": "owner-1",
        "contact_label": "tester-a",
        "purpose": "reminder",
        "surface": "in_app",
        "opted_in": True,
        "decided_at": NOW,
    }
    row.update(overrides)
    return row


def test_consent_store_design_is_unimplemented_and_owner_purpose_bound():
    design = consent_store_design()
    assert design["mode"] == "durable_consent_store_design"
    assert design["implemented"] is False
    assert design["durable_records_written"] == 0
    assert design["storage_today"] == "process_local_preparation_records_only"

    tables = {table["name"]: table for table in design["schema"]["tables"]}
    assert set(tables) == {"whatsapp_consent", "whatsapp_consent_event"}
    consent_columns = {col["name"] for col in tables["whatsapp_consent"]["columns"]}
    assert {"owner_user_id", "contact_label", "purpose", "opted_in", "decided_at"} <= consent_columns
    purpose_constraint = next(
        col["constraints"] for col in tables["whatsapp_consent"]["columns"]
        if col["name"] == "purpose"
    )
    assert "CHECK (purpose IN" in purpose_constraint
    assert "reminder" in purpose_constraint and "support_reply" in purpose_constraint

    indexes = {index["name"]: index for index in design["schema"]["indexes"]}
    assert "UNIQUE (owner_user_id, purpose, contact_label)" == indexes["uq_consent_triple"]["definition"]
    assert "never satisfy another" in indexes["uq_consent_triple"]["why"]
    assert "idx_consent_owner_purpose" in indexes

    invariants = " ".join(design["invariants"])
    assert "owner_user_id, purpose, and contact_label" in invariants
    assert "fail closed" in invariants or "rejected" in invariants
    assert "never deleted" in invariants
    assert "CHAN-A06" in " ".join(design["activation_blockers"])
    assert design["migration"]["from_schema_version"] == 7
    assert design["migration"]["to_schema_version"] == CONSENT_STORE_TARGET_SCHEMA_VERSION == 8
    assert design["migration"]["status"] == "designed_not_applied"
    assert design["sending"] is False and design["messages_sent"] == 0
    assert design["network_enabled"] is False and design["credential_lookup"] is False
    assert design["live"] is False
    assert any("No table is created" in item for item in design["non_actions"])


def test_validate_consent_row_enforces_designed_invariants():
    row = _valid_row()
    assert validate_consent_row(row) == row

    with pytest.raises(WhatsAppPreparationError) as non_dict:
        validate_consent_row("row")
    assert non_dict.value.code == "invalid_consent_row"
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(owner_user_id=""))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(owner_user_id="+963900000000"))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(contact_label="+963900123456"))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(purpose="marketing"))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(surface="unknown_surface"))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(opted_in=1))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(decided_at=float("inf")))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(decided_at=float("nan")))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(decided_at=True))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row(_valid_row(extra_field="x"))
    with pytest.raises(WhatsAppPreparationError):
        validate_consent_row({key: value for key, value in _valid_row().items() if key != "purpose"})


def test_withdrawal_evidence_records_scoped_and_fail_closed_results():
    evidence = withdrawal_evidence(NOW)
    assert evidence["mode"] == "withdrawal_evidence"
    summary = evidence["summary"]
    assert summary["all_passed"] is True
    assert summary["scenarios_run"] == summary["scenarios_passed"] == 5
    assert summary["fail_closed_incidents"] == 4
    assert summary["messages_suppressed"] == 2
    assert summary["messages_remaining"] == 4

    by_name = {item["name"]: item for item in evidence["scenarios"]}
    assert by_name["scoped_triple_suppression"]["status"] == "passed"
    assert by_name["scoped_triple_suppression"]["observed"] == (
        "suppressed=q1,q2;remaining=q3,q4,q5,q6;external=false"
    )
    assert by_name["missing_owner_fails_closed"]["observed"] == "raised:invalid_queue"
    assert by_name["missing_purpose_fails_closed"]["observed"] == "raised:invalid_queue"
    assert by_name["missing_contact_label_fails_closed"]["observed"] == (
        "raised:invalid_contact_label"
    )
    assert by_name["opted_in_record_rejected"]["observed"] == "raised:invalid_consent"

    assert evidence["durable_records_written"] == 0
    assert evidence["messages_sent"] == 0 and evidence["sending"] is False
    assert evidence["network_enabled"] is False
    assert evidence["credential_lookup"] is False
    assert evidence["external_delivery"] is False
    assert evidence["live"] is False

    # Deterministic for a fixed clock.
    assert withdrawal_evidence(NOW) == evidence


def test_template_lifecycle_states_are_measured_and_active_unreachable():
    lifecycle = template_lifecycle()
    assert lifecycle["mode"] == "template_lifecycle_preparation"
    assert set(lifecycle["states"]) == set(TEMPLATE_LIFECYCLE_STATES)
    assert set(lifecycle["current_states"]) == {
        "reminder", "approval_request", "task_completion", "delivery_update", "support_reply",
    }
    assert all(state == "validated" for state in lifecycle["current_states"].values())
    assert "local validate_template" in lifecycle["current_state_basis"]
    assert lifecycle["unreachable_in_preparation"] == ["active"]
    assert lifecycle["retired_terminal"] is True
    assert lifecycle["design_transitions"]["retired"] == []
    assert "approval_pending" in lifecycle["design_transitions"]["validated"]
    assert "active" in lifecycle["design_transitions"]["approved"]
    rules = " ".join(lifecycle["rules"])
    assert "active is unreachable" in rules
    assert "never activates anything" in rules
    blockers = " ".join(lifecycle["activation_blockers"])
    assert "owner explicit activation approval" in blockers
    assert "zero-spend" in blockers
    assert lifecycle["sending"] is False and lifecycle["messages_sent"] == 0
    assert lifecycle["network_enabled"] is False
    assert lifecycle["credential_lookup"] is False
    assert lifecycle["live"] is False
    assert any("No template is activated" in item for item in lifecycle["non_actions"])


def test_transition_template_simulates_only_and_blocks_activation():
    allowed = transition_template("reminder", "draft", "validated")
    assert allowed["simulated"] is True
    assert allowed["activated"] is False
    assert allowed["to_state"] == "validated"
    assert allowed["sending"] is False and allowed["messages_sent"] == 0
    assert allowed["live"] is False

    pending = transition_template("reminder", "validated", "approval_pending")
    assert pending["to_state"] == "approval_pending"

    with pytest.raises(WhatsAppPreparationError) as needs_flag:
        transition_template("reminder", "approval_pending", "approved")
    assert needs_flag.value.code == "approval_required"
    approved = transition_template(
        "reminder", "approval_pending", "approved", approved=True,
    )
    assert approved["to_state"] == "approved"
    assert approved["activated"] is False
    assert approved["approval_flag"] is True

    # Activation fails closed from every state, approval flag or not.
    for from_state in ("approved", "validated", "paused"):
        with pytest.raises(WhatsAppPreparationError) as blocked:
            transition_template("reminder", from_state, "active", approved=True)
        assert blocked.value.code == "activation_blocked"

    with pytest.raises(WhatsAppPreparationError) as illegal:
        transition_template("reminder", "draft", "approved")
    assert illegal.value.code == "invalid_transition"
    with pytest.raises(WhatsAppPreparationError) as retired:
        transition_template("reminder", "retired", "validated")
    assert retired.value.code == "invalid_transition"
    with pytest.raises(WhatsAppPreparationError) as noop:
        transition_template("reminder", "validated", "validated")
    assert noop.value.code == "invalid_transition"
    with pytest.raises(WhatsAppPreparationError) as unknown_state:
        transition_template("reminder", "validated", "archived")
    assert unknown_state.value.code == "invalid_transition"
    with pytest.raises(WhatsAppPreparationError) as unknown_template:
        transition_template("nope", "draft", "validated")
    assert unknown_template.value.code == "unknown_template"


def test_whatsapp_durable_api_is_authenticated_and_never_sends(monkeypatch):
    monkeypatch.setenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "synthetic-account")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "synthetic-not-a-real-token")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        for path in (
            "/api/channels/whatsapp/consent-design",
            "/api/channels/whatsapp/withdrawal-evidence",
            "/api/channels/whatsapp/template-lifecycle",
        ):
            assert client.get(path).status_code == 401
        assert (
            client.post(
                "/api/channels/whatsapp/template-lifecycle/transition", json={},
            ).status_code
            == 401
        )

        signup = client.post(
            "/api/auth/signup",
            json={"name": "whatsapp-durable", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        design = client.get("/api/channels/whatsapp/consent-design")
        assert design.status_code == 200
        design_body = design.json()
        assert design_body["implemented"] is False
        assert design_body["durable_records_written"] == 0
        assert design_body["messages_sent"] == 0
        assert "synthetic-not-a-real-token" not in design.text

        evidence = client.get("/api/channels/whatsapp/withdrawal-evidence")
        assert evidence.status_code == 200
        evidence_body = evidence.json()
        assert evidence_body["summary"]["all_passed"] is True
        assert evidence_body["messages_sent"] == 0
        assert evidence_body["live"] is False

        lifecycle = client.get("/api/channels/whatsapp/template-lifecycle")
        assert lifecycle.status_code == 200
        lifecycle_body = lifecycle.json()
        assert lifecycle_body["unreachable_in_preparation"] == ["active"]
        assert lifecycle_body["messages_sent"] == 0

        transition = client.post(
            "/api/channels/whatsapp/template-lifecycle/transition",
            headers=headers,
            json={
                "template_id": "reminder",
                "from_state": "validated",
                "to_state": "approval_pending",
            },
        )
        assert transition.status_code == 200
        assert transition.json()["activated"] is False
        assert transition.json()["simulated"] is True

        # Activation, missing CSRF, and unknown fields fail closed.
        assert (
            client.post(
                "/api/channels/whatsapp/template-lifecycle/transition",
                headers=headers,
                json={
                    "template_id": "reminder",
                    "from_state": "approved",
                    "to_state": "active",
                    "approved": True,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/channels/whatsapp/template-lifecycle/transition",
                json={
                    "template_id": "reminder",
                    "from_state": "draft",
                    "to_state": "validated",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/channels/whatsapp/template-lifecycle/transition",
                headers=headers,
                json={
                    "template_id": "reminder",
                    "from_state": "draft",
                    "to_state": "validated",
                    "extra": True,
                },
            ).status_code
            == 422
        )
        # There is deliberately no send route on this provider.
        assert (
            client.post("/api/channels/whatsapp/send", headers=headers, json={}).status_code
            in {404, 405}
        )
