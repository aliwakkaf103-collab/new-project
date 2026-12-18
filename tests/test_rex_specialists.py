from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from rex.app import create_app
from rex.specialists import (
    MAX_PROPOSAL_BYTES,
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
