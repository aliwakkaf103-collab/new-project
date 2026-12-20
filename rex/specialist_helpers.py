"""Rex specialist helpers — bounded delegation core (disabled, unwired).

Proves the proposal rules mechanically: bounded delegation (depth 1),
per-specialist tool allowlists, owner scope, approval gates for
write/external actions (fingerprint-bound, single-use, expiring),
step budgets, one-fix-round anti-loop cap, and a hash-chained audit log.
ENABLED=False; not wired into service/model/tools. Tool names need catalog mapping at integration.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field

ENABLED = False
MAX_DEPTH = 1
MAX_FIX_ROUNDS = 1
APPROVAL_TTL_SECONDS = 300

# tool -> kind: "read" runs inside allowlist+scope; "write"/"external"
# always need owner approval. Anything unlisted is denied.
SPECIALISTS: dict[str, dict[str, str]] = {
    "research": {"web.search": "read", "web.fetch_readonly": "read",
                 "memory.search": "read"},
    "files": {"file.list": "read", "file.search": "read",
              "file.summarise": "read", "file.write": "write",
              "file.move": "write"},  # file.delete deliberately absent
    "scheduling": {"task.list": "read", "calendar.freebusy": "read",
                   "reminder.list": "read", "task.create": "write",
                   "reminder.create": "write", "calendar.create": "write"},
    "voice": {"voice.transcribe_local": "read",
              "voice.synthesise_local": "read"},
    "channels": {"channel.status": "read", "channel.send_draft": "external"},
}


class Denied(Exception):
    """Fail-closed refusal; message is safe to show (no data leak)."""


def _hash(payload: object) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass
class AuditLog:
    events: list[dict] = field(default_factory=list)

    def append(self, kind: str, owner_id: str, specialist: str,
               tool: str = "") -> None:
        prev = self.events[-1]["hash"] if self.events else "GENESIS"
        event = {"seq": len(self.events), "kind": kind, "owner": owner_id,
                 "specialist": specialist, "tool": tool, "prev": prev}
        event["hash"] = _hash(event)
        self.events.append(event)

    def verify(self) -> bool:
        prev = "GENESIS"
        for i, event in enumerate(self.events):
            body = {k: v for k, v in event.items() if k != "hash"}
            if event["seq"] != i or event["prev"] != prev:
                return False
            if not hmac.compare_digest(event["hash"], _hash(body)):
                return False
            prev = event["hash"]
        return True


@dataclass
class Approval:
    fingerprint: str
    owner_id: str
    expires_at: float
    used: bool = False


@dataclass
class Run:
    owner_id: str
    specialist: str
    allowed_tools: frozenset
    budget_steps: int
    depth: int = 1
    steps_used: int = 0
    fix_rounds_used: int = 0
    status: str = "running"  # running | done | rejected | blocked


class Coordinator:
    def __init__(self, audit: AuditLog | None = None) -> None:
        self.audit = audit or AuditLog()
        self.approvals: dict[str, Approval] = {}

    # -- delegation -----------------------------------------------------
    def delegate(self, owner_id: str, specialist: str, tools: list[str],
                 budget_steps: int = 10, depth: int = 1) -> Run:
        if depth > MAX_DEPTH:
            self.audit.append("deny_depth", owner_id, specialist)
            raise Denied("specialists cannot delegate further")
        registry = SPECIALISTS.get(specialist)
        if registry is None:
            self.audit.append("deny_unknown_specialist", owner_id, specialist)
            raise Denied("unknown specialist")
        extra = [t for t in tools if t not in registry]
        if extra:
            self.audit.append("deny_tool_not_allowlisted", owner_id, specialist)
            raise Denied(f"tools outside allowlist: {sorted(extra)}")
        if budget_steps <= 0:
            raise Denied("budget must be positive")
        self.audit.append("delegate", owner_id, specialist)
        return Run(owner_id, specialist, frozenset(tools), budget_steps, depth)

    # -- approval -------------------------------------------------------
    def request_approval(self, run: Run, tool: str, payload: dict,
                         now: float | None = None) -> str:
        """Create a single-use approval bound to the exact payload."""
        now = time.time() if now is None else now
        fp = _hash({"owner": run.owner_id, "specialist": run.specialist,
                    "tool": tool, "payload": payload})
        self.approvals[fp] = Approval(fp, run.owner_id,
                                      now + APPROVAL_TTL_SECONDS)
        self.audit.append("approval_requested", run.owner_id,
                          run.specialist, tool)
        return fp

    # -- tool execution (fictional executor) ----------------------------
    def call_tool(self, run: Run, tool: str, resource_owner: str,
                  payload: dict | None = None, approval_fp: str = "",
                  now: float | None = None) -> str:
        now = time.time() if now is None else now
        payload = payload or {}
        if run.status != "running":
            raise Denied(f"run is {run.status}")
        if run.steps_used >= run.budget_steps:
            run.status = "blocked"
            self.audit.append("deny_budget", run.owner_id, run.specialist, tool)
            raise Denied("step budget exhausted; document and move on")
        if tool not in run.allowed_tools:
            self.audit.append("deny_tool", run.owner_id, run.specialist, tool)
            raise Denied("tool not in this run's allowlist")
        if resource_owner != run.owner_id:
            # Fail closed, no existence leak.
            self.audit.append("deny_cross_owner", run.owner_id,
                              run.specialist, tool)
            raise Denied("resource not accessible")
        kind = SPECIALISTS[run.specialist][tool]
        if kind in ("write", "external"):
            approval = self.approvals.get(approval_fp)
            expected = _hash({"owner": run.owner_id,
                              "specialist": run.specialist, "tool": tool,
                              "payload": payload})
            if (approval is None or approval.used
                    or approval.expires_at < now
                    or approval.owner_id != run.owner_id
                    or not hmac.compare_digest(approval.fingerprint, expected)):
                self.audit.append("deny_no_approval", run.owner_id,
                                  run.specialist, tool)
                raise Denied("write/external action needs valid approval")
            approval.used = True  # single-use
        run.steps_used += 1
        self.audit.append("tool_call", run.owner_id, run.specialist, tool)
        return f"ok:{tool}"  # fictional result, no real data

    # -- anti-loop ------------------------------------------------------
    def review_outcome(self, run: Run, accepted: bool) -> str:
        """One review, at most one fix round, then accept/reject and move on."""
        if accepted:
            run.status = "done"
            self.audit.append("accepted", run.owner_id, run.specialist)
            return "accepted"
        if run.fix_rounds_used < MAX_FIX_ROUNDS:
            run.fix_rounds_used += 1
            self.audit.append("fix_round", run.owner_id, run.specialist)
            return "one fix round granted"
        run.status = "rejected"
        self.audit.append("rejected", run.owner_id, run.specialist)
        return "rejected after fix cap; move to next task"
