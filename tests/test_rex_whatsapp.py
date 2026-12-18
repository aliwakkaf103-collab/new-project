import re

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.whatsapp import (
    TEMPLATES,
    WHATSAPP_ACCESS_TOKEN_ENV,
    WHATSAPP_BUSINESS_ACCOUNT_ENV,
    WhatsAppPreparationError,
    consent_record,
    conversation_window,
    propagate_withdrawal,
    simulate_outbound,
    validate_template,
    whatsapp_readiness,
)

NOW = 1_800_000_000.0
VARIABLES = {
    "reminder": {"title": "اشرب مي", "due_local": "2026-12-19 09:00"},
    "approval_request": {"title": "حذف مهمة قديمة"},
    "task_completion": {"title": "تجديد الرخصة"},
    "delivery_update": {"status": "تم", "item": "طلب محلي"},
    "support_reply": {"message": "تم فتح التذكرة"},
}


def test_whatsapp_preparation_is_disabled_and_reads_nothing():
    plan = whatsapp_readiness()
    assert plan["provider"] == "whatsapp"
    assert plan["mode"] == "preparation_only"
    for key in (
        "enabled", "activation_approved", "live", "network_enabled",
        "external_delivery", "real_account_connections", "credential_lookup",
    ):
        assert plan[key] is False, key
    assert plan["durable_consent_store"] is False
    assert plan["conversation_window_hours"] == 24
    assert set(plan["template_ids"]) == set(TEMPLATES)
    assert "send_message" in plan["blocked_capabilities"]
    assert "bulk_messaging" in plan["blocked_capabilities"]
    assert plan["activation_blockers"] and plan["alternatives_offered"]
    assert "personal_account_automation" in plan["forbidden"]
    # The module source itself must stay free of network/credential access.
    import rex.whatsapp as module

    source = open(module.__file__, encoding="utf-8").read()
    assert not re.search(r"\b(httpx|requests|urllib|aiohttp|socket)\b", source)
    assert "os.environ" not in source and "getenv" not in source


def test_templates_cover_required_categories_with_arabic_and_opt_out():
    assert set(TEMPLATES) == {
        "reminder", "approval_request", "task_completion", "delivery_update", "support_reply",
    }
    for template in TEMPLATES.values():
        assert template["copy_ar"].strip()
        assert re.search(r"[؀-ۿ]", template["copy_ar"]), template["id"]
        assert template["opt_out_wording"].strip()
        assert template["expiry_hours"] == 24
        assert template["variables"]
        # Arabic-first copy: the opt-out verb is «ردّ», never the ررد/ردد typos.
        assert "ررد" not in template["copy_ar"], template["id"]
        assert "ردد" not in template["copy_ar"], template["id"]
        assert "ررد" not in template["opt_out_wording"], template["id"]
        assert "ردد" not in template["opt_out_wording"], template["id"]
        assert "ردّ" in template["copy_ar"], template["id"]
        assert "ردّ" in template["opt_out_wording"], template["id"]


def test_template_validation_rejects_missing_long_bidi_and_secret_values():
    validated = validate_template("reminder", VARIABLES["reminder"])
    assert "اشرب مي" in validated["copy"] and validated["bidi_safe"] is True
    assert validated["live"] is False and validated["external_delivery"] is False

    with pytest.raises(WhatsAppPreparationError) as missing:
        validate_template("reminder", {"title": "x"})
    assert missing.value.code == "missing_variable"
    with pytest.raises(WhatsAppPreparationError) as extra:
        validate_template("reminder", {**VARIABLES["reminder"], "zzz": "1"})
    assert extra.value.code == "unexpected_variable"
    with pytest.raises(WhatsAppPreparationError) as unknown:
        validate_template("nope", {})
    assert unknown.value.code == "unknown_template"
    with pytest.raises(WhatsAppPreparationError) as long_value:
        validate_template("reminder", {"title": "x" * 121, "due_local": "now"})
    assert long_value.value.code == "variable_too_long"
    with pytest.raises(WhatsAppPreparationError) as bidi:
        validate_template(
            "reminder", {"title": "a‮b", "due_local": "now"}
        )
    assert bidi.value.code == "invalid_variable_content"
    with pytest.raises(WhatsAppPreparationError) as secret:
        validate_template(
            "support_reply", {"message": "api_key: sk-live-abcdef123456"}
        )
    assert secret.value.code == "secret_content_forbidden"


