from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import rex.specialists as specialists_module
from rex.app import create_app
from rex.specialists import (
    MAX_PROPOSAL_BYTES,
    SpecialistError,
    SpecialistVerdict,
    mutual_review,
    review_local_proposal,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_specialists_review_read_and_write_without_executing():
    read = review_local_proposal("memory.search", {"query": "العربية"}, NOW)
    assert read["review_approved"] is True
    assert read["requires_approval"] is False
    assert read["normalized"] == {
        "tool": "memory.search", "arguments": {"query": "العربية"}
    }
    assert read["executed"] is False and read["approval_created"] is False
    assert read["live"] is False and read["external_action"] is False
    assert read["cross_review"] == {
        "safety_reviewed_domain": True,
        "domain_reviewed_safety": True,
        "safety_veto": False,
        "domain_veto": False,
        "approval_requirement_agreement": True,
        "mutual_veto": True,
    }

    write = review_local_proposal(
        "task.create", {"title": "review only", "due_at": NOW + 60}, NOW
    )
    assert write["review_approved"] is True
    assert write["requires_approval"] is True
    assert write["normalized"]["tool"] == "task.create"
    assert write["normalized"]["arguments"]["title"] == "review only"
    assert write["executed"] is False and write["approval_created"] is False


def test_one_specialist_can_veto_and_bounds_are_enforced():
    invalid = review_local_proposal("task.create", {"title": "missing due"}, NOW)
    verdicts = {item["specialist"]: item for item in invalid["specialists"]}
    assert verdicts["safety"]["approved"] is True
    assert verdicts["domain"]["approved"] is False
    assert invalid["review_approved"] is False
    assert invalid["normalized"] is None

    unknown = review_local_proposal("shell", {"command": "not allowed"}, NOW)
    assert unknown["review_approved"] is False
    assert all(not item["approved"] for item in unknown["specialists"])

    oversized = review_local_proposal(
        "memory.search", {"query": "x" * MAX_PROPOSAL_BYTES}, NOW
    )
    assert oversized["review_approved"] is False
    assert any("size bound" in finding for finding in oversized["findings"])

    safety = SpecialistVerdict("safety", True)
    domain = SpecialistVerdict("domain", False, ("independent domain veto",))
    vetoed = mutual_review("memory.search", (safety, domain))
    assert vetoed["review_approved"] is False
    assert vetoed["executed"] is False
    assert any("independent domain veto" in finding for finding in vetoed["findings"])
    assert vetoed["cross_review"]["domain_veto"] is True


def test_specialist_api_requires_auth_csrf_and_has_no_side_effects(tmp_path):
    app = create_app(tmp_path / "specialists.db", clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.get("/api/specialists").status_code == 401
        signup = client.post(
            "/api/auth/signup",
            json={"name": "specialist-api", "password": "synthetic-password"},
        )
        assert signup.status_code == 200
        headers = {"X-Rex-CSRF": signup.json()["csrf"]}
        catalog = client.get("/api/specialists")
        assert catalog.status_code == 200
        assert [item["id"] for item in catalog.json()["items"]] == ["safety", "domain"]
        assert catalog.json()["live"] is False

        proposal = {
            "tool": "task.create",
            "arguments": {"title": "must not execute", "due_at": NOW + 60},
        }
        assert client.post("/api/specialists/review", json=proposal).status_code == 403
        reviewed = client.post(
            "/api/specialists/review", headers=headers, json=proposal
        )
        assert reviewed.status_code == 200
        assert reviewed.json()["review_approved"] is True
        assert reviewed.json()["requires_approval"] is True
        assert reviewed.json()["approval_created"] is False
        assert reviewed.json()["executed"] is False
        assert client.get("/api/tasks").json()["items"] == []
        assert client.get("/api/approvals").json()["items"] == []

        rejected = client.post(
            "/api/specialists/review",
            headers=headers,
            json={"tool": "publish", "arguments": {}},
        )
        assert rejected.status_code == 200
        assert rejected.json()["review_approved"] is False
        assert rejected.json()["normalized"] is None


def test_reviewer_failure_is_a_veto_and_other_helper_still_runs(monkeypatch):
    calls = []

    def broken_safety(tool, arguments):
        del tool, arguments
        calls.append("safety")
        raise RuntimeError("safety unavailable")

    def domain_ok(tool, arguments, now):
        del tool, arguments, now
        calls.append("domain")
        return SpecialistVerdict(
            "domain", True, ("domain passed",), {"query": "x"}, False
        )

    monkeypatch.setattr(specialists_module, "safety_specialist", broken_safety)
    monkeypatch.setattr(specialists_module, "domain_specialist", domain_ok)
    result = specialists_module.review_local_proposal(
        "memory.search", {"query": "x"}, NOW
    )
    assert calls == ["safety", "domain"]
    assert result["review_approved"] is False
    assert result["normalized"] is None
    assert result["cross_review"]["safety_veto"] is True
    assert result["cross_review"]["domain_veto"] is False
    assert any("safety review failed" in finding for finding in result["findings"])


def test_mutual_review_rejects_forged_or_inconsistent_verdicts():
    safety = SpecialistVerdict("safety", True, requires_approval=False)
    forged = SpecialistVerdict(
        "domain", True, ("forged approval",), "not-an-object", False
    )
    result = mutual_review("memory.search", (safety, forged))
    assert result["review_approved"] is False
    assert result["normalized"] is None
    assert any("invalid validated arguments" in finding for finding in result["findings"])

    disagreement = SpecialistVerdict(
        "domain", True, ("approval mismatch",), {"query": "x"}, True
    )
    result = mutual_review("memory.search", (safety, disagreement))
    assert result["review_approved"] is False
    assert result["cross_review"]["approval_requirement_agreement"] is False

    with pytest.raises(SpecialistError):
        mutual_review("memory.search", (safety, safety))


def test_specialist_rejects_non_json_numbers_without_execution():
    result = review_local_proposal(
        "memory.search", {"query": float("nan")}, NOW
    )
    assert result["review_approved"] is False
    assert result["executed"] is False
    assert result["approval_created"] is False
    assert any("not valid bounded JSON" in finding for finding in result["findings"])
