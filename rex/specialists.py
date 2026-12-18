"""Deterministic local specialist reviews for Rex tool proposals.

The safety and domain helpers inspect the same proposal independently.  Their
verdicts are cross-checked with a mutual veto: one rejection is enough to stop
the proposal.  This is not an autonomous agent or a model review.  It never
executes a tool, creates an approval, contacts a provider, or changes user data.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .store import StoreError
from .tools import (
    READ_ONLY_TOOLS,
    TOOL_DEFINITIONS,
    WRITE_TOOLS,
    ToolError,
    normalize_tool_call,
)

SPECIALIST_IDS = ("safety", "domain")
MAX_PROPOSAL_BYTES = 4000


class SpecialistError(ValueError):
    pass


@dataclass(frozen=True)
class SpecialistVerdict:
    specialist: str
    approved: bool
    findings: tuple[str, ...] = ()
    normalized_arguments: dict[str, Any] | None = None
    requires_approval: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "specialist": self.specialist,
            "approved": self.approved,
            "findings": list(self.findings),
            "requires_approval": self.requires_approval,
        }


def _rejected(specialist: str, finding: str, requires_approval: bool = False) -> SpecialistVerdict:
    return SpecialistVerdict(
        specialist=specialist,
        approved=False,
        findings=(finding,),
        requires_approval=requires_approval,
    )


def safety_specialist(tool: Any, arguments: Any) -> SpecialistVerdict:
    """Check only the local tool allowlist and bounded JSON proposal shape."""
    requires_approval = isinstance(tool, str) and tool in WRITE_TOOLS
    if not isinstance(tool, str) or tool not in TOOL_DEFINITIONS:
        return _rejected("safety", "tool is not on the local allowlist", requires_approval)
    if not isinstance(arguments, dict):
        return _rejected("safety", "proposal arguments must be an object", requires_approval)
    if tool not in READ_ONLY_TOOLS | WRITE_TOOLS:
        return _rejected("safety", "tool has no declared local execution class", requires_approval)
    try:
        size = len(json.dumps(
            arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8"))
    except (TypeError, ValueError, UnicodeEncodeError, OverflowError):
        return _rejected("safety", "proposal arguments are not valid bounded JSON", requires_approval)
    if size > MAX_PROPOSAL_BYTES:
        return _rejected("safety", "proposal exceeds the review size bound", requires_approval)
    return SpecialistVerdict(
        specialist="safety",
        approved=True,
        findings=("local allowlist and proposal bound passed",),
        requires_approval=requires_approval,
    )


def domain_specialist(tool: Any, arguments: Any, now: float) -> SpecialistVerdict:
    """Validate tool-specific arguments without executing the tool."""
    requires_approval = isinstance(tool, str) and tool in WRITE_TOOLS
    if not isinstance(tool, str) or not isinstance(arguments, dict):
        return _rejected("domain", "tool and arguments have invalid shapes", requires_approval)
    try:
        _normalized_tool, normalized = normalize_tool_call(tool, arguments, now)
    except (ToolError, StoreError, TypeError, ValueError) as exc:
        return _rejected("domain", str(exc), requires_approval)
    return SpecialistVerdict(
        specialist="domain",
        approved=True,
        findings=("tool-specific argument validation passed",),
        normalized_arguments=normalized,
        requires_approval=requires_approval,
    )


def mutual_review(
    tool: Any, verdicts: tuple[SpecialistVerdict, SpecialistVerdict]
) -> dict[str, Any]:
    """Combine two verdicts; any disagreement or veto rejects the proposal."""
    if len(verdicts) != 2 or any(
        not isinstance(verdict, SpecialistVerdict) for verdict in verdicts
    ):
        raise SpecialistError("exactly one safety and one domain verdict are required")
    by_id = {verdict.specialist: verdict for verdict in verdicts}
    if set(by_id) != set(SPECIALIST_IDS):
        raise SpecialistError("exactly one safety and one domain verdict are required")
    safety = by_id["safety"]
    domain = by_id["domain"]
    expected_approval = isinstance(tool, str) and tool in WRITE_TOOLS
    consistency_findings = []
    approval_requirements_agree = (
        isinstance(safety.requires_approval, bool)
        and isinstance(domain.requires_approval, bool)
        and safety.requires_approval == expected_approval
        and domain.requires_approval == expected_approval
    )
    if not approval_requirements_agree:
        consistency_findings.append("specialists disagree about approval requirements")
    if domain.approved and domain.normalized_arguments is None:
        consistency_findings.append("domain approval has no validated arguments")
    elif domain.approved and not isinstance(domain.normalized_arguments, dict):
        consistency_findings.append("domain approval has invalid validated arguments")
    approved = (
        safety.approved is True
        and domain.approved is True
        and not consistency_findings
        and isinstance(tool, str)
        and tool in TOOL_DEFINITIONS
    )
    findings = [
        f"{verdict.specialist}: {finding}"
        for verdict in verdicts
        for finding in verdict.findings
    ]
    findings.extend(consistency_findings)
    if not approved:
        findings.append("mutual veto: proposal was not accepted for execution")
    normalized = None
    if approved:
        normalized = {"tool": tool, "arguments": domain.normalized_arguments}
    return {
        "mode": "local_review",
        "live": False,
        "external_action": False,
        "executed": False,
        "review_approved": approved,
        "requires_approval": expected_approval,
        "approval_created": False,
        "specialists": [verdict.as_dict() for verdict in verdicts],
        "cross_review": {
            "safety_reviewed_domain": True,
            "domain_reviewed_safety": True,
            "safety_veto": not safety.approved,
            "domain_veto": not domain.approved,
            "approval_requirement_agreement": approval_requirements_agree,
            "mutual_veto": True,
        },
        "findings": findings,
        "normalized": normalized,
    }


def review_local_proposal(tool: Any, arguments: Any, now: float) -> dict[str, Any]:
    """Run both helpers; a broken helper is a veto, never a pass."""
    requires_approval = isinstance(tool, str) and tool in WRITE_TOOLS
    try:
        safety = safety_specialist(tool, arguments)
    except Exception as exc:
        safety = _rejected("safety", f"safety review failed: {exc}"[:200], requires_approval)
    try:
        domain = domain_specialist(tool, arguments, now)
    except Exception as exc:
        domain = _rejected("domain", f"domain review failed: {exc}"[:200], requires_approval)
    return mutual_review(tool, (safety, domain))


def specialist_catalog() -> list[dict[str, Any]]:
    """Describe the two deterministic helpers without enabling an agent loop."""
    return [
        {
            "id": "safety",
            "scope": "local allowlist and bounded proposal shape",
            "live": False,
            "external_action": False,
        },
        {
            "id": "domain",
            "scope": "existing local tool argument validation",
            "live": False,
            "external_action": False,
        },
    ]


__all__ = [
    "MAX_PROPOSAL_BYTES",
    "SPECIALIST_IDS",
    "SpecialistError",
    "SpecialistVerdict",
    "domain_specialist",
    "mutual_review",
    "review_local_proposal",
    "safety_specialist",
    "specialist_catalog",
]