def test_consent_opt_out_and_withdrawal_propagation():
    record = consent_record("owner-1", "tester-a", "reminder", "in_app", True, NOW)
    assert record["opted_in"] is True and record["durable"] is False
    with pytest.raises(WhatsAppPreparationError) as phone:
        consent_record("owner-1", "+963912345678", "reminder", "in_app", True, NOW)
    assert phone.value.code == "invalid_contact_label"
    with pytest.raises(WhatsAppPreparationError):
        consent_record("owner-1", "tester-b", "marketing", "in_app", True, NOW)

    withdrawn = consent_record("owner-1", "tester-a", "reminder", "in_app", False, NOW + 1)
    queued = [
        {"owner_user_id": "owner-1", "purpose": "reminder",
         "contact_label": "tester-a", "status": "queued"},
        {"owner_user_id": "owner-1", "purpose": "reminder",
         "contact_label": "tester-b", "status": "queued"},
        {"owner_user_id": "owner-2", "purpose": "reminder",
         "contact_label": "tester-a", "status": "queued"},
        {"owner_user_id": "owner-1", "purpose": "support_reply",
         "contact_label": "tester-a", "status": "queued"},
    ]
    result = propagate_withdrawal(withdrawn, queued)
    # Only the exact (owner, purpose, contact) triple is suppressed.
    assert [(item["owner_user_id"], item["contact_label"]) for item in result["suppressed"]] == [
        ("owner-1", "tester-a")
    ]
    assert len(result["remaining"]) == 3
    assert all(item["status"] == "queued" for item in result["remaining"])
    assert result["external_delivery"] is False

    # A record without a contact label and a queue entry without owner/purpose
    # fail closed instead of guessing whose queue to touch.
    with pytest.raises(WhatsAppPreparationError) as no_label:
        propagate_withdrawal(
            {"opted_in": False, "owner_user_id": "owner-1", "purpose": "reminder"},
            queued[:1],
        )
    assert no_label.value.code == "invalid_contact_label"
    with pytest.raises(WhatsAppPreparationError) as bare_queue:
        propagate_withdrawal(withdrawn, [{"contact_label": "tester-a"}])
    assert bare_queue.value.code == "invalid_queue"


def test_conversation_window_is_explicit_and_boundary_safe():
    closed = conversation_window(None, NOW)
    assert closed["in_window"] is False and closed["expires_at"] is None
    opened = conversation_window(NOW - 60, NOW)
    assert opened["in_window"] is True
    assert opened["allowed_scope"] == "free_form_replies"
    assert opened["expires_at"] == NOW - 60 + 86400
    boundary = conversation_window(NOW - 86400, NOW)
    assert boundary["in_window"] is False
    assert boundary["allowed_scope"] == "approved_templates_only"


def test_simulator_states_stay_separate_and_never_claim_delivery():
    consent = consent_record("owner-1", "tester-a", "reminder", "in_app", True, NOW)
    window = conversation_window(NOW - 60, NOW)
    seen = set()
    for outcome in ("accepted", "read", "failed", "blocked", "template_rejected"):
        result = simulate_outbound(
            "reminder", VARIABLES["reminder"],
            consent=consent, window=window, outcome=outcome,
        )
        assert result["simulated"] is True and result["live"] is False
        assert result["network_used"] is False and result["external_delivery"] is False
        seen.add(result["delivery_state"])
    assert len(seen) == 5
    assert "simulated_read" in seen and "simulated_accepted" in seen

    no_consent = simulate_outbound(
        "reminder", VARIABLES["reminder"],
        consent={"opted_in": False}, window=window,
    )
    assert no_consent["delivery_state"] == "blocked_no_consent"
    outside = simulate_outbound(
        "reminder", VARIABLES["reminder"],
        consent=consent, window=conversation_window(None, NOW),
    )
    assert outside["delivery_state"] == "blocked_outside_window"
    with pytest.raises(WhatsAppPreparationError):
        simulate_outbound(
            "reminder", VARIABLES["reminder"],
            consent=consent, window=window, outcome="sent",
        )


def test_whatsapp_api_is_local_only_and_has_no_send_route(monkeypatch):
    monkeypatch.setenv(WHATSAPP_BUSINESS_ACCOUNT_ENV, "synthetic-business-id")
    monkeypatch.setenv(WHATSAPP_ACCESS_TOKEN_ENV, "synthetic-not-a-real-token")
    app = create_app(":memory:", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/channels/whatsapp/readiness").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "whatsapp-prep", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}

        readiness = client.get("/api/channels/whatsapp/readiness")
        assert readiness.status_code == 200
        assert readiness.json()["enabled"] is False
        assert "synthetic-not-a-real-token" not in readiness.text
        assert "synthetic-business-id" not in readiness.text

        catalog = client.get("/api/channels").json()
        assert catalog["live"] is False and catalog["external_delivery"] is False
        providers = {item["provider"] for item in catalog["items"]}
        assert providers == {"telegram", "whatsapp"}

        templates = client.get("/api/channels/whatsapp/templates").json()
        assert len(templates["items"]) == 5
        assert templates["live"] is False

        validated = client.post(
            "/api/channels/whatsapp/validate-template",
            headers=headers,
            json={"template_id": "reminder", "variables": VARIABLES["reminder"]},
        )
        assert validated.status_code == 200
        assert validated.json()["live"] is False

        simulated = client.post(
            "/api/channels/whatsapp/simulate",
            headers=headers,
            json={
                "template_id": "reminder", "variables": VARIABLES["reminder"],
                "contact_label": "tester-a", "opted_in": True,
                "window_opened_at": NOW - 60, "outcome": "accepted",
            },
        )
        assert simulated.status_code == 200
        payload = simulated.json()
        assert payload["simulated"] is True and payload["live"] is False
        assert payload["delivery_state"] == "simulated_accepted"

        # There is deliberately no send/publish/queue endpoint on WhatsApp.
        for path in (
            "/api/channels/whatsapp/send",
            "/api/channels/whatsapp/publish",
            "/api/channels/whatsapp/queue",
        ):
            assert client.post(path, headers=headers, json={}).status_code in {404, 405}


def test_consent_is_bound_to_owner_and_template_purpose():
    from rex.whatsapp import CONSENT_PURPOSES

    # Consent purposes align one-to-one with template categories.
    assert set(CONSENT_PURPOSES) == {t["category"] for t in TEMPLATES.values()}
    window = conversation_window(NOW - 60, NOW)
    consent = consent_record("owner-1", "tester-a", "reminder", "in_app", True, NOW)

    accepted = simulate_outbound(
        "reminder", VARIABLES["reminder"], consent=consent, window=window,
        owner="owner-1",
    )
    assert accepted["delivery_state"] == "simulated_accepted"

    # Same consent, simulated by a different owner: blocked.
    wrong_owner = simulate_outbound(
        "reminder", VARIABLES["reminder"], consent=consent, window=window,
        owner="owner-2",
    )
    assert wrong_owner["delivery_state"] == "blocked_owner_mismatch"

    # Consent granted for another purpose never satisfies this template.
    support = consent_record("owner-1", "tester-a", "support_reply", "in_app", True, NOW)
    wrong_purpose = simulate_outbound(
        "reminder", VARIABLES["reminder"], consent=support, window=window,
        owner="owner-1",
    )
    assert wrong_purpose["delivery_state"] == "blocked_purpose_mismatch"

    # A bare consent dict fails closed: no owner identity -> owner gate;
    # with no owner argument passed -> purpose gate. Never accepted.
    bare = simulate_outbound(
        "reminder", VARIABLES["reminder"], consent={"opted_in": True},
        window=window, owner="owner-1",
    )
    assert bare["delivery_state"] == "blocked_owner_mismatch"
    bare_no_owner = simulate_outbound(
        "reminder", VARIABLES["reminder"], consent={"opted_in": True},
        window=window,
    )
    assert bare_no_owner["delivery_state"] == "blocked_purpose_mismatch"

    # Withdrawal in one purpose never suppresses another purpose's queue.
    withdrawn = consent_record("owner-1", "tester-a", "reminder", "in_app", False, NOW)
    queued = [
        {"owner_user_id": "owner-1", "purpose": "support_reply",
         "contact_label": "tester-a", "status": "queued"},
    ]
    assert propagate_withdrawal(withdrawn, queued)["suppressed"] == []


def test_conversation_window_rejects_future_infinite_and_bool_timestamps():
    with pytest.raises(WhatsAppPreparationError) as future:
        conversation_window(NOW + 10 * 86400, NOW)
    assert future.value.code == "invalid_window"
    with pytest.raises(WhatsAppPreparationError):
        conversation_window(float("inf"), NOW)
    with pytest.raises(WhatsAppPreparationError):
        conversation_window(NOW - 60, float("nan"))
    with pytest.raises(WhatsAppPreparationError):
        conversation_window(True, NOW)
    with pytest.raises(WhatsAppPreparationError):
        conversation_window(NOW - 60, True)
    # Small clock skew is tolerated; beyond it the opening is rejected.
    skewed = conversation_window(NOW + 60, NOW)
    assert skewed["in_window"] is True
    with pytest.raises(WhatsAppPreparationError):
        conversation_window(NOW + 301, NOW)


def test_consent_record_rejects_bool_and_nonfinite_time():
    with pytest.raises(WhatsAppPreparationError) as bool_time:
        consent_record("owner-1", "tester-a", "reminder", "in_app", True, True)
    assert bool_time.value.code == "invalid_consent"
    with pytest.raises(WhatsAppPreparationError):
        consent_record("owner-1", "tester-a", "reminder", "in_app", True, float("inf"))
    with pytest.raises(WhatsAppPreparationError):
        consent_record("owner-1", "tester-a", "reminder", "in_app", True, float("nan"))


def test_bidi_safe_claim_matches_actual_validation():
    # The claim covers explicit direction marks, zero-width characters, and
    # C1 controls in addition to overrides/isolates and C0 controls.
    for attack in (
        "a‎b",   # LRM
        "a‏b",   # RLM
        "a​b",   # ZWSP
        "﻿bom",        # BOM/ZWNBSP
        "ab",     # C1 NEL
        "a‮b",   # RLO override
        "a⁦b",   # LRI isolate
    ):
        with pytest.raises(WhatsAppPreparationError) as rejected:
            validate_template("reminder", {"title": attack, "due_local": "now"})
        assert rejected.value.code == "invalid_variable_content", repr(attack)
    # Legitimate Arabic-script shaping joiners stay allowed.
    validated = validate_template(
        "reminder", {"title": "مـوسـم", "due_local": "now"}
    )
    assert validated["bidi_safe"] is True
